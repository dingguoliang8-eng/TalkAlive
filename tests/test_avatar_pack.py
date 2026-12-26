"""End-to-end & deterministic spec tests for skills/avatar-pack (1080p start-end-locked I2V)."""

from __future__ import annotations

import base64
import hashlib
import json
import pickle
import shutil
import subprocess
import tempfile
from pathlib import Path

from click.testing import CliRunner
import cv2
import numpy as np
import pytest
import yaml

from avatar_pack.adapter import DEFAULT_ENDPOINT_BLEND, export_adapter, verify_adapter
from avatar_pack.bake import bake_pack, verify_baked_avatar
from avatar_pack.cli import main as cli_main
from avatar_pack.errors import InputError, QAFailure, RuntimeFailure
from avatar_pack.media import DEFAULT_CRF, encoding_args, keyframe_indices, read_frames, write_frames
from avatar_pack.pipeline import Pipeline
from avatar_pack.precheck import (
    FRAMING_SELF_CHECK_REMINDER,
    precheck_anchor,
    precheck_photo,
    precheck_source_photo,
)
from avatar_pack import vision as avatar_vision
from avatar_pack.prompts import (
    anchor_negative_constraints,
    anchor_prompt,
    load_prompts,
    state_video_prompt,
)
from avatar_pack.providers import (
    HttpTemplateProvider,
    LocalImportProvider,
    VideoGenProvider,
    create_provider,
)
from avatar_pack.seamlock import DEFAULT_BLEND_FRAMES, seamlock_frames
from avatar_pack.spec import (
    ACTION_STATES,
    STATE_ORDER,
    SYNTH_IDLE_FALLBACK_WARNING,
    ProjectSpec,
    load_spec,
)
from avatar_pack.verify import splice_boundaries_are_keyframes
from runtime.emotions import load_emotion_profile


def _make_base_canvas(width: int = 1080, height: int = 1920) -> np.ndarray:
    """Deterministic synthetic studio portrait canvas (zero real-person likeness)."""
    canvas = np.full((height, width, 3), (32, 36, 44), dtype=np.uint8)
    tx1, ty1 = int(width * 0.28), int(height * 0.34)
    tx2, ty2 = int(width * 0.72), int(height * 0.90)
    cv2.rectangle(canvas, (tx1, ty1), (tx2, ty2), (56, 64, 78), -1)
    cx, cy = width // 2, int(height * 0.24)
    r = int(width * 0.14)
    cv2.circle(canvas, (cx, cy), r, (145, 160, 180), -1)
    return canvas


def _synthesize_test_clip(
    out_path: Path,
    base_frame: np.ndarray,
    state_index: int,
    *,
    frames: int = 24,
    fps: int = 24,
) -> Path:
    """Synthesize a clean looping clip anchored to base_frame at start & end."""
    h, w = base_frame.shape[:2]
    seq: list[np.ndarray] = []
    for i in range(frames):
        frame = base_frame.copy()
        if 4 <= i <= frames - 5:
            t = (i - 4) / max(1, frames - 9)
            phase = float(np.sin(np.pi * t))
            if phase > 0.05:
                cx = int(w * (0.36 + 0.03 * (state_index % 4)) + 16 * phase)
                cy = int(h * 0.62 - 24 * phase)
                rad = max(8, w // 30)
                color = (60 + (state_index * 13) % 40, 75, 92)
                cv2.circle(frame, (cx % w, cy % h), rad, color, -1)
        seq.append(frame)
    return write_frames(seq, out_path, fps=fps, preset="veryfast", crf=18)


def test_prompts_template_contains_whitelist_blacklist_and_1080p_i2v_route():
    """prompts_9states.json must keep only the verified google_omni_1_2_flash preset in recommended_presets."""
    prompts = load_prompts()
    assert prompts["schema_version"] == "2.0"
    assert prompts["route"] == "native_1080p_start_end_locked_i2v"
    assert "recommended_model" not in prompts
    serialized = json.dumps({k: v for k, v in prompts.items() if k != "_path"}, ensure_ascii=False)
    serialized_lower = serialized.lower()
    assert "gflow" not in serialized_lower
    assert "/users/" not in serialized_lower
    assert "/home/" not in serialized_lower
    assert "~/" not in serialized_lower
    presets = prompts["recommended_presets"]
    assert set(presets.keys()) == {"google_omni_1_2_flash"}
    omni = presets["google_omni_1_2_flash"]
    assert omni["id"] == "omni-1.2-flash"
    assert omni["model"] == "Google Omni 1.2 Flash"
    assert omni["spec"] == "examples/project.local_import.yaml"
    assert omni["duration"] == 4
    assert omni["aspect"] == "9:16"
    assert omni["start_end_lock"] is True
    assert omni["status"] == "verified"
    assert len(prompts["appearance_whitelist"]) >= 4
    assert len(prompts["accessory_blacklist"]) >= 3
    for state in STATE_ORDER:
        vp = state_video_prompt(prompts, state)
        assert "1080x1920" in vp
        assert "bare wrist" in vp.lower()
        assert "wristwatch" in vp.lower()
        assert "eye contact" in vp.lower()


def test_providers_implement_videogen_protocol_and_http_template(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    spec_local = ProjectSpec(
        character_id="demo",
        output_root=tmp_path,
        provider={"kind": "local_import", "import_dir": tmp_path},
    )
    local_p = create_provider(spec_local)
    assert isinstance(local_p, LocalImportProvider)
    assert isinstance(local_p, VideoGenProvider)
    assert local_p.doctor()["ok"] is True

    spec_http = ProjectSpec(
        character_id="demo",
        output_root=tmp_path,
        provider={
            "kind": "http_template",
            "endpoint_url": "https://api.example.test",
            "api_key_env": "TEST_AVATAR_KEY",
        },
    )
    monkeypatch.setenv("TEST_AVATAR_KEY", "dummy-key")
    http_p = create_provider(spec_http)
    assert isinstance(http_p, HttpTemplateProvider)
    assert isinstance(http_p, VideoGenProvider)
    doc = http_p.doctor()
    assert doc["ok"] is True
    assert doc["api_key_present"] is True

    sample_bytes = b"fake-video-payload"
    monkeypatch.setattr(
        http_p,
        "_post_json",
        lambda path, payload: {"b64_json": base64.b64encode(sample_bytes).decode("ascii")},
    )
    start_img = tmp_path / "anchor.png"
    start_img.write_bytes(b"png-bytes")
    out_vid = tmp_path / "out.mp4"
    res = http_p.generate_video("prompt", start_img, start_img, out_vid)
    assert res["ok"] is True
    assert out_vid.read_bytes() == sample_bytes


@pytest.mark.slow
def test_local_import_build_verify_adapter_rebuild_and_bake_gates(monkeypatch: pytest.MonkeyPatch):
    """Real ffmpeg end-to-end test in /tmp with mandatory cleanup afterwards."""
    tmp_root = Path(tempfile.mkdtemp(prefix="talkalive-avatar-pack-e2e-"))
    try:
        input_dir = tmp_root / "inputs"
        output_root = tmp_root / "dist"
        input_dir.mkdir(parents=True)

        base = _make_base_canvas(1080, 1920)
        anchor_src = input_dir / "anchor.png"
        cv2.imwrite(str(anchor_src), base)

        for idx, state in enumerate(STATE_ORDER):
            _synthesize_test_clip(
                input_dir / f"demo_{state}.mp4",
                base,
                idx,
                frames=24,
                fps=24,
            )

        spec_file = tmp_root / "project.yaml"
        spec_data = {
            "character_id": "demo",
            "output_root": str(output_root),
            "frames": 24,
            "fps": 24,
            "provider": {
                "kind": "local_import",
                "import_dir": str(input_dir),
                "anchor_image": str(anchor_src),
            },
            "bake": {
                "engine": "musetalk",
                "worker_root": str(tmp_root / "worker"),
            },
        }
        spec_file.write_text(yaml.safe_dump(spec_data), encoding="utf-8")

        spec = load_spec(spec_file)
        pipeline = Pipeline(spec)

        img_res = pipeline.stage_images()
        assert img_res["status"] == "PASS"
        vid_res = pipeline.stage_videos()
        assert vid_res["status"] == "PASS"

        build_res = pipeline.stage_build(
            make_demo=True,
            engine="musetalk",
            adapter_frames=100,
            preset="veryfast",
        )
        assert build_res["status"] == "PASS"
        assert build_res["qa_status"] == "PASS"
        assert build_res["adapter_verify"] == "PASS"
        assert Path(build_res["splice_preview"]).is_file()

        pack_dir = Path(build_res["pack_dir"])
        qa_report = json.loads((pack_dir / "qa" / "qa_report.json").read_text(encoding="utf-8"))
        adapter_report = json.loads((pack_dir / "qa" / "adapter_report.json").read_text(encoding="utf-8"))
        assert qa_report["status"] == "PASS"
        assert qa_report["schema_version"] == "3.0"
        assert qa_report["summary"]["spec_ok"] is True
        assert qa_report["summary"]["boundary_keyframes_ok"] is True
        assert qa_report["summary"]["lossless_concat_ok"] is True
        assert qa_report["splice"]["lossless_concat_ok"] is True
        assert Path(qa_report["visual_review_targets"]["splice_preview"]).is_file()
        assert Path(qa_report["visual_review_targets"]["anchor"]).is_file()
        assert all(st["codec"]["faststart"] is True for st in qa_report["states"].values())
        assert adapter_report["status"] == "PASS"
        assert adapter_report["media_spec"]["fps"] == "25/1"
        assert adapter_report["media_spec"]["frame_count"] == 100
        assert adapter_report["engine"] == "musetalk"
        assert len(adapter_report["states"]) == 9

        runner = CliRunner()
        r_doc = runner.invoke(cli_main, ["doctor", "--spec", str(spec_file)])
        assert r_doc.exit_code == 0, r_doc.output
        assert json.loads(r_doc.output)["ok"] is True

        r_pre = runner.invoke(cli_main, ["precheck", str(anchor_src), "--mode", "photo", "--skip-cv"])
        assert r_pre.exit_code == 0, r_pre.output

        r_ver = runner.invoke(
            cli_main,
            ["verify", "--pack-dir", str(pack_dir), "--prefix", "demo", "--frames", "24"],
        )
        assert r_ver.exit_code == 0, r_ver.output
        assert json.loads(r_ver.output)["status"] == "PASS"

        r_va = runner.invoke(
            cli_main,
            [
                "verify-adapter",
                "--pack-dir",
                str(pack_dir),
                "--avatar-id",
                "demo",
                "--engine",
                "musetalk",
            ],
        )
        assert r_va.exit_code == 0, r_va.output
        cli_report = json.loads(r_va.output)
        assert cli_report["status"] == "PASS"
        assert cli_report["media_spec"]["width"] == 1080
        assert cli_report["media_spec"]["height"] == 1920
        assert cli_report["media_spec"]["frame_count"] == 100
        print("1080x1920 verify-adapter defaults: 100 frames at 25 fps, PASS CLI=0")

        r_bake_ok = runner.invoke(
            cli_main,
            [
                "bake",
                "--pack-dir",
                str(pack_dir),
                "--avatar-id",
                "demo",
                "--engine",
                "musetalk",
                "--dry-run",
            ],
        )
        assert r_bake_ok.exit_code == 0, r_bake_ok.output
        bake_payload = json.loads(r_bake_ok.output)
        assert bake_payload["status"] == "DRY_RUN"
        assert bake_payload["gates_passed"] is True
        assert len(bake_payload["states"]) == 9

        # Single-state rebuild reuses frozen common_anchor.png
        rebuild_res = pipeline.stage_rebuild(
            only_states=["happy"],
            engine="musetalk",
            adapter_frames=100,
            preset="veryfast",
        )
        assert rebuild_res["status"] == "PASS"

        # HARD GATE: engine mismatch MUST be rejected
        with pytest.raises(InputError, match="engine"):
            bake_pack(pack_dir, avatar_id="demo", engine="wav2lip", dry_run=True)

        # HARD GATE: quicktalk export+verify passes dry-run, non-dry-run refused without ENABLE_QUICKTALK=1
        export_adapter(
            pack_dir,
            pack_dir / "adapters" / "livetalking",
            avatar_id="demo",
            worker_model="quicktalk",
            prefix="demo",
            frames_count=100,
            preset="veryfast",
        )
        qt_va = verify_adapter(pack_dir, avatar_id="demo", engine="quicktalk", frames=100, preset="veryfast")
        assert qt_va["status"] == "PASS"
        monkeypatch.delenv("ENABLE_QUICKTALK", raising=False)
        with pytest.raises(InputError, match="ENABLE_QUICKTALK=1"):
            bake_pack(pack_dir, avatar_id="demo", engine="quicktalk", dry_run=False)

        export_adapter(
            pack_dir,
            pack_dir / "adapters" / "livetalking",
            avatar_id="demo",
            worker_model="musetalk",
            prefix="demo",
            frames_count=100,
            preset="veryfast",
        )
        assert verify_adapter(pack_dir, avatar_id="demo", engine="musetalk", frames=100, preset="veryfast")["status"] == "PASS"

        # HARD GATE: tampered 25fps adapter clip SHA-256 MUST be rejected
        clip_25 = pack_dir / "adapters" / "livetalking" / "clips_25fps" / "demo_happy.mp4"
        original_bytes = clip_25.read_bytes()
        clip_25.write_bytes(original_bytes + b"\x00")
        with pytest.raises(InputError, match="sha256 mismatch"):
            bake_pack(pack_dir, avatar_id="demo", engine="musetalk", dry_run=True)
        clip_25.write_bytes(original_bytes)

        # HARD GATE: tampered master clip SHA-256 MUST be rejected
        master_clip = pack_dir / "clips" / "demo_nod.mp4"
        orig_master = master_clip.read_bytes()
        master_clip.write_bytes(orig_master + b"\x01")
        with pytest.raises(InputError, match="sha256 mismatch"):
            bake_pack(pack_dir, avatar_id="demo", engine="musetalk", dry_run=True)
        master_clip.write_bytes(orig_master)

        # HARD GATE: missing qa_report.json MUST be rejected (CLI exit code 2)
        qa_path = pack_dir / "qa" / "qa_report.json"
        qa_backup = qa_path.read_text(encoding="utf-8")
        qa_path.unlink()
        r_missing_qa = runner.invoke(
            cli_main,
            ["bake", "--pack-dir", str(pack_dir), "--avatar-id", "demo", "--engine", "musetalk", "--dry-run"],
        )
        assert r_missing_qa.exit_code == 2
        assert "QA report missing" in r_missing_qa.output
        qa_path.write_text(qa_backup, encoding="utf-8")

        # HARD GATE: missing adapter_report.json MUST be rejected
        adapter_path = pack_dir / "qa" / "adapter_report.json"
        adapter_backup = adapter_path.read_text(encoding="utf-8")
        adapter_path.unlink()
        with pytest.raises(InputError, match="adapter report missing"):
            bake_pack(pack_dir, avatar_id="demo", engine="musetalk", dry_run=True)
        adapter_path.write_text(adapter_backup, encoding="utf-8")

        # Local GPU bake path invokes tools/bake_avatar.py, runs artifact QC, writes qa/bake_report.json
        from avatar_pack import bake as bake_mod

        fake_worker = tmp_root / "worker"
        (fake_worker / "tools").mkdir(parents=True)
        (fake_worker / "tools" / "bake_avatar.py").write_text("# stub\n", encoding="utf-8")
        out_avatars = fake_worker / "data" / "avatars"

        def fake_subprocess_run(cmd, **kwargs):
            if len(cmd) >= 3 and cmd[1] == "-c" and "torch.cuda.is_available" in cmd[2]:
                return subprocess.CompletedProcess(cmd, 0, stdout="True\n", stderr="")
            aid = cmd[cmd.index("--avatar-id") + 1]
            out_dir = Path(cmd[cmd.index("--output-dir") + 1]) / aid
            exp_frames = int(cmd[cmd.index("--expected-frames") + 1])
            (out_dir / "full_imgs").mkdir(parents=True, exist_ok=True)
            (out_dir / "mask").mkdir(parents=True, exist_ok=True)
            for idx in range(exp_frames):
                (out_dir / "full_imgs" / f"{idx:08d}.png").write_bytes(b"png")
                (out_dir / "mask" / f"{idx:08d}.png").write_bytes(b"png")
            with open(out_dir / "coords.pkl", "wb") as fh:
                pickle.dump([[0, 0, 10, 10]] * exp_frames, fh)
            with open(out_dir / "mask_coords.pkl", "wb") as fh:
                pickle.dump([[0, 0, 10, 10]] * exp_frames, fh)
            (out_dir / "latents.pt").write_bytes(b"stub-latents")
            (out_dir / "avator_info.json").write_text(json.dumps({"avatar_id": aid}), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout='{"status":"PASS"}\n', stderr="")

        monkeypatch.setattr(bake_mod.subprocess, "run", fake_subprocess_run)
        baked = bake_pack(
            pack_dir,
            avatar_id="demo",
            engine="musetalk",
            states=["idle", "happy"],
            worker_root=fake_worker,
            output_dir=out_avatars,
            dry_run=False,
        )
        assert baked["status"] == "PASS"
        assert (pack_dir / "qa" / "bake_report.json").is_file()
        assert baked["bake_qc"]["demo_idle"]["full_imgs"] == 100
        assert baked["bake_qc"]["demo_happy"]["mask"] == 100

        (out_avatars / "demo_idle" / "mask" / "00000099.png").unlink()
        with pytest.raises(RuntimeFailure, match="MuseTalk count mismatch"):
            verify_baked_avatar(out_avatars / "demo_idle", engine="musetalk", expected_frames=100)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def test_media_default_crf_is_8_and_configurable():
    assert DEFAULT_CRF == 8
    default_args = encoding_args(96)
    assert default_args[default_args.index("-crf") + 1] == "8"
    custom_args = encoding_args(96, crf=12)
    assert custom_args[custom_args.index("-crf") + 1] == "12"


def test_write_read_3gen_bt709_color_drift_under_threshold(tmp_path: Path):
    """3 generations of write_frames -> read_frames must stay <0.8 vs orig and <0.5 gen2->gen3."""
    h, w = 640, 360
    yy, xx = np.mgrid[0:h, 0:w]
    orig = np.stack(
        [
            np.clip(120 + (xx * 90) // w, 0, 255),
            np.clip(110 + (yy * 90) // h, 0, 255),
            np.clip(180 - ((xx + yy) * 70) // (w + h), 0, 255),
        ],
        axis=-1,
    ).astype(np.uint8)
    cv2.circle(orig, (180, 220), 90, (142, 165, 205), -1)
    cv2.rectangle(orig, (60, 360), (300, 580), (175, 130, 95), -1)

    orig_mean = orig.mean(axis=(0, 1))
    cur = orig.copy()
    gen_means: list[np.ndarray] = []

    for gen in range(1, 4):
        clip = tmp_path / f"gen_{gen}.mp4"
        write_frames([cur, cur, cur], clip, fps=24, preset="veryfast", crf=DEFAULT_CRF)
        decoded = read_frames(clip)
        assert len(decoded) == 3
        cur = decoded[0]
        m = cur.mean(axis=(0, 1))
        gen_means.append(m)
        max_drift = float(np.max(np.abs(m - orig_mean)))
        assert max_drift < 0.8, f"gen {gen} mean BGR drift {max_drift:.4f} >= 0.8"

    gen23_drift = float(np.max(np.abs(gen_means[2] - gen_means[1])))
    assert gen23_drift < 0.5, f"gen 2->3 mean BGR drift {gen23_drift:.4f} >= 0.5"


def test_seamlock_defaults_blend_3_color_alignment_and_strict_anchor_lock():
    assert DEFAULT_BLEND_FRAMES == 3
    assert DEFAULT_ENDPOINT_BLEND == 3

    anchor = np.full((240, 160, 3), (150, 145, 140), dtype=np.uint8)
    tinted = np.full((240, 160, 3), (145, 153, 140), dtype=np.uint8)
    frames = [tinted.copy() for _ in range(48)]

    locked = seamlock_frames(frames, anchor)
    assert np.array_equal(locked[0], anchor)
    assert np.array_equal(locked[-1], anchor)

    means = [f.mean(axis=(0, 1)) for f in locked[:16]]
    max_step = max(float(np.max(np.abs(means[i + 1] - means[i]))) for i in range(len(means) - 1))
    unaligned = seamlock_frames(frames, anchor, max_color_shift=0.0)
    unaligned_means = [f.mean(axis=(0, 1)) for f in unaligned[:16]]
    unaligned_step = max(
        float(np.max(np.abs(unaligned_means[i + 1] - unaligned_means[i])))
        for i in range(len(unaligned_means) - 1)
    )
    assert max_step <= 1.0
    assert max_step < unaligned_step


def test_stage_build_prefers_real_dynamic_idle_and_exports_scheme_a_fragment(tmp_path: Path):
    """When raw/{char}_idle.mp4 exists, stage_build uses it; falls back to synth_idle when missing."""
    base = _make_base_canvas(270, 480)
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    anchor_src = inputs / "anchor.png"
    cv2.imwrite(str(anchor_src), base)

    for idx, state in enumerate(ACTION_STATES, start=1):
        _synthesize_test_clip(inputs / f"demo_{state}.mp4", base, idx, frames=24, fps=24)

    out_dyn = tmp_path / "dist_dyn"
    spec_dyn = ProjectSpec(
        character_id="demo",
        output_root=out_dyn,
        frames=24,
        fps=24,
        provider={"kind": "local_import", "import_dir": inputs, "anchor_image": anchor_src},
        bake={"engine": "musetalk"},
    )
    pipe_dyn = Pipeline(spec_dyn)
    pipe_dyn.ensure_dirs()
    _synthesize_test_clip(pipe_dyn.raw_dir / "demo_idle.mp4", base, 9, frames=24, fps=24)

    res_dyn = pipe_dyn.stage_build(
        make_demo=False,
        width=270,
        height=480,
        adapter_frames=25,
        preset="veryfast",
    )
    assert res_dyn["status"] == "PASS"
    assert res_dyn["idle_source"] == "raw_dynamic"
    assert res_dyn["warnings"] == []
    dyn_qa = json.loads((pipe_dyn.pack_dir / "qa" / "qa_report.json").read_text(encoding="utf-8"))
    assert dyn_qa["idle_source"] == "raw_dynamic"
    assert dyn_qa["warnings"] == []

    dyn_manifest = json.loads((pipe_dyn.pack_dir / "manifest.json").read_text(encoding="utf-8"))
    dyn_states = {s["state_id"]: s for s in dyn_manifest["states"]}
    assert dyn_states["idle"]["source_kind"] == "raw_dynamic_idle"
    assert dyn_states["idle"]["seam_lock_frames"] == DEFAULT_BLEND_FRAMES
    assert dyn_manifest["anchor"]["derivation_method"] == "explicit_anchor"

    frag_profile = load_emotion_profile(pipe_dyn.adapter_dir / "avatar_emotions.fragment.json")
    assert set(frag_profile.emotions.keys()) == {"neutral", "welcome", "explain", "nod", "happy", "thinking"}
    assert frag_profile.policy.thinking_trigger_ms == 0
    assert frag_profile.policy.tail_lead_ms == 600
    assert [v.weight for v in frag_profile.emotions["explain"].variants] == [6, 3, 3, 1]

    out_fb = tmp_path / "dist_fb"
    spec_fb = ProjectSpec(
        character_id="demo",
        output_root=out_fb,
        frames=24,
        fps=24,
        provider={"kind": "local_import", "import_dir": inputs, "anchor_image": anchor_src},
        bake={"engine": "musetalk"},
    )
    pipe_fb = Pipeline(spec_fb)
    res_fb = pipe_fb.stage_build(
        make_demo=False,
        width=270,
        height=480,
        adapter_frames=25,
        preset="veryfast",
    )
    assert res_fb["status"] == "PASS"
    assert res_fb["idle_source"] == "synth_idle_fallback"
    assert SYNTH_IDLE_FALLBACK_WARNING in res_fb["warnings"]
    fb_build_report = json.loads((pipe_fb.pack_dir / "state" / "build_report.json").read_text(encoding="utf-8"))
    assert fb_build_report["idle_source"] == "synth_idle_fallback"
    assert SYNTH_IDLE_FALLBACK_WARNING in fb_build_report["warnings"]
    fb_qa = json.loads((pipe_fb.pack_dir / "qa" / "qa_report.json").read_text(encoding="utf-8"))
    assert fb_qa["idle_source"] == "synth_idle_fallback"
    assert SYNTH_IDLE_FALLBACK_WARNING in fb_qa["warnings"]
    fb_manifest = json.loads((pipe_fb.pack_dir / "manifest.json").read_text(encoding="utf-8"))
    fb_states = {s["state_id"]: s for s in fb_manifest["states"]}
    assert fb_states["idle"]["source_kind"] == "procedural_idle"

    # CLI verify must emit explicit warning on stderr while preserving JSON on stdout
    runner = CliRunner()
    r_fb_ver = runner.invoke(
        cli_main,
        ["verify", "--pack-dir", str(pipe_fb.pack_dir), "--prefix", "demo", "--frames", "24", "--width", "270", "--height", "480", "--no-demo"],
    )
    assert r_fb_ver.exit_code == 0, r_fb_ver.output
    assert "[avatar-pack][WARNING]" in r_fb_ver.output
    assert "synth_idle_fallback" in r_fb_ver.output


def test_keyframe_indices_accept_ffprobe44_sei_side_data_and_legacy_output(monkeypatch: pytest.MonkeyPatch):
    """Regression: ffprobe 4.4.2 prints `1H.26[45] ...` with no comma; 12 splice boundaries must stay keyframed."""
    segments, segment_frames = 12, 24
    total_frames = segments * segment_frames
    boundaries = [i * segment_frames for i in range(segments)]
    expected = boundaries + [total_frames - 1]

    sei_line = "1H.26[45] User Data Unregistered SEI message"
    ffprobe44_lines = [
        sei_line if idx in boundaries else ("1" if idx == total_frames - 1 else "0")
        for idx in range(total_frames)
    ]
    legacy_lines = ["1" if idx in expected else "0" for idx in range(total_frames)]

    monkeypatch.setattr("avatar_pack.media._require", lambda name: name)
    for payload, case in ((ffprobe44_lines, "ffprobe44-sei"), (legacy_lines, "legacy-plain")):
        def fake_run(cmd, *, timeout=None, _payload="\n".join(payload) + "\n"):
            return subprocess.CompletedProcess(cmd, 0, stdout=_payload, stderr="")

        monkeypatch.setattr("avatar_pack.media.run", fake_run)
        indices = keyframe_indices("splice_verify.mp4")
        assert indices == expected, case
        assert splice_boundaries_are_keyframes(indices, segment_frames, segments) is True, case


def test_splice_keyframe_gate_checks_boundaries_not_ffmpeg_gop_count():
    assert splice_boundaries_are_keyframes([0, 24, 48, 72], 24, 4) is True
    assert splice_boundaries_are_keyframes([0, 12, 24, 36, 72], 24, 4) is False
    assert splice_boundaries_are_keyframes([0, 12, 24, 36, 48, 60, 72], 24, 4) is True


def test_stage_videos_includes_real_dynamic_idle_by_default_for_cloud_providers(tmp_path: Path):
    spec_default = ProjectSpec(
        character_id="demo",
        output_root=tmp_path,
        provider={
            "kind": "http_template",
            "endpoint_url": "https://api.example.test",
            "api_key_env": "TEST_KEY",
        },
    )
    dry_default = Pipeline(spec_default).stage_videos(dry_run=True)
    assert dry_default["states"] == STATE_ORDER

    spec_opt_out = ProjectSpec(
        character_id="demo",
        output_root=tmp_path,
        provider={
            "kind": "http_template",
            "endpoint_url": "https://api.example.test",
            "api_key_env": "TEST_KEY",
            "use_imported_idle": False,
        },
    )
    dry_opt_out = Pipeline(spec_opt_out).stage_videos(dry_run=True)
    assert dry_opt_out["states"] == ACTION_STATES


def test_example_golden_presets_load_cleanly():
    examples_dir = Path(__file__).resolve().parents[1] / "skills" / "avatar-pack" / "examples"
    yaml_files = sorted(examples_dir.glob("project.*.yaml"))
    expected_names = {
        "project.aliyun_anchor.yaml",
        "project.aliyun_dashscope.yaml",
        "project.aliyun_stylized_3d.yaml",
        "project.google_gemini.yaml",
        "project.google_gflow.yaml",
        "project.http_template.yaml",
        "project.local_import.yaml",
        "project.minimax_h3.yaml",
        "project.muse2api.yaml",
        "project.wan_vace.yaml",
    }
    assert {p.name for p in yaml_files} == expected_names

    loaded = {p.name: load_spec(p) for p in yaml_files}
    for name, spec in loaded.items():
        expected_framing = (
            "full_body"
            if name in {"project.aliyun_anchor.yaml", "project.aliyun_stylized_3d.yaml", "project.google_gflow.yaml"}
            else "half_body"
        )
        assert spec.framing == expected_framing, name
        expected_fps = 30 if spec.avatar_style == "stylized_3d" else 24
        assert spec.fps == expected_fps, name
        assert spec.provider.use_imported_idle is True, name

    ali_anchor = loaded["project.aliyun_anchor.yaml"]
    assert ali_anchor.agent_goal == "anchor"
    assert ali_anchor.provider.kind == "aliyun_dashscope"
    assert ali_anchor.provider.image_model == "wan2.7-image-pro"
    assert ali_anchor.portrait_finish == "showroom"

    wan = loaded["project.wan_vace.yaml"]
    assert (wan.width, wan.height, wan.frames, wan.resolved_adapter_frames) == (720, 1280, 73, 76)

    mm = loaded["project.minimax_h3.yaml"]
    assert (mm.width, mm.height, mm.frames, mm.resolved_adapter_frames) == (1080, 1920, 96, 100)
    assert mm.provider.kind == "minimax_h3"
    assert mm.provider.reference_mode == "first_last_frame"
    assert mm.provider.video_model == "MiniMax-H3"

    muse = loaded["project.muse2api.yaml"]
    assert muse.effective_image_provider_config.kind == "muse2api"
    assert muse.effective_image_provider_config.image_model == "muse-image"
    assert muse.video_provider is not None and muse.video_provider.kind == "local_import"


def test_precheck_photo_checks_portrait_resolution_and_framing_reminder(tmp_path: Path):
    good = tmp_path / "good_1080x1920.png"
    cv2.imwrite(str(good), _make_base_canvas(1080, 1920))
    rep_good = precheck_photo(good, skip_cv=True)
    checks_good = {c["name"]: c for c in rep_good["checks"]}
    assert checks_good["portrait_aspect"]["status"] == "PASS"
    assert checks_good["resolution"]["status"] == "PASS"
    assert checks_good["framing_guidance"]["status"] == "PASS"
    assert FRAMING_SELF_CHECK_REMINDER in rep_good["suggestions"]

    hd720 = tmp_path / "portrait_720x1280.png"
    cv2.imwrite(str(hd720), _make_base_canvas(720, 1280))
    rep_720 = precheck_photo(hd720, skip_cv=True)
    checks_720 = {c["name"]: c for c in rep_720["checks"]}
    assert checks_720["portrait_aspect"]["status"] == "PASS"
    assert checks_720["resolution"]["status"] == "WARN"

    landscape = tmp_path / "landscape_1920x1080.png"
    cv2.imwrite(str(landscape), _make_base_canvas(1920, 1080))
    rep_land = precheck_photo(landscape, skip_cv=True)
    assert rep_land["status"] == "FAIL"
    assert {c["name"]: c["status"] for c in rep_land["checks"]}["portrait_aspect"] == "FAIL"

    tiny = tmp_path / "tiny_360x640.png"
    cv2.imwrite(str(tiny), _make_base_canvas(360, 640))
    rep_tiny = precheck_photo(tiny, skip_cv=True)
    assert rep_tiny["status"] == "FAIL"
    assert {c["name"]: c["status"] for c in rep_tiny["checks"]}["resolution"] == "FAIL"


def test_demo_avatar_male_pack_integrity_and_sanitization():
    pack_dir = Path(__file__).resolve().parents[1] / "assets" / "demo-avatar-male"
    assert pack_dir.is_dir(), f"Missing male demo pack directory: {pack_dir}"

    manifest_path = pack_dir / "manifest.json"
    sha_path = pack_dir / "SHA256SUMS"
    assert manifest_path.is_file()
    assert sha_path.is_file()

    # Verify manifest schema, idle_source, states, and emotion_slots coverage
    manifest_text = manifest_path.read_text(encoding="utf-8")
    manifest = json.loads(manifest_text)
    assert manifest["avatar_pack"] in {"demo_male_9state", "gflow_showroom_male_v2"}
    assert manifest["idle_source"] == "raw_dynamic"
    assert set(manifest["states"].keys()) == set(STATE_ORDER)

    expected_videos = {f"demo_male_{state}.mp4" for state in STATE_ORDER}
    expected_showcase = {f"showcase/{c['file']}" for c in manifest.get("showcase_clips", [])}
    expected_hashed_files = expected_videos | expected_showcase | {"manifest.json"}
    for video_name in expected_videos:
        assert (pack_dir / video_name).is_file(), f"Missing clip: {video_name}"

    # Verify SHA256SUMS entries and actual digests
    sha_text = sha_path.read_text(encoding="utf-8")
    parsed_hashes: dict[str, str] = {}
    for raw_line in sha_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        digest, filename = line.split(None, 1)
        filename = filename.lstrip("*")
        parsed_hashes[filename] = digest
    assert set(parsed_hashes.keys()) == expected_hashed_files
    for filename, expected_digest in parsed_hashes.items():
        actual_digest = hashlib.sha256((pack_dir / filename).read_bytes()).hexdigest()
        assert actual_digest == expected_digest, f"SHA-256 mismatch for {filename}"

    all_avatar_ids: set[str] = set()
    for state in STATE_ORDER:
        entry = manifest["states"][state]
        assert entry["avatar_id"] == f"demo_male_{state}"
        assert entry["video"] == f"demo_male_{state}.mp4"
        all_avatar_ids.add(entry["avatar_id"])

    expected_slots = {"neutral", "welcome", "explain", "nod", "happy", "thinking"}
    assert set(manifest["emotion_slots"].keys()) == expected_slots
    covered_ids: set[str] = set()
    for slot_name, slot in manifest["emotion_slots"].items():
        assert slot["primary"] in all_avatar_ids, slot_name
        assert slot["variants"], slot_name
        for vid in slot["variants"]:
            assert vid in all_avatar_ids, f"{slot_name}:{vid}"
            covered_ids.add(vid)
    assert covered_ids == all_avatar_ids

    # Align top-level schema and voice locale metadata with default female demo manifest
    female_manifest = json.loads(
        (pack_dir.parent / "demo-avatar" / "manifest.json").read_text(encoding="utf-8")
    )
    assert set(manifest.keys()) == set(female_manifest.keys())
    assert manifest["default_profile"] == female_manifest["default_profile"]
    assert manifest["languages"]["voice"]["primary_voice"] == "zh-CN-YunxiNeural"
    if "secondary_voice" in manifest["languages"]["voice"]:
        assert manifest["languages"]["voice"]["secondary_voice"] == "en-US-GuyNeural"

    # Verify zero local paths leaked in filenames and text metadata
    forbidden_tokens = ("/users/", "/home/", "c:\\")
    all_names = [p.name for p in pack_dir.iterdir()]
    for name in all_names:
        lower_name = name.lower()
        for token in forbidden_tokens:
            assert token not in lower_name, f"Forbidden token {token!r} in filename {name}"
    for label, content in (("manifest.json", manifest_text), ("SHA256SUMS", sha_text)):
        lower_content = content.lower()
        for token in forbidden_tokens:
            assert token not in lower_content, f"Forbidden token {token!r} in {label}"


def test_spec_anchor_mode_three_states_and_background_image_compat(tmp_path: Path):
    """Spec supports anchor_mode (auto/upload/generate) and background_image with stage_background fallback."""
    src = tmp_path / "raw.png"
    bg = tmp_path / "bg.png"
    legacy_bg = tmp_path / "legacy_bg.png"
    anchor = tmp_path / "anchor.png"
    for p in (src, bg, legacy_bg, anchor):
        cv2.imwrite(str(p), _make_base_canvas(1080, 1920))

    # 1. auto without provider.anchor_image -> generate; legacy stage_background fallback works
    spec_auto_gen = tmp_path / "auto_gen.yaml"
    spec_auto_gen.write_text(
        yaml.safe_dump(
            {
                "character_id": "demo",
                "source_photo": "./raw.png",
                "stage_background": "./legacy_bg.png",
                "output_root": "./dist",
            }
        ),
        encoding="utf-8",
    )
    loaded_gen = load_spec(spec_auto_gen)
    assert loaded_gen.anchor_mode == "auto"
    assert loaded_gen.resolved_anchor_mode == "generate"
    assert loaded_gen.background_image is None
    assert loaded_gen.stage_background == legacy_bg.resolve()
    assert loaded_gen.resolved_background_image == legacy_bg.resolve()

    # 2. auto with provider.anchor_image -> upload; background_image takes precedence over stage_background
    spec_auto_up = tmp_path / "auto_up.yaml"
    spec_auto_up.write_text(
        yaml.safe_dump(
            {
                "character_id": "demo",
                "source_photo": "./raw.png",
                "background_image": "./bg.png",
                "stage_background": "./legacy_bg.png",
                "output_root": "./dist",
                "provider": {"kind": "local_import", "anchor_image": "./anchor.png"},
            }
        ),
        encoding="utf-8",
    )
    loaded_up = load_spec(spec_auto_up)
    assert loaded_up.anchor_mode == "auto"
    assert loaded_up.resolved_anchor_mode == "upload"
    assert loaded_up.background_image == bg.resolve()
    assert loaded_up.resolved_background_image == bg.resolve()

    # 3. explicit upload & explicit generate override auto heuristic
    explicit_gen = ProjectSpec(
        character_id="demo",
        anchor_mode="generate",
        source_photo=src,
        provider={"kind": "local_import", "anchor_image": anchor},
    )
    assert explicit_gen.resolved_anchor_mode == "generate"

    explicit_up = ProjectSpec(
        character_id="demo",
        anchor_mode="upload",
        source_photo=src,
    )
    assert explicit_up.resolved_anchor_mode == "upload"

    # 4. invalid anchor_mode rejected by load_spec
    bad_spec = tmp_path / "bad_mode.yaml"
    bad_spec.write_text(yaml.safe_dump({"character_id": "demo", "anchor_mode": "invalid"}), encoding="utf-8")
    with pytest.raises(InputError):
        load_spec(bad_spec)


def test_anchor_dual_prompt_templates_and_cli_anchor_prompt(tmp_path: Path):
    """prompts_9states.json provides dual Step 0 templates and `avatar-pack anchor-prompt` emits text & JSON."""
    prompts = load_prompts()
    anchor_cfg = prompts["anchor"]
    assert anchor_cfg.get("image_prompt")
    assert anchor_cfg.get("default_studio_prompt")
    assert anchor_cfg.get("custom_background_prompt")
    studio_p = anchor_prompt(prompts, has_background_image=False).lower()
    assert "priority 1" in studio_p and "bone structure" in studio_p
    assert "priority 2" in studio_p and "softbox" in studio_p and "catchlights" in studio_p
    assert "#000000" in studio_p and "rim/edge separation" in studio_p
    assert "384" in studio_p
    assert "bare wrists" in studio_p
    light_p = anchor_prompt(
        prompts, has_background_image=False, background_preset="studio_light"
    ).lower()
    assert "blue-gray" in light_p and "gradient studio backdrop" in light_p
    custom_p = anchor_prompt(prompts, has_background_image=True).lower()
    assert "priority 1" in custom_p and "bone structure" in custom_p
    assert "priority 2" in custom_p and "softbox" in custom_p
    assert "image 2" in custom_p
    assert "sticker" in custom_p or "cutout" in custom_p
    assert "bare wrists" in custom_p
    full_body_p = anchor_prompt(prompts, has_background_image=False, framing="full_body").lower()
    assert "92%-94%" in full_body_p
    assert "3%-5%" in full_body_p
    assert "shoes" in full_body_p
    assert "190-210 px" in full_body_p
    assert "floor-horizon" not in full_body_p
    assert "ground-contact shadows" not in full_body_p
    assert "half-body" not in full_body_p
    assert "chest-up" not in full_body_p
    assert "priority 1" in full_body_p and "priority 2" in full_body_p

    half_body_p = anchor_prompt(prompts, has_background_image=False, framing="half_body").lower()
    assert "half-body" in half_body_p
    assert "7%-9%" in half_body_p
    assert ">= 384 px" in half_body_p
    assert "92%-94%" not in half_body_p
    assert "shoes" not in half_body_p

    neg_joined = " | ".join(anchor_negative_constraints(prompts)).lower()
    for required_neg in (
        "over-smoothed plastic waxy skin",
        "heavy beauty filter",
        "generic influencer face",
        "altered bone structure",
        "eye bags",
        "sloppy posture",
        "messy flyaway hair",
        "harsh flat frontal flash lighting",
    ):
        assert required_neg in neg_joined, f"missing negative constraint: {required_neg}"

    runner = CliRunner()

    # 1. Standalone default_studio JSON output
    r_studio_json = runner.invoke(
        cli_main,
        ["anchor-prompt", "--source-photo", "./raw.jpg", "--json"],
    )
    assert r_studio_json.exit_code == 0, r_studio_json.output
    studio_payload = json.loads(r_studio_json.output)
    assert studio_payload["anchor_mode"] == "generate"
    assert studio_payload["background_mode"] == "default_studio"
    assert studio_payload["skip_generation"] is False
    assert studio_payload["reference_order"] == ["source_photo"]
    assert len(studio_payload["reference_images"]) == 1
    assert studio_payload["positive_prompt"] == anchor_prompt(prompts, has_background_image=False)
    assert studio_payload["framing_spec"]["framing"] == "half_body"
    assert studio_payload["framing_spec"]["headroom_pct"] == "7%-9%"
    assert ">= 384 px" in studio_payload["framing_spec"]["face_target_px"]
    assert studio_payload["negative_constraints"]

    # 1b. Standalone full_body vs half_body CLI framing comparison (zero conflicting copy)
    r_full_json = runner.invoke(
        cli_main,
        ["anchor-prompt", "--source-photo", "./raw.jpg", "--framing", "full_body", "--json"],
    )
    assert r_full_json.exit_code == 0, r_full_json.output
    full_payload = json.loads(r_full_json.output)
    assert full_payload["framing"] == "full_body"
    assert full_payload["background_preset"] == "hologram_pure_black"
    assert full_payload["framing_spec"]["height_coverage"] == "92%-94%"
    assert full_payload["framing_spec"]["headroom_pct"] == "3%-5%"
    assert full_payload["framing_spec"]["footroom_pct"] == "3%-5%"
    assert "190-210 px" in full_payload["framing_spec"]["face_target_px"]
    full_prompt_l = full_payload["positive_prompt"].lower()
    assert "92%-94%" in full_prompt_l and "3%-5%" in full_prompt_l and "shoes" in full_prompt_l
    assert "half-body" not in full_prompt_l and "chest-up" not in full_prompt_l

    r_half_json = runner.invoke(
        cli_main,
        ["anchor-prompt", "--source-photo", "./raw.jpg", "--framing", "half_body", "--json"],
    )
    assert r_half_json.exit_code == 0, r_half_json.output
    half_payload = json.loads(r_half_json.output)
    assert half_payload["framing"] == "half_body"
    assert half_payload["framing_spec"]["headroom_pct"] == "7%-9%"
    assert ">= 384 px" in half_payload["framing_spec"]["face_target_px"]
    half_prompt_l = half_payload["positive_prompt"].lower()
    assert ">= 384 px" in half_prompt_l and "half-body" in half_prompt_l
    assert "92%-94%" not in half_prompt_l and "shoes" not in half_prompt_l

    # 2. Standalone custom_background plain text + JSON output
    r_bg_text = runner.invoke(
        cli_main,
        [
            "anchor-prompt",
            "--source-photo",
            "./raw.jpg",
            "--background-image",
            "./office_bg.png",
            "--framing",
            "half_body",
        ],
    )
    assert r_bg_text.exit_code == 0, r_bg_text.output
    assert "anchor_mode: generate" in r_bg_text.output
    assert "background_mode: custom_background" in r_bg_text.output
    assert "reference_order: source_photo, background_image" in r_bg_text.output
    assert "positive_prompt:" in r_bg_text.output
    assert "negative_constraints:" in r_bg_text.output

    r_bg_json = runner.invoke(
        cli_main,
        [
            "anchor-prompt",
            "--source-photo",
            "./raw.jpg",
            "--background-image",
            "./office_bg.png",
            "--json",
        ],
    )
    assert r_bg_json.exit_code == 0, r_bg_json.output
    bg_payload = json.loads(r_bg_json.output)
    assert bg_payload["anchor_mode"] == "generate"
    assert bg_payload["background_mode"] == "custom_background"
    assert bg_payload["reference_order"] == ["source_photo", "background_image"]
    assert [r["role"] for r in bg_payload["reference_images"]] == ["source_photo", "background_image"]
    assert bg_payload["positive_prompt"] == anchor_prompt(prompts, has_background_image=True)

    # 3. Spec-driven auto -> upload routing & CLI override to generate
    spec_file = tmp_path / "spec_upload.yaml"
    spec_file.write_text(
        yaml.safe_dump(
            {
                "character_id": "demo",
                "source_photo": "./raw.jpg",
                "provider": {"kind": "local_import", "anchor_image": "./ready_anchor.png"},
            }
        ),
        encoding="utf-8",
    )
    r_spec_up = runner.invoke(cli_main, ["anchor-prompt", "--spec", str(spec_file), "--json"])
    assert r_spec_up.exit_code == 0, r_spec_up.output
    up_payload = json.loads(r_spec_up.output)
    assert up_payload["anchor_mode"] == "upload"
    assert up_payload["skip_generation"] is True
    assert up_payload["reference_order"] == ["anchor_image"]

    r_spec_override = runner.invoke(
        cli_main,
        ["anchor-prompt", "--spec", str(spec_file), "--anchor-mode", "generate", "--json"],
    )
    assert r_spec_override.exit_code == 0, r_spec_override.output
    ov_payload = json.loads(r_spec_override.output)
    assert ov_payload["anchor_mode"] == "generate"
    assert ov_payload["skip_generation"] is False


def test_pipeline_step0_upload_generate_precheck_and_review_gate(tmp_path: Path):
    """Pipeline routes upload/generate, passes [source] or [source, bg], runs precheck, and enforces review gate."""
    raw_photo = tmp_path / "raw_photo.png"
    bg_photo = tmp_path / "bg_photo.png"
    good_anchor = tmp_path / "good_anchor.png"
    bad_landscape = tmp_path / "bad_landscape.png"
    cv2.imwrite(str(raw_photo), _make_base_canvas(1080, 1920))
    cv2.imwrite(str(bg_photo), _make_base_canvas(1080, 1920))
    cv2.imwrite(str(good_anchor), _make_base_canvas(1080, 1920))
    cv2.imwrite(str(bad_landscape), _make_base_canvas(1920, 1080))

    class RecordingProvider:
        name = "recording_mock"

        def __init__(self, *, out_w: int = 1080, out_h: int = 1920) -> None:
            self.out_w = out_w
            self.out_h = out_h
            self.image_calls: list[dict] = []
            self.video_calls: list[dict] = []

        def generate_image(self, prompt: str, refs: list[Path], out_file: Path, **kwargs):
            self.image_calls.append(
                {
                    "prompt": prompt,
                    "refs": [Path(r) for r in refs],
                    "out_file": Path(out_file),
                    "kwargs": kwargs,
                }
            )
            out_file = Path(out_file)
            out_file.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(out_file), _make_base_canvas(self.out_w, self.out_h))
            return {"ok": True, "provider": self.name, "path": str(out_file)}

        def generate_video(self, prompt: str, start_img: Path, end_img: Path | None, out_file: Path, **kwargs):
            self.video_calls.append({"state": kwargs.get("state"), "out_file": Path(out_file)})
            out_file = Path(out_file)
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_bytes(b"mock-mp4")
            return {"ok": True, "provider": self.name, "path": str(out_file)}

        def doctor(self):
            return {"ok": True, "provider": self.name}

    # Case 1: upload mode uses uploaded anchor directly (never calls provider.generate_image for anchor) and passes precheck
    spec_upload = ProjectSpec(
        character_id="demo",
        anchor_mode="upload",
        output_root=tmp_path / "out_upload",
        provider={"kind": "local_import", "anchor_image": good_anchor},
    )
    pipe_up = Pipeline(spec_upload)
    rec_up = RecordingProvider()
    pipe_up.provider = rec_up
    res_up = pipe_up.stage_anchor(skip_cv=True)
    assert res_up["status"] == "PASS"
    assert res_up["anchor_mode"] == "upload"
    assert res_up["precheck"]["status"] == "PASS"
    assert len(rec_up.image_calls) == 0
    assert (pipe_up.anchors / "anchor.png").is_file()

    # Case 2: upload mode rejects non-portrait uploaded anchor via precheck
    spec_bad_up = ProjectSpec(
        character_id="demo",
        anchor_mode="upload",
        output_root=tmp_path / "out_bad_upload",
        provider={"kind": "local_import", "anchor_image": bad_landscape},
    )
    pipe_bad_up = Pipeline(spec_bad_up)
    with pytest.raises(QAFailure):
        pipe_bad_up.stage_anchor(skip_cv=True)

    # Case 3: generate mode without standard template selects legacy default_studio_prompt & passes [source_photo]
    spec_gen_studio = ProjectSpec(
        character_id="demo",
        anchor_mode="generate",
        use_standard_template=False,
        source_photo=raw_photo,
        output_root=tmp_path / "out_gen_studio",
        provider={"kind": "http_template", "endpoint_url": "https://api.example.test"},
    )
    pipe_studio = Pipeline(spec_gen_studio)
    rec_studio = RecordingProvider()
    pipe_studio.provider = rec_studio
    res_studio = pipe_studio.stage_anchor(skip_cv=True)
    assert res_studio["status"] == "PASS"
    assert res_studio["anchor_mode"] == "generate"
    assert res_studio["background_mode"] == "default_studio"
    assert res_studio["background_preset"] == "hologram_pure_black"
    assert len(rec_studio.image_calls) == 1
    assert rec_studio.image_calls[0]["refs"] == [raw_photo]
    assert "#000000" in rec_studio.image_calls[0]["prompt"].lower()
    assert "bone structure" in rec_studio.image_calls[0]["prompt"].lower()
    assert res_studio["precheck"]["status"] == "PASS"

    # Case 4: generate mode WITH background_image (without standard template) selects custom_background_prompt,
    #         passes [source_photo, bg_photo], and enforces review=True facial confirmation gate before 9-state videos
    spec_gen_bg = ProjectSpec(
        character_id="demo",
        anchor_mode="generate",
        use_standard_template=False,
        source_photo=raw_photo,
        background_image=bg_photo,
        review=True,
        output_root=tmp_path / "out_gen_bg",
        provider={"kind": "http_template", "endpoint_url": "https://api.example.test"},
    )
    pipe_bg = Pipeline(spec_gen_bg)
    rec_bg = RecordingProvider()
    pipe_bg.provider = rec_bg

    # stage_images stops at Step 0 AWAITING_ANCHOR_REVIEW before generating 9 state images
    img_gate = pipe_bg.stage_images(skip_cv=True)
    assert img_gate["status"] == "AWAITING_ANCHOR_REVIEW"
    assert img_gate["background_mode"] == "custom_background"
    assert len(rec_bg.image_calls) == 1
    assert rec_bg.image_calls[0]["refs"] == [raw_photo, bg_photo]
    assert "image 2" in rec_bg.image_calls[0]["prompt"].lower()

    # stage_videos is blocked until anchor facial review is confirmed
    with pytest.raises(QAFailure):
        pipe_bg.stage_videos(only_states=["idle"])

    # Once confirmed, stage_videos proceeds cleanly
    vid_res = pipe_bg.stage_videos(only_states=["idle"], confirm_anchor=True)
    assert vid_res["status"] == "PASS"
    assert len(rec_bg.video_calls) == 1
    assert pipe_bg.is_anchor_confirmed() is True

    # Case 5: generated anchor with wrong dimensions fails precheck gate
    spec_bad_gen = ProjectSpec(
        character_id="demo",
        anchor_mode="generate",
        source_photo=raw_photo,
        output_root=tmp_path / "out_bad_gen",
        provider={"kind": "http_template", "endpoint_url": "https://api.example.test"},
    )
    pipe_bad_gen = Pipeline(spec_bad_gen)
    pipe_bad_gen.provider = RecordingProvider(out_w=720, out_h=1280)
    with pytest.raises(QAFailure):
        pipe_bad_gen.stage_anchor(skip_cv=True)


def test_precheck_source_mode_pass_and_reject_gates(tmp_path: Path):
    """Step 0.0 `--mode source` accepts sharp landscape/raw photos and rejects low-res, blurry, or blown-out inputs."""
    # 1. Sharp landscape raw photo (non-9:16 allowed in --mode source) -> pass_for_step0
    rng = np.random.default_rng(42)
    sharp_img = rng.integers(80, 180, size=(720, 1280, 3), dtype=np.uint8)
    cv2.rectangle(sharp_img, (420, 140), (860, 620), (160, 175, 190), 4)
    sharp_path = tmp_path / "raw_landscape_sharp.png"
    cv2.imwrite(str(sharp_path), sharp_img)

    rep_ok = precheck_source_photo(sharp_path, skip_cv=True)
    assert rep_ok["mode"] == "source"
    assert rep_ok["verdict"] == "pass_for_step0"
    assert rep_ok["reasons"] == []
    assert rep_ok["agent_visual_review_required"] is True

    runner = CliRunner()
    r_ok = runner.invoke(cli_main, ["precheck", str(sharp_path), "--mode", "source", "--skip-cv"])
    assert r_ok.exit_code == 0, r_ok.output
    assert json.loads(r_ok.output)["verdict"] == "pass_for_step0"

    # 2. Low-resolution photo (short side < 512) -> reject
    tiny_img = rng.integers(80, 180, size=(320, 480, 3), dtype=np.uint8)
    tiny_path = tmp_path / "raw_tiny.png"
    cv2.imwrite(str(tiny_path), tiny_img)
    rep_tiny = precheck_source_photo(tiny_path, skip_cv=True)
    assert rep_tiny["status"] == "FAIL"
    assert rep_tiny["verdict"] == "reject"
    assert any("too low" in reason.lower() for reason in rep_tiny["reasons"])

    r_tiny = runner.invoke(cli_main, ["precheck", str(tiny_path), "--mode", "source", "--skip-cv"])
    assert r_tiny.exit_code == 2, r_tiny.output
    assert json.loads(r_tiny.output)["verdict"] == "reject"

    # 3. Severely blurry / flat image -> reject
    blurry_img = np.full((720, 960, 3), 128, dtype=np.uint8)
    blurry_path = tmp_path / "raw_blurry.png"
    cv2.imwrite(str(blurry_path), blurry_img)
    rep_blur = precheck_source_photo(blurry_path, skip_cv=True)
    assert rep_blur["status"] == "FAIL"
    assert rep_blur["verdict"] == "reject"
    assert any("blurry" in reason.lower() for reason in rep_blur["reasons"])

    # 4. Blown-out / crushed exposure -> reject
    dark_img = rng.integers(0, 12, size=(720, 960, 3), dtype=np.uint8)
    dark_path = tmp_path / "raw_dark.png"
    cv2.imwrite(str(dark_path), dark_img)
    rep_dark = precheck_source_photo(dark_path, skip_cv=True)
    assert rep_dark["status"] == "FAIL"
    assert rep_dark["verdict"] == "reject"
    assert any("exposure" in reason.lower() for reason in rep_dark["reasons"])


def test_precheck_default_without_skip_cv_handles_mediapipe_without_solutions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Regression: default CLI `precheck --mode source/anchor` without `--skip-cv` must never crash when mediapipe lacks `solutions`."""
    rng = np.random.default_rng(123)
    sharp_source = tmp_path / "sharp_source.png"
    cv2.imwrite(str(sharp_source), rng.integers(80, 180, size=(720, 1280, 3), dtype=np.uint8))

    tiny_source = tmp_path / "tiny_source.png"
    cv2.imwrite(str(tiny_source), rng.integers(80, 180, size=(320, 480, 3), dtype=np.uint8))

    anchor_img = tmp_path / "anchor_1080x1920.png"
    cv2.imwrite(str(anchor_img), _make_base_canvas(1080, 1920))

    runner = CliRunner()

    # 1. Real environment check without --skip-cv (e.g. newer mediapipe lacking mp.solutions)
    if not avatar_vision.is_mediapipe_available():
        r_real_src = runner.invoke(cli_main, ["precheck", str(sharp_source), "--mode", "source"])
        assert r_real_src.exit_code == 0, r_real_src.output
        assert json.loads(r_real_src.output)["verdict"] == "pass_for_step0"

        r_real_tiny = runner.invoke(cli_main, ["precheck", str(tiny_source), "--mode", "source"])
        assert r_real_tiny.exit_code == 2, r_real_tiny.output
        assert json.loads(r_real_tiny.output)["verdict"] == "reject"

        r_real_anc = runner.invoke(cli_main, ["precheck", str(anchor_img), "--mode", "anchor"])
        assert r_real_anc.exit_code == 0, r_real_anc.output
        assert json.loads(r_real_anc.output)["status"] == "PASS"

    # 2. Explicitly simulate a newer mediapipe module that has no `solutions` attribute
    class _MediaPipeTasksOnly:
        __version__ = "0.10.30"

    monkeypatch.setattr(avatar_vision, "mp", _MediaPipeTasksOnly())
    assert avatar_vision.is_mediapipe_available() is False

    rep_src = precheck_source_photo(sharp_source, skip_cv=False)
    assert rep_src["verdict"] == "pass_for_step0"
    assert {c["name"]: c["status"] for c in rep_src["checks"]}["cv_face_check"] == "WARN"

    rep_anc = precheck_anchor(anchor_img, skip_cv=False)
    assert rep_anc["status"] == "PASS"

    r_cli_src = runner.invoke(cli_main, ["precheck", str(sharp_source), "--mode", "source"])
    assert r_cli_src.exit_code == 0, r_cli_src.output
    assert json.loads(r_cli_src.output)["verdict"] == "pass_for_step0"

    r_cli_tiny = runner.invoke(cli_main, ["precheck", str(tiny_source), "--mode", "source"])
    assert r_cli_tiny.exit_code == 2, r_cli_tiny.output
    assert json.loads(r_cli_tiny.output)["verdict"] == "reject"

    r_cli_anc = runner.invoke(cli_main, ["precheck", str(anchor_img), "--mode", "anchor"])
    assert r_cli_anc.exit_code == 0, r_cli_anc.output
    assert json.loads(r_cli_anc.output)["status"] == "PASS"

