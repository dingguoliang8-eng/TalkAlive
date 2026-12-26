"""Boundary & concurrency regression tests for runtime/ws_handler.py and runtime/session_service.py."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from runtime.config import load_config
from runtime.contracts import LLMEvent
from runtime.providers.lipsync.livetalking import LiveTalkingSessionGone
from runtime.providers.llm.base import BaseLLMProvider
from runtime.server import create_app
from runtime.session_service import (
    _is_session_expired,
    reset_session_context,
    set_avatar_with_recovery,
)


def _make_cfg(tmp_path: Path, *, admin_token: str = "", host: str = "127.0.0.1"):
    cfg = load_config()
    cfg.server.host = host
    cfg.admin.admin_token = admin_token
    cfg.admin.db_path = str(tmp_path / "studio.db")
    cfg.lipsync.backend = "mock"
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    cfg.tools.enabled = False
    return cfg


class _SlowInterruptibleLLM(BaseLLMProvider):
    provider_id = "slow_test_llm"

    def __init__(self, *, hold_seconds: float = 1.5) -> None:
        self.hold_seconds = hold_seconds
        self.reset_calls: list[str] = []
        self.interrupted_ids: list[str] = []
        self.started = asyncio.Event()

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        deadline: float | None = None,
        *,
        request_id: str | None = None,
    ) -> AsyncIterator[LLMEvent]:
        self.started.set()
        yield LLMEvent(kind="delta", text="[emo:explain] 正在播报第一句。")
        await asyncio.sleep(self.hold_seconds)
        yield LLMEvent(kind="delta", text="播报结束。")
        yield LLMEvent(kind="completed")

    async def interrupt(self, request_id: str | None = None) -> int:
        if request_id:
            self.interrupted_ids.append(request_id)
        return 1

    def reset_session(self, session_id: str) -> None:
        self.reset_calls.append(session_id)


def test_reset_session_context_keeps_ws_and_lipsync_open_and_clears_state(tmp_path: Path) -> None:
    """reset_session_context must clear history/turn and reset LLM without closing WS or LipSync."""
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        fake_llm = _SlowInterruptibleLLM(hold_seconds=0.01)
        state.llm = fake_llm  # type: ignore[assignment]

        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            rec = state.sessions[sid]
            rec.history.extend(
                [
                    {"role": "user", "content": "hi"},
                    {"role": "assistant", "content": "hello"},
                ]
            )
            ws_before = rec.active_ws
            ls_before = rec.lipsync
            closed_calls: list[bool] = []
            orig_close = ls_before.close

            async def _spy_close():
                closed_calls.append(True)
                await orig_close()

            ls_before.close = _spy_close  # type: ignore[method-assign]

            res = asyncio.run(reset_session_context(state, sid, turn_id="turn-reset-1"))
            assert res is rec
            assert sid in state.sessions
            assert rec.history == []
            assert rec.active_turn_id is None
            assert rec.active_pipe is None
            assert rec.active_ws is ws_before
            assert rec.ws_connected is True
            assert rec.lipsync is ls_before
            assert closed_calls == []
            assert sid in fake_llm.reset_calls
            assert sum(state._model_refcounts.values()) == 0

            # Connection must still respond cleanly to ping
            ws.send_json({"type": "ping", "ts": 42})
            assert ws.receive_json() == {"kind": "pong", "metadata": {"ts": 42}}


def test_ws_reset_context_and_new_chat_aliases_preserve_connection(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            rec = state.sessions[sid]
            for msg_type in ("reset_context", "new_chat"):
                rec.history.append({"role": "user", "content": f"msg-{msg_type}"})
                ws.send_json({"type": msg_type, "turn_id": f"t-{msg_type}"})
                ev = ws.receive_json()
                assert ev["kind"] == "context.cleared"
                assert ev["metadata"]["turn_id"] == f"t-{msg_type}"
                assert rec.history == []
                assert rec.ws_connected is True
            ws.send_json({"type": "ping", "ts": 99})
            assert ws.receive_json()["kind"] == "pong"


def test_disconnect_grace_reaping_and_orphan_ttl_semantics(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        state.session_disconnect_grace_s = 15.0
        state.session_idle_ttl_s = 300.0

        sid_ws = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        sid_orphan = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        rec_ws = state.sessions[sid_ws]
        rec_orphan = state.sessions[sid_orphan]

        now = time.monotonic()
        # Disconnected WS inside grace window -> NOT expired
        rec_ws.ws_connected = False
        rec_ws.ws_disconnected_at = now - 5.0
        assert _is_session_expired(state, rec_ws, now) is False

        # Disconnected WS past grace window -> expired
        rec_ws.ws_disconnected_at = now - 16.0
        assert _is_session_expired(state, rec_ws, now) is True

        # Active task blocks expiry even past grace window
        class _RunningTask:
            def done(self) -> bool:
                return False

        rec_ws.active_task = _RunningTask()  # type: ignore[assignment]
        assert _is_session_expired(state, rec_ws, now) is False
        rec_ws.active_task = None

        # Orphan HTTP-only session (never connected WS) uses min(idle_ttl, 60s)
        rec_orphan.ws_connected = False
        rec_orphan.ws_disconnected_at = None
        rec_orphan.last_active_ts = now - 30.0
        assert _is_session_expired(state, rec_orphan, now) is False
        rec_orphan.last_active_ts = now - 61.0
        assert _is_session_expired(state, rec_orphan, now) is True

        reaped = asyncio.run(state.reap_idle_sessions())
        assert reaped == 2
        assert state.sessions == {}


def test_ws_max_sessions_enforces_close_1013(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        state.max_sessions = 1
        sid1 = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        assert sid1 in state.sessions

        # Second HTTP session -> 429
        resp = client.post("/api/v1/session", json={"backend": "mock"})
        assert resp.status_code == 429

        # Second WS for unknown session -> closed with 1013
        with client.websocket_connect("/ws/chat/overflow-session") as ws:
            with pytest.raises(Exception) as exc_info:
                ws.receive_json()
            assert getattr(exc_info.value, "code", None) == 1013
        assert "overflow-session" not in state.sessions


def test_ws_config_enforces_admin_token_and_same_origin(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path, admin_token="tok-secret-qa")
    app = create_app(cfg)
    admin_hdr = {"X-Admin-Token": "tok-secret-qa"}
    with TestClient(app) as client:
        # 0. Public token mode rejects anonymous session creation with 401
        assert client.post("/api/v1/session", json={"backend": "mock"}).status_code == 401

        sid = client.post("/api/v1/session", json={"backend": "mock"}, headers=admin_hdr).json()["session_id"]

        # 1a. Missing token on WS -> closed with 4401 fail-closed
        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            with pytest.raises(Exception) as exc_info:
                ws.receive_json()
            assert getattr(exc_info.value, "code", None) == 4401

        # 1b. Device token can connect to its own WS session, but config mutation -> ADMIN_TOKEN_REQUIRED
        dev_tok = client.post(
            "/api/v1/admin/devices",
            headers=admin_hdr,
            json={"device_name": "WS-Config-Test", "device_type": "web_kiosk"},
        ).json()["device_token"]
        dev_hdr = {"Authorization": f"Bearer {dev_tok}"}
        dev_sid = client.post("/api/v1/session", json={"backend": "mock"}, headers=dev_hdr).json()["session_id"]
        with client.websocket_connect(f"/ws/chat/{dev_sid}", headers=dev_hdr) as ws:
            ws.send_json({"type": "config", "model": "evil-model"})
            ev = ws.receive_json()
            assert ev["kind"] == "error"
            assert ev["metadata"]["code"] == "ADMIN_TOKEN_REQUIRED"

        # 2. Valid token + cross-origin -> ORIGIN_INVALID
        with client.websocket_connect(
            f"/ws/chat/{sid}",
            headers={"X-Admin-Token": "tok-secret-qa", "Origin": "https://evil.example"},
        ) as ws:
            ws.send_json({"type": "config", "model": "evil-model"})
            ev = ws.receive_json()
            assert ev["kind"] == "error"
            assert ev["metadata"]["code"] == "ORIGIN_INVALID"

        # 3. Valid token + same-origin -> config.updated and api_key_persisted=False
        with client.websocket_connect(
            f"/ws/chat/{sid}",
            headers={"X-Admin-Token": "tok-secret-qa", "Origin": "http://testserver"},
        ) as ws:
            ws.send_json({"type": "config", "model": "gpt-4o-mini", "api_key": "sk-mem-only-test"})
            ev = ws.receive_json()
            assert ev["kind"] == "config.updated"
            assert ev["metadata"]["api_key_persisted"] is False
            assert ev["metadata"]["model"] == "gpt-4o-mini"


def test_set_avatar_with_recovery_handles_unavailable_and_session_gone(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        rec = state.sessions[sid]

        class _GoneWorkerSession:
            backend = "musetalk-1.5"
            session_id = sid
            current_avatar_id = "demo_idle"
            available_avatars = ["demo_idle", "demo_happy"]

            async def list_avatars(self) -> list[str]:
                return ["demo_idle", "demo_happy"]

            async def set_avatar(self, avatar_id: str, *, immediate: bool = False, seq: int | None = None) -> None:
                if avatar_id == "demo_happy":
                    raise LiveTalkingSessionGone("worker restarted")
                self.current_avatar_id = avatar_id

            async def close(self) -> None:
                return None

        rec.lipsync = _GoneWorkerSession()  # type: ignore[assignment]
        rec.resolved_avatar = "demo_idle"

        # Requesting an avatar absent on Worker skips cleanly without crashing
        skipped = asyncio.run(set_avatar_with_recovery(state, rec, "demo_thinking"))
        assert skipped["skipped"] is True
        assert skipped["degraded"] is False
        assert skipped["reason"] == "avatar_unavailable_on_worker"

        # Requesting an avatar that triggers LiveTalkingSessionGone degrades to mock seamlessly
        degraded = asyncio.run(set_avatar_with_recovery(state, rec, "demo_happy", immediate=True))
        assert degraded["degraded"] is True
        assert degraded["reason"] == "worker_session_gone"
        assert rec.lipsync.backend == "mock"
        assert rec.lipsync.current_avatar_id == "demo_happy"


def test_ws_chat_barge_in_cancels_lipsync_audio(tmp_path: Path) -> None:
    """Chat barge-in, rehearsal barge-in, and WS disconnect must cancel lipsync audio cleanly."""
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        slow_llm = _SlowInterruptibleLLM(hold_seconds=1.0)
        state.llm = slow_llm  # type: ignore[assignment]

        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        rec = state.sessions[sid]
        cancel_calls: list[bool] = []
        orig_cancel = rec.lipsync.cancel

        async def _spy_cancel():
            cancel_calls.append(True)
            await orig_cancel()

        rec.lipsync.cancel = _spy_cancel  # type: ignore[method-assign]

        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            ws.send_json({"type": "chat", "text": "第一问", "turn_id": "turn-1"})
            # Wait for first delta so active_task & active_pipe are in flight
            ev1 = ws.receive_json()
            assert ev1["kind"] in {"avatar.emotion", "delta"}

            # 1. Immediately barge-in by sending a second chat turn
            ws.send_json({"type": "chat", "text": "打断重问", "turn_id": "turn-2"})
            for _ in range(10):
                ev = ws.receive_json()
                if ev.get("metadata", {}).get("turn_id") == "turn-2":
                    break
            assert len(cancel_calls) >= 1, "barge-in via new chat message never called lipsync.cancel()"

            # 2. Barge-in active chat turn via rehearsal
            cancel_calls.clear()
            ws.send_json({"type": "rehearsal", "turn_id": "reh-1", "thinking_delay_ms": 10})
            for _ in range(10):
                ev = ws.receive_json()
                if ev.get("metadata", {}).get("turn_id") == "reh-1":
                    break
            assert len(cancel_calls) >= 1, "barge-in via rehearsal never called lipsync.cancel()"

            # 3. Start another slow chat turn, then disconnect WS mid-turn
            ws.send_json({"type": "chat", "text": "断连打断测试", "turn_id": "turn-3"})
            for _ in range(15):
                ev = ws.receive_json()
                if ev.get("metadata", {}).get("turn_id") == "turn-3":
                    break
            cancel_calls.clear()
            ws.close()
            for _ in range(50):
                if not rec.ws_connected and cancel_calls:
                    break
                time.sleep(0.01)

        assert len(cancel_calls) >= 1, "barge-in on WS disconnect never called lipsync.cancel()"


def test_ws_malformed_frame_and_bad_delay_stay_alive(tmp_path: Path) -> None:
    """Malformed JSON, non-object payloads, binary frames, and bad thinking_delay_ms must not crash the socket."""
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            # 1. Malformed JSON text
            ws.send_text("not-valid-json")
            ev = ws.receive_json()
            assert ev["kind"] == "error"
            assert ev["metadata"]["code"] == "INVALID_JSON"

            # 2. Non-dict JSON payload
            ws.send_text("[1, 2, 3]")
            ev_arr = ws.receive_json()
            assert ev_arr["kind"] == "error"
            assert ev_arr["metadata"]["code"] == "INVALID_PAYLOAD"

            # 3. Unexpected binary frame
            ws.send_bytes(b"\x80\x81\x82")
            ev_bin = ws.receive_json()
            assert ev_bin["kind"] == "error"
            assert ev_bin["metadata"]["code"] == "INVALID_JSON"

            # 4. Invalid thinking_delay_ms must not crash WS
            ws.send_json({"type": "rehearsal", "turn_id": "reh-bad-delay", "thinking_delay_ms": "not-an-int"})
            ev_reh = ws.receive_json()
            assert ev_reh["kind"] == "avatar.emotion"
            ws.send_json({"type": "interrupt", "turn_id": "reh-bad-delay"})
            for _ in range(15):
                ev_int = ws.receive_json()
                if ev_int["kind"] == "interrupted":
                    break
            assert ev_int["kind"] == "interrupted"

            ws.send_json({"type": "ping", "ts": 7})
            assert ws.receive_json()["kind"] == "pong"


def test_ws_disconnect_during_turn_stream_does_not_double_send(tmp_path: Path) -> None:
    """Disconnecting mid-stream must not make _run_turn_stream send a second error frame on the closed socket."""
    from fastapi import WebSocketDisconnect
    from runtime.ws_handler import handle_ws_chat

    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        state.llm = _SlowInterruptibleLLM(hold_seconds=0.05)  # type: ignore[assignment]
        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]

        send_calls: list[dict[str, Any]] = []
        disconnected = asyncio.Event()

        class _DisconnectOnFirstSendWS:
            query_params: dict[str, str] = {}
            headers: dict[str, str] = {}
            cookies: dict[str, str] = {}

            def __init__(self) -> None:
                self._rx_count = 0

            async def accept(self) -> None:
                return None

            async def receive_json(self) -> dict[str, Any]:
                self._rx_count += 1
                if self._rx_count == 1:
                    return {"type": "chat", "text": "触发断连", "turn_id": "turn-disc-1"}
                await disconnected.wait()
                raise WebSocketDisconnect(code=1001)

            async def send_json(self, payload: dict[str, Any]) -> None:
                send_calls.append(payload)
                disconnected.set()
                raise WebSocketDisconnect(code=1001)

        async def _run() -> None:
            ws = _DisconnectOnFirstSendWS()
            await handle_ws_chat(ws, sid, state)  # type: ignore[arg-type]
            rec = state.sessions[sid]
            if rec.active_task is not None:
                await asyncio.gather(rec.active_task, return_exceptions=False)

        asyncio.run(_run())
        assert len(send_calls) == 1, f"expected single failed send before exiting, got {send_calls!r}"
