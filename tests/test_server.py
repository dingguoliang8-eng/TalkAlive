"""HTTP & WebSocket smoke tests for runtime/server.py."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from runtime.config import load_config
from runtime.providers.lipsync.livetalking import LiveTalkingOfferTimeout, LiveTalkingSessionGone
from runtime.providers.lipsync.mock import MockLipSyncSession
from runtime.server import create_app


@pytest.fixture(autouse=True)
def _isolate_server_test_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests in this module isolated from any live data/talkalive.db and shell env."""
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "talkalive_test.db"))
    for key in (
        "TALKALIVE_START_MODE",
        "TALKALIVE_CONFIG",
        "TALKALIVE_ADMIN_TOKEN",
        "ASR_PROVIDER",
        "ASR_ENABLED",
        "TTS_PROVIDER",
        "TTS_ENABLED",
        "LIPSYNC_BACKEND",
        "OPENAI_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
    ):
        monkeypatch.delenv(key, raising=False)


def _make_client() -> TestClient:
    cfg = load_config()
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    cfg.lipsync.backend = "mock"
    app = create_app(cfg)
    return TestClient(app)


def test_health_status_emotions_and_static_index():
    with _make_client() as client:
        h = client.get("/api/v1/health")
        assert h.status_code == 200
        assert h.json()["ok"] is True
        assert h.json()["backend"] == "mock"

        st = client.get("/api/v1/status")
        assert st.status_code == 200
        data = st.json()
        assert data["active"]["lipsync"] == "mock"
        assert data["active"]["asr"] == "off"
        assert data["providers"]["tts"]["f5_tts"] is True
        assert data["providers"]["tts"]["qwen3_tts"] is True
        assert "profile" in data

        em = client.get("/api/v1/emotions")
        assert em.status_code == 200
        emotions_payload = em.json()["emotions"]
        assert set(emotions_payload.keys()) == {"neutral", "welcome", "explain", "nod", "happy", "thinking"}
        total_variants = sum(len(v["variants"]) for v in emotions_payload.values())
        assert total_variants == 9

        idx = client.get("/")
        assert idx.status_code == 200
        assert "TalkAlive" in idx.text
        assert "stage-app.js" in idx.text
        assert "langSwitcher" in idx.text
        assert "langEnBtn" in idx.text

        stage_js = client.get("/stage-app.js")
        assert stage_js.status_code == 200
        assert "emotion-controller.js" in stage_js.text


def test_session_lifecycle_avatar_switch_and_interrupt():
    with _make_client() as client:
        r = client.post("/api/v1/session", json={"backend": "mock"})
        assert r.status_code == 200
        sess = r.json()
        sid = sess["session_id"]
        assert sess["backend"] == "mock"
        assert sess["avatar_id"] == "demo_idle"

        sw = client.post(
            f"/api/v1/session/{sid}/avatar",
            json={"avatar_id": "demo_happy", "immediate": False, "seq": 1},
        )
        assert sw.status_code == 200
        assert sw.json()["avatar_id"] == "demo_happy"

        # Invalid avatar rejected with 422
        bad = client.post(
            f"/api/v1/session/{sid}/avatar",
            json={"avatar_id": "nonexistent_avatar", "immediate": False},
        )
        assert bad.status_code == 422

        # Interrupt snaps back to idle immediately
        intr = client.post(f"/api/v1/session/{sid}/interrupt")
        assert intr.status_code == 200
        assert intr.json()["avatar_id"] == "demo_idle"

        # ASR disabled returns 409 cleanly
        asr_resp = client.post(
            "/api/v1/asr/transcribe",
            files={"file": ("test.pcm", b"\x00\x00" * 320, "application/octet-stream")},
        )
        assert asr_resp.status_code == 409


def test_websocket_rehearsal_and_interrupt():
    with _make_client() as client:
        sess = client.post("/api/v1/session", json={"backend": "mock"}).json()
        sid = sess["session_id"]

        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            ws.send_json({"type": "rehearsal", "turn_id": "rehearsal-1", "thinking_delay_ms": 20})
            seen_kinds: list[str] = []
            seen_emos: list[str] = []
            while True:
                msg = ws.receive_json()
                kind = msg.get("kind")
                seen_kinds.append(kind)
                if kind == "avatar.emotion":
                    seen_emos.append(msg["metadata"]["emo"])
                if kind == "completed":
                    break

            assert "welcome" in seen_emos
            assert "thinking" in seen_emos
            assert "happy" in seen_emos
            assert "tool.start" in seen_kinds
            assert "tool.end" in seen_kinds

            ws.send_json({"type": "interrupt", "turn_id": "rehearsal-1"})
            ack = ws.receive_json()
            assert ack["kind"] == "interrupted"
            assert ack["metadata"]["avatar_id"] == "demo_idle"


def test_bilingual_rehearsal_http_and_websocket():
    with _make_client() as client:
        # HTTP default zh
        zh_resp = client.post("/api/v1/demo/rehearsal")
        assert zh_resp.status_code == 200
        zh_body = zh_resp.json()
        assert zh_body["lang"] == "zh"
        zh_completed = [e for e in zh_body["events"] if e["kind"] == "completed"][0]
        assert "欢迎来到 TalkAlive" in zh_completed["text"]
        assert zh_completed["metadata"]["lang"] == "zh"

        # HTTP en
        en_resp = client.post("/api/v1/demo/rehearsal?lang=en")
        assert en_resp.status_code == 200
        en_body = en_resp.json()
        assert en_body["lang"] == "en"
        en_emos = [e["metadata"]["emo"] for e in en_body["events"] if e["kind"] == "avatar.emotion"]
        assert {"welcome", "explain", "thinking", "nod", "happy"}.issubset(set(en_emos))
        en_completed = [e for e in en_body["events"] if e["kind"] == "completed"][0]
        assert "Welcome to TalkAlive" in en_completed["text"]
        assert en_completed["metadata"]["lang"] == "en"

        # WebSocket en rehearsal + localized NO_LLM_KEY error
        sid = en_body["session_id"]
        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            ws.send_json({"type": "rehearsal", "turn_id": "reh-en-1", "thinking_delay_ms": 15, "lang": "en"})
            completed_ev = None
            while True:
                msg = ws.receive_json()
                if msg.get("kind") == "completed":
                    completed_ev = msg
                    break
            assert completed_ev is not None
            assert "Rehearsal complete" in completed_ev["text"]
            assert completed_ev["metadata"]["lang"] == "en"

            ws.send_json({"type": "chat", "turn_id": "chat-en-1", "text": "Hello", "lang": "en"})
            err_en = ws.receive_json()
            assert err_en["kind"] == "error"
            assert err_en["metadata"]["code"] == "NO_LLM_KEY"
            assert "No LLM API Key detected" in err_en["text"]


def test_offer_failure_classification_never_returns_empty_detail(monkeypatch):
    """D1 regression: cold-start preparation is retryable (503); negotiation failures are 502 with detail."""
    with _make_client() as client:
        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        state = client.app.state.runtime

        class PreparingProvider:
            async def open_session(self, *_args, **_kwargs):
                raise LiveTalkingOfferTimeout(85.0)

        monkeypatch.setattr(state.registries, "create_lipsync", lambda _name: PreparingProvider())
        preparing = client.post(f"/api/v1/session/{sid}/offer", json={"type": "offer", "sdp": "v=0"})
        assert preparing.status_code == 503
        assert "prepar" in preparing.json()["detail"].lower()
        assert preparing.headers.get("retry-after")

        class FailureProvider:
            async def open_session(self, *_args, **_kwargs):
                raise RuntimeError("")

        monkeypatch.setattr(state.registries, "create_lipsync", lambda _name: FailureProvider())
        failure = client.post(f"/api/v1/session/{sid}/offer", json={"type": "offer", "sdp": "v=0"})
        assert failure.status_code == 502
        assert failure.json()["detail"].strip()


def test_avatar_switch_after_worker_session_loss_degrades_to_mock(monkeypatch):
    """D2 regression: a recoverable worker session loss must not surface as HTTP 500."""
    with _make_client() as client:
        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        state = client.app.state.runtime
        rec = state.sessions[sid]

        async def gone(*_args, **_kwargs):
            raise LiveTalkingSessionGone("session not found")

        monkeypatch.setattr(rec.lipsync, "set_avatar", gone)

        resp = client.post(
            f"/api/v1/session/{sid}/avatar",
            json={"avatar_id": "demo_happy", "immediate": True, "seq": 1},
        )
        assert resp.status_code == 200
        assert resp.json()["degraded"] is True
        assert resp.json()["avatar_id"] == "demo_happy"
        assert isinstance(state.sessions[sid].lipsync, MockLipSyncSession)
        assert state.sessions[sid].lipsync.current_avatar_id == "demo_happy"


def test_default_chinese_voice_and_english_env_override(monkeypatch):
    monkeypatch.delenv("EDGE_TTS_VOICE", raising=False)
    cfg = load_config()
    assert cfg.tts.edge_tts.voice == "zh-CN-XiaoxiaoNeural"
    assert cfg.asr.openai_whisper.language == "zh"

    monkeypatch.setenv("EDGE_TTS_VOICE", "en-US-AriaNeural")
    cfg_en = load_config()
    assert cfg_en.tts.edge_tts.voice == "en-US-AriaNeural"


def test_demo_avatar_manifest_and_nine_mp4_assets_served():
    with _make_client() as client:
        st = client.get("/api/v1/status")
        assert st.status_code == 200
        demo_manifest = st.json()["demo_avatar"]

        assert demo_manifest["avatar_pack"] in {"demo_9state", "gflow_showroom_female_v2"}
        assert demo_manifest["fps"] == 25
        assert demo_manifest["frame_count"] == 100
        assert demo_manifest["resolution"] == [540, 960]
        assert demo_manifest["color"]["matrix"] == "bt709"
        assert demo_manifest["idle_source"] == "raw_dynamic"
        assert demo_manifest["emotion_slots"]["thinking"]["thinking_trigger_ms"] == 0
        assert len(demo_manifest["emotion_slots"]["explain"]["variants"]) == 4

        expected_states = {
            "idle",
            "welcome",
            "thinking",
            "explain_base",
            "explain_left",
            "explain_right",
            "explain",
            "happy",
            "nod",
        }
        states = demo_manifest["states"]
        assert set(states.keys()) == expected_states

        for state_name, entry in states.items():
            video_name = entry["video"]
            assert video_name == f"demo_{state_name}.mp4"
            assert entry["avatar_id"] == f"demo_{state_name}"
            assert entry["label_zh"] and entry["label_en"]
            assert "/" not in video_name and "\\" not in video_name

            resp = client.get(f"/assets/demo-avatar/{video_name}")
            assert resp.status_code == 200
            assert "video/mp4" in resp.headers.get("content-type", "")
            assert len(resp.content) > 100_000


def test_asr_transcribe_pcm_wav_and_empty_payload(monkeypatch):
    import io
    import wave

    from runtime.contracts import Transcript

    cfg = load_config()
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = True
    cfg.asr.provider = "openai_whisper"
    cfg.lipsync.backend = "mock"
    app = create_app(cfg)

    seen_formats = []

    class StubASR:
        async def transcribe(self, stream):
            total_bytes = 0
            async for chunk in stream:
                seen_formats.append((chunk.format.sample_rate, chunk.format.channels, chunk.format.sample_width))
                total_bytes += len(chunk.data)
            if total_bytes > 0:
                yield Transcript(text="你好 TalkAlive", is_final=True, language="zh")

    with TestClient(app) as client:
        monkeypatch.setattr(client.app.state.runtime.registries, "create_asr", lambda _name: StubASR())

        # 1. Raw 16kHz mono PCM
        pcm_resp = client.post(
            "/api/v1/asr/transcribe",
            files={"file": ("recording.pcm", b"\x00\x01" * 320, "application/octet-stream")},
        )
        assert pcm_resp.status_code == 200
        assert pcm_resp.json() == {"ok": True, "text": "你好 TalkAlive"}

        # 2. WAV container payload
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00\x02" * 320)
        wav_resp = client.post(
            "/api/v1/asr/transcribe",
            files={"file": ("recording.wav", buf.getvalue(), "audio/wav")},
        )
        assert wav_resp.status_code == 200
        assert wav_resp.json() == {"ok": True, "text": "你好 TalkAlive"}
        assert seen_formats == [(16000, 1, 2), (16000, 1, 2)]

        # 3. Empty payload rejected with 422
        empty_resp = client.post(
            "/api/v1/asr/transcribe",
            files={"file": ("empty.pcm", b"", "application/octet-stream")},
        )
        assert empty_resp.status_code == 422

        # 4. Malformed WAV (framerate=0) rejected with 422 instead of 500
        import struct

        bad_wav = (
            b"RIFF"
            + struct.pack("<I", 36 + 4)
            + b"WAVE"
            + b"fmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, 0, 0, 2, 16)
            + b"data"
            + struct.pack("<I", 4)
            + b"\x00\x00\x00\x00"
        )
        bad_wav_resp = client.post(
            "/api/v1/asr/transcribe",
            files={"file": ("zero_rate.wav", bad_wav, "audio/wav")},
        )
        assert bad_wav_resp.status_code == 422

        # 5. Oversized payload (>16 MiB) rejected with 413
        oversized_resp = client.post(
            "/api/v1/asr/transcribe",
            files={"file": ("huge.pcm", b"\x00" * (16 * 1024 * 1024 + 1), "application/octet-stream")},
        )
        assert oversized_resp.status_code == 413


def test_web_ui_mic_button_wired_to_mediarecorder_and_asr():
    with _make_client() as client:
        idx = client.get("/")
        assert idx.status_code == 200
        assert "stage-app.js" in idx.text
        js_resp = client.get("/stage-app.js")
        assert js_resp.status_code == 200
        js = js_resp.text
        assert "toggleMicRecording" in js and "micBtn" in js
        assert "new MediaRecorder(" in js
        assert "/api/v1/asr/transcribe" in js
        assert "els.chatInput.value = text;" in js
        assert "sendChat(els.chatInput.value);" in js
        assert "录音中" in js and "Recording" in js
        assert "转写中" in js and "Transcribing" in js
        assert "asrPermissionDenied" in js
        assert "asrDecodeFailed" in js
        assert "return blob;" not in js


def test_p0_3_offer_resolves_avatar_against_worker_list_and_fallback(monkeypatch):
    """P0-3: GPU /offer aligns requested avatar with Worker /api/avatars and server.default_avatar."""
    with _make_client() as client:
        state = client.app.state.runtime
        state.config.lipsync.backend = "musetalk-1.5"
        sid = client.post("/api/v1/session", json={"backend": "musetalk-1.5"}).json()["session_id"]

        seen_calls: list[dict] = []

        class StubWorkerProvider:
            def __init__(self, avatars: list[str], fail_first_unsupported: bool = False):
                self._avatars = avatars
                self._fail_first = fail_first_unsupported

            async def list_avatars(self) -> list[str]:
                return list(self._avatars)

            async def open_session(self, avatar_id: str, **kwargs):
                seen_calls.append({"avatar_id": avatar_id, "avatar_ids": kwargs.get("avatar_ids")})
                if self._fail_first:
                    self._fail_first = False
                    raise RuntimeError("LiveTalking /offer returned code=-1: Unsupported or incomplete avatar: demo_idle")
                return type(
                    "FakeSess",
                    (),
                    {
                        "answer_sdp": "v=0-answer",
                        "pcm_version": 1,
                        "current_avatar_id": avatar_id,
                        "close": lambda self: __import__("asyncio").sleep(0),
                    },
                )()

        # Case 1: server.default_avatar not in Worker list -> fallback to first item
        state.config.server.default_avatar = "female"
        monkeypatch.setattr(
            state.registries,
            "create_lipsync",
            lambda _name: StubWorkerProvider(["boss_idle_r3a", "boss_happy_r3a"]),
        )
        r1 = client.post(f"/api/v1/session/{sid}/offer", json={"type": "offer", "sdp": "v=0"})
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        assert b1["avatar_id"] == "boss_idle_r3a"
        assert b1["requested_avatar"] == "demo_idle"
        assert b1["resolved_avatar"] == "boss_idle_r3a"
        assert seen_calls[-1]["avatar_id"] == "boss_idle_r3a"
        assert seen_calls[-1]["avatar_ids"] == ["boss_idle_r3a"]

        # Case 2: server.default_avatar IS in Worker list -> prefer server.default_avatar
        state.config.server.default_avatar = "boss_happy_r3a"
        r2 = client.post(f"/api/v1/session/{sid}/offer", json={"type": "offer", "sdp": "v=0"})
        assert r2.status_code == 200, r2.text
        assert r2.json()["resolved_avatar"] == "boss_happy_r3a"
        assert r2.json()["avatar_id"] == "boss_happy_r3a"

        # Case 3: Worker returns zero available avatars -> clear 502 error
        monkeypatch.setattr(state.registries, "create_lipsync", lambda _name: StubWorkerProvider([]))
        r3 = client.post(f"/api/v1/session/{sid}/offer", json={"type": "offer", "sdp": "v=0"})
        assert r3.status_code == 502
        assert "no available avatars" in r3.json()["detail"].lower()


def test_p2_10_runtime_reprobes_worker_health_after_cooldown(monkeypatch):
    """P2-10: Runtime started before Worker auto-recovers to gpu mode after short cooldown."""
    import runtime.server as server_mod

    probe_calls = 0
    worker_up = False
    now_ts = [100.0]

    def fake_probe(url: str, timeout_s: float = 1.0):
        nonlocal probe_calls
        probe_calls += 1
        if worker_up:
            return {"reachable": True, "url": url, "status_code": 200, "model": "musetalk", "active_sessions": 0, "error": ""}
        return {"reachable": False, "url": url, "status_code": 0, "model": "", "active_sessions": 0, "error": "refused"}

    monkeypatch.setattr(server_mod, "detect_nvidia_gpu", lambda timeout_s=2.0: {"available": True, "name": "RTX 4090", "reason": ""})
    monkeypatch.setattr(server_mod, "probe_worker_health", fake_probe)
    monkeypatch.setattr(server_mod.time, "monotonic", lambda: now_ts[0])

    cfg = load_config()
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    cfg.lipsync.backend = "auto"

    with TestClient(create_app(cfg)) as client:
        assert probe_calls == 1
        s0 = client.get("/api/v1/status").json()
        assert s0["runtime_mode"]["mode"] == "mock"
        assert probe_calls == 1  # Inside cooldown window

        # Worker comes up; inside 5s cooldown it still does not spam /health
        worker_up = True
        now_ts[0] = 102.0
        s1 = client.get("/api/v1/status").json()
        assert s1["runtime_mode"]["mode"] == "mock"
        assert probe_calls == 1

        # After 5s cooldown -> re-probes and transitions cleanly to gpu mode
        now_ts[0] = 106.0
        s2 = client.get("/api/v1/status").json()
        assert probe_calls == 2
        assert s2["runtime_mode"]["mode"] == "gpu"
        assert s2["active"]["lipsync"] == "musetalk"


def test_avatar_switch_skips_unavailable_worker_avatar_without_500(monkeypatch):
    """After /offer binds resolved_avatar, unavailable demo_* switches must return 200 skipped, never 500."""
    with _make_client() as client:
        state = client.app.state.runtime
        state.config.lipsync.backend = "musetalk-1.5"
        sid = client.post("/api/v1/session", json={"backend": "musetalk-1.5"}).json()["session_id"]

        worker_set_calls: list[str] = []

        class StubWorkerSession:
            def __init__(self, avatar_id: str, worker_avatars: list[str]):
                self.session_id = sid
                self.backend = "musetalk-1.5"
                self.answer_sdp = "v=0-answer"
                self.pcm_version = 1
                self.current_avatar_id = avatar_id
                self._worker_avatars = list(worker_avatars)
                self.available_avatars = list(worker_avatars)
                self.fail_unsupported = False

            async def list_avatars(self) -> list[str]:
                return list(self._worker_avatars)

            async def set_avatar(self, avatar_id: str, *, immediate: bool = False, seq: int | None = None) -> None:
                worker_set_calls.append(avatar_id)
                if self.fail_unsupported:
                    raise RuntimeError(f"LiveTalking /set_avatar returned code=-1: Unsupported or incomplete avatar: {avatar_id}")
                self.current_avatar_id = avatar_id

            async def close(self) -> None:
                return None

        class StubWorkerProvider:
            def __init__(self, avatars: list[str]):
                self._avatars = list(avatars)

            async def list_avatars(self) -> list[str]:
                return list(self._avatars)

            async def open_session(self, avatar_id: str, **kwargs):
                return StubWorkerSession(avatar_id, self._avatars)

        state.config.server.default_avatar = "female"
        monkeypatch.setattr(
            state.registries,
            "create_lipsync",
            lambda _name: StubWorkerProvider(["boss_idle_r3a", "boss_happy_r3a"]),
        )
        offer_resp = client.post(f"/api/v1/session/{sid}/offer", json={"type": "offer", "sdp": "v=0"})
        assert offer_resp.status_code == 200
        assert offer_resp.json()["resolved_avatar"] == "boss_idle_r3a"

        # 1. demo_explain_base is valid in emotion profile but missing on Worker -> 200 no-op skipped
        r1 = client.post(
            f"/api/v1/session/{sid}/avatar",
            json={"avatar_id": "demo_explain_base", "immediate": False, "seq": 1},
        )
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        assert b1["ok"] is True
        assert b1["skipped"] is True
        assert b1["requested_avatar"] == "demo_explain_base"
        assert b1["resolved_avatar"] == "boss_idle_r3a"
        assert b1["avatar_id"] == "boss_idle_r3a"
        assert b1["reason"]
        assert worker_set_calls == []

        # 2. If resolved_avatar differs from current_avatar_id, fall back to resolved_avatar on Worker
        rec = state.sessions[sid]
        rec.resolved_avatar = "boss_happy_r3a"
        r2 = client.post(
            f"/api/v1/session/{sid}/avatar",
            json={"avatar_id": "demo_nod", "immediate": False, "seq": 2},
        )
        assert r2.status_code == 200, r2.text
        b2 = r2.json()
        assert b2["skipped"] is True
        assert b2["requested_avatar"] == "demo_nod"
        assert b2["resolved_avatar"] == "boss_happy_r3a"
        assert b2["avatar_id"] == "boss_happy_r3a"
        assert worker_set_calls == ["boss_happy_r3a"]

        # 3. Concurrent asset removal: cache contains demo_idle, Worker rejects with Unsupported or incomplete avatar
        rec.worker_avatars = ["demo_idle", "boss_idle_r3a"]
        rec.lipsync._worker_avatars = ["boss_idle_r3a"]
        rec.lipsync.available_avatars = ["demo_idle", "boss_idle_r3a"]
        rec.lipsync.fail_unsupported = True
        rec.resolved_avatar = "boss_idle_r3a"
        r3 = client.post(
            f"/api/v1/session/{sid}/avatar",
            json={"avatar_id": "demo_idle", "immediate": True, "seq": 3},
        )
        assert r3.status_code == 200, r3.text
        b3 = r3.json()
        assert b3["skipped"] is True
        assert b3["requested_avatar"] == "demo_idle"
        assert b3["resolved_avatar"] == "boss_idle_r3a"
        assert b3["reason"] == "worker_unsupported_avatar"


def test_default_system_prompt_requires_get_current_time_tool():
    from runtime.config import load_config
    from runtime.db.store import DEFAULT_SYSTEM_PROMPT

    assert "get_current_time" in DEFAULT_SYSTEM_PROMPT
    assert "时间" in DEFAULT_SYSTEM_PROMPT
    assert "猜测" in DEFAULT_SYSTEM_PROMPT

    cfg = load_config()
    assert "get_current_time" in cfg.llm.openai_compat.system_prompt


def test_gzip_compression_and_cache_control_headers():
    with _make_client() as client:
        js_v = client.get("/admin/static/app.js?v=24", headers={"Accept-Encoding": "gzip"})
        assert js_v.status_code == 200
        assert js_v.headers.get("content-encoding") == "gzip"
        assert js_v.headers.get("cache-control") == "public, max-age=86400"

        js_plain = client.get("/admin/static/app.js", headers={"Accept-Encoding": "gzip"})
        assert js_plain.status_code == 200
        assert js_plain.headers.get("content-encoding") == "gzip"
        assert js_plain.headers.get("cache-control") == "public, max-age=3600"

        poster_v = client.get("/admin/posters/demo_idle.jpg?v=24")
        assert poster_v.status_code == 200
        assert poster_v.headers.get("cache-control") == "public, max-age=86400"

        poster_plain = client.get("/admin/posters/demo_idle.jpg")
        assert poster_plain.status_code == 200
        assert poster_plain.headers.get("cache-control") == "public, max-age=3600"

        css_v = client.get("/test-page.css?v=24", headers={"Accept-Encoding": "gzip"})
        assert css_v.status_code == 200
        assert css_v.headers.get("content-encoding") == "gzip"
        assert css_v.headers.get("cache-control") == "public, max-age=86400"

        css_plain = client.get("/test-page.css")
        assert css_plain.status_code == 200
        assert css_plain.headers.get("cache-control") == "public, max-age=3600"

        mp4 = client.get("/assets/demo-avatar/demo_idle.mp4")
        assert mp4.status_code == 200
        assert mp4.headers.get("cache-control") == "public, max-age=3600"

        for no_cache_path in ("/", "/admin", "/admin/", "/api/v1/health"):
            resp = client.get(no_cache_path, headers={"Accept-Encoding": "gzip"})
            assert resp.status_code == 200, no_cache_path
            assert resp.headers.get("cache-control") == "no-cache", no_cache_path

        missing = client.get("/admin/static/does-not-exist.js?v=24")
        assert missing.status_code == 404
        assert "max-age=86400" not in missing.headers.get("cache-control", "")


def test_start_mode_cpu_and_gpu_defaults_and_ollama_seeds(monkeypatch):
    from runtime.db.store import BUILTIN_MODEL_CONFIG_SEEDS
    from runtime.providers.llm.openai_compat import OpenAICompatLLM

    for key in (
        "TALKALIVE_CONFIG",
        "TALKALIVE_START_MODE",
        "ASR_PROVIDER",
        "ASR_ENABLED",
        "TTS_PROVIDER",
        "TTS_ENABLED",
        "LIPSYNC_BACKEND",
        "LIVETALKING_URL",
        "SENSEVOICE_URL",
        "SENSEVOICE_LANG",
        "OLLAMA_BASE_URL",
        "OPENAI_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "KNOWLEDGE_ENABLED",
        "TOOLS_ENABLED",
    ):
        monkeypatch.delenv(key, raising=False)

    # Default CPU mode
    cpu_cfg = load_config()
    assert cpu_cfg.lipsync.backend == "mock"
    assert cpu_cfg.active_asr_provider == "off"
    assert cpu_cfg.active_tts_provider == "edge_tts"
    assert cpu_cfg.tts.edge_tts.voice == "zh-CN-XiaoxiaoNeural"
    assert cpu_cfg.active_knowledge_provider == "local_docs"
    assert cpu_cfg.tools.enabled is True
    assert cpu_cfg.tools.builtins.get_current_time.enabled is True
    assert cpu_cfg.llm.openai_compat.api_key == ""

    # Explicit GPU mode (all open-source zero-key stack)
    monkeypatch.setenv("TALKALIVE_START_MODE", "gpu")
    gpu_cfg = load_config()
    assert gpu_cfg.active_asr_provider == "sensevoice_local"
    assert gpu_cfg.asr.enabled is True
    assert gpu_cfg.asr.sensevoice_local.url == "http://127.0.0.1:50000/api/v1/asr"
    assert gpu_cfg.asr.sensevoice_local.lang == "auto"
    assert gpu_cfg.llm.provider == "openai_compat"
    assert gpu_cfg.llm.openai_compat.base_url == "http://127.0.0.1:11434/v1"
    assert gpu_cfg.llm.openai_compat.api_key == "ollama"
    assert gpu_cfg.llm.openai_compat.model == "qwen3.5:4b"
    assert gpu_cfg.llm.openai_compat.temperature == 0.7
    assert gpu_cfg.llm.openai_compat.timeout_s == 60.0
    assert gpu_cfg.llm.openai_compat.max_tokens == 512
    assert gpu_cfg.llm.openai_compat.thinking_mode == "off"
    assert gpu_cfg.llm.openai_compat.thinking_dialect == "openai_effort"
    assert gpu_cfg.active_tts_provider == "edge_tts"
    assert gpu_cfg.tts.edge_tts.voice == "zh-CN-XiaoxiaoNeural"
    assert gpu_cfg.tts.edge_tts.rate == "+0%"
    assert gpu_cfg.lipsync.backend == "musetalk-1.5"
    assert gpu_cfg.lipsync.livetalking.base_url == "http://127.0.0.1:8010"
    assert gpu_cfg.lipsync.livetalking.pcm_v1_enabled is True
    assert gpu_cfg.active_knowledge_provider == "local_docs"
    assert gpu_cfg.knowledge.local_docs.docs_dir == "examples/knowledge"
    assert gpu_cfg.knowledge.local_docs.top_k == 3
    assert gpu_cfg.tools.enabled is True
    assert gpu_cfg.tools.builtins.get_current_time.enabled is True

    # Seed & preset alignment
    ollama_seed = next(s for s in BUILTIN_MODEL_CONFIG_SEEDS if s["id"] == "mc_seed_llm_ollama")
    assert ollama_seed["params"]["model"] == "qwen3.5:4b"
    assert ollama_seed["params"]["thinking_mode"] == "off"
    assert ollama_seed["params"]["thinking_dialect"] == "openai_effort"

    ollama_preset = next(p for p in OpenAICompatLLM.presets if p["id"] == "ollama")
    assert ollama_preset["model"] == "qwen3.5:4b"
    assert ollama_preset["thinking_dialect"] == "openai_effort"


def test_priority_env_gt_db_default_gt_start_mode_baseline(tmp_path, monkeypatch):
    import runtime.server as server_mod

    db_path = tmp_path / "priority.db"
    for key in (
        "TALKALIVE_CONFIG",
        "TALKALIVE_START_MODE",
        "TALKALIVE_ADMIN_TOKEN",
        "ASR_PROVIDER",
        "ASR_ENABLED",
        "TTS_PROVIDER",
        "TTS_ENABLED",
        "LIPSYNC_BACKEND",
        "OPENAI_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "KNOWLEDGE_ENABLED",
        "TOOLS_ENABLED",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(db_path))
    monkeypatch.setattr(server_mod, "detect_nvidia_gpu", lambda timeout_s=2.0: {"available": False, "name": "", "reason": "no nvidia-smi"})
    monkeypatch.setattr(
        server_mod,
        "probe_worker_health",
        lambda url, timeout_s=1.0: {"reachable": False, "url": url, "status_code": 0, "model": "", "active_sessions": 0, "error": "refused"},
    )

    # User persists custom defaults in SQLite
    with TestClient(create_app(load_config())) as client:
        assert client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "llm",
                "provider_id": "openai_compat",
                "name": "Custom Local LLM",
                "mode": "local",
                "params": {"base_url": "http://127.0.0.1:18080/v1", "model": "my-custom-llm"},
                "is_enabled": True,
                "is_default": True,
            },
        ).status_code == 201
        assert client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "asr",
                "provider_id": "off",
                "name": "Custom ASR Off",
                "mode": "local",
                "params": {},
                "is_enabled": True,
                "is_default": True,
            },
        ).status_code == 201
        assert client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "tts",
                "provider_id": "off",
                "name": "Custom TTS Off",
                "mode": "local",
                "params": {},
                "is_enabled": True,
                "is_default": True,
            },
        ).status_code == 201
        assert client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "lipsync",
                "provider_id": "mock",
                "name": "Custom LipSync Mock",
                "mode": "local",
                "params": {},
                "is_enabled": True,
                "is_default": True,
            },
        ).status_code == 201

    # Restart in GPU mode without explicit slot env vars -> DB defaults win over GPU baseline
    monkeypatch.setenv("TALKALIVE_START_MODE", "gpu")
    with TestClient(create_app(load_config())) as client_gpu:
        st = client_gpu.app.state.runtime
        assert st.llm.model == "my-custom-llm"
        assert st.llm.base_url == "http://127.0.0.1:18080/v1"
        assert st.config.active_asr_provider == "off"
        assert st.config.active_tts_provider == "off"
        assert st.config.lipsync.backend == "mock"
        assert st.runtime_mode["mode"] == "mock"

    # Restart in CPU mode without explicit slot env vars -> DB defaults win over CPU baseline
    monkeypatch.setenv("TALKALIVE_START_MODE", "cpu")
    with TestClient(create_app(load_config())) as client_cpu:
        st = client_cpu.app.state.runtime
        assert st.llm.model == "my-custom-llm"
        assert st.config.active_asr_provider == "off"
        assert st.config.active_tts_provider == "off"
        assert st.config.lipsync.backend == "mock"

    # Restart with explicit terminal env vars -> ENV wins over BOTH DB default and baseline
    monkeypatch.setenv("TALKALIVE_START_MODE", "cpu")
    monkeypatch.setenv("ASR_PROVIDER", "sensevoice_local")
    monkeypatch.setenv("TTS_PROVIDER", "edge_tts")
    monkeypatch.setenv("LIPSYNC_BACKEND", "musetalk-1.5")
    monkeypatch.setenv("OPENAI_MODEL", "env-override-model")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:19999/v1")
    with TestClient(create_app(load_config())) as client_env:
        st = client_env.app.state.runtime
        assert st.llm.model == "env-override-model"
        assert st.llm.base_url == "http://127.0.0.1:19999/v1"
        assert st.config.active_asr_provider == "sensevoice_local"
        assert st.config.active_tts_provider == "edge_tts"
        assert st.config.lipsync.backend == "musetalk-1.5"
        eff = client_env.get("/api/v1/admin/model-configs").json()["effective_runtime_slots"]
        assert eff["llm"]["source"] == "env"
        assert eff["asr"]["source"] == "env"
        assert eff["tts"]["source"] == "env"
        assert eff["lipsync"]["source"] == "env"


def test_gpu_mode_without_nvidia_smi_honors_reachable_worker_and_falls_back_when_offline(tmp_path, monkeypatch):
    import runtime.server as server_mod

    for key in (
        "TALKALIVE_CONFIG",
        "TALKALIVE_ADMIN_TOKEN",
        "ASR_PROVIDER",
        "TTS_PROVIDER",
        "LIPSYNC_BACKEND",
        "OPENAI_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "mps.db"))
    monkeypatch.setenv("TALKALIVE_START_MODE", "gpu")
    monkeypatch.setattr(server_mod, "detect_nvidia_gpu", lambda timeout_s=2.0: {"available": False, "name": "", "reason": "nvidia-smi not found"})

    # Reachable MPS / remote worker -> mode == gpu even without nvidia-smi
    monkeypatch.setattr(
        server_mod,
        "probe_worker_health",
        lambda url, timeout_s=1.0: {"reachable": True, "url": url, "status_code": 200, "model": "musetalk-1.5", "active_sessions": 0, "error": ""},
    )
    with TestClient(create_app(load_config())) as client_on:
        st_json = client_on.get("/api/v1/status").json()
        assert st_json["runtime_mode"]["mode"] == "gpu"
        assert st_json["active"]["lipsync"] == "musetalk-1.5"
        assert "accelerator" in st_json

    # Offline worker -> honest fallback to mock
    monkeypatch.setattr(
        server_mod,
        "probe_worker_health",
        lambda url, timeout_s=1.0: {"reachable": False, "url": url, "status_code": 0, "model": "", "active_sessions": 0, "error": "connection refused"},
    )
    with TestClient(create_app(load_config())) as client_off:
        st_json = client_off.get("/api/v1/status").json()
        assert st_json["runtime_mode"]["mode"] == "mock"
        assert st_json["active"]["lipsync"] == "mock"


def test_websocket_ping_returns_pong_and_touches_session():
    with _make_client() as client:
        sess = client.post("/api/v1/session", json={"backend": "mock"}).json()
        sid = sess["session_id"]
        state = client.app.state.runtime
        rec = state.sessions[sid]

        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            rec.last_active_ts -= 5.0
            before_ts = rec.last_active_ts
            client_ts = 1700000000123
            ws.send_json({"type": "ping", "ts": client_ts})
            # Queue an interrupt right after ping so missing ping handling fails fast instead of blocking
            ws.send_json({"type": "interrupt", "turn_id": "t-ping-check"})
            pong = ws.receive_json()
            assert pong == {"kind": "pong", "metadata": {"ts": client_ts}}
            assert rec.last_active_ts > before_ts

            ack = ws.receive_json()
            assert ack["kind"] == "interrupted"
