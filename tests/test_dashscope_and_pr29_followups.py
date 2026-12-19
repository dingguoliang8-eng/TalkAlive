"""Targeted offline regression tests for DashScope 4-state root causes, PR #29 follow-ups, and stylized_3d preset."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import threading
from pathlib import Path
from typing import Any

import aiohttp
import cv2
import numpy as np
import pytest
from aiohttp import web
from PIL import Image
from yarl import URL

from avatar_pack.errors import InputError, RuntimeFailure
from avatar_pack.media import check_video_mouth_closure
from avatar_pack.pipeline import Pipeline
from avatar_pack.presets import PRESET_REGISTRY
from avatar_pack.prompts import _strip_trailing_return_clause, compile_video_prompt, load_prompts
from avatar_pack.providers import AliyunDashScopeProvider, Muse2ApiProvider
from avatar_pack.providers._http_safety import download_public_file
from avatar_pack.providers.aliyun_dashscope import DASHSCOPE_ASYNC_IMAGE_PATH, _master_path_for
from avatar_pack.providers.muse2api import MAX_MEDIA_BYTES, resolve_muse2api_endpoint
from avatar_pack.scene_pack import validate_scene_pack
from avatar_pack.scenes import SCENES_ROOT, list_scene_presets, load_scene_preset, scene_state_order
from avatar_pack.spec import STATE_ORDER, ProjectSpec

API_KEY = "test-followup-key-not-real-0123456789"


def _png_bytes(size: tuple[int, int] = (1535, 2730), color: tuple[int, int, int] = (120, 120, 120)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _webp_bytes(size: tuple[int, int] = (32, 48)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (20, 140, 210)).save(buf, format="WEBP", lossless=True)
    return buf.getvalue()


class _LocalServer:
    def __init__(self, app: web.Application) -> None:
        self._app = app
        self._loop: asyncio.AbstractEventLoop | None = None
        self._runner: web.AppRunner | None = None
        self._thread: threading.Thread | None = None
        self.base_url = ""

    def start(self) -> None:
        ready = threading.Event()

        def run() -> None:
            loop = asyncio.new_event_loop()
            self._loop = loop
            asyncio.set_event_loop(loop)
            runner = web.AppRunner(self._app)
            loop.run_until_complete(runner.setup())
            site = web.TCPSite(runner, "127.0.0.1", 0)
            loop.run_until_complete(site.start())
            port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
            self.base_url = f"http://127.0.0.1:{port}"
            self._runner = runner
            ready.set()
            loop.run_forever()

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        assert ready.wait(timeout=5)

    def stop(self) -> None:
        if self._loop and self._runner:
            asyncio.run_coroutine_threadsafe(self._runner.cleanup(), self._loop).result(timeout=5)
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread:
            self._thread.join(timeout=5)


# ---------------------------------------------------------------------------
# 1. livestream_host/scene.json + prompts.py + presets.py
# ---------------------------------------------------------------------------


def test_livestream_host_prompt_fixes():
    preset = load_scene_preset("livestream_host")
    by_id = {s["id"]: s for s in preset["states"]}

    pitch_a = by_id["pitch_a"]
    assert "口播" not in pitch_a["image_prompt"]
    assert "口播" not in pitch_a["video_prompt_5seg"]["core_action"]
    assert "口播" not in pitch_a["video_prompt_5seg"]["dashscope_core_action"]

    for state_id in ("pitch_a", "pitch_b", "happy"):
        img_p = by_id[state_id]["image_prompt"].lower()
        assert "sealed" in img_p and "no visible teeth" in img_p, f"{state_id} image_prompt missing closed-lip lock"

    for state_id in ("point_cart", "showcase", "happy"):
        vp = by_id[state_id]["video_prompt_5seg"]
        assert "0.3s" in vp["core_action"] and "2.6s" in vp["core_action"]
        assert "0.3s-2.6s" in vp["dashscope_core_action"]


def test_strip_trailing_return_clause_and_no_duplicate_return():
    assert _strip_trailing_return_clause("双手自然挥动，随后平滑回到初始站姿") == "双手自然挥动"
    assert _strip_trailing_return_clause("右手轻点，随后平滑落回初始站姿") == "右手轻点"
    assert _strip_trailing_return_clause("轻微点头，最后缓缓回正") == "轻微点头"
    assert _strip_trailing_return_clause("随后平滑回到初始站姿") == "随后平滑回到初始站姿"

    for scene_id, avatar_style in (
        ("showroom_presenter", "realistic"),
        ("livestream_host", "realistic"),
        ("stylized_3d", "stylized_3d"),
    ):
        prompts = load_prompts(scene_preset=scene_id)
        for state in prompts["state_order"]:
            pos, _ = compile_video_prompt(
                prompts,
                state,
                duration_s=4,
                resolution="1080x1920",
                provider_kind="aliyun_dashscope",
                avatar_style=avatar_style,  # type: ignore[arg-type]
            )
            assert pos.count("回到初始站姿") <= 1, f"{scene_id}/{state}: duplicate return clause in {pos!r}"
            assert "随后平滑回到初始站姿" not in pos, f"{scene_id}/{state}: scene trailing return leaked into {pos!r}"


def test_dashscope_preset_frames_and_native_30fps_metadata():
    entry = PRESET_REGISTRY["aliyun_dashscope"]
    assert entry["duration"] == 4
    assert entry["frames"] == 96
    assert entry["native_fps"] == 30
    assert entry["native_frames"] == 120


# ---------------------------------------------------------------------------
# 2. media.py: nod-down tracking resists upward decoy drift
# ---------------------------------------------------------------------------


def test_mouth_closure_nod_down_resists_upward_decoy(monkeypatch: pytest.MonkeyPatch):
    rng = np.random.default_rng(123)
    h, w = 240, 200
    fx, fy, fw, fh = 50, 80, 100, 120

    # Create a distinctive upper-face texture block and a closed-lip mouth block.
    upper_tex = rng.integers(50, 200, size=(54, 100, 3), dtype=np.uint8)
    # Place a bright white decoy band right below an identical decoy upper-face block *above* fy
    # so an unrestricted upward search would match it and misread white sclera as teeth.
    base = np.full((h, w, 3), 110, dtype=np.uint8)
    frames: list[np.ndarray] = []
    nod_offsets = [0, 6, 12, 18, 24, 18, 12, 6, 0]
    for dy in nod_offsets:
        frame = base.copy()
        # Decoy slightly above the anchor (within the old 0.45*fh upward window, outside 0.12*fh)
        decoy_y = fy - 42
        frame[decoy_y : decoy_y + 54, fx : fx + 100] = upper_tex
        # White decoy strip where the mouth ROI would land if tracking jumped up onto the decoy
        frame[decoy_y + int(0.66 * fh) : decoy_y + int(0.86 * fh), fx + 28 : fx + 72] = 250
        # Real upper face moving *down* during the nod
        real_y = fy + dy
        frame[real_y : real_y + 54, fx : fx + 100] = upper_tex
        # Real mouth stays calm and closed (matching skin/lip tone)
        frame[real_y + int(0.66 * fh) : real_y + int(0.86 * fh), fx + 28 : fx + 72] = (120, 118, 125)
        frames.append(frame)

    monkeypatch.setattr("avatar_pack.media._detect_primary_face_cv2", lambda _bgr: (fx, fy, fw, fh))
    result = check_video_mouth_closure("nod.mp4", frames=frames, sample_count=len(frames))
    assert result["status"] == "PASS", result
    assert result["max_bright_teeth_ratio"] < 0.05


# ---------------------------------------------------------------------------
# 3. aliyun_dashscope.py & pipeline.py: per-state master paths + ledger passthrough
# ---------------------------------------------------------------------------


def test_master_path_for_keeps_anchor_and_separates_states():
    assert _master_path_for(Path("/tmp/anchors/anchor.png")) == Path("/tmp/anchors/anchor_master.png")
    assert _master_path_for(Path("/tmp/states/idle.png")) == Path("/tmp/states/idle_master.png")
    assert _master_path_for(Path("/tmp/states/happy.png")) == Path("/tmp/states/happy_master.png")


def test_dashscope_multistate_keep_master_does_not_overwrite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    provider = AliyunDashScopeProvider(image_model="wan2.7-image-pro", poll_interval_seconds=0.01)
    src = tmp_path / "anchor.png"
    src.write_bytes(_png_bytes((1080, 1920), (80, 80, 80)))
    blobs = {
        "idle": _png_bytes((1535, 2730), (10, 20, 30)),
        "happy": _png_bytes((1535, 2730), (200, 180, 160)),
    }
    state_seq = {"n": 0}
    task_map: dict[str, str] = {}

    async def fake_req(session, method, path, **kwargs):
        if method == "POST":
            assert path == DASHSCOPE_ASYNC_IMAGE_PATH
            state_seq["n"] += 1
            tid = f"task_{state_seq['n']}"
            task_map[tid] = "idle" if state_seq["n"] == 1 else "happy"
            return {"output": {"task_id": tid, "task_status": "PENDING"}}
        tid = path.rsplit("/", 1)[-1]
        return {
            "output": {
                "task_status": "SUCCEEDED",
                "choices": [{"message": {"content": [{"image": f"https://example.com/{task_map[tid]}.png"}]}}],
            }
        }

    async def fake_dl(session, target, out_file, **kwargs):
        out_file.parent.mkdir(parents=True, exist_ok=True)
        name = Path(str(target)).stem
        out_file.write_bytes(blobs[name])

    monkeypatch.setattr(provider, "_request_json", fake_req)
    monkeypatch.setattr("avatar_pack.providers.aliyun_dashscope.download_public_file", fake_dl)

    states_dir = tmp_path / "states"
    r_idle = provider.generate_image("idle", [src], states_dir / "idle.png", state="idle")
    r_happy = provider.generate_image("happy", [src], states_dir / "happy.png", state="happy")

    assert Path(r_idle["master"]) == states_dir / "idle_master.png"
    assert Path(r_happy["master"]) == states_dir / "happy_master.png"
    assert (states_dir / "idle_master.png").read_bytes() == blobs["idle"]
    assert (states_dir / "happy_master.png").read_bytes() == blobs["happy"]
    assert not (states_dir / "anchor_master.png").exists()


def test_pipeline_threads_jobs_ledger_for_non_dashscope_anchor_and_states(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    captured: list[dict[str, Any]] = []

    class FakeProvider:
        name = "fake_img"

        def doctor(self) -> dict[str, Any]:
            return {"ok": True}

        def generate_image(self, prompt, refs, out_file: Path, **kwargs: Any) -> dict[str, Any]:
            captured.append(
                {
                    "state": kwargs.get("state"),
                    "job_key": kwargs.get("job_key"),
                    "has_ledger": kwargs.get("jobs_ledger") is not None,
                    "force": kwargs.get("force"),
                }
            )
            out_file = Path(out_file)
            out_file.parent.mkdir(parents=True, exist_ok=True)
            img = np.full((64, 36, 3), 120, dtype=np.uint8)
            cv2.imwrite(str(out_file), img)
            return {"ok": True, "path": str(out_file)}

    src_photo = tmp_path / "src.png"
    cv2.imwrite(str(src_photo), np.full((64, 36, 3), 120, dtype=np.uint8))
    spec = ProjectSpec(
        scene_preset="livestream_host",
        provider={"kind": "google_gemini"},
        source_photo=src_photo,
        output_root=tmp_path,
        review=False,
    )
    pipe = Pipeline(spec, output_dir=tmp_path / "run")
    monkeypatch.setattr(pipe, "_image_provider", FakeProvider())
    monkeypatch.setattr("avatar_pack.pipeline.precheck_photo", lambda *a, **kw: {"status": "PASS"})
    monkeypatch.setattr("avatar_pack.pipeline.precheck_anchor", lambda *a, **kw: {"status": "PASS"})
    pipe.stage_images(
        only_states=["idle", "happy"],
        generate_state_images=True,
        force=True,
        skip_cv=True,
    )

    assert captured == [
        {"state": "anchor", "job_key": "image:anchor", "has_ledger": True, "force": True},
        {"state": "idle", "job_key": "image:idle", "has_ledger": True, "force": True},
        {"state": "happy", "job_key": "image:happy", "has_ledger": True, "force": True},
    ]


# ---------------------------------------------------------------------------
# 4. muse2api.py & _http_safety.py
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "models_status, expected_ok, expected_auth_ok",
    [
        (200, True, True),
        (401, False, False),
        (403, False, False),
        (404, True, None),
    ],
)
def test_muse2api_doctor_verifies_models_auth_after_readyz(
    monkeypatch: pytest.MonkeyPatch,
    models_status: int,
    expected_ok: bool,
    expected_auth_ok: bool | None,
):
    seen: list[str] = []

    async def readyz(request: web.Request) -> web.Response:
        seen.append("/readyz")
        return web.json_response({"status": "ok"})

    async def models(request: web.Request) -> web.Response:
        seen.append("/v1/models")
        return web.json_response({"data": []}, status=models_status)

    app = web.Application()
    app.router.add_get("/readyz", readyz)
    app.router.add_get("/v1/models", models)
    srv = _LocalServer(app)
    srv.start()
    try:
        monkeypatch.setenv("MUSE2API_API_KEY", API_KEY)
        report = Muse2ApiProvider(base_url=srv.base_url, allow_local=True, timeout_seconds=5).doctor()
        assert seen == ["/readyz", "/v1/models"]
        assert report["ok"] is expected_ok
        assert report["image_ready"] is expected_ok
        assert report["auth_ok"] is expected_auth_ok
        assert report["auth_status"] == models_status
        assert API_KEY not in json.dumps(report)
        if expected_auth_ok is False:
            assert f"HTTP {models_status}" in report["error"]
    finally:
        srv.stop()


@pytest.mark.parametrize(
    "url",
    [
        "https://localhost.",
        "https://foo.localhost.",
        "https://127.0.0.1.",
        "http://localhost.:18610",
    ],
)
def test_muse2api_endpoint_normalizes_trailing_dot(url: str):
    with pytest.raises(InputError, match="allow_local"):
        resolve_muse2api_endpoint(url)
    ep = resolve_muse2api_endpoint(url, allow_local=True)
    assert ep.local is True
    assert not ep.base.split("://", 1)[1].split(":", 1)[0].endswith(".")


def test_download_public_file_enforces_streaming_max_bytes(tmp_path: Path):
    async def big_cl(request: web.Request) -> web.Response:
        return web.Response(body=b"x" * 2048, content_type="application/octet-stream")

    async def big_chunked(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(status=200)
        await resp.prepare(request)
        for _ in range(16):
            await resp.write(b"y" * 256)
        await resp.write_eof()
        return resp

    async def small_ok(request: web.Request) -> web.Response:
        return web.Response(body=b"ok-bytes", content_type="application/octet-stream")

    app = web.Application()
    app.router.add_get("/big-cl", big_cl)
    app.router.add_get("/big-chunked", big_chunked)
    app.router.add_get("/small", small_ok)
    srv = _LocalServer(app)
    srv.start()
    try:
        async def run_checks() -> None:
            deadline = asyncio.get_running_loop().time() + 10
            async with aiohttp.ClientSession() as session:
                out1 = tmp_path / "cl.bin"
                with pytest.raises(RuntimeFailure, match="exceeds the 1024 byte limit"):
                    await download_public_file(
                        session, URL(f"{srv.base_url}/big-cl"), out1, deadline=deadline, provider_name="muse2api", max_bytes=1024
                    )
                assert not out1.exists()

                out2 = tmp_path / "chunked.bin"
                with pytest.raises(RuntimeFailure, match="exceeds the 1024 byte limit"):
                    await download_public_file(
                        session, URL(f"{srv.base_url}/big-chunked"), out2, deadline=deadline, provider_name="muse2api", max_bytes=1024
                    )
                assert not out2.exists()
                assert list(tmp_path.glob("*.part")) == []

                out3 = tmp_path / "small.bin"
                await download_public_file(
                    session, URL(f"{srv.base_url}/small"), out3, deadline=deadline, provider_name="muse2api", max_bytes=1024
                )
                assert out3.read_bytes() == b"ok-bytes"

        asyncio.run(run_checks())
    finally:
        srv.stop()
    assert MAX_MEDIA_BYTES == 64 * 1024 * 1024


def test_muse2api_negative_prompt_merged_and_unsupported_params_flagged(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
):
    seen_bodies: list[dict[str, Any]] = []
    media_bytes = _webp_bytes()

    async def submit(request: web.Request) -> web.Response:
        seen_bodies.append(await request.json())
        return web.json_response({"id": "task_n1", "status": "queued"})

    async def poll(request: web.Request) -> web.Response:
        return web.json_response(
            {"id": "task_n1", "status": "completed", "data": [{"url": "http://evil.invalid/v1/media/n1.webp"}]}
        )

    async def media(request: web.Request) -> web.Response:
        return web.Response(body=media_bytes, content_type="image/webp")

    app = web.Application()
    app.router.add_post("/v1/images/tasks", submit)
    app.router.add_get("/v1/images/tasks/{tid}", poll)
    app.router.add_get("/v1/media/{name}", media)
    srv = _LocalServer(app)
    srv.start()
    try:
        monkeypatch.setenv("MUSE2API_API_KEY", API_KEY)
        provider = Muse2ApiProvider(base_url=srv.base_url, allow_local=True, poll_interval_seconds=0.01)
        with caplog.at_level(logging.WARNING):
            result = provider.generate_image(
                "Studio portrait",
                [],
                tmp_path / "out.png",
                negative_prompt="open mouth, teeth",
                size="1080x1920",
                aspect_ratio="9:16",
            )
        assert result["negative_prompt_merged"] is True
        assert result["ignored_params"] == ["size", "aspect_ratio"]
        assert "ignores unsupported image parameter(s) size, aspect_ratio" in caplog.text
        body = seen_bodies[0]
        assert body["prompt"] == "Studio portrait\n\nAvoid: open mouth, teeth"
        assert "size" not in body and "aspect_ratio" not in body and "negative_prompt" not in body
    finally:
        srv.stop()


# ---------------------------------------------------------------------------
# 5. stylized_3d built-in scene preset
# ---------------------------------------------------------------------------


def test_stylized_3d_builtin_scene_pack_valid_and_open_eye_idle():
    pack_dir = SCENES_ROOT / "stylized_3d"
    report = validate_scene_pack(pack_dir)
    assert report["ok"] is True
    assert report["legacy"] is False
    assert report["errors"] == []
    assert report["warnings"] == []
    assert scene_state_order("stylized_3d") == list(STATE_ORDER)

    by_id = {p["id"]: p for p in list_scene_presets()}
    assert by_id["stylized_3d"]["source"] == "builtin"
    assert by_id["stylized_3d"]["state_count"] == 9

    preset = load_scene_preset("stylized_3d")
    assert preset["compliance"]["contains_real_person"] is False
    assert preset["compliance"]["template_source"] == "synthetic"
    files = {p.name for p in pack_dir.iterdir()}
    assert files == {"scene.json", "standard_template.jpg"}

    idle = next(s for s in preset["states"] if s["id"] == "idle")
    idle_img = idle["image_prompt"].lower()
    assert "eyes fully open" in idle_img and "looking straight into the camera" in idle_img
    assert "no blink" in idle_img
    assert "blinking" in idle["video_prompt_5seg"]["core_action"].lower()
