"""TDD tests for TalkAlive v1.1 Sprint A: REST /speak (Mock anti-double-TTS + queue) and 3-Tool MCP Server."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from runtime.admin.security import ADMIN_TOKEN_HEADER_NAME
from runtime.config import load_config
from runtime.contracts import AudioChunk, PCMFormat
from runtime.providers.lipsync.base import BaseLipSyncSession
from runtime.server import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_cfg(tmp_path: Path, *, admin_token: str = ""):
    cfg = load_config(REPO_ROOT / "config" / "talkalive.example.yaml")
    cfg.server.host = "127.0.0.1"
    cfg.admin.admin_token = admin_token
    cfg.admin.db_path = str(tmp_path / "studio.db")
    cfg.lipsync.backend = "mock"
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    return cfg


class _FakeCountingTTS:
    def __init__(self, counter: dict[str, int]) -> None:
        self._counter = counter

    async def synthesize(self, text: str, voice: str = ""):
        self._counter["tts_calls"] += 1
        yield AudioChunk(data=b"\x01\x00" * 320, format=PCMFormat(16000, 1, 2), seq=0, final=True)


class _FakeGPULipSyncSession(BaseLipSyncSession):
    def __init__(self, session_id: str, avatar_id: str) -> None:
        self.session_id = session_id
        self.backend = "musetalk-1.5"
        self.current_avatar_id = avatar_id
        self.pushed_samples = 0
        self.cancelled_count = 0
        self.closed = False
        self.avatar_history = [avatar_id]

    async def push_pcm(self, frame: AudioChunk) -> None:
        self.pushed_samples += frame.sample_count

    async def set_avatar(self, avatar_id: str, *, immediate: bool = False, seq: int | None = None) -> None:
        self.current_avatar_id = avatar_id
        self.avatar_history.append(avatar_id)

    async def cancel(self) -> None:
        self.cancelled_count += 1

    async def close(self) -> None:
        self.closed = True


def test_speak_mock_echo_skips_backend_tts_and_llm_while_gpu_uses_single_tts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app(_make_cfg(tmp_path))
    counter = {"tts_calls": 0, "llm_calls": 0}

    with TestClient(app) as client:
        state = app.state.runtime
        monkeypatch.setattr(
            state,
            "_resolve_tts_factory_for_role",
            lambda _role: (lambda: _FakeCountingTTS(counter), "fake-voice"),
        )
        orig_stream = state.llm.stream

        async def _fail_llm(*args: Any, **kwargs: Any):
            counter["llm_calls"] += 1
            async for x in orig_stream(*args, **kwargs):
                yield x

        monkeypatch.setattr(state.llm, "stream", _fail_llm)

        # 1. Mock session echo: 0 LLM calls, 0 backend TTS calls
        sess = client.post("/api/v1/session", json={"backend": "mock"}).json()
        sid = sess["session_id"]

        # Invalid emotion rejected with 422
        bad_emo = client.post(
            f"/api/v1/session/{sid}/speak",
            json={"text": "hello", "mode": "echo", "emo": "nonexistent_emotion_xyz"},
        )
        assert bad_emo.status_code == 422
        assert bad_emo.json()["code"] == "INVALID_EMOTION"

        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            r = client.post(
                f"/api/v1/session/{sid}/speak",
                json={"text": "**欢迎**来到 TalkAlive！", "mode": "echo", "emo": "happy"},
            )
            assert r.status_code == 202, r.text
            body = r.json()
            assert body["ok"] is True
            assert body["mode"] == "echo"
            assert body["emo"] == "happy"

            events = [ws.receive_json(), ws.receive_json(), ws.receive_json()]
            kinds = [e["kind"] for e in events]
            assert kinds == ["avatar.emotion", "delta", "completed"]
            assert events[0]["metadata"]["emo"] == "happy"
            assert events[0]["metadata"]["source"] == "echo"
            assert "**" not in events[1]["text"]
            assert events[2]["metadata"]["source"] == "echo"
            assert events[2]["metadata"]["audio_played_by"] == "client_preview"

        assert counter["llm_calls"] == 0
        assert counter["tts_calls"] == 0

        # 2. GPU session echo: synthesizes TTS exactly ONCE and pushes PCM to lipsync
        rec = state.sessions[sid]
        gpu_ls = _FakeGPULipSyncSession(sid, rec.lipsync.current_avatar_id)
        rec.lipsync = gpu_ls

        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            r_gpu = client.post(
                f"/api/v1/session/{sid}/speak",
                json={"text": "正在通过 GPU 通道播报。", "mode": "echo", "emo": "explain"},
            )
            assert r_gpu.status_code == 202
            events_gpu = [ws.receive_json(), ws.receive_json(), ws.receive_json()]
            assert [e["kind"] for e in events_gpu] == ["avatar.emotion", "delta", "completed"]
            assert events_gpu[2]["metadata"]["source"] == "echo"
            assert events_gpu[2]["metadata"]["audio_played_by"] == "webrtc"

        assert counter["llm_calls"] == 0
        assert counter["tts_calls"] == 1
        assert gpu_ls.pushed_samples == 320


def test_speak_queue_backpressure_and_interrupt(tmp_path: Path) -> None:
    app = create_app(_make_cfg(tmp_path))
    with TestClient(app) as client:
        state = app.state.runtime
        state.speak_max_queue = 2
        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        rec = state.sessions[sid]

        # Pre-fill speak queue directly to deterministically test 429 without flakiness
        from runtime.api_v1_ext import ensure_session_speak_queue

        q = ensure_session_speak_queue(rec)
        q.append({"turn_id": "t1", "text": "one", "mode": "echo", "emo": "explain", "lang": "zh"})
        q.append({"turn_id": "t2", "text": "two", "mode": "echo", "emo": "explain", "lang": "zh"})

        full = client.post(f"/api/v1/session/{sid}/speak", json={"text": "three", "mode": "echo"})
        assert full.status_code == 429
        assert full.json()["code"] == "SPEAK_QUEUE_FULL"
        assert full.headers.get("retry-after") == "2"

        # interrupt=True clears pending queue and succeeds with 202
        inter = client.post(
            f"/api/v1/session/{sid}/speak",
            json={"text": "urgent", "mode": "echo", "interrupt": True},
        )
        assert inter.status_code == 202


def test_p1_rest_and_ws_interrupt_clear_speak_queue_and_worker(tmp_path: Path) -> None:
    app = create_app(_make_cfg(tmp_path))
    with TestClient(app) as client:
        state = app.state.runtime
        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        rec = state.sessions[sid]
        from runtime.api_v1_ext import ensure_session_speak_queue

        # 1. REST POST /api/v1/session/{id}/interrupt MUST clear pending speak_queue
        q = ensure_session_speak_queue(rec)
        q.append({"turn_id": "t1", "text": "queued 1", "mode": "echo", "emo": "explain", "lang": "zh"})
        q.append({"turn_id": "t2", "text": "queued 2", "mode": "echo", "emo": "explain", "lang": "zh"})
        assert len(q) == 2

        r_int = client.post(f"/api/v1/session/{sid}/interrupt")
        assert r_int.status_code == 200
        assert len(q) == 0
        assert rec.speak_worker_task is None

        # 2. WS {"type": "interrupt"} MUST also clear pending speak_queue
        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            q.append({"turn_id": "t3", "text": "queued 3", "mode": "echo", "emo": "explain", "lang": "zh"})
            q.append({"turn_id": "t4", "text": "queued 4", "mode": "echo", "emo": "explain", "lang": "zh"})
            assert len(q) == 2
            ws.send_json({"type": "interrupt"})
            ev = ws.receive_json()
            assert ev["kind"] == "interrupted"
            assert len(q) == 0
            assert rec.speak_worker_task is None


def test_mcp_http_disabled_by_default_and_3_tools_with_origin_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TALKALIVE_MCP_ENABLED", raising=False)
    monkeypatch.delenv("TALKALIVE_MCP_TOKEN", raising=False)
    app_off = create_app(_make_cfg(tmp_path / "off"))
    with TestClient(app_off) as client:
        r_off = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert r_off.status_code == 404

    monkeypatch.setenv("TALKALIVE_MCP_ENABLED", "1")
    app_on = create_app(_make_cfg(tmp_path / "on"))
    with TestClient(app_on) as client:
        # Cross-origin request MUST be rejected with 403 EVEN on loopback auth_mode="none"
        for bad_origin in ("https://evil.example.com", "null"):
            r_x = client.post(
                "/mcp",
                headers={"Origin": bad_origin},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert r_x.status_code == 403, f"Origin={bad_origin} got {r_x.status_code}"
            assert r_x.json()["code"] == "CROSS_ORIGIN_FORBIDDEN"

        # tools/list exposes STRICTLY 3 tools: speak, set_emotion, interrupt
        r_list = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert r_list.status_code == 200, r_list.text
        tools = r_list.json()["result"]["tools"]
        assert {t["name"] for t in tools} == {"speak", "set_emotion", "interrupt"}
        assert len(tools) == 3

        # 0 active sessions -> NO_ACTIVE_SESSION
        r_no_sess = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "interrupt", "arguments": {}}},
        )
        assert r_no_sess.status_code == 200
        res0 = r_no_sess.json()["result"]
        assert res0["isError"] is True
        assert "NO_ACTIVE_SESSION" in res0["content"][0]["text"]

        # 1 active session -> auto-selects and executes speak, set_emotion, interrupt
        s1 = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        r_emo = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "set_emotion", "arguments": {"emo": "happy"}},
            },
        )
        assert r_emo.status_code == 200
        assert r_emo.json()["result"]["isError"] is False

        r_sp = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "speak", "arguments": {"text": "MCP 你好", "mode": "echo"}},
            },
        )
        assert r_sp.status_code == 200
        assert r_sp.json()["result"]["isError"] is False

        r_int = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "interrupt", "arguments": {}}},
        )
        assert r_int.status_code == 200
        assert r_int.json()["result"]["isError"] is False

        # >1 active sessions without session_id -> AMBIGUOUS_SESSION
        s2 = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        r_amb = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "interrupt", "arguments": {}}},
        )
        assert r_amb.status_code == 200
        amb_text = r_amb.json()["result"]["content"][0]["text"]
        assert r_amb.json()["result"]["isError"] is True
        assert "AMBIGUOUS_SESSION" in amb_text
        assert s1 in amb_text and s2 in amb_text


def test_mcp_http_requires_token_when_admin_or_mcp_token_configured(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TALKALIVE_MCP_ENABLED", "1")
    monkeypatch.setenv("TALKALIVE_MCP_TOKEN", "mcp-secret-token-123")
    app = create_app(_make_cfg(tmp_path, admin_token="admin-secret-456"))
    with TestClient(app) as client:
        assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
        ok_mcp = client.post(
            "/mcp",
            headers={"Authorization": "Bearer mcp-secret-token-123"},
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        )
        assert ok_mcp.status_code == 200
        ok_admin = client.post(
            "/mcp",
            headers={ADMIN_TOKEN_HEADER_NAME: "admin-secret-456"},
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        )
        assert ok_admin.status_code == 200
