"""Tests for two-tier provider ABC hierarchy, local-model fixes, SQLite migrations, and model_configs API."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from runtime.config import load_config
from runtime.db.migrations_runner import apply_migrations
from runtime.db.schema import SCHEMA_VERSION
from runtime.db.store import StudioStore
from runtime.providers.asr.base import BaseASRProvider
from runtime.providers.asr.off import OffASRProvider
from runtime.providers.asr.openai_whisper import OpenAIWhisperASR
from runtime.providers.asr.sensevoice_local import SenseVoiceLocalASR
from runtime.providers.base import BaseProvider, is_local_or_private_host, should_trust_env, validate_http_url
from runtime.providers.bootstrap import build_registries
from runtime.providers.knowledge.base import BaseKnowledgeProvider
from runtime.providers.knowledge.local_docs import LocalDocsKnowledge
from runtime.providers.knowledge.off import OffKnowledgeProvider
from runtime.providers.knowledge.ragflow import RAGFlowKnowledgeProvider
from runtime.providers.lipsync.base import BaseLipSyncProvider
from runtime.providers.lipsync.livetalking import LiveTalkingLipSyncProvider
from runtime.providers.lipsync.mock import MockLipSyncProvider
from runtime.providers.llm.base import BaseLLMProvider
from runtime.providers.llm.openai_compat import OpenAICompatLLM
from runtime.providers.tools.base import BaseToolProvider, BuiltinToolProvider, OffToolProvider
from runtime.providers.tts.base import BaseTTSProvider
from runtime.providers.tts.edge_tts import EdgeTTSProvider
from runtime.providers.tts.f5_tts import F5TTSProvider
from runtime.providers.tts.off import OffTTSProvider
from runtime.providers.tts.openai_tts import OpenAITTSProvider
from runtime.providers.tts.qwen3_tts import Qwen3TTSProvider
from runtime.server import create_app


def test_two_tier_abc_hierarchy_and_no_vad_s2s():
    mapping = [
        (OffASRProvider, BaseASRProvider),
        (OpenAIWhisperASR, BaseASRProvider),
        (SenseVoiceLocalASR, BaseASRProvider),
        (OpenAICompatLLM, BaseLLMProvider),
        (OffTTSProvider, BaseTTSProvider),
        (EdgeTTSProvider, BaseTTSProvider),
        (OpenAITTSProvider, BaseTTSProvider),
        (F5TTSProvider, BaseTTSProvider),
        (Qwen3TTSProvider, BaseTTSProvider),
        (MockLipSyncProvider, BaseLipSyncProvider),
        (LiveTalkingLipSyncProvider, BaseLipSyncProvider),
        (OffKnowledgeProvider, BaseKnowledgeProvider),
        (LocalDocsKnowledge, BaseKnowledgeProvider),
        (RAGFlowKnowledgeProvider, BaseKnowledgeProvider),
        (OffToolProvider, BaseToolProvider),
        (BuiltinToolProvider, BaseToolProvider),
    ]
    for impl_cls, slot_abc in mapping:
        assert issubclass(impl_cls, slot_abc)
        assert issubclass(impl_cls, BaseProvider)
        meta = impl_cls.describe()
        assert meta["provider_id"]
        assert meta["slot"]

    regs = build_registries(load_config())
    schemas = regs.schemas()
    assert set(schemas.keys()) == {"asr", "llm", "tts", "lipsync", "knowledge", "tools"}
    assert "vad" not in schemas
    assert "s2s" not in schemas


def test_local_private_host_detection_and_url_validation():
    assert is_local_or_private_host("http://127.0.0.1:8000/v1") is True
    assert is_local_or_private_host("http://localhost:11434/v1") is True
    assert is_local_or_private_host("http://192.168.10.25:8000/v1") is True
    assert is_local_or_private_host("http://172.16.0.5:8000/v1") is True
    assert is_local_or_private_host("http://10.0.0.8:9380") is True
    assert is_local_or_private_host("http://[::1]:8000/v1") is True
    assert is_local_or_private_host("https://api.openai.com/v1") is False

    # Metadata, link-local, multicast, unspecified, reserved, and obfuscated variants must NEVER be trusted
    blocked_urls = [
        "http://169.254.169.254/latest/meta-data",
        "http://169.254.169.254",
        "http://metadata.google.internal/computeMetadata/v1",
        "http://metadata.goog/computeMetadata/v1",
        "http://metadata.azure.com/metadata/instance",
        "http://0251.0376.0251.0376/latest/meta-data",  # octal 169.254.169.254
        "http://0xa9fea9fe/latest/meta-data",  # hex 169.254.169.254
        "http://2852039166/latest/meta-data",  # integer 169.254.169.254
        "http://[::ffff:169.254.169.254]/latest/meta-data",
        "http://[::ffff:a9fe:a9fe]/latest/meta-data",
        "http://[fe80::1]/",
        "http://0.0.0.0:8000/",
        "http://224.0.0.1/",
        "http://240.0.0.1/",
    ]
    for bad in blocked_urls:
        assert is_local_or_private_host(bad) is False, f"{bad} must not be treated as safe local/private"
        with pytest.raises(ValueError):
            validate_http_url(bad)

    assert should_trust_env("http://127.0.0.1:9380") is False
    assert should_trust_env("http://localhost:11434/v1") is False
    assert should_trust_env("http://192.168.1.10:8000/v1") is False
    assert should_trust_env("http://10.0.0.8:9380") is False
    assert should_trust_env("http://172.16.0.5:8000/v1") is False
    assert should_trust_env("https://api.openai.com/v1") is True

    assert validate_http_url("http://127.0.0.1:9380/") == "http://127.0.0.1:9380"
    assert validate_http_url("http://192.168.1.10:8000/v1/") == "http://192.168.1.10:8000/v1"
    with pytest.raises(ValueError):
        validate_http_url("file:///etc/passwd")
    with pytest.raises(ValueError):
        validate_http_url("http://user:pass@127.0.0.1:9380")

    # OpenAICompatLLM must not treat cloud metadata endpoint as a key-free local host
    assert OpenAICompatLLM(base_url="http://169.254.169.254/v1", api_key="", model="x").is_configured is False


def test_openai_compat_llm_lan_vllm_no_key_required():
    llm = OpenAICompatLLM(base_url="http://192.168.1.50:8000/v1", api_key="", model="Qwen/Qwen2.5-7B-Instruct")
    assert llm.is_configured is True
    cloud_llm = OpenAICompatLLM(base_url="https://api.openai.com/v1", api_key="", model="gpt-4o-mini")
    assert cloud_llm.is_configured is False


async def test_openai_tts_resamples_24k_pcm_to_16k():
    # 24000 samples/sec * 0.1s = 2400 samples (4800 bytes) -> 1600 samples (3200 bytes) at 16 kHz
    pcm_24k = b"\x00\x10" * 2400

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=pcm_24k, headers={"content-type": "audio/pcm; rate=24000"})

    tts = OpenAITTSProvider(
        base_url="http://127.0.0.1:8880/v1",
        model="kokoro",
        input_sample_rate=16000,
        transport=httpx.MockTransport(handler),
    )
    chunks = [c async for c in tts.synthesize("hello", "af_heart")]
    total_bytes = sum(len(c.data) for c in chunks)
    assert total_bytes == 3200


async def test_ragflow_async_datasets_and_aretrieve():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/datasets":
            return httpx.Response(
                200,
                json={"code": 0, "data": [{"id": "ds_1", "name": "FAQ", "document_count": 2, "chunk_count": 10}]},
            )
        assert request.url.path == "/api/v1/retrieval"
        payload = json.loads(request.content)
        assert payload["dataset_ids"] == ["ds_1"]
        return httpx.Response(
            200,
            json={"code": 0, "data": {"chunks": [{"document_keyword": "faq.md", "content": "支持 7 天无理由退款", "similarity": 0.91}]}},
        )

    rf = RAGFlowKnowledgeProvider(
        base_url="http://127.0.0.1:9380",
        api_key="demo-key",
        dataset_ids=["ds_1"],
        transport=httpx.MockTransport(handler),
    )
    ds = await rf.alist_datasets()
    assert ds[0]["id"] == "ds_1"
    hits = await rf.aretrieve("退款政策")
    assert len(hits) == 1
    assert "退款" in hits[0].content


def test_sqlite_migrations_create_backup_for_existing_v1_db(tmp_path: Path):
    db_file = tmp_path / "studio.db"
    init_sql = (Path(__file__).resolve().parent.parent / "runtime" / "db" / "migrations" / "0001_init.sql").read_text(encoding="utf-8")
    conn = sqlite3.connect(str(db_file))
    conn.executescript(init_sql)
    conn.commit()
    conn.close()

    store = StudioStore(db_file)
    store.initialize()
    try:
        assert store.last_migration_backup is not None
        assert store.last_migration_backup.exists()
        assert store.get_setting("schema_version") == SCHEMA_VERSION
        migs = store.list_migrations()
        assert [m["version"] for m in migs] == list(range(1, SCHEMA_VERSION + 1))
    finally:
        store.close()


def test_database_url_enterprise_seam_rejects_mysql_gracefully():
    with pytest.raises(NotImplementedError, match="Alembic"):
        StudioStore("mysql://user:pass@localhost/talkalive")


def test_model_configs_crud_memory_secret_and_role_bindings(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "studio.db"))
    monkeypatch.setenv("DEMO_TEST_API_KEY", "env-secret-value")
    cfg = load_config()
    app = create_app(cfg)

    with TestClient(app) as client:
        schema_resp = client.get("/api/v1/admin/providers/schema")
        assert schema_resp.status_code == 200
        assert set(schema_resp.json()["slots"]) == {"asr", "llm", "tts", "lipsync", "knowledge", "tools"}

        # Secret keys in params must be rejected
        bad = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "llm",
                "provider_id": "openai_compat",
                "name": "Bad",
                "params": {"api_key": "sk-1234567890abcdef"},
            },
        )
        assert bad.status_code == 422

        # Create local vLLM config with memory-only key
        r1 = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "llm",
                "provider_id": "openai_compat",
                "name": "本地 vLLM",
                "mode": "local",
                "params": {"base_url": "http://192.168.1.20:8000/v1", "model": "Qwen/Qwen2.5-7B-Instruct"},
                "api_key": "mem-only-token-value",
                "is_default": True,
            },
        )
        assert r1.status_code == 201, r1.text
        mc1 = r1.json()["model_config"]
        assert mc1["secret_source"] == "memory"
        assert "mem-only-token-value" not in json.dumps(mc1)

        # Verify SQLite does NOT contain plaintext memory key
        raw_db = (tmp_path / "studio.db").read_bytes()
        assert b"mem-only-token-value" not in raw_db

        # Create env-backed config
        r2 = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "llm",
                "provider_id": "openai_compat",
                "name": "Env Cloud",
                "mode": "cloud",
                "params": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
                "api_key_env": "DEMO_TEST_API_KEY",
            },
        )
        assert r2.status_code == 201
        mc2 = r2.json()["model_config"]
        assert mc2["secret_source"] == "env"

        # Bind mc2 + multi knowledge_bindings on default role
        roles = client.get("/api/v1/admin/roles").json()["roles"]
        rid = roles[0]["id"]
        upd = client.put(
            f"/api/v1/admin/roles/{rid}",
            json={
                "llm_config_id": mc2["id"],
                "knowledge_bindings": [{"type": "ragflow", "id": "ds_abc", "config_id": ""}],
            },
        )
        assert upd.status_code == 200
        role_after = client.get(f"/api/v1/admin/roles/{rid}").json()["role"]
        assert role_after["llm_config_id"] == mc2["id"]
        assert role_after["knowledge_bindings"] == [{"type": "ragflow", "id": "ds_abc"}]

        # Deleting mc2 clears role binding automatically
        assert client.delete(f"/api/v1/admin/model-configs/{mc2['id']}").status_code == 200
        role_cleared = client.get(f"/api/v1/admin/roles/{rid}").json()["role"]
        assert role_cleared["llm_config_id"] is None

        # Duplicate + invalid URL check
        dup = client.post(f"/api/v1/admin/model-configs/{mc1['id']}/duplicate")
        assert dup.status_code == 201
        bad_url = client.post(
            "/api/v1/admin/model-configs/test-draft",
            json={
                "slot": "knowledge",
                "provider_id": "ragflow",
                "params": {"base_url": "file:///etc/passwd"},
            },
        )
        assert bad_url.status_code == 422

        # Verify migrations endpoint
        mig_resp = client.get("/api/v1/admin/migrations")
        assert mig_resp.status_code == 200
        assert [m["version"] for m in mig_resp.json()["migrations"]] == list(range(1, SCHEMA_VERSION + 1))

        # SSRF metadata URL rejected on test-draft
        ssrf_draft = client.post(
            "/api/v1/admin/model-configs/test-draft",
            json={
                "slot": "knowledge",
                "provider_id": "ragflow",
                "params": {"base_url": "http://169.254.169.254/latest/meta-data"},
            },
        )
        assert ssrf_draft.status_code == 422


async def test_composite_knowledge_rejects_mixing_local_and_ragflow():
    from runtime.contracts import KnowledgeHit
    from runtime.providers.factory import CompositeKnowledgeProvider

    class StubSameSourceKB:
        def __init__(self, provider_id: str, hits: list[KnowledgeHit] | None = None, *, fail: bool = False) -> None:
            self.provider_id = provider_id
            self._hits = hits or []
            self._fail = fail

        def retrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
            if self._fail:
                raise RuntimeError("source down")
            return self._hits[:top_k]

        async def aretrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
            if self._fail:
                raise RuntimeError("source down")
            return self._hits[:top_k]

    local_a = StubSameSourceKB(
        "local_docs",
        [
            KnowledgeHit(source="a.md", title="A1", content="本地库 A 高分内容", score=8.5),
            KnowledgeHit(source="a.md", title="A2", content="本地库 A 次分内容", score=3.2),
        ],
    )
    local_b = StubSameSourceKB(
        "local_docs",
        [
            KnowledgeHit(source="b.md", title="B1", content="本地库 B 最高分内容", score=12.0),
        ],
    )
    local_broken = StubSameSourceKB("local_docs", fail=True)
    ragflow_src = StubSameSourceKB("ragflow", [KnowledgeHit(source="rf.pdf", title="RF", content="RAGFlow", score=0.9)])

    # Mixing local_docs and ragflow is strictly forbidden (no RRF fusion)
    with pytest.raises(ValueError, match="不能同时开启本地知识库和 RAGFlow"):
        CompositeKnowledgeProvider([(local_a, 3), (ragflow_src, 3)])

    # Same-source local_docs still merge by raw score and tolerate one failing source
    comp = CompositeKnowledgeProvider([(local_a, 3), (local_b, 3), (local_broken, 3)])
    hits = await comp.aretrieve("测试", top_k=3)
    assert [h.title for h in hits] == ["B1", "A1", "A2"]


def test_role_and_global_knowledge_mutex_local_vs_ragflow(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "studio.db"))
    cfg = load_config()
    app = create_app(cfg)

    with TestClient(app) as client:
        state = client.app.state.runtime
        kb = client.post("/api/v1/admin/knowledge-bases", json={"name": "LocalFAQ"}).json()["knowledge_base"]
        role_id = client.get("/api/v1/admin/roles").json()["roles"][0]["id"]

        # 1. Role cannot bind both local and ragflow at the same time
        mixed = client.put(
            f"/api/v1/admin/roles/{role_id}",
            json={
                "knowledge_bindings": [
                    {"type": "local", "id": kb["id"]},
                    {"type": "ragflow", "id": "ds_1"},
                ]
            },
        )
        assert mixed.status_code == 422

        # 2. Binding multiple ragflow datasets of the same config collapses into one RAGFlowKnowledgeProvider
        rf_only = client.put(
            f"/api/v1/admin/roles/{role_id}",
            json={
                "knowledge_bindings": [
                    {"type": "ragflow", "id": "ds_1"},
                    {"type": "ragflow", "id": "ds_2"},
                ]
            },
        )
        assert rf_only.status_code == 200
        resolved_kb, _ = state._knowledge_for_role(rf_only.json()["role"])
        assert isinstance(resolved_kb, RAGFlowKnowledgeProvider)
        assert resolved_kb.dataset_ids == ["ds_1", "ds_2"]

        # 3. Updating legacy knowledge_base_id while ragflow is active must be rejected
        conflict_legacy = client.put(
            f"/api/v1/admin/roles/{role_id}",
            json={"knowledge_base_id": kb["id"]},
        )
        assert conflict_legacy.status_code == 422

        # 4. Clearing ragflow allows switching to local KB
        assert client.put(f"/api/v1/admin/roles/{role_id}", json={"knowledge_bindings": []}).status_code == 200
        switch_local = client.put(
            f"/api/v1/admin/roles/{role_id}",
            json={"knowledge_bindings": [{"type": "local", "id": kb["id"]}]},
        )
        assert switch_local.status_code == 200

        # 5. Global model_configs mutex: enable local_docs -> ragflow blocked (create / toggle / default / legacy API)
        mc_local = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "knowledge",
                "provider_id": "local_docs",
                "name": "Local Docs",
                "mode": "local",
                "params": {"docs_dir": "examples/knowledge", "top_k": 3},
                "is_enabled": True,
                "is_default": True,
            },
        )
        assert mc_local.status_code == 201
        local_id = mc_local.json()["model_config"]["id"]

        mc_rf_blocked = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "knowledge",
                "provider_id": "ragflow",
                "name": "RAGFlow",
                "mode": "local",
                "params": {"base_url": "http://127.0.0.1:9380"},
                "is_enabled": True,
            },
        )
        assert mc_rf_blocked.status_code == 409
        assert mc_rf_blocked.json()["code"] == "KNOWLEDGE_MUTEX"

        # Legacy /providers/{slot}/activate route also respects mutex
        legacy_switch = client.post("/api/v1/admin/providers/knowledge/activate", json={"provider": "ragflow"})
        assert legacy_switch.status_code == 409

        # Creating ragflow disabled is allowed, but enabling or setting default is blocked while local_docs is on
        mc_rf_disabled = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "knowledge",
                "provider_id": "ragflow",
                "name": "RAGFlow",
                "mode": "local",
                "params": {"base_url": "http://127.0.0.1:9380"},
                "is_enabled": False,
            },
        )
        assert mc_rf_disabled.status_code == 201
        rf_id = mc_rf_disabled.json()["model_config"]["id"]
        assert client.post(f"/api/v1/admin/model-configs/{rf_id}/toggle").status_code == 409
        assert client.post(f"/api/v1/admin/model-configs/{rf_id}/default").status_code == 409

        # Disable active default local_docs (no deadlock!) -> global knowledge becomes off
        tog_off = client.post(f"/api/v1/admin/model-configs/{local_id}/toggle")
        assert tog_off.status_code == 200
        assert tog_off.json()["model_config"]["is_enabled"] is False
        assert tog_off.json()["model_config"]["is_default"] is False
        assert state.config.knowledge.enabled is False

        # Now enabling and defaulting RAGFlow succeeds
        assert client.post(f"/api/v1/admin/model-configs/{rf_id}/default").status_code == 200
        assert state.config.knowledge.provider == "ragflow"
        assert state.config.knowledge.enabled is True


async def test_invalidate_model_instance_defers_aclose_until_in_flight_turn_finishes(tmp_path: Path, monkeypatch):
    from runtime.server import RuntimeState

    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "studio.db"))
    state = RuntimeState(load_config())
    closed: list[str] = []

    class FakePooledLLM:
        def __init__(self, label: str) -> None:
            self.label = label

        async def aclose(self) -> None:
            closed.append(self.label)

    old_inst = FakePooledLLM("old")
    state._model_instances["cfg_1"] = old_inst
    state._pooled_instance_ids.add(id(old_inst))

    leased = state.acquire_model_instance(old_inst)
    assert leased is old_inst

    # Invalidate while in-flight turn holds a lease -> must NOT close yet
    await state.invalidate_model_instance("cfg_1")
    assert closed == []
    assert "cfg_1" not in state._model_instances

    # Release lease -> retired instance closes immediately
    await state.release_model_instance(leased)
    assert closed == ["old"]
    assert not state._retired_instances
    assert not state._model_refcounts

    # Unleased invalidation closes immediately
    new_inst = FakePooledLLM("new")
    state._model_instances["cfg_1"] = new_inst
    state._pooled_instance_ids.add(id(new_inst))
    await state.invalidate_model_instance("cfg_1")
    assert closed == ["old", "new"]
    await state.aclose()


def test_session_interrupt_hits_active_pipe_with_bound_llm(tmp_path: Path, monkeypatch):
    import asyncio
    from collections.abc import AsyncIterator

    from runtime.contracts import LLMEvent
    from runtime.providers.llm.base import LLMInterrupted
    from runtime.server import SessionRecord

    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "studio.db"))
    cfg = load_config()
    cfg.lipsync.backend = "mock"
    app = create_app(cfg)

    with TestClient(app) as client:
        state = client.app.state.runtime
        created = client.post("/api/v1/session", json={"backend": "mock"}).json()
        sid = created["session_id"]
        rec: SessionRecord = state.sessions[sid]

        # Configure global LLM key so WS chat check passes, but track whether global vs bound LLM got interrupted.
        global_interrupted: list[str | None] = []
        bound_interrupted: list[str | None] = []

        state.llm.configure(base_url="http://127.0.0.1:11434/v1", model="global-model")
        orig_global_interrupt = state.llm.interrupt

        async def track_global(request_id: str | None = None) -> int:
            global_interrupted.append(request_id)
            return await orig_global_interrupt(request_id)

        monkeypatch.setattr(state.llm, "interrupt", track_global)

        class BoundSlowLLM:
            is_configured = True

            def __init__(self) -> None:
                self.stop = asyncio.Event()

            async def interrupt(self, request_id: str | None = None) -> int:
                bound_interrupted.append(request_id)
                self.stop.set()
                return 1

            async def stream(
                self,
                messages,
                tools=None,
                deadline=None,
                *,
                request_id=None,
            ) -> AsyncIterator[LLMEvent]:
                yield LLMEvent(kind="delta", text="[emo:explain] 正在流式输出")
                await self.stop.wait()
                raise LLMInterrupted("stopped")

        bound_llm = BoundSlowLLM()
        mc_resp = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "llm",
                "provider_id": "openai_compat",
                "name": "Bound Local",
                "mode": "local",
                "params": {"base_url": "http://127.0.0.1:11434/v1", "model": "bound-model"},
            },
        )
        assert mc_resp.status_code == 201
        mc_id = mc_resp.json()["model_config"]["id"]
        state._model_instances[mc_id] = bound_llm
        state._pooled_instance_ids.add(id(bound_llm))

        role_id = client.get("/api/v1/admin/roles").json()["roles"][0]["id"]
        assert client.put(f"/api/v1/admin/roles/{role_id}", json={"llm_config_id": mc_id}).status_code == 200
        rec.role_id = role_id

        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            ws.send_json({"type": "chat", "turn_id": "turn-bound-1", "text": "开始长讲解"})
            # Wait until first delta arrives (turn is actively streaming on bound_llm)
            got_delta = False
            for _ in range(10):
                ev = ws.receive_json()
                if ev["kind"] == "delta":
                    got_delta = True
                    break
            assert got_delta

            # Interrupt via HTTP endpoint must hit rec.active_pipe -> bound_llm
            ir = client.post(f"/api/v1/session/{sid}/interrupt")
            assert ir.status_code == 200
            assert ir.json()["avatar_id"] == state.profile.idle_avatar_id

        assert "turn-bound-1" in bound_interrupted
        assert "turn-bound-1" not in global_interrupted


def test_api_key_env_allowlist_blocks_sensitive_host_envs(tmp_path: Path, monkeypatch):
    from runtime.providers.factory import resolve_secret

    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "studio.db"))
    monkeypatch.setenv("HF_TOKEN", "hf_super_secret")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws_super_secret")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_super_secret")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/etc/gcp.json")
    monkeypatch.setenv("TALKALIVE_ADMIN_TOKEN", "admin_secret_never_leak")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-allowed")
    monkeypatch.setenv("CUSTOM_LLM_API_KEY", "sk-custom-allowed")

    # resolve_secret itself blocks sensitive env vars even if present in a row
    for blocked_env in (
        "HF_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ACCESS_KEY_ID",
        "GITHUB_TOKEN",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "TALKALIVE_ADMIN_TOKEN",
        "PATH",
    ):
        assert resolve_secret({"id": "x", "api_key_env": blocked_env}) == ("", "none"), f"{blocked_env} must be blocked"

    assert resolve_secret({"id": "x", "api_key_env": "DEEPSEEK_API_KEY"}) == ("sk-deepseek-allowed", "env")
    assert resolve_secret({"id": "x", "api_key_env": "CUSTOM_LLM_API_KEY"}) == ("sk-custom-allowed", "env")

    # Clear admin token for zero-login API check
    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    cfg = load_config()
    cfg.admin.admin_token = ""
    app = create_app(cfg)
    with TestClient(app) as client:
        for blocked_env in ("HF_TOKEN", "AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN", "GOOGLE_APPLICATION_CREDENTIALS", "TALKALIVE_ADMIN_TOKEN"):
            r_create = client.post(
                "/api/v1/admin/model-configs",
                json={
                    "slot": "llm",
                    "provider_id": "openai_compat",
                    "name": f"Bad-{blocked_env}",
                    "params": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
                    "api_key_env": blocked_env,
                },
            )
            assert r_create.status_code == 422, f"create should reject {blocked_env}"
            r_draft = client.post(
                "/api/v1/admin/model-configs/test-draft",
                json={
                    "slot": "llm",
                    "provider_id": "openai_compat",
                    "params": {"base_url": "http://127.0.0.1:1/v1", "model": "gpt-4o-mini"},
                    "api_key_env": blocked_env,
                },
            )
            assert r_draft.status_code == 422, f"test-draft should reject {blocked_env}"


def test_startup_syncs_default_model_config_to_runtime_state(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "studio.db"))

    cfg1 = load_config()
    app1 = create_app(cfg1)
    with TestClient(app1) as client:
        resp = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "llm",
                "provider_id": "openai_compat",
                "name": "Local vLLM Default",
                "mode": "local",
                "params": {"base_url": "http://192.168.1.88:8000/v1", "model": "Qwen/Qwen2.5-14B-Instruct"},
                "is_enabled": True,
                "is_default": True,
            },
        )
        assert resp.status_code == 201

    # Simulate restart on the same SQLite DB
    cfg2 = load_config()
    app2 = create_app(cfg2)
    with TestClient(app2) as client2:
        st = client2.app.state.runtime
        assert st.llm.base_url == "http://192.168.1.88:8000/v1"
        assert st.llm.model == "Qwen/Qwen2.5-14B-Instruct"
        assert st.llm.is_configured is True


def test_ws_chat_allows_role_bound_local_vllm_when_global_llm_unconfigured(tmp_path: Path, monkeypatch):
    from collections.abc import AsyncIterator

    from runtime.contracts import LLMEvent

    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "studio.db"))
    cfg = load_config()
    cfg.llm.openai_compat.base_url = "https://api.openai.com/v1"
    cfg.llm.openai_compat.api_key = ""
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.lipsync.backend = "mock"
    app = create_app(cfg)

    with TestClient(app) as client:
        state = client.app.state.runtime
        assert state.llm.is_configured is False

        # Bind a local vLLM model config (no key required) to a role
        mc_resp = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "llm",
                "provider_id": "openai_compat",
                "name": "Role Local vLLM",
                "mode": "local",
                "params": {"base_url": "http://192.168.1.50:8000/v1", "model": "Qwen/Qwen2.5-7B-Instruct"},
                "is_enabled": True,
                "is_default": False,
            },
        )
        assert mc_resp.status_code == 201
        mc_id = mc_resp.json()["model_config"]["id"]

        roles = client.get("/api/v1/admin/roles").json()["roles"]
        unbound_role = roles[0]
        local_role = client.post(
            "/api/v1/admin/roles",
            json={
                "name": "本地模型角色",
                "avatar_id": unbound_role["avatar_id"],
                "voice_id": unbound_role["voice_id"],
                "llm_config_id": mc_id,
                "system_prompt": "你是本地模型助手。",
            },
        ).json()["role"]

        # Stub the pooled OpenAICompatLLM.stream created for mc_id (keeping real is_configured property!)
        real_local_llm = state._get_or_create_singleton_instance(mc_resp.json()["model_config"])
        assert real_local_llm.is_configured is True

        async def fake_stream(messages, tools=None, deadline=None, *, request_id=None) -> AsyncIterator[LLMEvent]:
            yield LLMEvent(kind="delta", text="[emo:happy] 本地模型响应成功！")

        monkeypatch.setattr(real_local_llm, "stream", fake_stream)

        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            # Role bound to local vLLM succeeds even though global state.llm has no key
            ws.send_json({"type": "chat", "turn_id": "t-local", "role_id": local_role["id"], "text": "你好"})
            events = []
            for _ in range(10):
                ev = ws.receive_json()
                events.append(ev)
                if ev["kind"] in {"completed", "error"}:
                    break
            assert not any(e["kind"] == "error" for e in events), events
            assert any(e["kind"] == "completed" and "本地模型响应成功" in e["text"] for e in events)

            # Unbound role still hits NO_LLM_KEY when global LLM is unconfigured
            ws.send_json({"type": "chat", "turn_id": "t-unbound", "role_id": unbound_role["id"], "text": "你好"})
            err_ev = ws.receive_json()
            assert err_ev["kind"] == "error"
            assert err_ev["metadata"]["code"] == "NO_LLM_KEY"


def test_p1_7_model_configs_exposes_effective_runtime_slots_without_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1-7: /api/v1/admin/model-configs surfaces active YAML/env/db runtime slots with zero secrets."""
    secret = "sk-never-leak-effective-slot-999"
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "eff.db"))
    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("KNOWLEDGE_ENABLED", raising=False)

    cfg = load_config()
    cfg.admin.db_path = str(tmp_path / "eff.db")
    cfg.llm.openai_compat.base_url = "http://127.0.0.1:50013/v1"
    cfg.llm.openai_compat.model = "qwen3.8-27b"
    cfg.llm.openai_compat.api_key = secret
    cfg.knowledge.enabled = True
    cfg.knowledge.provider = "local_docs"
    cfg.tts.enabled = True
    cfg.tts.provider = "qwen3_tts"
    cfg.tts.qwen3_tts.base_url = "http://127.0.0.1:8092"
    cfg.tts.qwen3_tts.model = "Qwen3-TTS-12Hz-1.7B-Base"

    with TestClient(create_app(cfg), base_url="http://127.0.0.1:8000") as client:
        resp = client.get("/api/v1/admin/model-configs")
        assert resp.status_code == 200
        body = resp.json()
        assert secret not in json.dumps(body)
        eff = body["effective_runtime_slots"]
        assert eff["llm"]["enabled"] is True
        assert eff["llm"]["provider"] == "openai_compat"
        assert eff["llm"]["model"] == "qwen3.8-27b"
        assert eff["llm"]["base_url"] == "http://127.0.0.1:50013/v1"
        assert eff["llm"]["source"] == "yaml"
        assert "api_key" not in eff["llm"]

        assert eff["knowledge"]["enabled"] is True
        assert eff["knowledge"]["provider"] == "local_docs"
        assert eff["knowledge"]["source"] == "yaml"

        assert eff["tts"]["enabled"] is True
        assert eff["tts"]["provider"] == "qwen3_tts"
        assert eff["tts"]["base_url"] == "http://127.0.0.1:8092"

        # Enabling a DB default overrides source to "db"
        created = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "llm",
                "provider_id": "openai_compat",
                "name": "DB LLM",
                "params": {"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5"},
                "is_enabled": True,
                "is_default": True,
            },
        )
        assert created.status_code == 201
        eff2 = client.get("/api/v1/admin/model-configs").json()["effective_runtime_slots"]
        assert eff2["llm"]["source"] == "db"
        assert eff2["llm"]["model"] == "qwen2.5"
        assert eff2["llm"]["base_url"] == "http://127.0.0.1:11434/v1"

