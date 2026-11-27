"""HTTP & WebSocket smoke tests for runtime/server.py."""

from __future__ import annotations

from fastapi.testclient import TestClient

from runtime.config import load_config
from runtime.providers.lipsync.livetalking import LiveTalkingOfferTimeout, LiveTalkingSessionGone
from runtime.providers.lipsync.mock import MockLipSyncSession
from runtime.server import create_app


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
        assert data["providers"]["tts"]["f5_tts"] is False
        assert data["providers"]["tts"]["qwen3_tts"] is False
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
        assert "emotion-controller.js" in idx.text
        assert "langSwitcher" in idx.text
        assert "langEnBtn" in idx.text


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

        assert demo_manifest["avatar_pack"] == "demo_9state"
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


