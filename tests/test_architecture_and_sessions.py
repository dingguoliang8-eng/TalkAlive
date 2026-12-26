"""Tests for declarative Provider.from_params, exclusive_group mutex, and session governance API."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from fastapi.testclient import TestClient

from runtime.admin.routes import _tts_supports_voice_clone as routes_vc
from runtime.config import TalkAliveConfig
from runtime.contracts import KnowledgeHit
from runtime.providers.base import BaseProvider, ConfigField
from runtime.providers.bootstrap import build_registries
from runtime.providers.factory import build_provider_instance, tts_supports_voice_clone
from runtime.providers.knowledge.base import BaseKnowledgeProvider
from runtime.server import RuntimeState, SessionRecord, create_app


def _make_client(tmp_path: Path, monkeypatch, *, admin_token: str = "") -> TestClient:
    monkeypatch.setenv("LIPSYNC_BACKEND", "mock")
    monkeypatch.setenv("ASR_PROVIDER", "off")
    monkeypatch.setenv("TTS_PROVIDER", "off")
    if admin_token:
        monkeypatch.setenv("TALKALIVE_ADMIN_TOKEN", admin_token)
    else:
        monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    cfg = TalkAliveConfig()
    cfg.admin.db_path = str(tmp_path / "studio.db")
    cfg.admin.admin_token = admin_token
    cfg.lipsync.backend = "mock"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    return TestClient(create_app(cfg))


def test_all_25_providers_build_via_declarative_from_params() -> None:
    cfg = TalkAliveConfig()
    regs = build_registries(cfg)
    count = 0
    for slot in ("asr", "llm", "tts", "lipsync", "knowledge", "tools"):
        reg = getattr(regs, slot)
        for pid in reg.names():
            inst = build_provider_instance(slot, pid, {}, registries=regs, config=cfg)
            assert isinstance(inst, BaseProvider)
            count += 1
    assert count == 25

    # Bounds clamping & type coercion through from_params
    llm = build_provider_instance(
        "llm",
        "openai_compat",
        {"temperature": 9.5, "max_tokens": -20, "timeout_s": 0.1},
        api_key="sk-test-123",
        registries=regs,
    )
    assert llm.temperature == 2.0
    assert llm.max_tokens == 0
    assert llm.timeout_s == 1.0
    assert llm.api_key == "sk-test-123"

    kb = build_provider_instance(
        "knowledge",
        "ragflow",
        {"dataset_ids": "ds_a, ds_b, ", "similarity_threshold": 3.0, "top_k": 99, "timeout_s": 0},
        api_key="rf-key",
        registries=regs,
    )
    assert kb.dataset_ids == ["ds_a", "ds_b"]
    assert kb.similarity_threshold == 1.0
    assert kb.top_k == 20
    assert kb.timeout_s == 1.0


def test_custom_provider_uses_base_from_params_without_factory_edits() -> None:
    class CustomKB(BaseKnowledgeProvider):
        provider_id = "custom_kb_a"
        exclusive_group = "custom_vec"
        config_schema = (
            ConfigField(key="endpoint", label="Endpoint", field_type="text", default="https://kb.local"),
            ConfigField(key="top_k", label="Top K", field_type="integer", default=5, min_value=1, max_value=10),
            ConfigField(key="enabled_flag", label="Flag", field_type="boolean", default=False),
            ConfigField(key="tags", label="Tags", field_type="csv", default=""),
        )

        def __init__(self, *, endpoint: str = "", top_k: int = 5, enabled_flag: bool = False, tags=None) -> None:
            self.endpoint = endpoint
            self.top_k = top_k
            self.enabled_flag = enabled_flag
            self.tags = list(tags or [])

        def retrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
            return []

    regs = build_registries(TalkAliveConfig())
    regs.knowledge.register("custom_kb_a", lambda: CustomKB(), provider_cls=CustomKB)
    inst = build_provider_instance(
        "knowledge",
        "custom_kb_a",
        {"top_k": 42, "enabled_flag": "true", "tags": "alpha, beta", "unknown_ignored": 123},
        registries=regs,
    )
    assert isinstance(inst, CustomKB)
    assert inst.endpoint == "https://kb.local"
    assert inst.top_k == 10
    assert inst.enabled_flag is True
    assert inst.tags == ["alpha", "beta"]
    assert inst.describe()["exclusive_group"] == "custom_vec"


def test_exclusive_group_mutex_schema_and_dynamic_providers(tmp_path: Path, monkeypatch) -> None:
    class VecAlpha(BaseKnowledgeProvider):
        provider_id = "vec_alpha"
        display_name = "Vec Alpha"
        exclusive_group = "custom_vec"

        def retrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
            return []

    class VecBeta(BaseKnowledgeProvider):
        provider_id = "vec_beta"
        display_name = "Vec Beta"
        exclusive_group = "custom_vec"

        def retrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
            return []

    with _make_client(tmp_path, monkeypatch) as client:
        schema = client.get("/api/v1/admin/providers/schema").json()["schemas"]["knowledge"]
        by_id = {item["provider_id"]: item for item in schema}
        assert by_id["local_docs"]["exclusive_group"] == "primary_kb"
        assert by_id["ragflow"]["exclusive_group"] == "primary_kb"
        assert by_id["off"]["exclusive_group"] == ""

        # Built-in primary_kb mutex
        r1 = client.post(
            "/api/v1/admin/model-configs",
            json={"slot": "knowledge", "provider_id": "local_docs", "name": "KB Local", "is_enabled": True},
        )
        assert r1.status_code == 201
        r2 = client.post(
            "/api/v1/admin/model-configs",
            json={"slot": "knowledge", "provider_id": "ragflow", "name": "KB RF", "is_enabled": True},
        )
        assert r2.status_code == 409
        assert r2.json()["code"] == "KNOWLEDGE_MUTEX"

        # Custom exclusive_group dynamically enforced without hardcoded provider IDs
        state: RuntimeState = client.app.state.runtime
        state.registries.knowledge.register("vec_alpha", lambda: VecAlpha(), provider_cls=VecAlpha)
        state.registries.knowledge.register("vec_beta", lambda: VecBeta(), provider_cls=VecBeta)
        ra = client.post(
            "/api/v1/admin/model-configs",
            json={"slot": "knowledge", "provider_id": "vec_alpha", "name": "Alpha", "is_enabled": True},
        )
        assert ra.status_code == 201
        rb = client.post(
            "/api/v1/admin/model-configs",
            json={"slot": "knowledge", "provider_id": "vec_beta", "name": "Beta", "is_enabled": True},
        )
        assert rb.status_code == 409
        assert rb.json()["code"] == "KNOWLEDGE_MUTEX"
        assert "Vec Alpha" in rb.json()["message"] and "Vec Beta" in rb.json()["message"]


def test_admin_sessions_governance_and_disconnect_grace_reaping(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TALKALIVE_SESSION_DISCONNECT_GRACE_S", "0.2")
    with _make_client(tmp_path, monkeypatch) as client:
        state: RuntimeState = client.app.state.runtime
        assert state.session_disconnect_grace_s == 0.2

        # Create 2 sessions via HTTP
        s1 = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        s2 = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]

        # Connect WS to s1 then disconnect -> marked ws_connected=False with timestamp
        with client.websocket_connect(f"/ws/chat/{s1}"):
            rec1 = state.sessions[s1]
            assert rec1.ws_connected is True
            assert rec1.ws_disconnected_at is None

        rec1 = state.sessions[s1]
        assert rec1.ws_connected is False
        assert rec1.ws_disconnected_at is not None

        # Within grace window, list_sessions keeps s1
        state.session_disconnect_grace_s = 30.0
        lst = client.get("/api/v1/admin/sessions")
        assert lst.status_code == 200
        body = lst.json()
        assert body["total"] == 2
        assert body["max_sessions"] == state.max_sessions
        assert body["idle_ttl_s"] == state.session_idle_ttl_s
        required_keys = {
            "session_id",
            "role_id",
            "role_name",
            "avatar_key",
            "backend",
            "ws_connected",
            "created_at",
            "last_active_at",
            "idle_seconds",
        }
        assert required_keys.issubset(body["sessions"][0].keys())

        # Single delete returns 200 then 404 on unknown
        d1 = client.delete(f"/api/v1/admin/sessions/{s2}")
        assert d1.status_code == 200
        assert d1.json() == {"ok": True, "session_id": s2}
        assert client.delete("/api/v1/admin/sessions/does_not_exist").status_code == 404

        # Simulate elapsed grace period -> auto-reaped on next GET /api/v1/admin/sessions
        state.session_disconnect_grace_s = 0.05
        state.sessions[s1].ws_disconnected_at = time.monotonic() - 1.0
        after_reap = client.get("/api/v1/admin/sessions").json()
        assert after_reap["total"] == 0
        assert s1 not in state.sessions

        # Cleanup endpoint removes disconnected sessions while preserving active WS session
        s_active = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        s_disc = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        with client.websocket_connect(f"/ws/chat/{s_active}"):
            cl = client.post("/api/v1/admin/sessions/cleanup")
            assert cl.status_code == 200
            assert cl.json() == {"ok": True, "removed": 1, "remaining": 1}
            assert s_disc not in state.sessions
            assert s_active in state.sessions


def test_admin_sessions_require_token_when_enabled(tmp_path: Path, monkeypatch) -> None:
    with _make_client(tmp_path, monkeypatch, admin_token="secret-tok-123") as client:
        assert client.get("/api/v1/admin/sessions").status_code == 401
        assert client.delete("/api/v1/admin/sessions/abc").status_code == 401
        assert client.post("/api/v1/admin/sessions/cleanup").status_code == 401

        hdr = {"X-Admin-Token": "secret-tok-123"}
        assert client.get("/api/v1/admin/sessions", headers=hdr).status_code == 200
        assert client.post("/api/v1/admin/sessions/cleanup", headers=hdr).status_code == 200


def test_shared_voice_clone_helper_and_reexports() -> None:
    regs = build_registries(TalkAliveConfig())
    assert tts_supports_voice_clone(regs, "f5_tts") is True
    assert tts_supports_voice_clone(regs, "edge_tts") is False
    dummy_state = type("S", (), {"registries": regs})()
    assert routes_vc(dummy_state, "qwen3_tts") is True
    assert routes_vc(dummy_state, "off") is False
    # SessionRecord dataclass accepts new fields with defaults
    assert hasattr(SessionRecord, "__dataclass_fields__")
    assert "ws_disconnected_at" in SessionRecord.__dataclass_fields__


def test_admin_static_serves_nested_views_and_blocks_path_traversal(tmp_path: Path, monkeypatch) -> None:
    with _make_client(tmp_path, monkeypatch) as client:
        # Nested files under web/admin/posters and web/admin/views must serve 200 with cache headers
        for ok_path in (
            "/admin/static/posters/demo_idle.jpg?v=41",
            "/admin/static/views/shared.js?v=41",
            "/admin/static/views/roles.js?v=41",
            "/admin/static/views/avatars.js?v=41",
            "/admin/static/views/avatar-demo-lightbox.js?v=41",
            "/admin/static/views/kb.js?v=41",
            "/admin/static/views/devices.js?v=41",
        ):
            ok_nested = client.get(ok_path)
            assert ok_nested.status_code == 200, f"Expected 200 for {ok_path}, got {ok_nested.status_code}"
            assert ok_nested.headers.get("cache-control") == "public, max-age=86400"

        # Directory path itself must return 404
        for dir_path in ("/admin/static/posters", "/admin/static/views"):
            dir_resp = client.get(dir_path)
            assert dir_resp.status_code == 404

        # Path traversal vectors (URL-encoded & backslash so client does not pre-normalize)
        for bad_path in (
            "/admin/static/..%2Ftest-page.css",
            "/admin/static/%2e%2e/test-page.css",
            "/admin/static/..%2F..%2Fpyproject.toml",
            "/admin/static/views/%2e%2e/%2e%2e/test-page.css",
            "/admin/static/views/%2e%2e/%2e%2e/%2e%2e/pyproject.toml",
            "/admin/static/views\\..\\..\\test-page.css",
        ):
            r = client.get(bad_path)
            assert r.status_code == 404, f"Expected 404 for {bad_path}, got {r.status_code}"


def test_reset_context_clears_history_without_closing_session_or_ws(tmp_path: Path, monkeypatch) -> None:
    with _make_client(tmp_path, monkeypatch) as client:
        resp = client.post("/api/v1/session", json={"backend": "mock"})
        assert resp.status_code == 200
        sid = resp.json()["session_id"]
        state = client.app.state.runtime
        rec = state.sessions[sid]
        rec.history.extend([
            {"role": "user", "content": "你好"},
            {"role": "assistant", "content": "你好！有什么可以帮你？"},
        ])
        state.llm._conversations = {sid: "conv-123"}  # type: ignore[attr-defined]
        state.llm.reset_session = lambda s: state.llm._conversations.pop(s, None)  # type: ignore[attr-defined]
        orig_lipsync = rec.lipsync

        # WS reset_context clears history and Dify conversation while keeping WS and lipsync open
        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            ws.send_json({"type": "reset_context", "turn_id": "turn-old"})
            ev = ws.receive_json()
            assert ev["kind"] == "context.cleared"
            assert ev["metadata"]["turn_id"] == "turn-old"
            assert rec.history == []
            assert sid not in state.llm._conversations  # type: ignore[attr-defined]
            assert state.sessions[sid] is rec
            assert rec.lipsync is orig_lipsync
            # Same WS stays alive and still responds to ping
            ws.send_json({"type": "ping", "ts": 99})
            assert ws.receive_json()["kind"] == "pong"

        # REST fallback /reset also clears history in-place
        rec.history.append({"role": "user", "content": "第二轮"})
        r_rest = client.post(f"/api/v1/session/{sid}/reset")
        assert r_rest.status_code == 200
        assert r_rest.json()["ok"] is True
        assert rec.history == []
        assert state.sessions[sid] is rec
        assert rec.lipsync is orig_lipsync

