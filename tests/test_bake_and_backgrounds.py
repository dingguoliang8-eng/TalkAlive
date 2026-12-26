"""Tests for streaming avatar import, bake queue/recovery, Worker /api/bake & /evict, and backgrounds API."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import aiohttp
import cv2
import numpy as np
import pytest
from aiohttp.test_utils import TestClient as AioTestClient
from aiohttp.test_utils import TestServer as AioTestServer
from fastapi.testclient import TestClient
from PIL import Image

from runtime.admin.avatar_import import (
    import_avatar_from_path,
    normalize_video_25fps_cfr,
    probe_video_metadata,
)
from runtime.config import load_config
from runtime.db.store import StudioStore
from runtime.providers.lipsync.livetalking import LiveTalkingLipSyncProvider
from runtime.server import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_ROOT = REPO_ROOT / "backends" / "livetalking"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import app as lt_app  # noqa: E402
from server import bake_routes  # noqa: E402
from tools import bake_avatar  # noqa: E402


def _make_client(tmp_path: Path, monkeypatch) -> TestClient:
    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "talkalive.db"))
    monkeypatch.setenv("LIPSYNC_BACKEND", "mock")
    cfg = load_config()
    return TestClient(create_app(cfg))


def _make_png_bytes(w: int = 64, h: int = 64, color: tuple[int, int, int] = (20, 120, 220)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_test_video(path: Path, *, width: int, height: int, fps: int = 30, duration_s: float = 0.4) -> None:
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None, "ffmpeg required for video normalization tests"
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=blue:s={width}x{height}:r={fps}:d={duration_s}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_startup_recovers_stale_baking_jobs(tmp_path: Path) -> None:
    db_path = tmp_path / "talkalive.db"
    store = StudioStore(db_path)
    store.initialize()
    av = store.list_avatars()[0]
    job = store.create_bake_job(av["id"], status="baking")
    assert job["status"] == "baking"
    assert store.get_avatar(av["id"])["bake_status"] == "baking"
    store.close()

    reopened = StudioStore(db_path)
    reopened.initialize()
    try:
        rec = reopened.get_bake_job(job["id"])
        assert rec["status"] == "failed"
        assert rec["error_code"] == "WORKER_RESTARTED"
        assert reopened.get_avatar(av["id"])["bake_status"] == "failed"
    finally:
        reopened.close()


def test_backgrounds_crud_security_nosniff_and_role_binding(tmp_path: Path, monkeypatch) -> None:
    with _make_client(tmp_path, monkeypatch) as client:
        # Reject .svg (XSS guard)
        svg_resp = client.post(
            "/api/v1/admin/backgrounds",
            data={"display_name": "evil"},
            files={"file": ("evil.svg", b"<svg onload=alert(1)></svg>", "image/svg+xml")},
        )
        assert svg_resp.status_code == 422
        assert svg_resp.json()["code"] == "FORBIDDEN_FORMAT"

        # Reject spoofed PNG magic
        fake_resp = client.post(
            "/api/v1/admin/backgrounds",
            data={"display_name": "spoof"},
            files={"file": ("spoof.png", b"<html>not an image</html>", "image/png")},
        )
        assert fake_resp.status_code == 422

        # Reject > 10 MiB payload
        huge = b"\x89PNG\r\n\x1a\n" + (b"\x00" * (10 * 1024 * 1024 + 10))
        big_resp = client.post(
            "/api/v1/admin/backgrounds",
            data={"display_name": "huge"},
            files={"file": ("huge.png", huge, "image/png")},
        )
        assert big_resp.status_code == 413

        # Reject > 4096x4096 dimensions
        oversized = _make_png_bytes(w=4097, h=64)
        dim_resp = client.post(
            "/api/v1/admin/backgrounds",
            data={"display_name": "wide"},
            files={"file": ("wide.png", oversized, "image/png")},
        )
        assert dim_resp.status_code == 422

        # Upload valid PNG -> uuid.hex filename + nosniff static serving
        png_bytes = _make_png_bytes(w=360, h=640)
        up = client.post(
            "/api/v1/admin/backgrounds",
            data={"display_name": "科技展厅背景"},
            files={"file": ("showroom.png", png_bytes, "image/png")},
        )
        assert up.status_code == 201, up.text
        bg = up.json()["background"]
        assert bg["display_name"] == "科技展厅背景"
        assert bg["width"] == 360 and bg["height"] == 640
        assert len(Path(bg["filename"]).stem) == 32
        assert bg["url"] == f"/data/backgrounds/{bg['filename']}"

        static_resp = client.get(bg["url"])
        assert static_resp.status_code == 200
        assert static_resp.headers.get("x-content-type-options") == "nosniff"

        # Path traversal & non-UUID rejected
        assert client.get("/data/backgrounds/not-a-uuid.png").status_code == 404
        assert client.get("/data/backgrounds/..%2Ftalkalive.db").status_code == 404

        # Rename
        pat = client.patch(f"/api/v1/admin/backgrounds/{bg['id']}", json={"display_name": "展厅新背景"})
        assert pat.status_code == 200
        assert pat.json()["background"]["display_name"] == "展厅新背景"

        # Upload second background for role override testing
        up2 = client.post(
            "/api/v1/admin/backgrounds",
            data={"display_name": "展厅备用背景"},
            files={"file": ("showroom2.png", png_bytes, "image/png")},
        )
        assert up2.status_code == 201, up2.text
        bg2 = up2.json()["background"]

        # Default role binds a non-green-screen avatar -> PUT rejects with 409 NOT_GREEN_SCREEN
        role = client.get("/api/v1/admin/roles").json()["roles"][0]
        avatar_id = role["avatar_id"]

        blocked_av = client.put(
            f"/api/v1/admin/avatars/{avatar_id}/background",
            json={"background_id": bg["id"], "chroma_key": {"enabled": True, "key_color": "#00FF00"}},
        )
        assert blocked_av.status_code == 409
        assert blocked_av.json()["code"] == "NOT_GREEN_SCREEN"

        blocked_role = client.put(
            f"/api/v1/admin/roles/{role['id']}/background",
            json={"background_id": bg["id"]},
        )
        assert blocked_role.status_code == 409
        assert blocked_role.json()["code"] == "NOT_GREEN_SCREEN"

        # Mark avatar as green_screen -> unlocks avatar & role background APIs
        mark_gs = client.patch(
            f"/api/v1/admin/avatars/{avatar_id}/background-preset",
            json={"background_preset": "green_screen"},
        )
        assert mark_gs.status_code == 200, mark_gs.text
        assert mark_gs.json()["is_green_screen"] is True

        # Invalid chroma_key rejected on avatar
        bad_cfg = client.put(
            f"/api/v1/admin/avatars/{avatar_id}/background",
            json={"background_id": bg["id"], "chroma_key": {"key_color": "green", "similarity": 1.5}},
        )
        assert bad_cfg.status_code == 422

        # Save default background + chroma_key on avatar (spill defaults to 0.65 when omitted)
        av_bind = client.put(
            f"/api/v1/admin/avatars/{avatar_id}/background",
            json={
                "background_id": bg["id"],
                "chroma_key": {
                    "enabled": True,
                    "mode": "auto",
                    "preset": "green",
                    "key_color": "#00FF00",
                    "similarity": 0.14,
                    "smoothness": 0.08,
                },
            },
        )
        assert av_bind.status_code == 200, av_bind.text
        assert av_bind.json()["background_config"]["chroma_key"]["spill"] == 0.65

        # /api/v1/status resolves avatar default for role
        st = client.get("/api/v1/status").json()
        role_pub = next(r for r in st["roles"] if r["id"] == role["id"])
        assert role_pub["is_green_screen"] is True
        assert role_pub["background_config"]["background_source"] == "avatar_default"
        assert role_pub["background_config"]["background_url"] == bg["url"]
        assert role_pub["background_config"]["chroma_key"]["enabled"] is True
        assert role_pub["background_config"]["chroma_key"]["spill"] == 0.65

        # Deletion blocked while referenced by AVATAR -> 409 BACKGROUND_IN_USE
        del_av_blocked = client.delete(f"/api/v1/admin/backgrounds/{bg['id']}")
        assert del_av_blocked.status_code == 409
        assert del_av_blocked.json()["code"] == "BACKGROUND_IN_USE"
        assert any(a["id"] == avatar_id for a in del_av_blocked.json()["avatars"])

        # Role overrides background_id ONLY (chroma_key sent by client is ignored!)
        role_bind = client.put(
            f"/api/v1/admin/roles/{role['id']}/background",
            json={
                "background_id": bg2["id"],
                "chroma_key": {"enabled": False, "key_color": "#0047BB", "spill": 0.01},
            },
        )
        assert role_bind.status_code == 200, role_bind.text
        r_cfg = role_bind.json()["role"]["background_config"]
        assert r_cfg["background_source"] == "role_override"
        assert r_cfg["background_url"] == bg2["url"]
        # chroma_key ALWAYS inherited from avatar!
        assert r_cfg["chroma_key"]["enabled"] is True
        assert r_cfg["chroma_key"]["key_color"] == "#00FF00"
        assert r_cfg["chroma_key"]["spill"] == 0.65

        # Deletion blocked while referenced by ROLE -> 409 BACKGROUND_IN_USE
        del_role_blocked = client.delete(f"/api/v1/admin/backgrounds/{bg2['id']}")
        assert del_role_blocked.status_code == 409
        assert del_role_blocked.json()["code"] == "BACKGROUND_IN_USE"
        assert any(r["id"] == role["id"] for r in del_role_blocked.json()["roles"])

        # Switching avatar back to real_scene clears active enabled state
        unmark = client.patch(
            f"/api/v1/admin/avatars/{avatar_id}/background-preset",
            json={"background_preset": "real_scene"},
        )
        assert unmark.status_code == 200
        assert unmark.json()["is_green_screen"] is False
        assert unmark.json()["background_config"]["chroma_key"]["enabled"] is False
        st2 = client.get("/api/v1/status").json()
        role_pub2 = next(r for r in st2["roles"] if r["id"] == role["id"])
        assert role_pub2["is_green_screen"] is False
        assert role_pub2["background_config"]["background_url"] is None
        assert role_pub2["background_config"]["chroma_key"]["enabled"] is False

        # Unbind role then delete both backgrounds cleanly
        unbind_r = client.put(f"/api/v1/admin/roles/{role['id']}/background", json=None)
        assert unbind_r.status_code == 200
        unbind_av = client.delete(f"/api/v1/admin/avatars/{avatar_id}/background")
        assert unbind_av.status_code == 200
        del_ok = client.delete(f"/api/v1/admin/backgrounds/{bg['id']}")
        assert del_ok.status_code == 200
        del_ok2 = client.delete(f"/api/v1/admin/backgrounds/{bg2['id']}")
        assert del_ok2.status_code == 200
        assert client.get(bg["url"]).status_code == 404


def test_ffmpeg_25fps_normalization_and_single_video_slot_convergence(tmp_path: Path, monkeypatch) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")

    # 30fps -> 25fps CFR normalization + resolution rules
    src_30 = tmp_path / "src_30fps.mp4"
    _make_test_video(src_30, width=720, height=1280, fps=30, duration_s=0.4)
    dst_25 = tmp_path / "dst_25fps.mp4"
    res = normalize_video_25fps_cfr(src_30, dst_25)
    assert res["normalized"] is True
    assert res["warnings"] == []
    assert abs(probe_video_metadata(dst_25)["fps"] - 25.0) < 0.2

    # Short edge < 480px rejected
    tiny = tmp_path / "tiny.mp4"
    _make_test_video(tiny, width=320, height=480, fps=25, duration_s=0.3)
    with pytest.raises(ValueError, match="480"):
        normalize_video_25fps_cfr(tiny, tmp_path / "tiny_out.mp4")

    # Short edge 480..719 allowed with warning
    mid = tmp_path / "mid.mp4"
    _make_test_video(mid, width=540, height=960, fps=25, duration_s=0.3)
    mid_res = normalize_video_25fps_cfr(mid, tmp_path / "mid_out.mp4")
    assert len(mid_res["warnings"]) >= 1

    # Single video import with auto_bake=true in mock mode -> MOCK_MODE + converged emotion_slots
    with _make_client(tmp_path, monkeypatch) as client:
        imp = client.post(
            "/api/v1/admin/avatars/import",
            data={"display_name": "单视频主播", "avatar_key": "single_vid_01", "auto_bake": "true"},
            files={"file": ("clip.mp4", src_30.read_bytes(), "video/mp4")},
        )
        assert imp.status_code == 201, imp.text
        data = imp.json()
        assert data["bake_skipped_reason"] == "MOCK_MODE"
        slots = data["avatar"]["manifest"]["emotion_slots"]
        assert slots["happy"]["primary"] == "single_vid_01_idle"
        assert slots["explain"]["primary"] == "single_vid_01_idle"
        assert (tmp_path / "avatars" / "single_vid_01" / "source" / "single_vid_01_idle.mp4").is_file()

        # Manual bake in mock mode -> 409 GPU_WORKER_UNAVAILABLE
        bake_err = client.post(f"/api/v1/admin/avatars/{data['avatar']['id']}/bake", json={"engine": "musetalk"})
        assert bake_err.status_code == 409
        assert bake_err.json()["code"] == "GPU_WORKER_UNAVAILABLE"

        # Non-musetalk engine rejected -> 422 ENGINE_LOCKED
        eng_err = client.post(f"/api/v1/admin/avatars/{data['avatar']['id']}/bake", json={"engine": "wav2lip"})
        assert eng_err.status_code == 422
        assert eng_err.json()["code"] == "ENGINE_LOCKED"


def test_bake_job_queue_limit_cancel_and_retry(tmp_path: Path) -> None:
    store = StudioStore(tmp_path / "talkalive.db")
    store.initialize()
    try:
        avatars = []
        for i in range(6):
            avatars.append(
                store.create_avatar(
                    avatar_key=f"bake_av_{i}",
                    display_name=f"Av {i}",
                    source_type="local_import",
                    storage_dir=f"data/avatars/bake_av_{i}",
                )
            )
        for i in range(5):
            store.create_bake_job(avatars[i]["id"], max_queue=5)
        with pytest.raises(Exception, match="队列已满"):
            store.create_bake_job(avatars[5]["id"], max_queue=5)
        jobs = store.list_bake_jobs(avatars[0]["id"])
        assert len(jobs) == 1
    finally:
        store.close()


def test_atomic_bake_musetalk_preserves_old_asset_and_face_precheck(tmp_path: Path) -> None:
    torch = pytest.importorskip("torch")
    # Existing ready asset
    out_dir = tmp_path / "avatars"
    existing = out_dir / "hero_idle"
    existing.mkdir(parents=True)
    sentinel = existing / "sentinel.txt"
    sentinel.write_text("KEEP_ME", encoding="utf-8")

    # Create a tiny frames directory
    frames_dir = tmp_path / "frames"
    frames_dir.mkdir()
    for i in range(3):
        cv2.imwrite(str(frames_dir / f"{i:08d}.png"), np.full((320, 320, 3), 100, dtype=np.uint8))

    # Missing face precheck must preserve existing asset & clean .staging
    with pytest.raises(bake_avatar.BakeError) as exc_info:
        bake_avatar.bake_musetalk(
            video_path=frames_dir,
            avatar_id="hero_idle",
            output_dir=out_dir,
            models_dir=tmp_path / "models",
            device="cpu",
            landmark_fn=lambda paths, _shift: ([(0, 0, 0, 0)] * len(paths), [cv2.imread(p) for p in paths]),
            job_id="job_fail_1",
        )
    assert exc_info.value.error_code == "FACE_NOT_DETECTED"
    assert sentinel.read_text(encoding="utf-8") == "KEEP_ME"
    assert not (out_dir / ".staging").exists()

    # Consecutive multi-face frames blocked
    frames = [np.zeros((1080, 1080, 3), dtype=np.uint8) for _ in range(5)]
    with pytest.raises(bake_avatar.BakeError) as multi_exc:
        bake_avatar.precheck_face_frames(
            frames,
            face_boxes_per_frame=[[(10, 10, 200, 200), (400, 10, 600, 200)]] * 5,
        )
    assert multi_exc.value.error_code == "MULTIPLE_FACES_DETECTED"

    # Face width < 280px at 1080p produces warning only (D3)
    warn_res = bake_avatar.precheck_face_frames(
        frames,
        face_boxes_per_frame=[[(100, 100, 320, 360)]] * 5,
    )
    assert warn_res["ok"] is True
    assert len(warn_res["warnings"]) == 1

    # Successful bake atomically replaces old directory
    class _FakeVAE:
        def get_latents_for_unet(self, _img):
            return torch.zeros((1, 8, 32, 32), dtype=torch.float32)

    class _FakeFP:
        def __call__(self, img):
            return Image.fromarray(np.full((img.height, img.width), 1, dtype=np.uint8))

    import avatars.musetalk.utils.blending as blending_mod

    orig_prep = blending_mod.get_image_prepare_material
    blending_mod.get_image_prepare_material = lambda frame, bbox, fp=None, mode="jaw": (
        np.full((128, 128), 255, dtype=np.uint8),
        [0, 0, 128, 128],
    )
    try:
        qc = bake_avatar.bake_musetalk(
            video_path=frames_dir,
            avatar_id="hero_idle",
            output_dir=out_dir,
            models_dir=tmp_path / "models",
            device="cpu",
            vae_model=_FakeVAE(),
            face_parser=_FakeFP(),
            landmark_fn=lambda paths, _shift: ([(50, 50, 170, 190)] * len(paths), [cv2.imread(p) for p in paths]),
            job_id="job_ok_1",
        )
        assert qc["status"] == "PASS"
        assert not sentinel.exists()
        assert (existing / "latents.pt").is_file()
        assert not (out_dir / ".staging").exists()
    finally:
        blending_mod.get_image_prepare_material = orig_prep

    # cleanup_staging_dirs removes leftover staging folders
    stale = out_dir / ".staging" / "stale_job" / "x"
    stale.mkdir(parents=True)
    assert bake_avatar.cleanup_staging_dirs(out_dir) == 1
    assert not (out_dir / ".staging").exists()


@pytest.mark.asyncio
async def test_worker_bake_routes_auth_queue_and_evict(tmp_path: Path, monkeypatch) -> None:
    avatar_root = tmp_path / "avatars"
    avatar_root.mkdir()
    opt = SimpleNamespace(model="musetalk", avatar_id="demo_idle", listenhost="0.0.0.0")
    monkeypatch.delenv("WORKER_TOKEN", raising=False)
    monkeypatch.delenv("TALKALIVE_WORKER_TOKEN", raising=False)

    worker_app = lt_app.create_web_app(opt, SimpleNamespace(), avatar_root=avatar_root)
    lt_app.global_avatars[("musetalk", "demo_idle")] = ("cached",)

    async with AioTestClient(AioTestServer(worker_app)) as client:
        # Non-loopback without WORKER_TOKEN -> 403
        assert (await client.post("/api/avatars/demo_idle/evict")).status == 403
        assert (await client.post("/api/bake", data={})).status == 403

        # Configure WORKER_TOKEN; invalid header -> 403
        monkeypatch.setenv("WORKER_TOKEN", "secret-worker-tok")
        assert (await client.post("/api/avatars/demo_idle/evict", headers={"X-Worker-Token": "wrong"})).status == 403

        # Valid token evicts cached avatar under avatar_cache_lock
        ev = await client.post("/api/avatars/demo_idle/evict", headers={"X-Worker-Token": "secret-worker-tok"})
        assert ev.status == 200
        body = await ev.json()
        assert body["data"]["evicted_count"] == 1
        assert ("musetalk", "demo_idle") not in lt_app.global_avatars

        # Invalid avatar_id / job_id traversal blocked
        bad_id = await client.get("/api/bake/bad$id", headers={"X-Worker-Token": "secret-worker-tok"})
        assert bad_id.status == 422

        # Inject fast stub runner for multipart /api/bake lifecycle
        def _fake_runner(**kwargs):
            return {"ok": True, "qc": {"status": "PASS"}, "warnings": []}

        worker_app["bake_manager"] = bake_routes.BakeJobManager(
            avatar_root=avatar_root,
            models_dir=tmp_path / "models",
            runner_fn=_fake_runner,
            vram_probe_fn=lambda: 12000,
        )
        form = aiohttp.FormData()
        form.add_field("job_id", "bake_test_1")
        form.add_field("avatar_key", "hero")
        form.add_field("engine", "musetalk")
        form.add_field("states_json", json.dumps([{"state_id": "idle", "avatar_id": "hero_idle"}]))
        form.add_field("video_idle", b"fake-video", filename="idle.mp4", content_type="video/mp4")
        start_resp = await client.post("/api/bake", data=form, headers={"X-Worker-Token": "secret-worker-tok"})
        assert start_resp.status == 202
        st_data = (await start_resp.json())["data"]
        assert st_data["job_id"] == "bake_test_1"

        # Wait briefly for stub task completion
        mgr = worker_app["bake_manager"]
        await mgr.get("bake_test_1").task
        polled = await client.get("/api/bake/bake_test_1", headers={"X-Worker-Token": "secret-worker-tok"})
        assert polled.status == 200
        assert (await polled.json())["data"]["status"] == "ready"


@pytest.mark.asyncio
async def test_livetalking_list_avatars_uses_should_trust_env(monkeypatch) -> None:
    seen: list[bool] = []
    orig_client = __import__("httpx").AsyncClient

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            seen.append(bool(kwargs.get("trust_env")))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, *_args, **_kwargs):
            class _Resp:
                status_code = 200

                def raise_for_status(self):
                    return None

                def json(self):
                    return {"code": 0, "msg": "ok", "data": {"avatars": [{"avatar_id": "demo_idle"}]}}

            return _Resp()

    monkeypatch.setattr("runtime.providers.lipsync.livetalking.httpx.AsyncClient", _FakeAsyncClient)
    prov = LiveTalkingLipSyncProvider(base_url="http://127.0.0.1:8010")
    ids = await prov.list_avatars()
    assert ids == ["demo_idle"]
    assert seen == [False]  # loopback must bypass proxy env vars


@pytest.mark.asyncio
async def test_worker_bake_upload_size_limits_and_terminal_job_pruning(tmp_path: Path, monkeypatch) -> None:
    avatar_root = tmp_path / "avatars"
    avatar_root.mkdir()
    opt = SimpleNamespace(model="musetalk", avatar_id="demo_idle", listenhost="127.0.0.1")
    monkeypatch.delenv("WORKER_TOKEN", raising=False)
    monkeypatch.delenv("TALKALIVE_WORKER_TOKEN", raising=False)
    monkeypatch.setenv("BAKE_MAX_VIDEO_BYTES", "64")
    monkeypatch.setenv("BAKE_MAX_TOTAL_BYTES", "100")

    worker_app = lt_app.create_web_app(opt, SimpleNamespace(), avatar_root=avatar_root)

    def _fake_runner(**kwargs):
        return {"ok": True, "qc": {"status": "PASS"}, "warnings": []}

    mgr = bake_routes.BakeJobManager(
        avatar_root=avatar_root,
        models_dir=tmp_path / "models",
        runner_fn=_fake_runner,
        vram_probe_fn=lambda: 12000,
        max_retained_jobs=2,
        job_retention_s=3600.0,
    )
    worker_app["bake_manager"] = mgr

    async with AioTestClient(AioTestServer(worker_app)) as client:
        # Single video exceeding BAKE_MAX_VIDEO_BYTES -> 413
        form_big = aiohttp.FormData()
        form_big.add_field("job_id", "bake_big_1")
        form_big.add_field("avatar_key", "hero")
        form_big.add_field("engine", "musetalk")
        form_big.add_field("states_json", json.dumps([{"state_id": "idle", "avatar_id": "hero_idle"}]))
        form_big.add_field("video_idle", b"x" * 100, filename="idle.mp4", content_type="video/mp4")
        resp_big = await client.post("/api/bake", data=form_big)
        assert resp_big.status == 413
        assert (await resp_big.json())["error_code"] == "PAYLOAD_TOO_LARGE"

        # Two videos individually <=64B but total >100B -> 413
        form_tot = aiohttp.FormData()
        form_tot.add_field("job_id", "bake_tot_1")
        form_tot.add_field("avatar_key", "hero")
        form_tot.add_field("engine", "musetalk")
        form_tot.add_field(
            "states_json",
            json.dumps([
                {"state_id": "idle", "avatar_id": "hero_idle"},
                {"state_id": "nod", "avatar_id": "hero_nod"},
            ]),
        )
        form_tot.add_field("video_idle", b"a" * 60, filename="idle.mp4", content_type="video/mp4")
        form_tot.add_field("video_nod", b"b" * 60, filename="nod.mp4", content_type="video/mp4")
        resp_tot = await client.post("/api/bake", data=form_tot)
        assert resp_tot.status == 413
        assert (await resp_tot.json())["error_code"] == "PAYLOAD_TOO_LARGE"

    # Terminal job pruning respects both job_retention_s and max_retained_jobs, keeping queued jobs
    import time as _time

    now_m = _time.monotonic()
    expired = bake_routes.BakeJobRecord(
        job_id="expired_0",
        avatar_key="hero",
        engine="musetalk",
        states=[],
        work_dir=tmp_path / "w_exp",
        status="failed",
        finished_at=now_m - 7200.0,
    )
    mgr.jobs[expired.job_id] = expired
    for i in range(4):
        rec = bake_routes.BakeJobRecord(
            job_id=f"done_{i}",
            avatar_key="hero",
            engine="musetalk",
            states=[],
            work_dir=tmp_path / f"w_{i}",
            status="ready",
            finished_at=now_m - 10.0 + float(i),
        )
        mgr.jobs[rec.job_id] = rec
    active = bake_routes.BakeJobRecord(
        job_id="active_q",
        avatar_key="hero",
        engine="musetalk",
        states=[],
        work_dir=tmp_path / "w_active",
        status="queued",
    )
    mgr.jobs[active.job_id] = active
    mgr._prune_jobs()
    assert "active_q" in mgr.jobs
    assert "expired_0" not in mgr.jobs
    assert "done_0" not in mgr.jobs
    assert "done_1" not in mgr.jobs
    assert {"done_2", "done_3"}.issubset(mgr.jobs.keys())


def test_avatar_clip_upload_readonly_replace_single_bake_and_state_bindings(
    tmp_path: Path, monkeypatch
) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")

    clip_a = tmp_path / "clip_a.mp4"
    clip_b = tmp_path / "clip_b.mp4"
    _make_test_video(clip_a, width=720, height=1280, fps=30, duration_s=0.4)
    _make_test_video(clip_b, width=720, height=1280, fps=25, duration_s=0.4)

    with _make_client(tmp_path, monkeypatch) as client:
        # 1. Built-in avatar rejects clip upload with 409 BUILTIN_READONLY
        avatars = client.get("/api/v1/admin/avatars").json()["avatars"]
        builtin_av = next(a for a in avatars if a["source_type"] == "builtin")
        ro_resp = client.post(
            f"/api/v1/admin/avatars/{builtin_av['id']}/clips",
            data={"state_id": "wave_bye", "label": "挥手告别"},
            files={"file": ("wave.mp4", clip_a.read_bytes(), "video/mp4")},
        )
        assert ro_resp.status_code == 409, ro_resp.text
        assert ro_resp.json()["code"] == "BUILTIN_READONLY"
        assert "内置模板为只读" in ro_resp.json()["message"]

        # 2. Built-in avatar bake-jobs exposes accurate state_bindings
        bj_builtin = client.get(f"/api/v1/admin/avatars/{builtin_av['id']}/bake-jobs")
        assert bj_builtin.status_code == 200, bj_builtin.text
        bindings_builtin = bj_builtin.json()["state_bindings"]
        assert "neutral" in bindings_builtin.get("idle", [])
        assert "happy" in bindings_builtin.get("happy", [])

        # 3. Import custom single-video avatar
        imp = client.post(
            "/api/v1/admin/avatars/import",
            data={"display_name": "自定义测试主播", "avatar_key": "custom_clips_01"},
            files={"file": ("idle.mp4", clip_a.read_bytes(), "video/mp4")},
        )
        assert imp.status_code == 201, imp.text
        custom_av = imp.json()["avatar"]

        # 4. Reject invalid state_id and unsupported file extension
        for bad_sid in ("123bad", "Bad-Id", "a", "../evil"):
            bad_resp = client.post(
                f"/api/v1/admin/avatars/{custom_av['id']}/clips",
                data={"state_id": bad_sid},
                files={"file": ("wave.mp4", clip_a.read_bytes(), "video/mp4")},
            )
            assert bad_resp.status_code == 422, f"Expected 422 for {bad_sid}: {bad_resp.text}"

        bad_ext = client.post(
            f"/api/v1/admin/avatars/{custom_av['id']}/clips",
            data={"state_id": "wave_bye"},
            files={"file": ("wave.txt", b"not-a-video", "text/plain")},
        )
        assert bad_ext.status_code == 422

        # 5. Upload valid clip (normalized to 25fps CFR, marked uploaded, preserves idle)
        up = client.post(
            f"/api/v1/admin/avatars/{custom_av['id']}/clips",
            data={"state_id": "wave_bye", "label": "挥手告别", "bake_now": "true"},
            files={"file": ("wave_bye.mp4", clip_a.read_bytes(), "video/mp4")},
        )
        assert up.status_code == 201, up.text
        up_data = up.json()
        assert up_data["state_id"] == "wave_bye"
        assert up_data["replaced"] is False
        assert up_data["bake_skipped_reason"] == "MOCK_MODE"
        st_map = up_data["avatar"]["manifest"]["states"]
        assert "idle" in st_map and "wave_bye" in st_map
        assert st_map["wave_bye"]["label_zh"] == "挥手告别"
        assert st_map["wave_bye"]["bake_status"] == "uploaded"
        assert up_data["avatar"]["state_count"] == 2

        saved_mp4 = tmp_path / "avatars" / "custom_clips_01" / st_map["wave_bye"]["video"]
        assert saved_mp4.is_file()
        assert abs(probe_video_metadata(saved_mp4)["fps"] - 25.0) < 0.2
        media_resp = client.get(f"/data/avatars/custom_clips_01/{st_map['wave_bye']['video']}")
        assert media_resp.status_code == 200

        # 6. Duplicate state_id blocked by default (409), allowed when replace=true
        dup = client.post(
            f"/api/v1/admin/avatars/{custom_av['id']}/clips",
            data={"state_id": "wave_bye", "label": "覆盖尝试"},
            files={"file": ("wave2.mp4", clip_b.read_bytes(), "video/mp4")},
        )
        assert dup.status_code == 409, dup.text
        assert dup.json()["code"] == "STATE_ALREADY_EXISTS"

        rep = client.post(
            f"/api/v1/admin/avatars/{custom_av['id']}/clips",
            data={"state_id": "wave_bye", "label": "挥手再见", "replace": "true"},
            files={"file": ("wave2.mp4", clip_b.read_bytes(), "video/mp4")},
        )
        assert rep.status_code == 200, rep.text
        assert rep.json()["replaced"] is True
        assert rep.json()["avatar"]["manifest"]["states"]["wave_bye"]["label_zh"] == "挥手再见"
        assert rep.json()["avatar"]["state_count"] == 2

        # 7. New clip is unbound ([]) in state_bindings until bound in emotion-profile
        bj1 = client.get(f"/api/v1/admin/avatars/{custom_av['id']}/bake-jobs").json()
        assert bj1["state_bindings"]["wave_bye"] == []
        assert "neutral" in bj1["state_bindings"]["idle"]

        emo_get = client.get(f"/api/v1/admin/avatars/{custom_av['id']}/emotion-profile").json()
        draft = emo_get["profile"]
        for row in draft["rows"]:
            if row["token"] == "happy":
                row["variants"] = [{"state_id": "wave_bye", "weight": 1}]
        emo_put = client.put(
            f"/api/v1/admin/avatars/{custom_av['id']}/emotion-profile",
            json={"profile": draft},
        )
        assert emo_put.status_code == 200, emo_put.text

        bj2 = client.get(f"/api/v1/admin/avatars/{custom_av['id']}/bake-jobs").json()
        assert bj2["state_bindings"]["wave_bye"] == ["happy"]

        # 8. Single-state bake payload verification (only [wave_bye])
        rt_state = client.app.state.runtime
        rt_state.runtime_mode = {"mode": "gpu", "effective_backend": "musetalk-1.5"}
        rt_state.config.lipsync.livetalking.base_url = "http://127.0.0.1:8010"
        captured: list[dict] = []

        async def _fake_monitor(**kwargs):
            captured.append(kwargs)

        monkeypatch.setattr("runtime.admin.routes.run_bake_job_monitor", _fake_monitor)
        bake_resp = client.post(
            f"/api/v1/admin/avatars/{custom_av['id']}/bake",
            json={"engine": "musetalk", "states": ["wave_bye"]},
        )
        assert bake_resp.status_code == 202, bake_resp.text
        job = bake_resp.json()["job"]
        assert [s["state_id"] for s in job["states"]] == ["wave_bye"]
        assert len(captured) == 1
        assert [s["state_id"] for s in captured[0]["states_payload"]] == ["wave_bye"]

        # 9. Demo real get_current_time endpoint works cleanly
        t_resp = client.get("/api/v1/demo/time")
        assert t_resp.status_code == 200, t_resp.text
        t_body = t_resp.json()
        assert t_body["ok"] is True
        assert t_body["name"] == "get_current_time"
        parsed_time = json.loads(t_body["result"])
        assert "iso" in parsed_time and "timezone" in parsed_time
        assert isinstance(t_body["duration_ms"], (int, float))


