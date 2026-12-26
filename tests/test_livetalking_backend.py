"""Tests for backends/livetalking (4 patches, compliance gates, and runtime contract alignment)."""

from __future__ import annotations

import asyncio
import json
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import httpx
import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_ROOT = REPO_ROOT / "backends" / "livetalking"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import app as lt_app  # noqa: E402
from avatars.base_avatar import BaseAvatar  # noqa: E402
from server.pcm_stream import (  # noqa: E402
    FRAME_SAMPLES,
    PCM_VERSION,
    WINDOW_SAMPLES,
    PcmStream,
    supports_pcm,
)
from server.routes import setup_routes  # noqa: E402
from server.session_manager import session_manager  # noqa: E402
from server.rtc_manager import (  # noqa: E402
    OFFER_CLIENT_TIMEOUT_SECONDS as WORKER_OFFER_CLIENT_TIMEOUT_SECONDS,
    OFFER_PREP_TIMEOUT_SECONDS,
)

from runtime.contracts import AudioChunk, PCMFormat  # noqa: E402
from runtime.providers.lipsync.livetalking import (  # noqa: E402
    OFFER_CLIENT_TIMEOUT_SECONDS as RUNTIME_OFFER_CLIENT_TIMEOUT_SECONDS,
    LiveTalkingLipSyncProvider,
    LiveTalkingOfferTimeout,
    pack_pcm_v1_frame,
)


def _make_avatar_dir(root: Path, name: str, kind: str) -> Path:
    folder = root / name
    (folder / "full_imgs").mkdir(parents=True, exist_ok=True)
    if kind == "quicktalk":
        (folder / "quicktalk_bundle.pt").write_bytes(b"stub")
    elif kind == "musetalk":
        (folder / "coords.pkl").write_bytes(b"stub")
        (folder / "latents.pt").write_bytes(b"stub")
        (folder / "mask_coords.pkl").write_bytes(b"stub")
        (folder / "mask").mkdir(exist_ok=True)
    elif kind == "wav2lip":
        (folder / "coords.pkl").write_bytes(b"stub")
        (folder / "face_imgs").mkdir(exist_ok=True)
    return folder


def test_detect_avatar_model_and_quicktalk_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _make_avatar_dir(tmp_path, "demo_qt", "quicktalk")
    _make_avatar_dir(tmp_path, "demo_mt", "musetalk")
    _make_avatar_dir(tmp_path, "demo_w2l", "wav2lip")
    _make_avatar_dir(tmp_path, "demo_broken", "broken")

    assert lt_app.detect_avatar_model("demo_qt", avatar_root=tmp_path) == "quicktalk"
    assert lt_app.detect_avatar_model("demo_mt", avatar_root=tmp_path) == "musetalk"
    assert lt_app.detect_avatar_model("demo_w2l", avatar_root=tmp_path) == "wav2lip"

    with pytest.raises(ValueError, match="Unsupported or incomplete avatar"):
        lt_app.detect_avatar_model("demo_broken", avatar_root=tmp_path)

    with pytest.raises(ValueError, match="Invalid avatar ID"):
        lt_app.detect_avatar_model("../escape", avatar_root=tmp_path)

    # QuickTalk MUST be disabled by default and emit non-commercial/research notice
    monkeypatch.delenv("ENABLE_QUICKTALK", raising=False)
    monkeypatch.setenv("ENABLE_MUSETALK", "1")
    assert lt_app.is_quicktalk_enabled() is False
    assert "quicktalk" not in lt_app.enabled_dual_models()

    with pytest.raises(ValueError, match="ENABLE_QUICKTALK=1"):
        lt_app.resolve_startup_models("quicktalk", "demo_qt", avatar_root=tmp_path)

    with pytest.raises(ValueError, match="non-commercial"):
        lt_app.resolve_startup_models("musetalk", "demo_qt", avatar_root=tmp_path)

    # Explicit opt-in enables QuickTalk
    monkeypatch.setenv("ENABLE_QUICKTALK", "1")
    assert lt_app.is_quicktalk_enabled() is True
    models, default_model = lt_app.resolve_startup_models("quicktalk", "demo_qt", avatar_root=tmp_path)
    assert "quicktalk" in models
    assert default_model == "quicktalk"


def test_musetalk_no_syncnet_and_apache_headers():
    import ast

    # Ensure zero SyncNet files or code imports/symbols remain in backends/livetalking
    syncnet_files = [p for p in BACKEND_ROOT.rglob("*syncnet*")]
    assert syncnet_files == []

    for py_file in BACKEND_ROOT.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "syncnet" not in alias.name.lower(), f"SyncNet import in {py_file}"
                    assert "training_utils" not in alias.name.lower(), f"training_utils import in {py_file}"
            elif isinstance(node, ast.ImportFrom):
                mod = (node.module or "").lower()
                assert "syncnet" not in mod, f"SyncNet import in {py_file}"
                assert "training_utils" not in mod, f"training_utils import in {py_file}"
                for alias in node.names:
                    assert "syncnet" not in alias.name.lower(), f"SyncNet symbol in {py_file}"
            elif isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                assert "syncnet" not in node.name.lower(), f"SyncNet def in {py_file}"

    # Verify Apache-2.0 header retained on key derived files
    for rel in (
        "app.py",
        "avatars/base_avatar.py",
        "avatars/musetalk_avatar.py",
        "avatars/wav2lip_avatar.py",
        "avatars/musetalk/genavatar.py",
        "avatars/wav2lip/genavatar.py",
        "tools/bake_avatar.py",
        "server/routes.py",
        "server/rtc_manager.py",
        "server/webrtc.py",
    ):
        content = (BACKEND_ROOT / rel).read_text(encoding="utf-8")
        assert "LiveTalking@lipku" in content
        assert "Apache License, Version 2.0" in content


def test_frame_anchor_avatar_transition_state_machine():
    opt = SimpleNamespace(
        fps=25,
        sessionid="test-sess",
        avatar_id="demo_idle",
        batch_size=4,
        transport="none",
        customopt=[],
    )
    avatar = BaseAvatar(opt)
    bundles = {
        f"demo_{s}": ([np.zeros((16, 16, 3), dtype=np.uint8)] * 10,)
        for s in ("idle", "thinking", "welcome", "happy")
    }
    avatar.configure_multi_avatar("demo_idle", bundles["demo_idle"], loader=lambda aid: bundles[aid])
    switched_events: list[tuple[str, bool]] = []
    avatar.on_avatar_switched = lambda aid, imm: switched_events.append((aid, imm))

    # 1. idle -> welcome switches immediately to frame 0
    active = avatar.set_active_avatar("demo_welcome", immediate=False)
    assert active == "demo_welcome"
    assert avatar._active_avatar_id == "demo_welcome"
    assert avatar._reset_index_pending is True
    idx, _bundle = avatar._avatar_batch_start(7)
    assert idx == 0
    assert switched_events[-1] == ("demo_welcome", True)

    # 2. welcome (active speech) -> happy (non-immediate) waits for N-1 anchor
    target = avatar.set_active_avatar("demo_happy", immediate=False)
    assert target == "demo_happy"
    assert avatar._active_avatar_id == "demo_welcome"  # Not switched yet!
    assert avatar._pending_avatar_target == "demo_happy"
    assert avatar._reset_index_pending is False

    # Commit at N-1 anchor switches atomically
    committed = avatar._commit_pending_avatar_locked()
    assert committed == "demo_happy"
    assert avatar._active_avatar_id == "demo_happy"
    assert avatar._pending_avatar_target is None

    # 3. happy -> idle with immediate=True switches immediately (barge-in path)
    avatar.set_active_avatar("demo_idle", immediate=True)
    assert avatar._active_avatar_id == "demo_idle"
    assert avatar._reset_index_pending is True
    idx2, _ = avatar._avatar_batch_start(5)
    assert idx2 == 0

    # 4. resting pose (demo_thinking) -> demo_welcome switches immediately to frame 0
    avatar.set_active_avatar("demo_thinking", immediate=True)
    avatar._avatar_batch_start(0)
    avatar.set_active_avatar("demo_welcome", immediate=False)
    assert avatar._active_avatar_id == "demo_welcome"
    assert avatar._reset_index_pending is True


def test_pcm_begin_preserves_manual_avatar_and_empty_choreography():
    """pcm.begin (begin_auto_choreography) must never snap a manually chosen avatar back to idle."""
    opt = SimpleNamespace(
        fps=25,
        sessionid="test-choreo-preserve",
        avatar_id="demo_idle",
        batch_size=4,
        transport="none",
        customopt=[],
    )
    avatar = BaseAvatar(opt)
    bundles = {
        f"demo_{s}": ([np.zeros((16, 16, 3), dtype=np.uint8)] * 10,)
        for s in ("idle", "welcome", "happy")
    }
    avatar.configure_multi_avatar("demo_idle", bundles["demo_idle"], loader=lambda aid: bundles[aid])

    # 1. Empty auto-choreography sequence + manual override -> pcm.begin keeps demo_welcome
    avatar.set_active_avatar("demo_welcome", immediate=True)
    avatar.begin_auto_choreography()
    assert avatar._start_auto_speech() is False
    assert avatar._advance_auto_speech(4, 10) is False
    assert avatar._reset_auto_speech() is False
    assert avatar._active_avatar_id == "demo_welcome"

    # 2. Populated auto-choreography sequence still yields to explicit manual override until flush_talk
    avatar.configure_auto_avatars(["demo_happy", "demo_welcome"])
    avatar.set_active_avatar("demo_happy", immediate=True)
    avatar.begin_auto_choreography()
    assert avatar._start_auto_speech() is False
    assert avatar._advance_auto_speech(4, 10) is False
    assert avatar._active_avatar_id == "demo_happy"

    # 3. After flush_talk(), auto-choreography resumes normally on the next speaking turn
    avatar.flush_talk()
    assert avatar._active_avatar_id == "demo_idle"
    avatar.begin_auto_choreography()
    assert avatar._start_auto_speech() is True
    assert avatar._active_avatar_id == "demo_happy"


def test_pcm_v1_stream_protocol_and_backpressure(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("PCM_ALLOWED_MODELS", raising=False)
    monkeypatch.delenv("PCM_ALLOWED_AVATAR_PREFIXES", raising=False)
    assert supports_pcm(1, "demo_idle", "musetalk") is True
    assert supports_pcm(1, "demo_idle", "quicktalk") is True
    assert supports_pcm(1, "demo_idle", "wav2lip") is True
    assert supports_pcm(2, "demo_idle", "musetalk") is False
    assert supports_pcm(1, "bad/id", "musetalk") is False

    monkeypatch.setenv("PCM_ALLOWED_MODELS", "musetalk")
    assert supports_pcm(1, "demo_idle", "musetalk") is True
    assert supports_pcm(1, "demo_idle", "wav2lip") is False
    monkeypatch.delenv("PCM_ALLOWED_MODELS", raising=False)

    pushed: list[tuple[np.ndarray, dict]] = []
    flushed = []

    class DummyAvatar:
        def put_audio_frame(self, samples, datainfo):
            pushed.append((samples, datainfo))

        def flush_talk(self):
            flushed.append(True)

    stream = PcmStream(DummyAvatar())
    stream.control(json.dumps({"type": "pcm.begin", "turn_id": "t1", "stream_id": 1}))

    # Fill exact 32,000-sample backpressure window (100 * 320 samples)
    frame_bytes = b"\x01\x00" * FRAME_SAMPLES
    max_frames = WINDOW_SAMPLES // FRAME_SAMPLES
    for seq in range(max_frames):
        stream.frame(struct.pack(">I", seq) + frame_bytes)
    assert len(pushed) == max_frames

    # Next frame exceeds 32,000-sample window and MUST be rejected
    with pytest.raises(ValueError, match="playback window"):
        stream.frame(struct.pack(">I", max_frames) + frame_bytes)

    # Consume frame 0 to free 320 samples; now frame 100 succeeds
    stream.consume(pushed[0][1]["pcm_cursor"])
    stream.frame(struct.pack(">I", max_frames) + frame_bytes)
    assert len(pushed) == max_frames + 1

    # Out-of-sequence frame rejected
    with pytest.raises(ValueError, match="out of sequence"):
        stream.frame(struct.pack(">I", max_frames + 5) + frame_bytes)

    # A mismatched total is reconciled by the worker (received-count wins); it is
    # recoverable and must not be treated as a fatal protocol rejection.
    stream.control(
        json.dumps({"type": "pcm.end", "turn_id": "t1", "stream_id": 1, "total_samples": 123})
    )
    assert stream.active is not None
    assert stream.active.final is True
    with pytest.raises(ValueError, match="invalid PCM end"):
        stream.control(
            json.dumps({"type": "pcm.end", "turn_id": "t1", "stream_id": 1, "total_samples": 123})
        )

    # Cancel flushes avatar and clears active turn
    stream.control(json.dumps({"type": "pcm.cancel", "turn_id": "t1", "stream_id": 1}))
    assert len(flushed) == 1
    assert stream.active is None


async def test_runtime_livetalking_client_contract_matches_worker_server(tmp_path: Path):
    """End-to-end contract test: runtime LiveTalkingSession <-> real aiohttp worker routes + PcmStream."""
    _make_avatar_dir(tmp_path, "demo_idle", "musetalk")
    _make_avatar_dir(tmp_path, "demo_happy", "musetalk")

    opt = SimpleNamespace(
        fps=25,
        sessionid="sess-contract-1",
        avatar_id="demo_idle",
        model="musetalk",
        batch_size=4,
        transport="none",
        customopt=[],
    )
    avatar = BaseAvatar(opt)
    bundles = {
        "demo_idle": ([np.zeros((16, 16, 3), dtype=np.uint8)] * 10,),
        "demo_happy": ([np.zeros((16, 16, 3), dtype=np.uint8)] * 10,),
    }
    avatar.configure_multi_avatar("demo_idle", bundles["demo_idle"], loader=lambda aid: bundles[aid])
    avatar._pcm_stream_allowed = True

    pushed_frames: list[tuple[np.ndarray, dict]] = []
    avatar.put_audio_frame = lambda samples, info=None: pushed_frames.append((samples, info or {}))

    closed_ids: list[str] = []

    class FakeRTCManager:
        async def close_session(self, sid: str) -> bool:
            closed_ids.append(sid)
            session_manager.remove_session(sid)
            return True

    session_manager.add_session("sess-contract-1", avatar)
    worker_app = web.Application()
    worker_app["opt"] = opt
    worker_app["rtc_manager"] = FakeRTCManager()
    worker_app["avatar_root"] = tmp_path
    worker_app["detect_avatar_model"] = lambda aid: lt_app.detect_avatar_model(aid, avatar_root=tmp_path)
    setup_routes(worker_app)

    async def fake_offer(request):
        body = await request.json()
        assert body["type"] == "offer"
        assert body["avatar"] == "demo_idle"
        assert body["pcm_stream_version"] == PCM_VERSION
        return web.json_response(
            {
                "code": 0,
                "sdp": "v=0-answer",
                "type": "answer",
                "sessionid": "sess-contract-1",
                "model": "musetalk",
                "avatar_id": "demo_idle",
                "pcm_stream_version": PCM_VERSION,
            }
        )

    worker_app.router.add_post("/offer", fake_offer)

    try:
        async with TestClient(TestServer(worker_app)) as client:
            base_url = str(client.make_url("")).rstrip("/")

            # Check /health and /api/avatars
            health_resp = await client.get("/health")
            assert health_resp.status == 200
            assert (await health_resp.json())["code"] == 0

            avatars_resp = await client.get("/api/avatars")
            avatars_json = await avatars_resp.json()
            assert avatars_json["code"] == 0
            avatar_ids = [item["avatar_id"] for item in avatars_json["data"]["avatars"]]
            assert avatar_ids == ["demo_happy", "demo_idle"]

            # Drive runtime LiveTalkingLipSyncProvider directly against live aiohttp worker!
            provider = LiveTalkingLipSyncProvider(base_url=base_url, backend="musetalk-1.5")
            session = await provider.open_session(
                "demo_idle",
                pcm_v1=True,
                offer_sdp="v=0-offer",
                avatar_ids=["demo_idle", "demo_happy"],
                worker_model="musetalk",
            )
            assert session.pcm_version == 1
            assert session.worker_session_id == "sess-contract-1"

            # Real /set_avatar with immediate=True
            await session.set_avatar("demo_happy", immediate=True, seq=1)
            assert avatar._active_avatar_id == "demo_happy"

            # Real /api/pcm_stream WebSocket push -> PcmStream validates pcm.begin, >I seq=0..1, pcm.end
            pcm_2frames = b"\x10\x00" * (FRAME_SAMPLES * 2)
            await session.push_pcm(
                AudioChunk(data=pcm_2frames, format=PCMFormat(), seq=0, final=True),
                turn_id="turn_contract_1",
            )
            await asyncio.sleep(0.05)
            assert len(pushed_frames) == 2
            assert pushed_frames[0][1]["pcm_cursor"] == (1, 0, 320)
            assert pushed_frames[1][1]["pcm_cursor"] == (1, 1, 640)

            # Simulate outgoing WebRTC track consuming turn 1 -> triggers pcm.progress + pcm.drained
            avatar._pcm_stream.consume(pushed_frames[0][1]["pcm_cursor"])
            avatar._pcm_stream.consume(pushed_frames[1][1]["pcm_cursor"])
            # The runtime client now owns PCM feedback: consume ready/progress/drained
            # through its drain wait instead of racing the client for WS messages.
            ws_events: list[dict] = []
            original_recv = session._pcm_ws.recv

            async def recording_recv():
                raw = await original_recv()
                ws_events.append(json.loads(raw))
                return raw

            session._pcm_ws.recv = recording_recv
            await asyncio.wait_for(session._wait_for_pcm_drain(session._pcm_ws), timeout=2.0)
            assert [e["type"] for e in ws_events] == ["pcm.ready", "pcm.progress", "pcm.drained"]
            assert ws_events[-1]["consumed_samples"] == 640
            assert avatar._pcm_stream.active is None

            # Start a second turn and verify cancel() sends valid pcm.cancel + /interrupt_talk
            await session.push_pcm(
                AudioChunk(data=b"\x05\x00" * FRAME_SAMPLES, format=PCMFormat(), seq=0, final=False),
                turn_id="turn_contract_2",
            )
            await asyncio.sleep(0.05)
            assert len(pushed_frames) == 3
            assert pushed_frames[2][1]["pcm_cursor"] == (2, 0, 320)
            await session.cancel()
            await asyncio.sleep(0.05)
            assert avatar._active_avatar_id == "demo_idle"
            assert avatar._pcm_stream.active is None

            # Close session hits /api/close_session
            await session.close()
            assert "sess-contract-1" in closed_ids
    finally:
        session_manager.remove_session("sess-contract-1")


def test_offline_baker_cli_preflight_and_quicktalk_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import subprocess
    from tools import bake_avatar

    dummy_video = tmp_path / "demo_idle.mp4"
    dummy_video.write_bytes(b"stub-video")
    models_dir = tmp_path / "models"
    models_dir.mkdir()

    # 1. QuickTalk offline baker MUST refuse without ENABLE_QUICKTALK=1 and emit compliance notice
    env_off = {k: v for k, v in __import__("os").environ.items() if k != "ENABLE_QUICKTALK"}
    res_qt_denied = subprocess.run(
        [
            sys.executable,
            str(BACKEND_ROOT / "tools" / "bake_avatar.py"),
            "--engine",
            "quicktalk",
            "--video",
            str(dummy_video),
            "--avatar-id",
            "demo_idle",
            "--models-dir",
            str(models_dir),
            "--check-only",
        ],
        capture_output=True,
        text=True,
        env=env_off,
        check=False,
    )
    assert res_qt_denied.returncode == 2
    assert "ENABLE_QUICKTALK=1" in res_qt_denied.stderr
    assert "non-commercial" in res_qt_denied.stderr.lower()

    # 2. QuickTalk --check-only with ENABLE_QUICKTALK=1 passes once checkpoints exist
    qt_ckpt = models_dir / "quicktalk" / "checkpoints"
    (qt_ckpt / "chinese-hubert-large").mkdir(parents=True)
    (qt_ckpt / "quicktalk.pth").write_bytes(b"stub")
    (qt_ckpt / "repair.npy").write_bytes(b"stub")
    env_on = {**env_off, "ENABLE_QUICKTALK": "1"}
    res_qt_ok = subprocess.run(
        [
            sys.executable,
            str(BACKEND_ROOT / "tools" / "bake_avatar.py"),
            "--engine",
            "quicktalk",
            "--video",
            str(dummy_video),
            "--avatar-id",
            "demo_idle",
            "--models-dir",
            str(models_dir),
            "--check-only",
        ],
        capture_output=True,
        text=True,
        env=env_on,
        check=False,
    )
    assert res_qt_ok.returncode == 0, res_qt_ok.stderr
    qt_payload = json.loads(res_qt_ok.stdout)
    assert qt_payload["ok"] is True

    # 3. MuseTalk --check-only detects missing weights then passes when populated
    res_mt_miss = subprocess.run(
        [
            sys.executable,
            str(BACKEND_ROOT / "tools" / "bake_avatar.py"),
            "--engine",
            "musetalk",
            "--video",
            str(dummy_video),
            "--avatar-id",
            "demo_idle",
            "--models-dir",
            str(models_dir),
            "--check-only",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_mt_miss.returncode == 1
    assert len(json.loads(res_mt_miss.stdout)["missing_weights"]) == 4

    (models_dir / "sd-vae").mkdir(parents=True)
    (models_dir / "sd-vae" / "config.json").write_text("{}", encoding="utf-8")
    (models_dir / "face-parse-bisent").mkdir(parents=True)
    (models_dir / "face-parse-bisent" / "79999_iter.pth").write_bytes(b"stub")
    (models_dir / "face-parse-bisent" / "resnet18-5c106cde.pth").write_bytes(b"stub")
    (models_dir / "s3fd").mkdir(parents=True)
    (models_dir / "s3fd" / "s3fd.pth").write_bytes(b"stub")

    res_mt_ok = subprocess.run(
        [
            sys.executable,
            str(BACKEND_ROOT / "tools" / "bake_avatar.py"),
            "--engine",
            "musetalk",
            "--video",
            str(dummy_video),
            "--avatar-id",
            "demo_idle",
            "--models-dir",
            str(models_dir),
            "--check-only",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_mt_ok.returncode == 0, res_mt_ok.stderr
    assert json.loads(res_mt_ok.stdout)["ok"] is True

    # 4. Wav2Lip-384 --check-only passes with s3fd weight present
    res_w2l_ok = subprocess.run(
        [
            sys.executable,
            str(BACKEND_ROOT / "tools" / "bake_avatar.py"),
            "--engine",
            "wav2lip-384",
            "--video",
            str(dummy_video),
            "--avatar-id",
            "demo_idle",
            "--models-dir",
            str(models_dir),
            "--check-only",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_w2l_ok.returncode == 0, res_w2l_ok.stderr

    # 5. Pure-math helpers & Wav2Lip offline baker roundtrip work cleanly on CPU without torch
    affine = np.array([[1.5, 0.0, 12.0], [0.0, 1.5, -8.0]], dtype=np.float32)
    inv = bake_avatar._invert_affine_2x3(affine)
    m33 = np.vstack([affine, [0.0, 0.0, 1.0]])
    i33 = np.vstack([inv, [0.0, 0.0, 1.0]])
    assert np.allclose(m33 @ i33, np.eye(3), atol=1e-5)

    import cv2

    frames_dir = tmp_path / "src_frames_cpu"
    frames_dir.mkdir()
    for i in range(4):
        img = np.full((320, 240, 3), 80 + i * 10, dtype=np.uint8)
        cv2.circle(img, (120, 140), 50, (180, 160, 150), -1)
        cv2.imwrite(str(frames_dir / f"{i:08d}.png"), img)

    class StubS3FD:
        def get_detections_for_batch(self, batch):
            return [(60, 80, 180, 200) for _ in range(len(batch))]

    out_cpu = tmp_path / "baked_cpu"
    qc_w2l = bake_avatar.bake_wav2lip(
        frames_dir,
        "demo_w2l_cpu",
        out_cpu,
        models_dir,
        img_size=384,
        device="cpu",
        expected_frames=4,
        detector=StubS3FD(),
    )
    assert qc_w2l["status"] == "PASS"
    assert qc_w2l["face_shape"] == [384, 384, 3]
    assert lt_app.detect_avatar_model("demo_w2l_cpu", avatar_root=out_cpu) == "wav2lip"


def test_offline_baker_three_engines_roundtrip_with_torch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """End-to-end CPU roundtrip for musetalk, wav2lip-384, and quicktalk offline bakers when torch is present."""
    torch = pytest.importorskip("torch")
    import cv2
    from PIL import Image
    from tools import bake_avatar

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    frames_dir = tmp_path / "src_frames"
    frames_dir.mkdir()
    for i in range(4):
        img = np.full((320, 240, 3), 80 + i * 10, dtype=np.uint8)
        cv2.circle(img, (120, 140), 50, (180, 160, 150), -1)
        cv2.imwrite(str(frames_dir / f"{i:08d}.png"), img)

    out_root = tmp_path / "baked"

    # 1. Wav2Lip-384 roundtrip
    class StubS3FD:
        def get_detections_for_batch(self, batch):
            return [(60, 80, 180, 200) for _ in range(len(batch))]

    qc_w2l = bake_avatar.bake_wav2lip(
        frames_dir,
        "demo_w2l",
        out_root,
        models_dir,
        img_size=384,
        device="cpu",
        expected_frames=4,
        detector=StubS3FD(),
    )
    assert qc_w2l["status"] == "PASS"
    assert lt_app.detect_avatar_model("demo_w2l", avatar_root=out_root) == "wav2lip"

    # 2. MuseTalk roundtrip
    class StubVAE:
        def get_latents_for_unet(self, _img):
            return torch.zeros((1, 8, 32, 32), dtype=torch.float32)

    def stub_fp(pil_img, mode="jaw"):
        return Image.new("L", pil_img.size, 255)

    qc_mt = bake_avatar.bake_musetalk(
        frames_dir,
        "demo_mt",
        out_root,
        models_dir,
        device="cpu",
        expected_frames=4,
        vae_model=StubVAE(),
        face_parser=stub_fp,
        landmark_fn=lambda paths, _shift: ([(60, 80, 180, 200)] * len(paths), [cv2.imread(p) for p in paths]),
    )
    assert qc_mt["status"] == "PASS"
    assert lt_app.detect_avatar_model("demo_mt", avatar_root=out_root) == "musetalk"

    # 3. QuickTalk roundtrip (gated by ENABLE_QUICKTALK=1): 5-point SCRFD default + 3-point legacy compat
    monkeypatch.setenv("ENABLE_QUICKTALK", "1")
    qc_qt5 = bake_avatar.bake_quicktalk(
        frames_dir,
        "demo_qt5",
        out_root,
        models_dir,
        device="cpu",
        expected_frames=4,
        smooth_alpha=0.90,
        landmark5_fn=lambda _rgb: np.array(
            [[95.0, 110.0], [145.0, 110.0], [120.0, 138.0], [100.0, 165.0], [140.0, 165.0]],
            dtype=np.float32,
        ),
    )
    assert qc_qt5["status"] == "PASS"
    assert qc_qt5["alignment_mode"] == "5pt_scrfd"
    assert qc_qt5["smooth_alpha"] == 0.9
    qt5_info = json.loads((out_root / "demo_qt5" / "avator_info.json").read_text(encoding="utf-8"))
    assert qt5_info["alignment_mode"] == "5pt_scrfd" and qt5_info["smooth_alpha"] == 0.9
    assert lt_app.detect_avatar_model("demo_qt5", avatar_root=out_root) == "quicktalk"

    qc_qt = bake_avatar.bake_quicktalk(
        frames_dir,
        "demo_qt",
        out_root,
        models_dir,
        device="cpu",
        expected_frames=4,
        landmark3_fn=lambda _rgb: np.array([[95.0, 125.0], [145.0, 125.0], [120.0, 155.0]], dtype=np.float32),
    )
    assert qc_qt["status"] == "PASS"
    assert qc_qt["alignment_mode"] == "3pt_legacy"
    assert lt_app.detect_avatar_model("demo_qt", avatar_root=out_root) == "quicktalk"
    loaded_bundle = torch.load(out_root / "demo_qt" / "quicktalk_bundle.pt", map_location="cpu", weights_only=True)
    assert tuple(loaded_bundle["faces_rgb"].shape) == (4, 256, 256, 3)
    assert tuple(loaded_bundle["inv_affine_rois"].shape) == (4, 2, 3)
    assert len(loaded_bundle["hard_masks_roi"]) == 4
    assert len(loaded_bundle["soft_masks_roi"]) == 4


def test_cold_offer_timeout_budget_is_aligned_and_descriptive():
    """D1 regression: client waits through the worker's cold-prep budget; timeouts are never blank."""
    assert OFFER_PREP_TIMEOUT_SECONDS == 75.0
    assert RUNTIME_OFFER_CLIENT_TIMEOUT_SECONDS == WORKER_OFFER_CLIENT_TIMEOUT_SECONDS
    assert RUNTIME_OFFER_CLIENT_TIMEOUT_SECONDS >= OFFER_PREP_TIMEOUT_SECONDS

    timeout = LiveTalkingOfferTimeout(RUNTIME_OFFER_CLIENT_TIMEOUT_SECONDS)
    assert str(timeout).strip()
    assert "prepar" in str(timeout).lower()
    assert timeout.retryable is True


def test_pcm_finalized_turn_overlap_never_rejects_the_new_stream():
    """D2 regression: a drained-pending (already ended) turn may be superseded without killing the session."""
    flushed: list[bool] = []

    class DummyAvatar:
        def put_audio_frame(self, samples, datainfo):
            return None

        def flush_talk(self):
            flushed.append(True)

    stream = PcmStream(DummyAvatar())
    stream.control(json.dumps({"type": "pcm.begin", "turn_id": "t1", "stream_id": 1}))
    stream.frame(struct.pack(">I", 0) + b"\x01\x00" * FRAME_SAMPLES)
    stream.control(json.dumps({"type": "pcm.end", "turn_id": "t1", "stream_id": 1, "total_samples": 320}))
    assert stream.active is not None  # pcm.drained has not reached the client yet

    stream.control(json.dumps({"type": "pcm.begin", "turn_id": "t2", "stream_id": 2}))
    assert stream.active is not None
    assert stream.active.turn_id == "t2"
    assert stream.active.stream_id == 2
    assert flushed == [True]

    # A still-active (unterminated) turn remains a protocol error.
    busy = PcmStream(DummyAvatar())
    busy.control(json.dumps({"type": "pcm.begin", "turn_id": "t1", "stream_id": 1}))
    busy.frame(struct.pack(">I", 0) + b"\x01\x00" * FRAME_SAMPLES)
    with pytest.raises(ValueError, match="already active"):
        busy.control(json.dumps({"type": "pcm.begin", "turn_id": "t2", "stream_id": 2}))


async def _pcm_worker_app(tmp_path: Path, session_id: str):
    """Build a real aiohttp PCM worker with a recording RTC manager (no GPU models)."""
    _make_avatar_dir(tmp_path, "demo_idle", "musetalk")
    _make_avatar_dir(tmp_path, "demo_happy", "musetalk")
    opt = SimpleNamespace(
        fps=25,
        sessionid=session_id,
        avatar_id="demo_idle",
        model="musetalk",
        batch_size=4,
        transport="none",
        customopt=[],
    )
    avatar = BaseAvatar(opt)
    bundles = {
        "demo_idle": ([np.zeros((16, 16, 3), dtype=np.uint8)] * 10,),
        "demo_happy": ([np.zeros((16, 16, 3), dtype=np.uint8)] * 10,),
    }
    avatar.configure_multi_avatar("demo_idle", bundles["demo_idle"], loader=lambda aid: bundles[aid])
    avatar._pcm_stream_allowed = True
    cursors: list[dict] = []
    original_put = avatar.put_audio_frame

    def record_audio(samples, datainfo=None):
        info = datainfo or {}
        if "pcm_cursor" in info:
            cursors.append(info["pcm_cursor"])
        return original_put(samples, info)

    avatar.put_audio_frame = record_audio

    closed: list[str] = []

    class RecordingRTCManager:
        async def close_session(self, sid: str) -> bool:
            closed.append(sid)
            session_manager.remove_session(sid)
            return True

    worker_app = web.Application()
    worker_app["opt"] = opt
    worker_app["rtc_manager"] = RecordingRTCManager()
    worker_app["avatar_root"] = tmp_path
    worker_app["detect_avatar_model"] = lambda aid: lt_app.detect_avatar_model(aid, avatar_root=tmp_path)
    setup_routes(worker_app)
    session_manager.add_session(session_id, avatar)
    return worker_app, avatar, cursors, closed


async def _receive_pcm_event(ws, *, timeout: float = 2.0) -> dict:
    """Read the next JSON feedback event; a closed socket is an explicit test failure."""
    message = await asyncio.wait_for(ws.receive_json(), timeout)
    assert isinstance(message, dict)
    return message


async def test_mismatched_pcm_end_keeps_worker_session_and_allows_next_turn(tmp_path: Path):
    """D2 rework: a count-mismatched end is recoverable, never a WebSocket/RTC teardown."""
    sid = "sess-d2-mismatch"
    worker_app, avatar, cursors, closed = await _pcm_worker_app(tmp_path, sid)
    try:
        async with TestClient(TestServer(worker_app)) as client:
            ws = await client.ws_connect(f"/api/pcm_stream?sessionid={sid}")
            assert (await _receive_pcm_event(ws))["type"] == "pcm.ready"

            await ws.send_json({"type": "pcm.begin", "turn_id": "turn-1", "stream_id": 1})
            await ws.send_bytes(struct.pack(">I", 0) + b"\x01\x00" * FRAME_SAMPLES)
            # Runtime and worker counters diverged: the worker must reconcile, not kill the lease.
            await ws.send_json(
                {"type": "pcm.end", "turn_id": "turn-1", "stream_id": 1, "total_samples": 321}
            )
            assert not ws.closed

            await ws.send_json({"type": "pcm.begin", "turn_id": "turn-2", "stream_id": 2})
            await ws.send_bytes(struct.pack(">I", 0) + b"\x02\x00" * FRAME_SAMPLES)
            await ws.send_json(
                {"type": "pcm.end", "turn_id": "turn-2", "stream_id": 2, "total_samples": 320}
            )
            assert not ws.closed
            await asyncio.sleep(0.05)  # let the WS receive task process the binary frames

            # The real outgoing track consumes both turns; turn-2 must reach pcm.drained.
            assert len(cursors) == 2
            for cursor in cursors:
                avatar._pcm_stream.consume(cursor)
            events: list[dict] = []
            for _ in range(8):
                events.append(await _receive_pcm_event(ws))
                if any(e["type"] == "pcm.drained" and e["stream_id"] == 2 for e in events):
                    break
            assert any(e["type"] == "pcm.drained" and e["stream_id"] == 2 for e in events)

            # Real worker avatar switch path used by the runtime: no session-not-found, no degradation.
            switched = await client.post(
                "/set_avatar",
                json={"sessionid": sid, "avatarid": "demo_happy", "immediate": True},
            )
            assert switched.status == 200
            assert (await switched.json())["code"] == 0
            assert avatar._active_avatar_id == "demo_happy"
            assert closed == []
            assert session_manager.get_session(sid) is avatar
            await ws.close()
    finally:
        session_manager.remove_session(sid)


async def test_illegal_pcm_frame_is_rejected_without_tearing_down_session(tmp_path: Path):
    """D2 rework: forged/out-of-sequence frames stay rejected but cannot remove the RTC session."""
    sid = "sess-d2-illegal"
    worker_app, avatar, cursors, closed = await _pcm_worker_app(tmp_path, sid)
    try:
        async with TestClient(TestServer(worker_app)) as client:
            ws = await client.ws_connect(f"/api/pcm_stream?sessionid={sid}")
            assert (await _receive_pcm_event(ws))["type"] == "pcm.ready"
            await ws.send_json({"type": "pcm.begin", "turn_id": "turn-1", "stream_id": 1})
            await ws.send_bytes(struct.pack(">I", 0) + b"\x01\x00" * FRAME_SAMPLES)
            await ws.send_bytes(struct.pack(">I", 5) + b"\x01\x00" * FRAME_SAMPLES)

            rejected = await _receive_pcm_event(ws)
            assert rejected["type"] == "pcm.rejected"
            assert not ws.closed

            # Valid frames on the same lease still work after the isolated rejection.
            await ws.send_bytes(struct.pack(">I", 1) + b"\x01\x00" * FRAME_SAMPLES)
            await ws.send_json(
                {"type": "pcm.end", "turn_id": "turn-1", "stream_id": 1, "total_samples": 640}
            )
            await asyncio.sleep(0.05)
            assert len(cursors) == 2
            for cursor in cursors:
                avatar._pcm_stream.consume(cursor)
            events: list[dict] = []
            for _ in range(8):
                events.append(await _receive_pcm_event(ws))
                if any(e["type"] == "pcm.drained" and e["stream_id"] == 1 for e in events):
                    break
            assert any(e["type"] == "pcm.drained" and e["stream_id"] == 1 for e in events)
            assert closed == []
            assert session_manager.get_session(sid) is avatar
            await ws.close()
    finally:
        session_manager.remove_session(sid)


async def test_undrained_final_turn_reports_drained_without_client_cancel(tmp_path: Path):
    """D2 rework: flushed/unplayed frames cannot leave the runtime blocked until its 15s cancel."""
    sid = "sess-d2-undrained"
    worker_app, avatar, _cursors, closed = await _pcm_worker_app(tmp_path, sid)
    try:
        async with TestClient(TestServer(worker_app)) as client:
            ws = await client.ws_connect(f"/api/pcm_stream?sessionid={sid}")
            assert (await _receive_pcm_event(ws))["type"] == "pcm.ready"
            await ws.send_json({"type": "pcm.begin", "turn_id": "turn-1", "stream_id": 1})
            await ws.send_bytes(struct.pack(">I", 0) + b"\x01\x00" * FRAME_SAMPLES)
            await ws.send_json(
                {"type": "pcm.end", "turn_id": "turn-1", "stream_id": 1, "total_samples": 320}
            )
            started = asyncio.get_running_loop().time()
            events: list[dict] = []
            for _ in range(8):
                events.append(await _receive_pcm_event(ws, timeout=8.0))
                if any(e["type"] == "pcm.drained" and e["stream_id"] == 1 for e in events):
                    break
            assert any(e["type"] == "pcm.drained" and e["stream_id"] == 1 for e in events)
            assert asyncio.get_running_loop().time() - started < 8.0
            assert not ws.closed
            assert closed == []
            assert session_manager.get_session(sid) is avatar
            await ws.close()
    finally:
        session_manager.remove_session(sid)


def test_p0_1_enable_wav2lip_defaults_off_and_supports_explicit_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """P0-1: pure --model musetalk must not force-load wav2lip unless ENABLE_WAV2LIP=1."""
    _make_avatar_dir(tmp_path, "demo_mt", "musetalk")
    _make_avatar_dir(tmp_path, "demo_w2l", "wav2lip")

    monkeypatch.delenv("ENABLE_WAV2LIP", raising=False)
    monkeypatch.delenv("ENABLE_QUICKTALK", raising=False)
    monkeypatch.setenv("ENABLE_MUSETALK", "1")

    assert lt_app.is_wav2lip_enabled() is False
    assert lt_app.enabled_dual_models() == ("musetalk",)

    models_mt, def_mt = lt_app.resolve_startup_models("musetalk", "demo_mt", avatar_root=tmp_path)
    assert models_mt == ("musetalk",)
    assert def_mt == "musetalk"

    # Wav2Lip avatar rejected when only musetalk is enabled
    with pytest.raises(ValueError, match="not in enabled models"):
        lt_app.resolve_startup_models("musetalk", "demo_w2l", avatar_root=tmp_path)

    # Explicit --model wav2lip remains supported even without ENABLE_WAV2LIP=1
    models_w2l, def_w2l = lt_app.resolve_startup_models("wav2lip", "demo_w2l", avatar_root=tmp_path)
    assert models_w2l == ("wav2lip",)
    assert def_w2l == "wav2lip"

    # Explicit ENABLE_WAV2LIP=1 enables dual musetalk + wav2lip loading
    monkeypatch.setenv("ENABLE_WAV2LIP", "1")
    assert lt_app.is_wav2lip_enabled() is True
    assert lt_app.enabled_dual_models() == ("musetalk", "wav2lip")
    dual_models, dual_def = lt_app.resolve_startup_models("musetalk", "demo_mt", avatar_root=tmp_path)
    assert dual_models == ("musetalk", "wav2lip")
    assert dual_def == "musetalk"


async def test_p1_4_worker_listenhost_and_cors_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """P1-4: worker binds 127.0.0.1 by default and restricts CORS instead of wildcard '*'."""
    from config import parse_args

    monkeypatch.delenv("LISTEN_HOST", raising=False)
    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)

    assert parse_args([]).listenhost == "127.0.0.1"
    assert parse_args(["--listenhost", "0.0.0.0"]).listenhost == "0.0.0.0"

    monkeypatch.setenv("LISTEN_HOST", "0.0.0.0")
    assert parse_args([]).listenhost == "0.0.0.0"

    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    assert lt_app.resolve_allowed_origins() == ("http://127.0.0.1:8000", "http://localhost:8000")

    monkeypatch.setenv("ALLOWED_ORIGINS", "https://studio.example.com, http://127.0.0.1:3000 ")
    assert lt_app.resolve_allowed_origins() == ("https://studio.example.com", "http://127.0.0.1:3000")

    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    opt = SimpleNamespace(avatar_id="demo_mt", model="musetalk")
    worker_app = lt_app.create_web_app(opt, SimpleNamespace(), avatar_root=tmp_path)
    async with TestClient(TestServer(worker_app)) as client:
        ok_resp = await client.get("/health", headers={"Origin": "http://127.0.0.1:8000"})
        assert ok_resp.status == 200
        assert ok_resp.headers.get("Access-Control-Allow-Origin") == "http://127.0.0.1:8000"

        blocked_resp = await client.get("/health", headers={"Origin": "https://evil.example.com"})
        assert blocked_resp.headers.get("Access-Control-Allow-Origin") is None


def test_p1_6_avatar_symlink_validation_and_traversal_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """P1-6: escaping symlinks stay rejected by default with guidance; allowlisted root works."""
    avatar_root = tmp_path / "avatars"
    avatar_root.mkdir()
    outside_root = tmp_path / "shared_assets"
    outside_root.mkdir()
    target_dir = _make_avatar_dir(outside_root, "boss_idle_r3a", "musetalk")

    link_path = avatar_root / "boss_idle_r3a"
    link_path.symlink_to(target_dir)

    monkeypatch.delenv("AVATAR_ALLOWED_ROOTS", raising=False)
    with pytest.raises(ValueError, match="AVATAR_ALLOWED_ROOTS"):
        lt_app.avatar_directory("boss_idle_r3a", avatar_root=avatar_root)

    # Real subdirectory containing internal symlinks is always allowed
    real_dir = avatar_root / "boss_real"
    real_dir.mkdir()
    (real_dir / "full_imgs").symlink_to(target_dir / "full_imgs")
    assert lt_app.avatar_directory("boss_real", avatar_root=avatar_root) == real_dir

    # Controlled root allowlist permits valid direct symlink inside that root
    monkeypatch.setenv("AVATAR_ALLOWED_ROOTS", str(outside_root))
    assert lt_app.avatar_directory("boss_idle_r3a", avatar_root=avatar_root) == link_path

    # Path traversal and non-allowlisted target remain blocked
    etc_link = avatar_root / "evil_link"
    unrelated_root = tmp_path / "unrelated"
    unrelated_root.mkdir()
    etc_link.symlink_to(unrelated_root)
    with pytest.raises(ValueError, match="Invalid avatar directory"):
        lt_app.avatar_directory("evil_link", avatar_root=avatar_root)
    with pytest.raises(ValueError, match="Invalid avatar ID"):
        lt_app.avatar_directory("../boss_idle_r3a", avatar_root=avatar_root)


def test_face_detector_accepts_mps_device():
    """FaceDetector base class must allow cpu, cuda, and mps devices while rejecting unknown ones."""
    pytest.importorskip("torch")
    from avatars.wav2lip.face_detection.detection.core import FaceDetector

    assert FaceDetector("cpu").device == "cpu"
    assert FaceDetector("cuda:0").device == "cuda:0"
    assert FaceDetector("mps").device == "mps"
    assert FaceDetector("mps:0").device == "mps:0"

    with pytest.raises(ValueError, match="mps"):
        FaceDetector("tpu:0")


def test_musetalk_preprocessing_mps_resize_mapping_and_batching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """get_landmark_and_bbox keeps MPS, downscales >960px frames before S3FD, batches with halving, and maps coords back."""
    pytest.importorskip("torch")
    import cv2
    from avatars.musetalk.utils import preprocessing

    # 1. High-res 1080x1920 frames -> downscaled to 540x960 (long side <= 960), batched by 8, mapped back accurately
    hi_paths: list[str] = []
    for i in range(10):
        p = tmp_path / f"hi_{i:04d}.png"
        img = np.full((1920, 1080, 3), 60 + i, dtype=np.uint8)
        cv2.imwrite(str(p), img)
        hi_paths.append(str(p))

    seen_shapes: list[tuple[int, ...]] = []

    class RecordingDetector:
        def __init__(self, fail_over_bs: int = 999):
            self.fail_over_bs = fail_over_bs

        def get_detections_for_batch(self, batch: np.ndarray):
            seen_shapes.append(tuple(batch.shape))
            if batch.shape[0] > self.fail_over_bs:
                raise RuntimeError("Simulated MPS/CUDA OOM")
            # Return bbox in 540x960 space, including slight out-of-bounds value to verify clamping
            return [(100, 200, 300, 500) for _ in range(batch.shape[0])]

    coords, frames = preprocessing.get_landmark_and_bbox(
        hi_paths,
        upperbondrange=-10,
        device="mps",
        detector=RecordingDetector(),
        skip_dlib=True,
    )
    assert len(frames) == 10
    assert frames[0].shape == (1920, 1080, 3)
    # 10 frames batched at batch_size=8 -> chunks of 8 and 2, each resized to (960, 540, 3)
    assert seen_shapes == [(8, 960, 540, 3), (2, 960, 540, 3)]
    # 2x scale back to 1080x1920 with upperbondrange=-10 -> (200, 390, 600, 1000)
    assert coords[0] == (200, 390, 600, 1000)
    assert all(c == (200, 390, 600, 1000) for c in coords)

    # 2. Clamping and OOM batch-size halving (8 -> 4 -> 2)
    seen_shapes.clear()

    class ClampingHalvingDetector:
        def get_detections_for_batch(self, batch: np.ndarray):
            seen_shapes.append(tuple(batch.shape))
            if batch.shape[0] > 2:
                raise RuntimeError("MPS OOM")
            return [(-5, 10, 600, 1000) for _ in range(batch.shape[0])]

    coords_oom, _ = preprocessing.get_landmark_and_bbox(
        hi_paths[:4],
        device="mps",
        detector=ClampingHalvingDetector(),
        skip_dlib=True,
    )
    assert seen_shapes[0][0] == 4
    assert seen_shapes[-1][0] == 2
    assert coords_oom == [(0, 20, 1080, 1920)] * 4

    # 3. Frame already <=960px (540x960) is passed at native resolution without resizing
    lo_path = tmp_path / "lo_0000.png"
    cv2.imwrite(str(lo_path), np.zeros((960, 540, 3), dtype=np.uint8))
    seen_shapes.clear()
    coords_lo, _ = preprocessing.get_landmark_and_bbox(
        [str(lo_path)],
        device="cpu",
        detector=RecordingDetector(),
        skip_dlib=True,
    )
    assert seen_shapes == [(1, 960, 540, 3)]
    assert coords_lo == [(100, 200, 300, 500)]

    # 4. MPS device is preferred first and falls back to CPU only when MPS init/inference fails
    init_devices: list[str] = []

    class FakeFAFallback:
        def __init__(self, *args, device="cpu", **kwargs):
            init_devices.append(device)
            if device.startswith("mps"):
                raise RuntimeError("mps init failed")

        def get_detections_for_batch(self, batch: np.ndarray):
            return [(50, 60, 150, 200) for _ in range(batch.shape[0])]

    monkeypatch.setattr(preprocessing, "FaceAlignment", FakeFAFallback)
    coords_fb, _ = preprocessing.get_landmark_and_bbox(
        [str(lo_path)],
        device="mps",
        skip_dlib=True,
    )
    assert init_devices == ["mps", "cpu"]
    assert coords_fb == [(50, 60, 150, 200)]


def test_bake_musetalk_avoids_duplicate_full_img_png_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """bake_musetalk must not redundantly re-encode full_imgs/*.png already written by extract_frames_to_dir."""
    torch = pytest.importorskip("torch")
    import cv2
    from PIL import Image
    from tools import bake_avatar

    frames_dir = tmp_path / "src_frames"
    frames_dir.mkdir()
    for i in range(4):
        img = np.full((320, 240, 3), 90 + i * 5, dtype=np.uint8)
        cv2.imwrite(str(frames_dir / f"{i:08d}.png"), img)

    class StubVAE:
        def get_latents_for_unet(self, _img):
            return torch.zeros((1, 8, 32, 32), dtype=torch.float32)

    def stub_fp(pil_img, mode="jaw"):
        return Image.new("L", pil_img.size, 255)

    real_imwrite = cv2.imwrite
    full_img_writes: list[str] = []

    def counting_imwrite(path, img, *args, **kwargs):
        if "/full_imgs/" in str(path):
            full_img_writes.append(str(path))
        return real_imwrite(path, img, *args, **kwargs)

    monkeypatch.setattr(bake_avatar.cv2, "imwrite", counting_imwrite)

    out_root = tmp_path / "baked"
    qc = bake_avatar.bake_musetalk(
        frames_dir,
        "demo_no_dup",
        out_root,
        tmp_path / "models",
        device="cpu",
        expected_frames=4,
        vae_model=StubVAE(),
        face_parser=stub_fp,
        landmark_fn=lambda paths, _shift: ([(40, 50, 180, 210)] * len(paths), [cv2.imread(p) for p in paths]),
    )
    assert qc["status"] == "PASS"
    # Exactly 4 writes (once during extract_frames_to_dir), NOT 8!
    assert len(full_img_writes) == 4


@pytest.mark.asyncio
async def test_bake_routes_job_deadline_starts_after_lock_and_default_timeouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Queued bake jobs must not burn job_timeout_s while waiting for the single-concurrency lock."""
    import time as _time
    from server import bake_routes

    assert bake_routes.DEFAULT_STATE_TIMEOUT_S == 300.0
    assert bake_routes.DEFAULT_JOB_TIMEOUT_S == 1800.0

    monkeypatch.setenv("BAKE_STATE_TIMEOUT_S", "420")
    monkeypatch.setenv("BAKE_JOB_TIMEOUT_S", "2400")
    env_mgr = bake_routes.BakeJobManager(avatar_root=tmp_path / "env_av")
    assert env_mgr.state_timeout_s == 420.0
    assert env_mgr.job_timeout_s == 2400.0

    def slow_then_fast_runner(**kwargs):
        if kwargs["job_id"] == "job_blocker":
            _time.sleep(0.45)
        else:
            _time.sleep(0.02)
        return {"ok": True, "qc": {"status": "PASS"}, "warnings": []}

    mgr = bake_routes.BakeJobManager(
        avatar_root=tmp_path / "queue_av",
        models_dir=tmp_path / "models",
        state_timeout_s=5.0,
        job_timeout_s=0.30,
        vram_probe_fn=lambda: 12000,
        runner_fn=slow_then_fast_runner,
    )

    dummy_v = tmp_path / "dummy.mp4"
    dummy_v.write_bytes(b"mp4")

    rec_a = mgr.enqueue(
        job_id="job_blocker",
        avatar_key="av_a",
        engine="musetalk",
        states=[{"state_id": "idle", "avatar_id": "av_a_idle", "video_path": str(dummy_v), "status": "queued", "progress": 0}],
        work_dir=tmp_path / "work_a",
    )
    # Wait briefly so job_blocker definitely acquires self._lock first
    await asyncio.sleep(0.03)
    rec_b = mgr.enqueue(
        job_id="job_queued_second",
        avatar_key="av_b",
        engine="musetalk",
        states=[
            {"state_id": "idle", "avatar_id": "av_b_idle", "video_path": str(dummy_v), "status": "queued", "progress": 0},
            {"state_id": "nod", "avatar_id": "av_b_nod", "video_path": str(dummy_v), "status": "queued", "progress": 0},
        ],
        work_dir=tmp_path / "work_b",
    )

    assert rec_a.task is not None and rec_b.task is not None
    await asyncio.gather(rec_a.task, rec_b.task)

    assert rec_a.status == "ready"
    # job_queued_second waited ~0.42s (> job_timeout_s=0.30s) in queue, yet its actual runtime is ~0.04s -> must succeed!
    assert rec_b.status == "ready", f"Expected ready, got {rec_b.status}: {rec_b.error_code} {rec_b.error_message}"
    assert all(s["status"] == "ready" for s in rec_b.states)
