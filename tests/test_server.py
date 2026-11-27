"""HTTP & WebSocket smoke tests for runtime/server.py."""

from __future__ import annotations

from fastapi.testclient import TestClient

from runtime.config import load_config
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
