"""End-to-end & gate tests for skills/avatar-pack (local_import, build, verify-adapter, bake gates)."""

from __future__ import annotations

import base64
import json
import shutil
import tempfile
from pathlib import Path

from click.testing import CliRunner
import cv2
import numpy as np
import pytest
import yaml

from avatar_pack.adapter import export_adapter, verify_adapter
from avatar_pack.bake import bake_pack, verify_baked_avatar
from avatar_pack.cli import main as cli_main
from avatar_pack.errors import InputError, RuntimeFailure
from avatar_pack.media import DEFAULT_CRF, encoding_args, write_frames
from avatar_pack.pipeline import Pipeline
from avatar_pack.providers import (
    HttpTemplateProvider,
    LocalImportProvider,
    VideoGenProvider,
    create_provider,
)
from avatar_pack.spec import ACTION_STATES, ProjectSpec, STATE_ORDER, load_spec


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
