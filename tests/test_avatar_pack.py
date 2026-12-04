"""End-to-end & gate tests for skills/avatar-pack (local_import, build, verify-adapter, bake gates)."""

from __future__ import annotations

import base64
import json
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
from avatar_pack.align import (
    align_and_normalize_frames,
    lock_static_background_frames,
    normalize_per_frame_exposure_lab,
)
from avatar_pack.anchor import extract_canonical_anchor
from avatar_pack.bake import bake_pack, verify_baked_avatar
from avatar_pack.cli import main as cli_main
from avatar_pack.errors import InputError, RuntimeFailure
from avatar_pack.face_id import FaceDetection
from avatar_pack.face_lock import lock_face_identity_frames
from avatar_pack.media import DEFAULT_CRF, encoding_args, keyframe_indices, read_frames, write_frames
from avatar_pack.pipeline import Pipeline
from avatar_pack.providers import (
    HttpTemplateProvider,
    LocalImportProvider,
    VideoGenProvider,
    create_provider,
)
from avatar_pack.restyle import render_restyle_command, run_restyle_command
from avatar_pack.seamlock import DEFAULT_BLEND_FRAMES, seamlock_frames
from avatar_pack.spec import ACTION_STATES, ProjectSpec, STATE_ORDER, load_spec
from avatar_pack.verify import (
    FACE_EMBEDDING_DIM,
    _face_identity_embedding,
    audit_video_consistency,
    consistency_metrics,
    render_face_audit_sheet,
    splice_boundaries_are_keyframes,
)
from runtime.emotions import load_emotion_profile


def _synthesize_test_clip(
    out_path: Path,
    base_frame: np.ndarray,
    state_index: int,
    *,
    frames: int = 24,
    fps: int = 24,
) -> Path:
    """Synthesize a lightweight 1080x1920 looping clip anchored to base_frame at start & end."""
    h, w = base_frame.shape[:2]
    seq: list[np.ndarray] = []
    for i in range(frames):
        frame = base_frame.copy()
        # Smooth motion only in the middle frames; endpoints match base_frame exactly
        phase = float(np.sin(np.pi * i / max(1, frames - 1)))
        if phase > 0.05:
            cx = int(w * (0.25 + 0.06 * state_index) + 40 * phase)
            cy = int(h * 0.55 - 60 * phase)
            color = (40 + (state_index * 23) % 180, 120, 200 - (state_index * 17) % 150)
            cv2.circle(frame, (cx % w, cy % h), 45, color, -1)
        seq.append(frame)
    return write_frames(seq, out_path, fps=fps, preset="veryfast", crf=18)


def _make_base_canvas(width: int = 1080, height: int = 1920) -> np.ndarray:
    canvas = np.full((height, width, 3), (32, 36, 44), dtype=np.uint8)
    # Clean studio gradient & geometric silhouette (no real person likeness)
    cv2.rectangle(canvas, (300, 320), (780, 1680), (54, 62, 76), -1)
    cv2.circle(canvas, (540, 520), 195, (140, 150, 165), -1)
    return canvas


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

    # Test HttpTemplateProvider base64 response materialization without network calls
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

        # Synthesize 8 action videos + 1 idle video (9 states total) at 1080x1920, 24fps
        # Use 24 frames (1.0s) for master & 25 frames for adapter in unit test to keep runtime fast
        # while exercising real 1080x1920 H.264 High, bt709, -bf 0, I-frame, SSIM, MAD, and concat gates.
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

        # 1. Stage images & videos via local_import
        img_res = pipeline.stage_images()
        assert img_res["status"] == "PASS"
        vid_res = pipeline.stage_videos()
        assert vid_res["status"] == "PASS"

        # 2. Full build: normalize -> freeze anchor -> synth_idle -> seamlock -> verify -> 25fps adapter -> verify-adapter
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

        pack_dir = Path(build_res["pack_dir"])
        qa_report = json.loads((pack_dir / "qa" / "qa_report.json").read_text(encoding="utf-8"))
        adapter_report = json.loads((pack_dir / "qa" / "adapter_report.json").read_text(encoding="utf-8"))
        assert qa_report["status"] == "PASS"
        assert qa_report["summary"]["min_anchor_ssim"] >= 0.993
        assert qa_report["splice"]["lossless_concat_ok"] is True
        assert (pack_dir / "qa" / "face_audit_sheet.png").is_file()
        assert adapter_report["status"] == "PASS"
        assert adapter_report["media_spec"]["fps"] == "25/1"
        assert adapter_report["media_spec"]["frame_count"] == 100
        assert adapter_report["engine"] == "musetalk"
        assert len(adapter_report["states"]) == 9

        # 3. Standalone CLI verify-adapter + bake --dry-run PASS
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

        # 4. Single-state rebuild reuses frozen common_anchor.png
        rebuild_res = pipeline.stage_rebuild(
            only_states=["happy"],
            skip_lipsync_cv=True,
            allow_heuristic_face=True,
            engine="musetalk",
            adapter_frames=100,
            preset="veryfast",
        )
        assert rebuild_res["status"] == "PASS"

        # 5. HARD GATE: engine mismatch MUST be rejected
        with pytest.raises(InputError, match="engine"):
            bake_pack(pack_dir, avatar_id="demo", engine="wav2lip", dry_run=True)

        # 6. HARD GATE: quicktalk export+verify passes dry-run, but non-dry-run refused without ENABLE_QUICKTALK=1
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

        # Switch adapter back to musetalk for tamper & missing-report tests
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

        # 7. HARD GATE: tampered 25fps adapter clip SHA-256 MUST be rejected
        clip_25 = pack_dir / "adapters" / "livetalking" / "clips_25fps" / "demo_happy.mp4"
        original_bytes = clip_25.read_bytes()
        clip_25.write_bytes(original_bytes + b"\x00")
        with pytest.raises(InputError, match="sha256 mismatch"):
            bake_pack(pack_dir, avatar_id="demo", engine="musetalk", dry_run=True)
        clip_25.write_bytes(original_bytes)  # restore

        # 8. HARD GATE: tampered master clip SHA-256 MUST be rejected
        master_clip = pack_dir / "clips" / "demo_nod.mp4"
        orig_master = master_clip.read_bytes()
        master_clip.write_bytes(orig_master + b"\x01")
        with pytest.raises(InputError, match="sha256 mismatch"):
            bake_pack(pack_dir, avatar_id="demo", engine="musetalk", dry_run=True)
        master_clip.write_bytes(orig_master)  # restore

        # 9. HARD GATE: missing qa_report.json MUST be rejected (CLI exit code 2)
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

        # 10. HARD GATE: missing adapter_report.json MUST be rejected
        adapter_path = pack_dir / "qa" / "adapter_report.json"
        adapter_backup = adapter_path.read_text(encoding="utf-8")
        adapter_path.unlink()
        with pytest.raises(InputError, match="adapter report missing"):
            bake_pack(pack_dir, avatar_id="demo", engine="musetalk", dry_run=True)
        adapter_path.write_text(adapter_backup, encoding="utf-8")

        # 11. Local GPU bake path invokes tools/bake_avatar.py, runs artifact QC, writes qa/bake_report.json
        import pickle
        import subprocess
        from avatar_pack import bake as bake_mod

        fake_worker = tmp_root / "worker"
        (fake_worker / "tools").mkdir(parents=True)
        (fake_worker / "tools" / "bake_avatar.py").write_text("# stub\n", encoding="utf-8")
        out_avatars = fake_worker / "data" / "avatars"

        def fake_subprocess_run(cmd, **kwargs):
            if len(cmd) >= 3 and cmd[1] == "-c" and "torch.cuda.is_available" in cmd[2]:
                return subprocess.CompletedProcess(cmd, 0, stdout="True\n", stderr="")
            # Materialize expected MuseTalk baked avatar artifacts for the requested state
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

        # Post-bake QC rejects missing frame
        (out_avatars / "demo_idle" / "mask" / "00000099.png").unlink()
        with pytest.raises(RuntimeFailure, match="MuseTalk count mismatch"):
            verify_baked_avatar(out_avatars / "demo_idle", engine="musetalk", expected_frames=100)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def test_media_default_crf_is_8_and_configurable():
    assert DEFAULT_CRF == 8
    default_args = encoding_args(96)
    crf_idx = default_args.index("-crf")
    assert default_args[crf_idx + 1] == "8"

    custom_args = encoding_args(96, crf=12)
    assert custom_args[custom_args.index("-crf") + 1] == "12"


def test_write_read_3gen_bt709_color_drift_under_threshold(tmp_path: Path):
    """Regression test: 3 generations of write_frames -> read_frames must stay <0.8 vs orig and <0.5 gen2->gen3."""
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
        assert max_drift < 0.8, f"gen {gen} mean BGR drift {max_drift:.4f} >= 0.8 (delta={m - orig_mean})"

    gen23_drift = float(np.max(np.abs(gen_means[2] - gen_means[1])))
    assert gen23_drift < 0.5, f"gen 2->3 mean BGR drift {gen23_drift:.4f} >= 0.5"


def test_seamlock_defaults_blend_10_color_alignment_and_strict_anchor_lock():
    assert DEFAULT_BLEND_FRAMES == 10
    assert DEFAULT_ENDPOINT_BLEND == 6

    anchor = np.full((240, 160, 3), (150, 145, 140), dtype=np.uint8)
    # Source frames have a uniform +8 green, -5 blue cast relative to anchor
    tinted = np.full((240, 160, 3), (145, 153, 140), dtype=np.uint8)
    frames = [tinted.copy() for _ in range(48)]

    locked = seamlock_frames(frames, anchor)
    assert np.array_equal(locked[0], anchor)
    assert np.array_equal(locked[-1], anchor)

    # Color alignment smooths the blend boundary vs unaligned blending (<= 1 LSB/frame on flat tint)
    means = [f.mean(axis=(0, 1)) for f in locked[:16]]
    max_step = max(float(np.max(np.abs(means[i + 1] - means[i]))) for i in range(len(means) - 1))
    unaligned = seamlock_frames(frames, anchor, max_color_shift=0.0)
    unaligned_means = [f.mean(axis=(0, 1)) for f in unaligned[:16]]
    unaligned_step = max(
        float(np.max(np.abs(unaligned_means[i + 1] - unaligned_means[i])))
        for i in range(len(unaligned_means) - 1)
    )
    assert max_step <= 1.0, f"endpoint color step too steep: {max_step:.4f}"
    assert max_step < unaligned_step, f"expected aligned step {max_step:.4f} < unaligned {unaligned_step:.4f}"


def test_stage_build_prefers_real_dynamic_idle_and_exports_scheme_a_fragment(tmp_path: Path):
    """When raw/{char}_idle.mp4 exists, stage_build uses it; only falls back to synth_idle when missing."""
    base = _make_base_canvas(270, 480)
    # Build 8 action clips in a shared input folder
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    anchor_src = inputs / "anchor.png"
    cv2.imwrite(str(anchor_src), base)

    for idx, state in enumerate(ACTION_STATES, start=1):
        _synthesize_test_clip(inputs / f"demo_{state}.mp4", base, idx, frames=24, fps=24)

    # Case A: Provide a real dynamic raw/demo_idle.mp4 with visible breathing motion marker in middle frames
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
        make_demo=False,
        width=270,
        height=480,
        adapter_frames=25,
        preset="veryfast",
    )
    assert res_dyn["status"] == "PASS"
    assert res_dyn["idle_source"] == "raw_dynamic"

    # Verify synced manifest metadata fields for dynamic idle
    dyn_manifest = json.loads((pipe_dyn.pack_dir / "manifest.json").read_text(encoding="utf-8"))
    dyn_states = {s["state_id"]: s for s in dyn_manifest["states"]}
    assert dyn_states["idle"]["source_kind"] == "raw_dynamic_idle"
    assert dyn_states["idle"]["seam_lock_frames"] == 10
    assert all(s["seam_lock_frames"] == 10 for s in dyn_manifest["states"])
    assert dyn_manifest["anchor"]["derivation_method"] == "explicit_anchor"

    # Verify middle frame of built idle preserves real dynamic motion (differs clearly from static anchor)
    built_idle_frames = read_frames(pipe_dyn.clips_dir / "demo_idle.mp4")
    mid_mad = float(np.mean(np.abs(built_idle_frames[12].astype(np.float32) - base.astype(np.float32))))
    assert mid_mad > 0.5, f"expected dynamic idle motion in middle frame, got MAD={mid_mad:.4f}"

    # Verify exported adapter fragment aligns with Scheme A and loads cleanly via load_emotion_profile
    frag_path = pipe_dyn.adapter_dir / "avatar_emotions.fragment.json"
    frag_profile = load_emotion_profile(frag_path)
    assert set(frag_profile.emotions.keys()) == {"neutral", "welcome", "explain", "nod", "happy", "thinking"}
    assert frag_profile.policy.thinking_trigger_ms == 0
    assert frag_profile.policy.tail_lead_ms == 600
    assert frag_profile.policy.tail_return_delay_ms == 350
    assert frag_profile.policy.long_speech_beat_ms == 1400
    assert frag_profile.emotions["explain"].rotation_emotions == ["nod"]
    assert [v.weight for v in frag_profile.emotions["explain"].variants] == [6, 3, 3, 1]

    # Case B: No raw idle file -> falls back to synth_idle cleanly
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
    assert fb_states["idle"]["seam_lock_frames"] == 10
    assert fb_manifest["anchor"]["derivation_method"] == "explicit_anchor"


def test_keyframe_indices_accept_ffprobe44_sei_side_data_and_legacy_output(monkeypatch: pytest.MonkeyPatch):
    """Regression: ffprobe 4.4.2 prints `1H.26[45] ...` with no comma; 12 splice boundaries must stay keyframed."""
    segments, segment_frames = 12, 24
    total_frames = segments * segment_frames
    boundaries = [i * segment_frames for i in range(segments)]  # 0,24,...,264
    expected = boundaries + [total_frames - 1]  # final frame is a forced I-frame too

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
        assert indices == expected, f"{case}: expected all 12 boundaries + final I-frame, got {indices}"
        assert splice_boundaries_are_keyframes(indices, segment_frames, segments) is True, case


def test_splice_keyframe_gate_checks_boundaries_not_ffmpeg_gop_count():
    """Concat gate must survive ffmpeg GOP policy changes while still proving every cut is keyframed."""
    # 24-frame clips: hand-derived boundaries for four concatenated segments.
    assert splice_boundaries_are_keyframes([0, 24, 48, 72], 24, 4) is True
    # Extra in-GOP keyframes are harmless; the missing cut at frame 48 must fail.
    assert splice_boundaries_are_keyframes([0, 12, 24, 36, 72], 24, 4) is False
    assert splice_boundaries_are_keyframes([0, 12, 24, 36, 48, 60, 72], 24, 4) is True


def test_canonical_anchor_and_align_reduce_color_and_geometry_drift(tmp_path: Path):
    """In-domain canonical anchor + clip-wide Lab normalization and geometry alignment remove drift."""
    ref_canvas = _make_base_canvas(270, 480)
    ref_clip = _synthesize_test_clip(tmp_path / "welcome.mp4", ref_canvas, 1, frames=24, fps=24)
    anchor_out = tmp_path / "canonical_anchor.png"

    anchor_report = extract_canonical_anchor(ref_clip, anchor_out, frame_index=0, skip_face_check=True)
    assert anchor_report["status"] == "PASS"
    assert anchor_report["method"] == "canonical_ref"
    assert anchor_out.is_file()
    anchor = cv2.imread(str(anchor_out), cv2.IMREAD_COLOR)
    assert anchor is not None

    # Create a drifted clip: shifted by (6, -5) px and darkened/green-tinted in BGR
    M = np.array([[1.0, 0.0, 6.0], [0.0, 1.0, -5.0]], dtype=np.float32)
    drifted_base = cv2.warpAffine(anchor, M, (270, 480), borderMode=cv2.BORDER_REPLICATE)
    drifted_base = np.clip(
        drifted_base.astype(np.float32) + np.array([-14.0, -4.0, -16.0], dtype=np.float32),
        0,
        255,
    ).astype(np.uint8)
    drifted_frames = [drifted_base.copy() for _ in range(24)]

    aligned, meta = align_and_normalize_frames(
        drifted_frames,
        anchor,
        align_geometry=True,
        normalize_color=True,
    )
    assert meta["color"]["applied"] is True
    assert meta["color"]["bg_delta_e_before"] > 5.0

    locked = seamlock_frames(aligned, anchor, blend_frames=8)
    cons = consistency_metrics(locked, anchor, allow_heuristic_face=True)
    assert cons["consistency_ok"] is True, cons
    assert cons["bg_lab_delta_e_max"] <= 2.5
    assert cons["pre_overwrite_ok"] is True
    assert cons["silhouette_ok"] is True


def test_consistency_gate_blocks_hard_overwrite_cheat_and_color_drift():
    """Hard-overwriting only f[0]/f[-1] over a drifted clip must be caught by consistency_metrics."""
    anchor = _make_base_canvas(270, 480)
    # Interior frames are severely darkened/tinted and shifted -> mimics domain-mismatch V2V clip
    M = np.array([[1.0, 0.0, 28.0], [0.0, 1.0, -24.0]], dtype=np.float32)
    shifted = cv2.warpAffine(anchor, M, (270, 480), borderMode=cv2.BORDER_REPLICATE)
    bad_interior = np.clip(
        shifted.astype(np.float32) + np.array([-22.0, 18.0, -24.0], dtype=np.float32),
        0,
        255,
    ).astype(np.uint8)
    cheated = [bad_interior.copy() for _ in range(24)]
    cheated[0] = anchor.copy()
    cheated[-1] = anchor.copy()

    report = consistency_metrics(cheated, anchor, allow_heuristic_face=True)
    assert report["consistency_ok"] is False
    assert report["pre_overwrite_ok"] is False
    assert report["color_ok"] is False


def test_restyle_command_hook_dry_run_exec_and_validation(tmp_path: Path):
    """Neutral external restyle hook supports dry-run, execution, caching, and placeholder checks."""
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    (in_dir / "welcome.mp4").write_bytes(b"src-welcome")
    (in_dir / "explain_base.mp4").write_bytes(b"src-explain")
    anchor = tmp_path / "ref.png"
    anchor.write_bytes(b"png")

    with pytest.raises(InputError, match="placeholders"):
        render_restyle_command("echo {input}", input_path=in_dir / "welcome.mp4", output_path=out_dir / "welcome.mp4", state="welcome")

    dry = run_restyle_command(
        in_dir,
        out_dir,
        "cp {input} {output}",
        anchor_path=anchor,
        states=["welcome", "explain_base"],
        dry_run=True,
    )
    assert dry["status"] == "DRY_RUN"
    assert dry["matched_states"] == 2
    assert not (out_dir / "welcome.mp4").exists()

    runner = CliRunner()
    res = runner.invoke(
        cli_main,
        [
            "restyle",
            "--input-dir",
            str(in_dir),
            "--output-dir",
            str(out_dir),
            "--cmd",
            "cp {input} {output}",
            "--only-states",
            "welcome,explain_base",
        ],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["status"] == "PASS"
    assert (out_dir / "welcome.mp4").read_bytes() == b"src-welcome"
    assert (out_dir / "explain_base.mp4").read_bytes() == b"src-explain"

    # Second run without --force uses cache
    cached = run_restyle_command(
        in_dir,
        out_dir,
        "cp {input} {output}",
        states=["welcome"],
        force=False,
    )
    assert cached["states"]["welcome"]["status"] == "CACHED"


def test_restyle_rejects_traversal_prefix_and_inplace_overwrite(tmp_path: Path):
    """restyle must reject path-traversal prefixes and in-place overwrites when input_dir == output_dir."""
    in_dir = tmp_path / "clips"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    (in_dir / "welcome.mp4").write_bytes(b"src-welcome")

    for bad_prefix in ("../escape", "a/b", "bad prefix", "demo.v1"):
        with pytest.raises(InputError, match="invalid --prefix"):
            run_restyle_command(
                in_dir,
                out_dir,
                "cp {input} {output}",
                prefix=bad_prefix,
                states=["welcome"],
                dry_run=True,
            )

    with pytest.raises(InputError, match="in place"):
        run_restyle_command(
            in_dir,
            in_dir,
            "cp {input} {output}",
            states=["welcome"],
            force=True,
        )


def test_restyle_placeholder_substitution_preserves_shell_braces(tmp_path: Path):
    """Targeted placeholder replacement must not crash on shell braces like awk '{print $1}' or ${VAR}."""
    rendered = render_restyle_command(
        "echo ${TAG} && awk '{print $1}' {input} > {output} # {state}",
        input_path=tmp_path / "welcome.mp4",
        output_path=tmp_path / "out.mp4",
        state="welcome",
    )
    assert "${TAG}" in rendered
    assert "awk '{print $1}'" in rendered
    assert str(tmp_path / "welcome.mp4") in rendered
    assert str(tmp_path / "out.mp4") in rendered


def test_face_identity_embedding_empty_crop_returns_fixed_896_dim_zero_vector():
    """Empty/out-of-bounds face crop must return an 896-dim zero vector compatible with np.dot."""
    img = _make_base_canvas(270, 480)
    normal = _face_identity_embedding(img, (20, 20, 120, 120))
    empty = _face_identity_embedding(img, (100, 100, 100, 100))
    assert normal.shape == (FACE_EMBEDDING_DIM,) == (896,)
    assert empty.shape == (FACE_EMBEDDING_DIM,) == (896,)
    assert float(np.dot(normal, empty)) == 0.0


def test_consistency_gate_refuses_silent_fallback_when_face_id_weights_missing(tmp_path: Path):
    """Default consistency_metrics must raise InputError when real Face-ID weights are absent."""
    anchor = _make_base_canvas(270, 480)
    frames = [anchor.copy() for _ in range(12)]
    empty_model_root = tmp_path / "empty_insightface"
    empty_model_root.mkdir()
    with pytest.raises(InputError, match="InsightFace model"):
        consistency_metrics(frames, anchor, face_id_model_root=empty_model_root)


def test_consistency_gate_blocks_mid_clip_identity_exposure_and_aspect_drift(tmp_path: Path):
    """Real Face-ID gate must catch mid-clip identity drop, highlight overexposure, and aspect drift."""
    anchor = _make_base_canvas(270, 480)
    frames = [anchor.copy() for _ in range(12)]
    # Blow out highlight inside face ROI on frame 6
    frames[6][100:220, 85:185] = 245

    class _FakeFace:
        def __init__(self, bbox, emb):
            self.bbox = np.array(bbox, dtype=np.float32)
            self.normed_embedding = np.asarray(emb, dtype=np.float32)
            self.det_score = 0.99
            self.kps = np.zeros((5, 2), dtype=np.float32)

    ref_emb = np.zeros((512,), dtype=np.float32)
    ref_emb[0] = 1.0
    drifted_emb = np.zeros((512,), dtype=np.float32)
    drifted_emb[0] = 0.70
    drifted_emb[1] = float(np.sqrt(1.0 - 0.70**2))

    class _FakeAnalyzer:
        def get(self, img):
            # Detect overexposed mid-frame by brightness in face ROI
            if float(img[130:190, 100:170].mean()) > 200.0:
                # Elongated/narrowed bbox + drifted identity
                return [_FakeFace([95, 80, 175, 230], drifted_emb)]
            return [_FakeFace([80, 90, 190, 220], ref_emb)]

    rep = consistency_metrics(frames, anchor, analyzer=_FakeAnalyzer())
    assert rep["consistency_ok"] is False
    assert rep["face"]["backend"] == "insightface_arcface"
    assert rep["face"]["face_id_cosine_min"] < 0.75
    assert rep["face"]["face_exposure_ok"] is False
    assert rep["face"]["face_geometry_ok"] is False
    assert rep["face"]["face_ok"] is False

    sheet = render_face_audit_sheet(
        anchor,
        tuple(rep["face"]["ref_bbox"]),
        [
            {
                "label": f"f{r['frame']}",
                "frame": frames[r["frame"]],
                "bbox": r["bbox"],
                "face_id_cosine": r["face_id_cosine"],
                "face_lab_delta_l": r["face_lab_delta_l"],
                "face_highlight_delta_l": r["face_highlight_delta_l"],
                "face_lab_delta_e": r["face_lab_delta_e"],
                "face_aspect_diff_pct": r["face_aspect_diff_pct"],
                "bg_p95_delta_e": r["bg_p95_delta_e"],
                "ok": r["frame_ok"],
            }
            for r in rep["per_frame"][:4]
        ],
        tmp_path / "face_audit_sheet.png",
    )
    assert sheet.is_file()
    img = cv2.imread(str(sheet))
    assert img is not None and img.shape[0] > 200 and img.shape[1] > 400


def test_per_frame_exposure_and_static_bg_lock_flatten_mid_clip_drift():
    """Temporally smoothed per-frame exposure + static BG lock eliminate mid-clip brightness/BG spikes."""
    anchor = _make_base_canvas(270, 480)
    frames: list[np.ndarray] = []
    for i in range(24):
        f = anchor.copy().astype(np.float32)
        # Mid-clip exposure & background brightness spike around frames 8..15
        spike = float(np.exp(-0.5 * ((i - 12.0) / 3.0) ** 2))
        f += spike * np.array([22.0, 20.0, 24.0], dtype=np.float32)
        frames.append(np.clip(f, 0, 255).astype(np.uint8))

    before = consistency_metrics(frames, anchor, allow_heuristic_face=True)
    assert before["bg_ok"] is False

    exp_fixed, exp_meta = normalize_per_frame_exposure_lab(frames, anchor)
    assert exp_meta["applied"] is True
    bg_fixed, bg_meta = lock_static_background_frames(
        exp_fixed,
        anchor,
        matting_model=Path("/nonexistent/selfie_segmenter.tflite"),
        allow_fallback_matte=True,
    )
    assert bg_meta["applied"] is True
    locked = seamlock_frames(bg_fixed, anchor, blend_frames=6)
    after = consistency_metrics(locked, anchor, allow_heuristic_face=True)
    assert after["bg_p95_delta_e_max"] < before["bg_p95_delta_e_max"]
    assert after["bg_ok"] is True


def test_face_lock_requires_model_and_runs_with_mocked_swapper(tmp_path: Path):
    """lock_face_identity_frames fails clearly when weights are absent and runs cleanly when provided."""
    anchor = _make_base_canvas(270, 480)
    frames = [anchor.copy() for _ in range(4)]

    with pytest.raises(InputError, match="InsightFace model|Face-ID lock model"):
        lock_face_identity_frames(
            frames,
            anchor,
            model_root=tmp_path / "missing_root",
            swapper_model=tmp_path / "missing.onnx",
        )

    class _FakeFace:
        bbox = np.array([80, 90, 190, 220], dtype=np.float32)
        normed_embedding = np.ones((512,), dtype=np.float32)
        det_score = 0.99
        kps = np.zeros((5, 2), dtype=np.float32)

    class _FakeAnalyzer:
        def get(self, _img):
            return [_FakeFace()]

    class _FakeSwapper:
        def get(self, img, _target, _source, paste_back=True):
            assert paste_back is True
            return img

    out, meta = lock_face_identity_frames(
        frames,
        anchor,
        analyzer=_FakeAnalyzer(),
        swapper=_FakeSwapper(),
    )
    assert len(out) == 4
    assert meta["applied"] is True
    assert meta["frames_swapped"] == 4


def test_audit_video_cli_generates_sheet(tmp_path: Path):
    """avatar-pack audit-video runs end-to-end and outputs a 1:1 face audit sheet."""
    anchor = _make_base_canvas(270, 480)
    clip = _synthesize_test_clip(tmp_path / "clip.mp4", anchor, 0, frames=12, fps=24)
    sheet_out = tmp_path / "audit.png"
    runner = CliRunner()
    res = runner.invoke(
        cli_main,
        [
            "audit-video",
            "--video",
            str(clip),
            "--output-sheet",
            str(sheet_out),
            "--frames",
            "0,4,8,11",
            "--allow-heuristic-face",
        ],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["status"] == "PASS"
    assert Path(payload["face_audit_sheet"]).is_file()


def test_exposure_norm_preserves_dark_torso_and_sharpness_restores_soft_face():
    """Highlight compression must not lift dark suit/hair shadows, and sharpness restores soft swaps."""
    from avatar_pack.face_lock import _face_laplacian_var, _restore_face_sharpness

    anchor = np.full((480, 270, 3), (205, 205, 205), dtype=np.uint8)
    # Deep navy/charcoal suit torso (L* ~ 22)
    anchor[220:440, 60:210] = (48, 38, 34)
    # Bright skin face with texture
    anchor[70:190, 90:180] = (170, 185, 215)
    cv2.circle(anchor, (118, 120), 6, (50, 50, 50), -1)
    cv2.circle(anchor, (152, 120), 6, (50, 50, 50), -1)
    cv2.line(anchor, (120, 155), (150, 155), (90, 95, 130), 2)

    frames = []
    for i in range(12):
        f = anchor.copy().astype(np.float32)
        if 3 <= i <= 8:
            # Strong highlight spike on face/BG while suit stays dark
            mask_bright = cv2.cvtColor(anchor, cv2.COLOR_BGR2LAB)[..., 0] > 140
            f[mask_bright] += np.array([18.0, 18.0, 20.0], dtype=np.float32)
        frames.append(np.clip(f, 0, 255).astype(np.uint8))

    fixed, _ = normalize_per_frame_exposure_lab(frames, anchor)
    rep = consistency_metrics(fixed, anchor, allow_heuristic_face=True)
    assert rep["torso_lab_delta_e_max"] <= 4.0

    # Adaptive sharpness restoration recovers Laplacian variance on blurred face ROI
    bbox = (90, 70, 180, 190)
    target_lap = _face_laplacian_var(anchor, bbox)
    soft = anchor.copy()
    soft[70:190, 90:180] = cv2.GaussianBlur(soft[70:190, 90:180], (5, 5), 1.4)
    soft_lap = _face_laplacian_var(soft, bbox)
    restored = _restore_face_sharpness(soft, bbox, target_lap_var=target_lap, base_amount=0.35)
    restored_lap = _face_laplacian_var(restored, bbox)
    assert restored_lap > soft_lap * 1.4

