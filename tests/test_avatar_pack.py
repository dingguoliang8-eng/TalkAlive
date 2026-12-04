"""End-to-end & 4-hard-gate tests for skills/avatar-pack (1080p start-end-locked I2V)."""

from __future__ import annotations

import base64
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
from avatar_pack.errors import InputError, RuntimeFailure
from avatar_pack.media import DEFAULT_CRF, encoding_args, keyframe_indices, read_frames, write_frames
from avatar_pack.pipeline import Pipeline
from avatar_pack.prompts import load_prompts, state_video_prompt
from avatar_pack.providers import (
    HttpTemplateProvider,
    LocalImportProvider,
    VideoGenProvider,
    create_provider,
)
from avatar_pack.seamlock import DEFAULT_BLEND_FRAMES, seamlock_frames
from avatar_pack.spec import ACTION_STATES, ProjectSpec, STATE_ORDER, load_spec
from avatar_pack.verify import (
    FACE_EMBEDDING_DIM,
    _face_identity_embedding,
    check_cross_clip_appearance_gate,
    check_mid_sharpness_gate,
    check_pose_return_gate,
    check_transition_ghosting_gate,
    render_face_audit_sheet,
    splice_boundaries_are_keyframes,
)
from runtime.emotions import load_emotion_profile


def _make_base_canvas(width: int = 1080, height: int = 1920) -> np.ndarray:
    """Deterministic synthetic studio portrait canvas (zero real-person likeness)."""
    canvas = np.full((height, width, 3), (32, 36, 44), dtype=np.uint8)
    # Torso garment with subtle crisp fabric texture
    tx1, ty1 = int(width * 0.28), int(height * 0.34)
    tx2, ty2 = int(width * 0.72), int(height * 0.90)
    cv2.rectangle(canvas, (tx1, ty1), (tx2, ty2), (56, 64, 78), -1)
    # Collar detail
    cv2.line(
        canvas,
        (int(width * 0.42), ty1),
        (int(width * 0.50), int(height * 0.42)),
        (195, 200, 208),
        max(2, width // 180),
    )
    cv2.line(
        canvas,
        (int(width * 0.58), ty1),
        (int(width * 0.50), int(height * 0.42)),
        (195, 200, 208),
        max(2, width // 180),
    )
    # Crisp head/face features for sharpness & silhouette gates
    cx, cy = width // 2, int(height * 0.24)
    r = int(width * 0.14)
    cv2.circle(canvas, (cx, cy), r, (145, 160, 180), -1)
    eye_dx = max(4, int(r * 0.35))
    eye_r = max(2, int(r * 0.10))
    cv2.circle(canvas, (cx - eye_dx, cy - int(r * 0.15)), eye_r, (35, 38, 42), -1)
    cv2.circle(canvas, (cx + eye_dx, cy - int(r * 0.15)), eye_r, (35, 38, 42), -1)
    cv2.line(
        canvas,
        (cx - int(r * 0.28), cy + int(r * 0.35)),
        (cx + int(r * 0.28), cy + int(r * 0.35)),
        (75, 80, 110),
        max(2, r // 20),
    )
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
        # Smooth motion strictly in interior frames; endpoints & near-endpoints match base_frame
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
    """prompts_9states.json must define native 1080p I2V route, appearance whitelist, and accessory blacklist."""
    prompts = load_prompts()
    assert prompts["schema_version"] == "2.0"
    assert prompts["route"] == "native_1080p_start_end_locked_i2v"
    assert prompts["recommended_model"] == "vertex/gemini-omni-1.2-flash"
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
            skip_lipsync_cv=True,
            allow_heuristic_face=True,
            make_demo=False,
            engine="musetalk",
            adapter_frames=100,
            preset="veryfast",
        )
        assert build_res["status"] == "PASS"
        assert build_res["qa_status"] == "PASS"
        assert build_res["adapter_verify"] == "PASS"
        assert build_res["failed_gates"] == []

        pack_dir = Path(build_res["pack_dir"])
        qa_report = json.loads((pack_dir / "qa" / "qa_report.json").read_text(encoding="utf-8"))
        adapter_report = json.loads((pack_dir / "qa" / "adapter_report.json").read_text(encoding="utf-8"))
        assert qa_report["status"] == "PASS"
        assert qa_report["schema_version"] == "2.0"
        assert qa_report["hard_gates"]["gate1_mid_sharpness"]["passed"] is True
        assert qa_report["hard_gates"]["gate2_transition_ghosting"]["passed"] is True
        assert qa_report["hard_gates"]["gate3_cross_clip_appearance"]["passed"] is True
        assert qa_report["hard_gates"]["gate4_pose_return"]["passed"] is True
        assert qa_report["summary"]["min_anchor_ssim"] >= 0.993
        assert qa_report["splice"]["lossless_concat_ok"] is True
        assert (pack_dir / "qa" / "face_audit_sheet.png").is_file()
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
                "--frames",
                "100",
            ],
        )
        assert r_va.exit_code == 0, r_va.output
        assert json.loads(r_va.output)["status"] == "PASS"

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
            skip_lipsync_cv=True,
            allow_heuristic_face=True,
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


def test_seamlock_defaults_blend_10_color_alignment_and_strict_anchor_lock():
    assert DEFAULT_BLEND_FRAMES == 10
    assert DEFAULT_ENDPOINT_BLEND == 6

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

    # Case A: Real dynamic raw/demo_idle.mp4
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
        skip_lipsync_cv=True,
        allow_heuristic_face=True,
        make_demo=False,
        width=270,
        height=480,
        adapter_frames=25,
        preset="veryfast",
    )
    assert res_dyn["status"] == "PASS"
    assert res_dyn["idle_source"] == "raw_dynamic"

    dyn_manifest = json.loads((pipe_dyn.pack_dir / "manifest.json").read_text(encoding="utf-8"))
    dyn_states = {s["state_id"]: s for s in dyn_manifest["states"]}
    assert dyn_states["idle"]["source_kind"] == "raw_dynamic_idle"
    assert dyn_states["idle"]["seam_lock_frames"] == 10
    assert dyn_manifest["anchor"]["derivation_method"] == "explicit_anchor"

    frag_profile = load_emotion_profile(pipe_dyn.adapter_dir / "avatar_emotions.fragment.json")
    assert set(frag_profile.emotions.keys()) == {"neutral", "welcome", "explain", "nod", "happy", "thinking"}
    assert frag_profile.policy.thinking_trigger_ms == 0
    assert frag_profile.policy.tail_lead_ms == 600
    assert [v.weight for v in frag_profile.emotions["explain"].variants] == [6, 3, 3, 1]

    # Case B: No raw idle file -> synth_idle fallback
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
        skip_lipsync_cv=True,
        allow_heuristic_face=True,
        make_demo=False,
        width=270,
        height=480,
        adapter_frames=25,
        preset="veryfast",
    )
    assert res_fb["status"] == "PASS"
    assert res_fb["idle_source"] == "synth_idle"
    fb_manifest = json.loads((pipe_fb.pack_dir / "manifest.json").read_text(encoding="utf-8"))
    fb_states = {s["state_id"]: s for s in fb_manifest["states"]}
    assert fb_states["idle"]["source_kind"] == "procedural_idle"


def test_keyframe_indices_accept_ffprobe44_sei_side_data_and_legacy_output(monkeypatch: pytest.MonkeyPatch):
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


def test_face_identity_embedding_empty_crop_returns_fixed_896_dim_zero_vector():
    img = _make_base_canvas(270, 480)
    normal = _face_identity_embedding(img, (20, 20, 120, 120))
    empty = _face_identity_embedding(img, (100, 100, 100, 100))
    assert normal.shape == (FACE_EMBEDDING_DIM,) == (896,)
    assert empty.shape == (FACE_EMBEDDING_DIM,) == (896,)
    assert float(np.dot(normal, empty)) == 0.0


# =============================================================================
# Hard Gate 1 Tests: Mid-Clip Sharpness (Positive + Negative)
# =============================================================================
def test_gate1_mid_sharpness_pass_and_reject_mid_blur():
    """Gate 1 passes crisp clips and fails when any mid-clip frame drops below 85% anchor sharpness."""
    anchor = _make_base_canvas(270, 480)
    face_roi = (85, 65, 185, 165)

    # Positive: all frames crisp
    good_frames = [anchor.copy() for _ in range(24)]
    rep_ok = check_mid_sharpness_gate(good_frames, anchor, face_bbox=face_roi)
    assert rep_ok["passed"] is True
    assert rep_ok["min_ratio"] >= 0.99
    assert rep_ok["below_threshold_frames"] == []

    # Negative: mid-clip frames 10..13 go blurry ("sharp -> blur -> sharp" flicker)
    bad_frames = [anchor.copy() for _ in range(24)]
    for i in range(10, 14):
        x1, y1, x2, y2 = face_roi
        bad_frames[i][y1:y2, x1:x2] = cv2.GaussianBlur(bad_frames[i][y1:y2, x1:x2], (9, 9), 2.5)
    rep_bad = check_mid_sharpness_gate(bad_frames, anchor, face_bbox=face_roi)
    assert rep_bad["passed"] is False
    assert rep_bad["min_ratio"] < 0.85
    assert rep_bad["worst_frame"] in {10, 11, 12, 13}
    assert len(rep_bad["below_threshold_frames"]) >= 4

    # Positive (seamlock margin): sharper native 1080p interior + mild seamlock blend softness (>=55% floor) passes
    sharper_mid = anchor.copy()
    x1, y1, x2, y2 = face_roi
    sharper_mid[y1:y2, x1:x2] = cv2.addWeighted(
        sharper_mid[y1:y2, x1:x2], 1.5, cv2.GaussianBlur(sharper_mid[y1:y2, x1:x2], (5, 5), 1.0), -0.5, 0
    )
    seam_frames = [sharper_mid.copy() for _ in range(48)]
    seam_frames[0] = anchor.copy()
    seam_frames[-1] = anchor.copy()
    # Mild seam-margin softness (~70% of anchor_ref) at f[43] stays above 55% floor
    blurred_roi = cv2.GaussianBlur(anchor[y1:y2, x1:x2], (5, 5), 1.0)
    seam_frames[43][y1:y2, x1:x2] = cv2.addWeighted(anchor[y1:y2, x1:x2], 0.80, blurred_roi, 0.20, 0)
    rep_seam = check_mid_sharpness_gate(seam_frames, anchor, face_bbox=face_roi)
    assert rep_seam["passed"] is True
    assert rep_seam["min_ratio"] >= 0.85
    assert rep_seam["min_all_ratio"] >= 0.55


# =============================================================================
# Hard Gate 2 Tests: Transition +/-12f Ghosting & Residual (Positive + Negative)
# =============================================================================
def test_gate2_transition_ghosting_pass_and_reject_crossfade_ghosting():
    """Gate 2 passes clean +/-12f transitions and fails on semi-transparent cross-fade ghosting."""
    anchor = _make_base_canvas(270, 480)

    # Positive: clean natural endpoints matching anchor cleanly across +/-12f window
    tail_good = [anchor.copy() for _ in range(24)]
    head_good = [anchor.copy() for _ in range(24)]
    rep_ok = check_transition_ghosting_gate(tail_good, head_good, anchor, window_frames=12)
    assert rep_ok["passed"] is True
    assert rep_ok["cut_ok"] is True
    assert rep_ok["ghost_ok"] is True
    assert rep_ok["max_ghost_score"] == 0.0

    # Positive B: natural continuous translation motion back to anchor (no alpha cross-fade) passes
    tail_natural = []
    for i in range(24):
        dx = max(0.0, (12 - max(0, i - 11)) * 1.5) if i < 23 else 0.0
        M_nat = np.array([[1.0, 0.0, dx], [0.0, 1.0, 0.0]], dtype=np.float32)
        tail_natural.append(cv2.warpAffine(anchor, M_nat, (270, 480), borderMode=cv2.BORDER_REPLICATE))
    tail_natural[-1] = anchor.copy()
    rep_nat = check_transition_ghosting_gate(tail_natural, head_good, anchor, window_frames=12)
    assert rep_nat["passed"] is True
    assert rep_nat["ghost_ok"] is True

    # Negative: displaced pose cross-faded (alpha-blended) into anchor over the last 12 frames -> double-edge ghosting
    M = np.array([[1.0, 0.0, 26.0], [0.0, 1.0, -18.0]], dtype=np.float32)
    displaced = cv2.warpAffine(anchor, M, (270, 480), borderMode=cv2.BORDER_REPLICATE)
    tail_ghost = [displaced.copy() for _ in range(12)]
    for i in range(12):
        alpha = i / 11.0
        blended = (alpha * anchor.astype(np.float32) + (1.0 - alpha) * displaced.astype(np.float32)).clip(0, 255).astype(np.uint8)
        tail_ghost.append(blended)
    head_clean = [anchor.copy() for _ in range(24)]

    rep_bad = check_transition_ghosting_gate(tail_ghost, head_clean, anchor, window_frames=12)
    assert rep_bad["passed"] is False
    assert rep_bad["ghost_ok"] is False
    assert rep_bad["max_ghost_score"] > 0.30


# =============================================================================
# Hard Gate 3 Tests: Cross-Clip Appearance + Wrist Watch + ArcFace (Pos + Neg)
# =============================================================================
def test_gate3_refuses_silent_fallback_when_arcface_weights_missing(tmp_path: Path):
    """Default Gate 3 must raise InputError when real ArcFace weights are absent."""
    anchor = _make_base_canvas(270, 480)
    clips = {"idle": [anchor.copy() for _ in range(12)]}
    empty_root = tmp_path / "empty_insightface"
    empty_root.mkdir()
    with pytest.raises(InputError, match="InsightFace model"):
        check_cross_clip_appearance_gate(clips, anchor, face_id_model_root=empty_root)


def test_gate3_cross_clip_appearance_pass_and_reject_wrist_watch_garment_and_arcface(tmp_path: Path):
    """Gate 3 passes consistent clips and blocks added wristwatch, garment drift, and ArcFace identity drop."""
    anchor = _make_base_canvas(270, 480)

    class _FakeFace:
        def __init__(self, bbox, emb):
            self.bbox = np.array(bbox, dtype=np.float32)
            self.normed_embedding = np.asarray(emb, dtype=np.float32)
            self.det_score = 0.99
            self.kps = np.zeros((5, 2), dtype=np.float32)

    ref_emb = np.zeros((512,), dtype=np.float32)
    ref_emb[0] = 1.0
    mild_expr_emb = np.zeros((512,), dtype=np.float32)
    mild_expr_emb[0] = 0.72
    mild_expr_emb[1] = float(np.sqrt(1.0 - 0.72**2))
    drifted_emb = np.zeros((512,), dtype=np.float32)
    drifted_emb[0] = 0.50
    drifted_emb[1] = float(np.sqrt(1.0 - 0.50**2))

    # Positive: 2 clips with identical appearance, bare wrists, mild micro-expression (0.72 vs anchor) & strong cross-clip (1.0)
    class _ConsistentAnalyzer:
        def get(self, img):
            if tuple(int(v) for v in img[0, 0]) == (0, 255, 0):
                return [_FakeFace([95, 75, 175, 155], mild_expr_emb)]
            return [_FakeFace([95, 75, 175, 155], ref_emb)]

    welcome_good = [anchor.copy() for _ in range(16)]
    welcome_good[8][0, 0] = (0, 255, 0)  # single micro-expression frame at 0.72 vs anchor
    good_clips = {
        "idle": [anchor.copy() for _ in range(16)],
        "welcome": welcome_good,
    }
    rep_ok = check_cross_clip_appearance_gate(good_clips, anchor, analyzer=_ConsistentAnalyzer())
    assert rep_ok["passed"] is True
    assert rep_ok["face_backend"] == "insightface_arcface"
    assert rep_ok["cross_clip"]["passed"] is True

    # Negative A1: Added bright metallic wristwatch on resting wrist at boundaries
    watch_frames = [anchor.copy() for _ in range(16)]
    for i in range(1, 15):
        cv2.rectangle(watch_frames[i], (48, 320), (86, 360), (235, 225, 210), -1)
    rep_watch = check_cross_clip_appearance_gate(
        {"idle": [anchor.copy() for _ in range(16)], "welcome": watch_frames},
        anchor,
        analyzer=_ConsistentAnalyzer(),
    )
    assert rep_watch["passed"] is False
    assert rep_watch["states"]["welcome"]["wrist_ok"] is False

    # Negative A2: Added bright watch ONLY during mid-clip raised gesture (boundary frames remain clean)
    mid_watch_frames = [anchor.copy() for _ in range(24)]
    for i in range(7, 16):
        # Wide forearm/wrist zone x:[0.10w, 0.40w] -> [27..108], y:[0.45h, 0.86h] -> [216..412]
        cv2.rectangle(mid_watch_frames[i], (32, 230), (96, 290), (245, 240, 235), -1)
    rep_mid_watch = check_cross_clip_appearance_gate(
        {"idle": [anchor.copy() for _ in range(24)], "welcome": mid_watch_frames},
        anchor,
        analyzer=_ConsistentAnalyzer(),
    )
    assert rep_mid_watch["passed"] is False
    assert rep_mid_watch["states"]["welcome"]["wrist_boundary_ok"] is True
    assert rep_mid_watch["states"]["welcome"]["wrist_mid_ok"] is False
    assert rep_mid_watch["states"]["welcome"]["wrist_ok"] is False

    # Negative B: Garment color/fabric drift across clips
    garment_frames = [anchor.copy() for _ in range(16)]
    for i in range(1, 15):
        garment_frames[i][180:400, 80:190] = (170, 120, 60)
    rep_garment = check_cross_clip_appearance_gate(
        {"idle": [anchor.copy() for _ in range(16)], "explain": garment_frames},
        anchor,
        analyzer=_ConsistentAnalyzer(),
    )
    assert rep_garment["passed"] is False
    assert rep_garment["states"]["explain"]["garment_ok"] is False
    assert rep_garment["cross_clip"]["garment_ok"] is False

    # Negative C: ArcFace Face-ID drop in mid-clip
    id_frames = [anchor.copy() for _ in range(16)]
    id_frames[8][0, 0] = (255, 0, 255)  # marker pixel for fake analyzer

    class _DriftedAnalyzer:
        def get(self, img):
            if tuple(int(v) for v in img[0, 0]) == (255, 0, 255):
                return [_FakeFace([95, 75, 175, 155], drifted_emb)]
            return [_FakeFace([95, 75, 175, 155], ref_emb)]

    rep_id = check_cross_clip_appearance_gate(
        {"idle": [anchor.copy() for _ in range(16)], "happy": id_frames},
        anchor,
        analyzer=_DriftedAnalyzer(),
    )
    assert rep_id["passed"] is False
    assert rep_id["states"]["happy"]["face_ok"] is False
    assert rep_id["states"]["happy"]["face_id_cosine_min"] < 0.70

    # Audit sheet rendering smoke test
    sheet = render_face_audit_sheet(
        anchor,
        (95, 75, 175, 155),
        [{"label": "happy:f8", "frame": id_frames[8], "bbox": (95, 75, 175, 155), "face_id_cosine": 0.65, "sharpness_ratio": 0.96, "ok": False}],
        tmp_path / "face_audit_sheet.png",
    )
    assert sheet.is_file()


# =============================================================================
# Hard Gate 4 Tests: Endpoint Pose Return (Positive + Negative)
# =============================================================================
def test_gate4_pose_return_pass_and_reject_unreturned_hand_shoulder_head():
    """Gate 4 passes clips whose head/shoulder/hand return to anchor and fails when endpoints stay displaced."""
    anchor = _make_base_canvas(270, 480)

    # Positive: interior motion returns cleanly to anchor before tail frames
    good = [anchor.copy() for _ in range(24)]
    for i in range(6, 18):
        cv2.circle(good[i], (60, 300), 25, (150, 165, 185), -1)
    rep_ok = check_pose_return_gate(good, anchor, allow_heuristic_face=True)
    assert rep_ok["passed"] is True
    assert rep_ok["boundary_ssim_ok"] is True
    assert rep_ok["shoulder_ok"] is True
    assert rep_ok["hand_ok"] is True

    # Negative A: hand remains raised at f[-3], f[-2] and only f[-1] is hard-overwritten to anchor
    bad_hand = [anchor.copy() for _ in range(24)]
    for i in range(6, 23):
        cv2.rectangle(bad_hand[i], (15, 250), (95, 420), (165, 175, 195), -1)
    bad_hand[0] = anchor.copy()
    bad_hand[-1] = anchor.copy()
    rep_hand = check_pose_return_gate(bad_hand, anchor, allow_heuristic_face=True)
    assert rep_hand["passed"] is False
    assert rep_hand["hand_ok"] is False

    # Negative B: shoulder & head shifted at tail endpoint frames (not returned to idle anchor)
    M = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, -35.0]], dtype=np.float32)
    raised = cv2.warpAffine(anchor, M, (270, 480), borderMode=cv2.BORDER_REPLICATE)
    bad_sh = [anchor.copy() for _ in range(24)]
    for i in range(10, 23):
        bad_sh[i] = raised.copy()
    bad_sh[-1] = anchor.copy()
    rep_sh = check_pose_return_gate(bad_sh, anchor, allow_heuristic_face=True)
    assert rep_sh["passed"] is False
    assert rep_sh["shoulder_ok"] is False
