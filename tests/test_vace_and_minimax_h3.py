"""Unit & integration tests for Wan2.1-VACE-14B (720p/73f) workflow and MiniMax H3 async provider."""

from __future__ import annotations

import importlib.util
import time
import json
import shutil
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from click.testing import CliRunner
from yarl import URL
import cv2
import numpy as np
import pytest
import yaml

from avatar_pack.adapter import export_adapter, verify_adapter
from avatar_pack.bake import bake_pack
from avatar_pack.cli import main as cli_main
from avatar_pack.errors import InputError, RuntimeFailure
from avatar_pack.mannequin import lock_mannequin_clip, lock_mannequin_dir
from avatar_pack.media import keyframe_indices, read_frames, video_info, write_frames
from avatar_pack.pipeline import Pipeline
from avatar_pack.providers import MiniMaxH3Provider, VideoGenProvider, create_provider
from avatar_pack.providers import minimax_h3
from avatar_pack.providers.minimax_h3 import MINIMAX_ENDPOINTS, validate_content_roles
from avatar_pack.spec import (
    ProjectSpec,
    STATE_ORDER,
    SUPPORTED_MINIMAX_MODELS,
    compute_adapter_frames,
    is_vace_frame_count,
    load_spec,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
VACE_SCRIPT = REPO_ROOT / "skills" / "avatar-pack" / "scripts" / "wan_vace" / "run_vace_9states.py"
EXAMPLES_DIR = REPO_ROOT / "skills" / "avatar-pack" / "examples"


def _make_canvas(width: int = 720, height: int = 1280, tint: tuple[int, int, int] = (34, 38, 46)) -> np.ndarray:
    canvas = np.full((height, width, 3), tint, dtype=np.uint8)
    cv2.rectangle(
        canvas,
        (int(width * 0.28), int(height * 0.34)),
        (int(width * 0.72), int(height * 0.90)),
        (58, 66, 80),
        -1,
    )
    cv2.circle(canvas, (width // 2, int(height * 0.24)), int(width * 0.14), (145, 160, 180), -1)
    return canvas


def _make_loop_clip(out_path: Path, base: np.ndarray, idx: int, *, frames: int = 73, fps: int = 24) -> Path:
    h, w = base.shape[:2]
    seq: list[np.ndarray] = []
    for i in range(frames):
        frame = base.copy()
        if 4 <= i <= frames - 5:
            t = (i - 4) / max(1, frames - 9)
            phase = float(np.sin(np.pi * t))
            cx = int(w * (0.38 + 0.02 * (idx % 4)) + 14 * phase)
            cy = int(h * 0.60 - 18 * phase)
            cv2.circle(frame, (cx, cy), max(8, w // 32), (70 + (idx * 11) % 50, 82, 98), -1)
        seq.append(frame)
    return write_frames(seq, out_path, fps=fps, preset="veryfast", crf=18)


def _load_vace_module():
    spec = importlib.util.spec_from_file_location("run_vace_9states", VACE_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# Module 1: Wan2.1-VACE-14B (720x1280 / 73f 4n+1 -> 25fps/76f) & Mannequin Lock
# ---------------------------------------------------------------------------


def test_spec_defaults_and_vace_frame_conversion():
    default_spec = ProjectSpec(character_id="demo")
    assert default_spec.width == 1080
    assert default_spec.height == 1920
    assert default_spec.frames == 96
    assert default_spec.resolved_adapter_frames == 100

    vace_spec = ProjectSpec(character_id="vace_demo", width=720, height=1280, frames=73)
    assert vace_spec.width == 720
    assert vace_spec.height == 1280
    assert vace_spec.frames == 73
    assert vace_spec.resolved_adapter_frames == 76

    assert compute_adapter_frames(96) == 100
    assert compute_adapter_frames(73) == 76
    assert compute_adapter_frames(24) == 25
    assert is_vace_frame_count(73) is True
    assert is_vace_frame_count(81) is True
    assert is_vace_frame_count(72) is False
    assert is_vace_frame_count(96) is False


def test_example_yaml_specs_load_cleanly():
    vace = load_spec(EXAMPLES_DIR / "project.wan_vace.yaml")
    assert vace.width == 720
    assert vace.height == 1280
    assert vace.frames == 73
    assert vace.resolved_adapter_frames == 76
    assert vace.provider.kind == "local_import"

    mm = load_spec(EXAMPLES_DIR / "project.minimax_h3.yaml")
    assert mm.provider.kind == "minimax_h3"
    assert mm.provider.video_model == "MiniMax-H3"
    assert mm.provider.api_key_env == "MINIMAX_API_KEY"
    assert mm.provider.region == "intl"
    assert mm.provider.reference_mode == "first_last_frame"


def test_mannequin_zero_pose_lock_clip_and_cli(tmp_path: Path):
    base = _make_canvas(360, 640)
    rest_img = tmp_path / "rest.png"
    cv2.imwrite(str(rest_img), base)

    # Create a 60-frame clip with a tinted head/tail that differs from rest_frame
    shifted = _make_canvas(360, 640, tint=(60, 65, 72))
    src_clip = tmp_path / "mannequin_welcome.mp4"
    _make_loop_clip(src_clip, shifted, 1, frames=60, fps=24)

    out_clip = tmp_path / "locked_welcome_73f.mp4"
    report = lock_mannequin_clip(
        src_clip,
        rest_img,
        out_clip,
        frames=73,
        width=720,
        height=1280,
        ramp_frames=6,
        preset="veryfast",
    )
    assert report["status"] == "PASS"
    assert report["frames"] == 73
    assert report["vace_4n_plus_1"] is True
    assert report["width"] == 720
    assert report["height"] == 1280
    assert keyframe_indices(out_clip) == [0, 72]

    decoded = read_frames(out_clip)
    assert len(decoded) == 73
    # First and last frames match rest_frame tightly (within H.264 CRF=8 rounding)
    rest_720 = cv2.resize(base, (720, 1280), interpolation=cv2.INTER_LANCZOS4)
    assert float(np.mean(np.abs(decoded[0].astype(np.float32) - rest_720.astype(np.float32)))) < 1.5
    assert float(np.mean(np.abs(decoded[-1].astype(np.float32) - rest_720.astype(np.float32)))) < 1.5

    # Batch directory mode via CLI
    batch_in = tmp_path / "batch_in"
    batch_out = tmp_path / "batch_out"
    batch_in.mkdir()
    shutil.copy2(src_clip, batch_in / "mannequin_idle.mp4")
    shutil.copy2(src_clip, batch_in / "mannequin_happy.mp4")
    runner = CliRunner()
    res = runner.invoke(
        cli_main,
        [
            "lock-mannequin",
            "--input-dir",
            str(batch_in),
            "--output-dir",
            str(batch_out),
            "--rest-frame",
            str(rest_img),
            "--only-states",
            "idle,happy",
            "--frames",
            "73",
            "--width",
            "720",
            "--height",
            "1280",
        ],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["status"] == "PASS"
    assert payload["locked_count"] == 2
    assert (batch_out / "shared_mannequin_rest.png").is_file()
    assert (batch_out / "mannequin_idle_locked_73f.mp4").is_file()


def test_vace_script_conditioning_and_dry_run(tmp_path: Path):
    mod = _load_vace_module()
    anchor = np.full((64, 36, 3), 120, dtype=np.uint8)
    poses = [np.full((64, 36, 3), i, dtype=np.uint8) for i in range(73)]
    src_video, src_mask = mod.build_vace_conditioning_frames(anchor, poses)
    assert len(src_video) == 73
    assert len(src_mask) == 73
    assert np.array_equal(src_video[0], anchor)
    assert np.array_equal(src_video[-1], anchor)
    assert int(src_mask[0].max()) == 0
    assert int(src_mask[-1].max()) == 0
    assert int(src_mask[1].min()) == 255
    assert int(src_mask[71].min()) == 255

    with pytest.raises(ValueError, match="4n\\+1"):
        mod.build_vace_conditioning_frames(anchor, poses[:72])

    anchor_file = tmp_path / "anchor.png"
    anchor_file.write_bytes(b"png")
    mannequin_dir = tmp_path / "mannequins"
    mannequin_dir.mkdir()
    args = mod.parse_args(
        [
            "--character-id",
            "vace_demo",
            "--anchor",
            str(anchor_file),
            "--mannequin-dir",
            str(mannequin_dir),
            "--output-dir",
            str(tmp_path / "out"),
            "--dry-run",
        ]
    )
    res = mod.run_generation(args)
    assert res["status"] == "DRY_RUN"
    assert res["plan"]["frames"] == 73
    assert res["plan"]["width"] == 720
    assert res["plan"]["height"] == 1280
    assert res["plan"]["steps"] == 4
    assert res["plan"]["guidance_scale"] == 1.0
    assert len(res["plan"]["states"]) == 9


@pytest.mark.slow
def test_vace_720p_73f_full_build_verify_adapter_and_bake_closure():
    """End-to-end 720x1280 / 73f @ 24fps -> 76f @ 25fps closure with zero 96/100 hardcoding."""
    tmp_root = Path(tempfile.mkdtemp(prefix="talkalive-vace-720p-73f-"))
    try:
        inputs = tmp_root / "inputs"
        output_root = tmp_root / "dist"
        inputs.mkdir(parents=True)

        base = _make_canvas(720, 1280)
        anchor_src = inputs / "anchor.png"
        cv2.imwrite(str(anchor_src), base)

        for idx, state in enumerate(STATE_ORDER):
            _make_loop_clip(inputs / f"vace_{state}.mp4", base, idx, frames=73, fps=24)

        spec_file = tmp_root / "project.wan_vace.yaml"
        spec_data = {
            "character_id": "vace",
            "output_root": str(output_root),
            "width": 720,
            "height": 1280,
            "frames": 73,
            "fps": 24,
            "provider": {
                "kind": "local_import",
                "import_dir": str(inputs),
                "anchor_image": str(anchor_src),
                "use_imported_idle": True,
            },
            "bake": {"engine": "musetalk", "worker_root": str(tmp_root / "worker")},
        }
        spec_file.write_text(yaml.safe_dump(spec_data), encoding="utf-8")

        spec = load_spec(spec_file)
        assert spec.resolved_adapter_frames == 76
        pipeline = Pipeline(spec)
        build_res = pipeline.stage_build(make_demo=True, engine="musetalk", preset="veryfast")
        assert build_res["status"] == "PASS"
        assert build_res["idle_source"] == "raw_dynamic"

        pack_dir = Path(build_res["pack_dir"])
        qa = json.loads((pack_dir / "qa" / "qa_report.json").read_text(encoding="utf-8"))
        adapter_qa = json.loads((pack_dir / "qa" / "adapter_report.json").read_text(encoding="utf-8"))
        assert qa["status"] == "PASS"
        assert qa["media_spec"]["width"] == 720
        assert qa["media_spec"]["height"] == 1280
        assert qa["media_spec"]["frame_count"] == 73
        assert qa["states"]["idle"]["keyframes"] == [0, 72]
        assert adapter_qa["status"] == "PASS"
        assert adapter_qa["media_spec"]["width"] == 720
        assert adapter_qa["media_spec"]["height"] == 1280
        assert adapter_qa["media_spec"]["frame_count"] == 76
        assert adapter_qa["states"]["idle"]["keyframes"] == [0, 75]

        # CLI auto-detects 720x1280, 73f master and 76f adapter without passing hardcoded 96/100
        runner = CliRunner()
        r_ver = runner.invoke(cli_main, ["verify", "--pack-dir", str(pack_dir), "--prefix", "vace"])
        assert r_ver.exit_code == 0, r_ver.output
        assert json.loads(r_ver.output)["media_spec"]["frame_count"] == 73

        r_exp = runner.invoke(
            cli_main,
            ["export-adapter", "--pack-dir", str(pack_dir), "--avatar-id", "vace", "--engine", "musetalk"],
        )
        assert r_exp.exit_code == 0, r_exp.output
        assert json.loads(r_exp.output)["frame_count"] == 76

        r_va = runner.invoke(
            cli_main,
            ["verify-adapter", "--pack-dir", str(pack_dir), "--avatar-id", "vace", "--engine", "musetalk"],
        )
        assert r_va.exit_code == 0, r_va.output
        va_payload = json.loads(r_va.output)
        assert va_payload["status"] == "PASS"
        assert va_payload["media_spec"]["frame_count"] == 76

        r_bake = runner.invoke(
            cli_main,
            ["bake", "--pack-dir", str(pack_dir), "--avatar-id", "vace", "--engine", "musetalk", "--dry-run"],
        )
        assert r_bake.exit_code == 0, r_bake.output
        bake_payload = json.loads(r_bake.output)
        assert bake_payload["status"] == "DRY_RUN"
        assert bake_payload["expected_frames"] == 76
        assert bake_payload["gates_passed"] is True
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


# ---------------------------------------------------------------------------
# Module 2: MiniMax H3 Async Provider (Local Mock HTTP Server Tests)
# ---------------------------------------------------------------------------


class _MockMiniMaxState:
    def __init__(self, statuses: list[str], video_bytes: bytes = b"MINIMAX-MP4-BYTES") -> None:
        self.statuses = list(statuses)
        self.video_bytes = video_bytes
        self.submitted_payloads: list[dict[str, Any]] = []
        self.submitted_auths: list[str] = []
        self.poll_count = 0
        self.base_resp_error: dict[str, Any] | None = None
        self.submit_delay = 0.0
        self.poll_delay = 0.0
        self.download_delay = 0.0
        self.redirect_stage = None
        self.redirect_target_hits = 0
        self.download_auths: list[str | None] = []


def _start_mock_minimax_server(state: _MockMiniMaxState) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            try:
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _redirect(self) -> None:
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{self.server.server_port}/unexpected-redirect")
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            state.submitted_payloads.append(body)
            state.submitted_auths.append(self.headers.get("Authorization", ""))
            time.sleep(state.submit_delay)
            if state.redirect_stage == "submit":
                self._redirect()
                return
            if state.base_resp_error is not None:
                self._send_json(200, {"base_resp": state.base_resp_error})
                return
            if self.path == "/v2/video_generation":
                self._send_json(200, {"task_id": "mm-task-001", "base_resp": {"status_code": 0}})
                return
            self._send_json(404, {"error": f"unexpected POST {self.path}"})

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/unexpected-redirect":
                state.redirect_target_hits += 1
                self._send_json(200, {})
                return
            if self.path == "/v2/query/video_generation/mm-task-001":
                time.sleep(state.poll_delay)
                if state.redirect_stage == "poll":
                    self._redirect()
                    return
                idx = min(state.poll_count, len(state.statuses) - 1)
                st = state.statuses[idx]
                state.poll_count += 1
                host, port = self.server.server_address[:2]
                task_obj: dict[str, Any] = {
                    "id": "mm-task-001",
                    "model": state.submitted_payloads[-1].get("model", "MiniMax-H3"),
                    "status": st,
                }
                if st == "succeeded":
                    task_obj["content"] = {"url": f"http://{host}:{port}/cdn/mm-task-001.mp4?signature=fixture-only"}
                elif st == "failed":
                    task_obj["error"] = {"message": "synthetic generation error"}
                self._send_json(200, {"task": task_obj, "base_resp": {"status_code": 0}})
                return
            if self.path == "/cdn/mm-task-001.mp4?signature=fixture-only":
                state.download_auths.append(self.headers.get("Authorization"))
                time.sleep(state.download_delay)
                if state.redirect_stage == "download":
                    self._redirect()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(state.video_bytes)))
                self.end_headers()
                try:
                    self.wfile.write(state.video_bytes)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            self._send_json(404, {"error": f"unexpected GET {self.path}"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    return server, f"http://{host}:{port}"


def _mock_minimax_transport(monkeypatch: pytest.MonkeyPatch, endpoint: str) -> None:
    monkeypatch.setitem(MINIMAX_ENDPOINTS, "intl", endpoint)
    monkeypatch.setattr(minimax_h3, "_download_target", lambda value: URL(value, encoded=True))


def test_minimax_h3_registry_regions_models_and_doctor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for model in SUPPORTED_MINIMAX_MODELS:
        spec = ProjectSpec(
            character_id="demo",
            output_root=tmp_path,
            provider={"kind": "minimax_h3", "region": "cn", "video_model": model},
        )
        provider = create_provider(spec)
        assert isinstance(provider, MiniMaxH3Provider)
        assert isinstance(provider, VideoGenProvider)
        assert provider.endpoint_url == MINIMAX_ENDPOINTS["cn"]
        assert provider.api_key_env == "MINIMAX_API_KEY"

    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    spec_intl = ProjectSpec(character_id="demo", output_root=tmp_path, provider={"kind": "minimax_h3"})
    p_intl = create_provider(spec_intl)
    assert p_intl.endpoint_url == MINIMAX_ENDPOINTS["intl"]
    assert p_intl.doctor()["ok"] is False
    assert p_intl.doctor()["api_key_present"] is False

    monkeypatch.setenv("MINIMAX_API_KEY", "test-minimax-key")
    assert p_intl.doctor()["ok"] is True
    assert p_intl.doctor()["api_key_present"] is True

    with pytest.raises(ValueError, match="unsupported minimax_h3 video_model"):
        ProjectSpec(
            character_id="demo",
            output_root=tmp_path,
            provider={"kind": "minimax_h3", "video_model": "Unknown-Model-X"},
        )


def test_minimax_h3_async_submit_poll_and_download_first_last_frame(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    state = _MockMiniMaxState(
        statuses=["preparing", "queueing", "processing", "succeeded"],
        video_bytes=b"FAKE-MINIMAX-H3-VIDEO",
    )
    server, base_url = _start_mock_minimax_server(state)
    try:
        monkeypatch.setenv("MINIMAX_API_KEY", "dummy-h3-token")
        anchor = tmp_path / "anchor.png"
        anchor.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        out_vid = tmp_path / "welcome.mp4"

        _mock_minimax_transport(monkeypatch, base_url)
        provider = MiniMaxH3Provider(
            video_model="MiniMax-H3-Highspeed",
            resolution="768P",
            duration=6,
            poll_interval_seconds=0.01,
            timeout_seconds=10,
        )
        res = provider.generate_video("wave warmly with closed mouth", anchor, anchor, out_vid)
        assert res["ok"] is True
        assert res["task_id"] == "mm-task-001"
        assert res["polls"] == 4
        assert res["video_url"] == base_url
        assert state.download_auths == [None]
        assert out_vid.read_bytes() == b"FAKE-MINIMAX-H3-VIDEO"

        assert len(state.submitted_payloads) == 1
        assert state.submitted_auths[0] == "Bearer dummy-h3-token"
        payload = state.submitted_payloads[0]
        assert payload["model"] == "MiniMax-H3-Highspeed"
        assert payload["resolution"] == "768P"
        assert payload["duration"] == 6
        roles = [item.get("role") for item in payload["content"]]
        assert roles == [None, "first_frame", "last_frame"]
        assert [item["type"] for item in payload["content"]] == ["text", "image_url", "image_url"]
        assert payload["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
        assert payload["content"][2]["image_url"]["url"].startswith("data:image/png;base64,")
    finally:
        server.shutdown()
        server.server_close()


def test_minimax_h3_reference_mode_and_mutual_exclusion_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("MINIMAX_API_KEY", "dummy-h3-token")
    anchor = tmp_path / "anchor.png"
    anchor.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    # 1. Mutual exclusion: first_last_frame + reference_images MUST fail before HTTP call
    p_bad = MiniMaxH3Provider(
        reference_mode="first_last_frame",
        reference_images=["https://example.com/ref.png"],
    )
    with pytest.raises(InputError, match="mutual-exclusion"):
        p_bad.generate_video("prompt", anchor, anchor, tmp_path / "out.mp4")

    # 2. Inline replacement of protected content must also fail
    p_bad_extra = MiniMaxH3Provider(
        reference_mode="first_last_frame",
        extra_payload={
            "content": [{"type": "image", "image_url": {"url": "https://example.com/r.png"}, "role": "reference_image"}]
        },
    )
    with pytest.raises(InputError, match="protected"):
        p_bad_extra.build_video_payload("prompt", anchor, anchor)

    # 3. Switching to reference_image mode emits reference_image and NO first_frame/last_frame
    state = _MockMiniMaxState(statuses=["succeeded"], video_bytes=b"REF-MODE-VIDEO")
    server, base_url = _start_mock_minimax_server(state)
    try:
        _mock_minimax_transport(monkeypatch, base_url)
        p_ref = MiniMaxH3Provider(
            video_model="MiniMax-H3-Lite",
            reference_mode="reference_image",
            reference_images=[str(anchor)],
            poll_interval_seconds=0.01,
            timeout_seconds=10,
        )
        out_vid = tmp_path / "ref_mode.mp4"
        res = p_ref.generate_video("reference prompt", anchor, None, out_vid)
        assert res["ok"] is True
        assert out_vid.read_bytes() == b"REF-MODE-VIDEO"
        roles = [item.get("role") for item in state.submitted_payloads[0]["content"]]
        assert "reference_image" in roles
        assert "first_frame" not in roles
        assert "last_frame" not in roles
    finally:
        server.shutdown()
        server.server_close()


def test_minimax_h3_failure_and_timeout_handling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MINIMAX_API_KEY", "dummy-h3-token")
    anchor = tmp_path / "anchor.png"
    anchor.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    # Failed status
    fail_state = _MockMiniMaxState(statuses=["preparing", "failed"])
    server, base_url = _start_mock_minimax_server(fail_state)
    try:
        _mock_minimax_transport(monkeypatch, base_url)
        p = MiniMaxH3Provider(poll_interval_seconds=0.01, timeout_seconds=5)
        with pytest.raises(RuntimeFailure, match="task failed") as error:
            p.generate_video("prompt", anchor, anchor, tmp_path / "fail.mp4")
        assert "synthetic generation error" not in str(error.value)
    finally:
        server.shutdown()
        server.server_close()

    # Timeout while stuck in processing
    slow_state = _MockMiniMaxState(statuses=["processing"])
    server2, base_url2 = _start_mock_minimax_server(slow_state)
    try:
        _mock_minimax_transport(monkeypatch, base_url2)
        p2 = MiniMaxH3Provider(poll_interval_seconds=0.05, timeout_seconds=1)
        with pytest.raises(RuntimeFailure, match="timed out"):
            p2.generate_video("prompt", anchor, anchor, tmp_path / "timeout.mp4")
    finally:
        server2.shutdown()
        server2.server_close()


@pytest.mark.parametrize("width,height", [(1080, 1920), (720, 1280)], ids=["1080p", "720p"])
def test_adapter_rejects_crf8_local_mouth_edit(tmp_path: Path, width: int, height: int):
    anchor = _make_canvas(width, height)
    anchor_dir = tmp_path / "anchors"
    anchor_dir.mkdir()
    cv2.imwrite(str(anchor_dir / "common_anchor.png"), anchor)
    clips = tmp_path / "clips"
    clips.mkdir()
    original = write_frames([anchor] * 3, clips / "demo_idle.mp4", preset="veryfast", crf=8)
    for state in STATE_ORDER[1:]:
        shutil.copyfile(original, clips / f"demo_{state}.mp4")
    adapter_dir = tmp_path / "adapters" / "livetalking"
    export_adapter(tmp_path, adapter_dir, avatar_id="demo", prefix="demo", frames_count=3)
    adapter_clips = adapter_dir / "clips_25fps"

    # Tiny opposing endpoint edits preserve each anchor check while the cut must fail.
    mouth = np.s_[int(height * 0.251):int(height * 0.299), int(width * 0.425):int(width * 0.575)]
    darker, lighter = anchor.copy(), anchor.copy()
    darker[mouth] = anchor[mouth] - 35
    lighter[mouth] = anchor[mouth] + 35
    write_frames([anchor, anchor, darker], adapter_clips / "demo_idle.mp4", fps=25, preset="veryfast", crf=8)
    write_frames([lighter, anchor, anchor], adapter_clips / "demo_welcome.mp4", fps=25, preset="veryfast", crf=8)
    result = CliRunner().invoke(
        cli_main, ["verify-adapter", "--pack-dir", str(tmp_path), "--avatar-id", "demo"]
    )
    report = json.loads(result.output)
    cut = report["splice"]["cuts"][0]
    print(f"{width}x{height} CRF=8 cut SSIM={cut['cut_ssim']:.6f} MAD={cut['cut_mad']:.5f} "
          f"gate={report['splice']['cut_gate_ok']} status={report['status']} CLI={result.exit_code}")
    assert all(report["states"][state]["seam_ok"] for state in ("idle", "welcome"))
    assert cut["cut_ssim"] >= 0.993 and 0.45 < cut["cut_mad"] < 1.0
    assert report["splice"]["cut_gate_ok"] is False
    assert report["status"] == "FAIL"
    assert result.exit_code == 3


def test_wan_example_resolves_paths_from_repo_root():
    spec = load_spec(EXAMPLES_DIR / "project.wan_vace.yaml")
    assert spec.provider.import_dir == REPO_ROOT / "vace_outputs"
    assert spec.provider.anchor_image == REPO_ROOT / "vace_outputs" / "anchor.png"
    assert spec.output_root == REPO_ROOT / "dist"
    assert (REPO_ROOT / spec.bake.worker_root).resolve() == REPO_ROOT / "backends" / "livetalking"


def test_default_mannequin_cli_rejects_incomplete_batch(tmp_path: Path):
    source = tmp_path / "source"
    source.mkdir()
    out_dir = tmp_path / "locked"
    frame = _make_canvas(32, 48)
    write_frames([frame] * 5, source / "idle.mp4", preset="veryfast")
    result = CliRunner().invoke(cli_main, [
        "lock-mannequin", "--input-dir", str(source), "--output-dir", str(out_dir),
        "--frames", "5", "--width", "32", "--height", "48",
    ])
    report = json.loads(result.output)
    assert result.exit_code != 0 and report["status"] == "FAIL"
    assert "welcome" in result.output
    assert not list(out_dir.glob("*.mp4"))


def test_wan_rejects_unsafe_character_id_in_dry_run(tmp_path: Path):
    mod = _load_vace_module()
    args = mod.parse_args([
        "--character-id", "invalid name", "--anchor", "anchor.png", "--mannequin-dir", "mannequins",
        "--output-dir", str(tmp_path / "out"), "--dry-run",
    ])
    with pytest.raises(ValueError, match="character_id"):
        mod.run_generation(args)


def test_minimax_doctor_and_submit_reject_non_v2_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MINIMAX_API_KEY", "test-minimax-key")
    provider = MiniMaxH3Provider(resolution="1080P")
    assert provider.doctor()["ok"] is False
    frame = tmp_path / "anchor.png"
    frame.write_bytes(b"png")
    with pytest.raises(InputError, match="resolution"):
        provider.build_video_payload("prompt", frame, None)


def test_minimax_rejects_custom_endpoint():
    with pytest.raises(InputError, match="endpoint_url"):
        MiniMaxH3Provider(endpoint_url="https://example.com")


def test_minimax_protects_core_payload_and_rejects_reference_end_frame(tmp_path: Path):
    frame = tmp_path / "anchor.png"
    frame.write_bytes(b"png")
    provider = MiniMaxH3Provider(extra_payload={"resolution": "1080P"})
    with pytest.raises(InputError, match="protected"):
        provider.build_video_payload("prompt", frame, None)
    with pytest.raises(InputError, match="end_img"):
        MiniMaxH3Provider(reference_mode="reference_image").build_video_payload("prompt", frame, frame)


def test_wan_weight_downloader_declares_default_model_and_pose():
    from scripts.download_weights import ENGINES

    wan = ENGINES["wan-vace-14b"]
    dwpose = ENGINES["dwpose"]
    assert any(path.endswith("/model_index.json") for path, _ in wan.files)
    assert any(path.endswith("rank64.safetensors") for path, _ in wan.files)
    assert {Path(path).name for path, _ in dwpose.files} == {"dw-ll_ucoco_384.onnx", "yolox_l.onnx"}
    assert all(url.startswith("https://huggingface.co/") for _, url in wan.files + dwpose.files)


@pytest.mark.parametrize("stage", ["submit", "poll", "download"])
def test_minimax_rejects_redirects_and_omits_remote_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str,
):
    state = _MockMiniMaxState(statuses=["succeeded"])
    state.redirect_stage = stage
    server, endpoint = _start_mock_minimax_server(state)
    try:
        _mock_minimax_transport(monkeypatch, endpoint)
        monkeypatch.setenv("MINIMAX_API_KEY", "test-minimax-key")
        frame = tmp_path / "anchor.png"
        frame.write_bytes(b"png")
        with pytest.raises(RuntimeFailure, match=rf"{stage} HTTP 302") as error:
            MiniMaxH3Provider().generate_video("prompt", frame, None, tmp_path / "out.mp4")
        assert state.redirect_target_hits == 0
        assert "signature" not in str(error.value)
        assert "unexpected-redirect" not in str(error.value)
    finally:
        server.shutdown()
        server.server_close()


def test_minimax_deadline_includes_submit_poll_and_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    state = _MockMiniMaxState(statuses=["succeeded"])
    state.submit_delay = state.poll_delay = state.download_delay = 0.4
    server, endpoint = _start_mock_minimax_server(state)
    try:
        _mock_minimax_transport(monkeypatch, endpoint)
        monkeypatch.setenv("MINIMAX_API_KEY", "test-minimax-key")
        frame = tmp_path / "anchor.png"
        frame.write_bytes(b"png")
        output = tmp_path / "out.mp4"
        output.write_bytes(b"existing complete output")
        with pytest.raises(RuntimeFailure, match="timed out.*last_status=downloading"):
            MiniMaxH3Provider(timeout_seconds=1).generate_video("prompt", frame, None, output)
        assert output.read_bytes() == b"existing complete output"
        assert not list(tmp_path.glob("*.part"))
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("url", ["http://example.com/video.mp4", "https://[::1]/video.mp4"])
def test_minimax_download_requires_public_https(url: str):
    with pytest.raises(RuntimeFailure, match="public HTTPS"):
        minimax_h3._download_target(url)


async def test_minimax_resolver_rejects_nonpublic_dns_answer(monkeypatch: pytest.MonkeyPatch):
    async def private_answer(*args):
        return [{"host": "::1"}]

    monkeypatch.setattr(minimax_h3.AsyncResolver, "resolve", private_answer)
    resolver = minimax_h3._PublicResolver()
    try:
        with pytest.raises(OSError, match="non-public"):
            await resolver.resolve("example.com", 443)
    finally:
        await resolver.close()


@pytest.mark.parametrize("role", ["first_frame", "last_frame"])
def test_minimax_roles_allow_each_frame_only_once(role: str):
    with pytest.raises(InputError, match="at most once"):
        validate_content_roles([{"role": role}, {"role": role}])


@pytest.mark.parametrize("options", [{"prefix": "invalid name"}, {"states": ["invalid name"]}])
def test_mannequin_rejects_unsafe_names_before_looking_up_clips(tmp_path: Path, options: dict):
    with pytest.raises(InputError, match="prefix|states"):
        lock_mannequin_dir(tmp_path, tmp_path / "locked", **options)
    assert not (tmp_path / "locked").exists()


def test_minimax_invalid_spec_does_not_echo_raw_values(tmp_path: Path):
    config = tmp_path / "project.yaml"
    config.write_text(yaml.safe_dump({
        "provider": {
            "kind": "minimax_h3",
            "video_model": "https://example.com/?signature=redaction-fixture",
            "headers": {"Authorization": "Bearer redaction-fixture"},
            "endpoint_url": "https://example.com/?signature=redaction-fixture",
        },
    }))
    result = CliRunner().invoke(cli_main, ["doctor", "--spec", str(config)])
    assert result.exit_code != 0 and "unsupported minimax_h3 video_model" in result.output
    assert "redaction-fixture" not in result.output


def test_wan_cli_explains_missing_local_weights(tmp_path: Path):
    mod = _load_vace_module()
    anchor = tmp_path / "anchor.png"
    anchor.write_bytes(b"png")
    args = [
        "--anchor", str(anchor), "--mannequin-dir", str(tmp_path),
        "--output-dir", str(tmp_path / "outputs"), "--weights-dir", str(tmp_path / "weights"),
    ]
    with pytest.raises(FileNotFoundError, match=r"scripts/download_weights.py --engine wan-vace-14b"):
        mod.run_generation(mod.parse_args(args))
    assert not (tmp_path / "outputs").exists()


def test_wan_decodes_raw_yolox_person_boxes():
    module = _load_vace_module()
    # For 32x32 input, strides 8, 16 and 32 give 16 + 4 + 1 cells.
    predictions = np.zeros((1, 21, 85), dtype=np.float32)
    assert module._yolox_people(predictions, 1.0, (32, 32), 0.3) == []
    predictions[0, 5, 4:6] = [0.9, 0.8]
    predictions[0, 6, [4, 7]] = [0.9, 0.9]  # Strong non-person should be ignored.
    assert module._yolox_people(predictions, 1.0, (32, 32), 0.3) == [[4.0, 4.0, 12.0, 12.0]]


@pytest.mark.parametrize("representation", ["float32", "uint8", "pil"])
def test_wan_export_normalizes_to_exact_bgr(representation: str):
    from PIL import Image

    module = _load_vace_module()
    rgb = np.full((4, 6, 3), (64, 128, 192), dtype=np.uint8)
    frame = {
        "float32": rgb.astype(np.float32) / 255,
        "uint8": rgb,
        "pil": Image.fromarray(rgb),
    }[representation]
    actual = module.generated_frame_to_bgr(frame)
    assert actual.dtype == np.uint8
    assert np.all(actual == [192, 128, 64])
    print(f"{representation} BGR={actual[0, 0].tolist()}")


def test_wan_export_from_video_processor():
    torch = pytest.importorskip("torch")
    pytest.importorskip("diffusers")
    from diffusers.video_processor import VideoProcessor

    module = _load_vace_module()
    video = torch.tensor([64, 128, 192], dtype=torch.float32).reshape(1, 3, 1, 1, 1)
    video = (video / 127.5 - 1).expand(1, 3, 2, 4, 6)
    result = VideoProcessor().postprocess_video(video, output_type="np")
    frames = [module.generated_frame_to_bgr(frame) for frame in result[0]]
    assert len(frames) == 2
    assert all(np.all(frame == [192, 128, 64]) for frame in frames)
    print(f"VideoProcessor CPU shape={result.shape} BGR={frames[0][0, 0].tolist()}")


def test_wan_pose_cache_refreshes_when_same_state_clip_is_replaced(tmp_path: Path):
    from avatar_pack.media import sha256_file

    module = _load_vace_module()
    source = tmp_path / "welcome.mp4"
    pose_clip = tmp_path / "pose_welcome_5f.mp4"
    options = {"width": 32, "height": 48, "fps": 24}
    for value in (24, 192):
        input_frame = np.full((48, 32, 3), value, dtype=np.uint8)
        write_frames([input_frame] * 5, source, fps=24, preset="veryfast")
        result = module.extract_dwpose_video(source, pose_clip, **options)
        digest, mean = sha256_file(result), read_frames(result)[0].mean()
        if value == 24:
            first_digest, first_mean = digest, mean
    assert digest != first_digest
    assert mean > first_mean + 100
    print(f"pose SHA-256 changed={digest != first_digest}, mean={first_mean:.1f}->{mean:.1f}")


def test_minimax_cn_v2_uses_regional_host_and_rejects_480p(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("MINIMAX_API_KEY", "doctor-fixture")
    frame = tmp_path / "anchor.png"
    frame.write_bytes(b"fixture")
    config = tmp_path / "project.yaml"
    config.write_text(yaml.safe_dump({
        "provider": {"kind": "minimax_h3", "region": "cn", "video_model": "MiniMax-H3", "resolution": "480P"},
    }))
    result = CliRunner().invoke(cli_main, ["doctor", "--spec", str(config)])
    profile = json.loads(result.output)["checks"]["provider"]
    assert profile["endpoint_url"] == "https://api.minimax.cn"
    assert result.exit_code == 4 and profile["ok"] is False
    assert "768P" in profile["config_error"] and "2K" in profile["config_error"]
    with pytest.raises(InputError, match="resolution"):
        MiniMaxH3Provider(region="cn", resolution="480P").build_video_payload("prompt", frame, None)
    assert MiniMaxH3Provider(region="cn", resolution="768P").doctor()["ok"]
    assert MiniMaxH3Provider(region="intl", resolution="480P").build_video_payload("prompt", frame, None)["resolution"] == "480P"
    print(f"cn endpoint={profile['endpoint_url']}, 480P doctor ok={profile['ok']}, CLI={result.exit_code}")


def test_wan_pose_cache_checks_parameters_and_supports_forced_refresh(tmp_path: Path):
    module = _load_vace_module()
    source = tmp_path / "idle.mp4"
    pose_clip = tmp_path / "pose_idle_5f.mp4"
    write_frames([np.full((48, 32, 3), 40, np.uint8)] * 5, source, fps=24, preset="veryfast")
    rendered = []

    def render(frame):
        rendered.append(frame.shape)
        return 255 - frame

    options = {"width": 32, "height": 48, "fps": 24}
    module.extract_dwpose_video(source, pose_clip, **options)
    module.extract_dwpose_video(source, pose_clip, **options, render_pose=render)
    assert len(rendered) == 5
    module.extract_dwpose_video(source, pose_clip, **options, render_pose=render)
    assert len(rendered) == 5
    module.extract_dwpose_video(source, pose_clip, **options, render_pose=render, force=True)
    assert len(rendered) == 10
    module.extract_dwpose_video(source, pose_clip, width=48, height=64, fps=25, render_pose=render)
    assert rendered[-1] == (64, 48, 3)
    assert video_info(pose_clip).fps == 25
