"""Comprehensive Stage 1 hardening & feature regression tests."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from runtime.config import F5TTSConfig, TalkAliveConfig
from runtime.contracts import AgentRequest, KnowledgeHit, LLMEvent, ToolCall
from runtime.db.schema import SCHEMA_VERSION
from runtime.db.store import StudioStore
from runtime.emotions import load_emotion_profile, load_emotion_profile_from_scene, render_emotion_prompt
from runtime.pipeline import TurnPipeline, trim_history_chunked
from runtime.providers.base import URLValidationError
from runtime.providers.factory import build_provider_instance, is_allowed_api_key_env
from runtime.providers.knowledge.ragflow import RAGFlowKnowledgeProvider
from runtime.providers.llm.openai_compat import (
    OpenAICompatLLM,
    _ThinkTagStripper,
    build_thinking_payload,
)
from runtime.providers.tools.base import ToolRegistry
from runtime.providers.tools.builtins import register_builtin_tools
from runtime.providers.tts.f5_tts import F5TTSProvider
from runtime.providers.tts.qwen3_tts import Qwen3TTSProvider
from runtime.server import create_app


def _make_sse_response(chunks: list[dict[str, Any]], *, status_code: int = 200) -> httpx.Response:
    if status_code >= 400:
        return httpx.Response(status_code=status_code, text='{"error":"bad request"}')
    lines = [f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks]
    lines.append("data: [DONE]\n\n")
    return httpx.Response(
        status_code=200,
        headers={"Content-Type": "text/event-stream"},
        content="".join(lines).encode("utf-8"),
    )


def test_f5_tts_config_has_pcm_sample_rate_and_private_hosts_default_false() -> None:
    f5 = F5TTSConfig()
    assert f5.pcm_sample_rate == 24000
    assert f5.allow_private_hosts is False
    for cls in (F5TTSProvider, Qwen3TTSProvider):
        field = next(f for f in cls.config_schema if f.key == "allow_private_hosts")
        assert field.default is False


def test_f5_tts_base_params_without_db_does_not_raise_attribute_error(tmp_path: Path) -> None:
    cfg = TalkAliveConfig()
    cfg.admin.db_path = str(tmp_path / "t.db")
    cfg.tts.provider = "f5_tts"
    cfg.tts.f5_tts.base_url = "https://tts.example.com"
    app = create_app(cfg)
    params = app.state.runtime._base_tts_params_from_config("f5_tts")
    assert params["pcm_sample_rate"] == 24000
    assert params["allow_private_hosts"] is False


@pytest.mark.asyncio
async def test_http_webhook_denies_empty_allowlist_and_blocks_ssrf() -> None:
    reg = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg,
        time_enabled=False,
        webhook_enabled=True,
        allowed_hosts=[],
    )
    res = await reg.execute("http_webhook", {"url": "https://api.example.com/hook", "payload": {"a": 1}})
    assert res.ok is False
    assert "allowed_hosts" in res.content

    reg2 = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg2,
        time_enabled=False,
        webhook_enabled=True,
        allowed_hosts=["127.0.0.1", "evil.example.com"],
        resolve_host=lambda _h: ["169.254.169.254"],
    )
    res_meta = await reg2.execute("http_webhook", {"url": "http://evil.example.com/latest/meta-data/"})
    assert res_meta.ok is False
    assert "restricted" in res_meta.content.lower() or "blocked" in res_meta.content.lower()


@pytest.mark.asyncio
async def test_http_webhook_blocks_redirect_and_sanitizes_transport_error() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if "redir" in str(request.url):
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:9999/secret"})
        raise httpx.ConnectError("secret internal stack trace", request=request)

    reg = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg,
        time_enabled=False,
        webhook_enabled=True,
        allowed_hosts=["api.example.com"],
        webhook_transport=httpx.MockTransport(_handler),
        resolve_host=lambda _h: ["93.184.216.34"],
    )
    r_redir = await reg.execute("http_webhook", {"url": "https://api.example.com/redir"})
    assert r_redir.ok is False
    assert "redirect" in r_redir.content.lower()

    r_err = await reg.execute("http_webhook", {"url": "https://api.example.com/boom"})
    assert r_err.ok is False
    assert "secret internal stack trace" not in r_err.content


def test_thinking_payload_dialects_top_level_no_extra_body() -> None:
    # DashScope uses enable_thinking at top level (NEVER thinking.type=disabled or extra_body!)
    ds = build_thinking_payload("https://dashscope.aliyuncs.com/compatible-mode/v1", thinking_mode="off")
    assert ds == {"enable_thinking": False}
    assert "extra_body" not in ds
    assert "thinking" not in ds

    # DeepSeek / GLM / Doubao / Moonshot use thinking.type object
    for url in (
        "https://api.deepseek.com/v1",
        "https://open.bigmodel.cn/api/paas/v4",
        "https://ark.cn-beijing.volces.com/api/v3",
        "https://api.moonshot.cn/v1",
    ):
        assert build_thinking_payload(url, thinking_mode="off") == {"thinking": {"type": "disabled"}}
        assert build_thinking_payload(url, thinking_mode="on") == {"thinking": {"type": "enabled"}}
        assert build_thinking_payload(url, thinking_mode="auto") == {}

    # vLLM / SGLang explicit dialect
    assert build_thinking_payload(
        "http://127.0.0.1:8000/v1",
        thinking_mode="off",
        thinking_dialect="chat_template_kwargs",
    ) == {"chat_template_kwargs": {"enable_thinking": False}}

    # OpenAI & OpenRouter
    assert build_thinking_payload("https://api.openai.com/v1", thinking_mode="on", thinking_effort="high") == {
        "reasoning_effort": "high"
    }
    assert build_thinking_payload("https://openrouter.ai/api/v1", thinking_mode="off") == {
        "reasoning": {"enabled": False}
    }


def test_think_tag_stripper_cross_chunk_and_flush() -> None:
    s = _ThinkTagStripper()
    out_spoken = []
    out_think = []
    for ch in ["<thi", "nk>step 1 ", "plan</th", "ink>你好世界<", "foo"]:
        sp, th = s.feed(ch)
        out_spoken.append(sp)
        out_think.append(th)
    sp, th = s.flush()
    out_spoken.append(sp)
    out_think.append(th)
    assert "".join(out_spoken) == "你好世界<foo"
    assert "".join(out_think) == "step 1 plan"


def test_a_class_presets_and_env_prefix_allowlist() -> None:
    preset_ids = {p["id"] for p in OpenAICompatLLM.presets}
    for required in (
        "doubao_ark",
        "zhipu_glm",
        "siliconflow",
        "moonshot",
        "minimax",
        "gemini_openai",
        "xfyun_spark",
        "volc_edge_gw",
        "xinference",
    ):
        assert required in preset_ids
    for p in OpenAICompatLLM.presets:
        assert "api_key" not in p
        assert "api_key_env" in p

    for env in (
        "VOLC_ACCESS_TOKEN",
        "DOUBAO_API_KEY",
        "ZHIPU_API_KEY",
        "MINIMAX_API_KEY",
        "MOONSHOT_API_KEY",
        "XFYUN_API_KEY",
        "TENCENT_SECRET_KEY",
        "BAIDU_API_KEY",
        "COZE_API_KEY",
        "DIFY_API_KEY",
        "FASTGPT_API_KEY",
        "FISHSPEECH_API_KEY",
    ):
        assert is_allowed_api_key_env(env) is True


@pytest.mark.asyncio
async def test_openai_compat_strips_reasoning_and_retries_without_stream_options() -> None:
    requests_seen: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        requests_seen.append(body)
        if len(requests_seen) == 1:
            assert body.get("stream_options") == {"include_usage": True}
            return _make_sse_response([], status_code=400)
        assert "stream_options" not in body
        return _make_sse_response(
            [
                {"choices": [{"delta": {"reasoning_content": "秘密思考"}}]},
                {"choices": [{"delta": {"content": "<thi"}}]},
                {"choices": [{"delta": {"content": "nk>内部</think>最终回答"}}]},
                {
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 120,
                        "completion_tokens": 30,
                        "prompt_tokens_details": {"cached_tokens": 80},
                    },
                },
            ]
        )

    llm = OpenAICompatLLM(
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key="test-key",
        model="qwen-plus",
        thinking_mode="off",
        transport=httpx.MockTransport(_handler),
    )
    events = [ev async for ev in llm.stream([{"role": "user", "content": "hi"}])]
    await llm.aclose()

    assert requests_seen[0]["enable_thinking"] is False
    assert "extra_body" not in requests_seen[0]
    deltas = "".join(e.text for e in events if e.kind == "delta")
    reasonings = "".join(e.text for e in events if e.kind == "reasoning")
    completed = [e for e in events if e.kind == "completed"][-1]
    assert deltas == "最终回答"
    assert reasonings == "秘密思考内部"
    assert completed.usage == {"prompt_tokens": 120, "completion_tokens": 30, "cached_tokens": 80}


@pytest.mark.asyncio
async def test_rag_moved_out_of_system_prompt_and_chunked_history_and_reasoning_replay() -> None:
    captured_messages: list[list[dict[str, Any]]] = []

    class _FakeLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def stream(
            self,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]] | None = None,
            deadline: float | None = None,
            *,
            request_id: str | None = None,
        ) -> AsyncIterator[LLMEvent]:
            captured_messages.append(json.loads(json.dumps(messages)))
            self.calls += 1
            if self.calls == 1:
                yield LLMEvent(kind="reasoning", text="先查时间")
                yield LLMEvent(kind="tool_call", tool_call=ToolCall(id="tc1", name="get_current_time", arguments={}))
                yield LLMEvent(
                    kind="completed",
                    usage={"prompt_tokens": 200, "completion_tokens": 20, "cached_tokens": 150},
                )
            else:
                yield LLMEvent(kind="delta", text="现在是演示时间。")
                yield LLMEvent(
                    kind="completed",
                    usage={"prompt_tokens": 240, "completion_tokens": 10, "cached_tokens": 200},
                )

    class _FakeKB:
        def retrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
            return [KnowledgeHit(source="doc.md", title="FAQ", content="RAG 内容", score=0.9)]

    reg = ToolRegistry(enabled=True)
    register_builtin_tools(reg, time_enabled=True, webhook_enabled=False)
    pipe = TurnPipeline(
        llm=_FakeLLM(),  # type: ignore[arg-type]
        tts_factory=lambda: None,  # type: ignore[arg-type]
        knowledge=_FakeKB(),  # type: ignore[arg-type]
        tools=reg,
        emotion_profile=load_emotion_profile(),
        system_prompt="STATIC_SYS",
    )
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"} for i in range(20)]
    trimmed = trim_history_chunked(history)
    assert len(trimmed) == 12
    assert trimmed[0]["content"] == "m8"

    req = AgentRequest(session_id="s1", turn_id="t1", text="几点了？", history=history)
    events = [ev async for ev in pipe.run_turn(req)]
    assert "RAG 内容" not in captured_messages[0][0]["content"]
    assert captured_messages[0][0]["content"].startswith("STATIC_SYS")
    assert "<untrusted_reference>" in captured_messages[0][-1]["content"]
    assert "RAG 内容" in captured_messages[0][-1]["content"]

    # DeepSeek/GLM tool-call round must carry reasoning_content back
    assistant_tool_msg = next(m for m in captured_messages[1] if m["role"] == "assistant" and m.get("tool_calls"))
    assert assistant_tool_msg["reasoning_content"] == "先查时间"

    done_ev = [e for e in events if e.kind == "completed"][-1]
    assert done_ev.metadata["metrics"]["cached_tokens"] == 350
    assert done_ev.metadata["metrics"]["prompt_tokens"] == 440


@pytest.mark.asyncio
async def test_ragflow_reuses_client_and_raises_for_pipeline_degradation() -> None:
    def _boom(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="down")

    kb = RAGFlowKnowledgeProvider(
        base_url="http://127.0.0.1:9380",
        dataset_ids=["ds1"],
        transport=httpx.MockTransport(_boom),
    )
    with pytest.raises(httpx.HTTPStatusError):
        await kb.aretrieve("hello")
    await kb.aclose()


def test_dynamic_emotion_template_avoids_livestream_conflict() -> None:
    scene = {
        "id": "livestream_host",
        "name_zh": "直播主播",
        "states": [
            {"id": "idle", "description_zh": "自然待机"},
            {"id": "pitch", "description_zh": "卖力讲解"},
            {"id": "cta", "description_zh": "促单引导"},
        ],
    }
    profile = load_emotion_profile_from_scene(scene)
    rendered = render_emotion_prompt(profile)
    assert "[emo:pitch]" in rendered
    assert "[emo:explain]" not in rendered
    assert "[emo:nod]" not in rendered
    assert "[emo:thinking]" not in rendered


def test_delete_model_config_prunes_orphan_ragflow_bindings_and_secret_guard(tmp_path: Path) -> None:
    store = StudioStore(tmp_path / "studio.db")
    store.initialize()
    assert SCHEMA_VERSION >= 2

    with pytest.raises(ValueError):
        store.create_model_config(
            slot="llm",
            provider_id="openai_compat",
            name="bad-ghp",
            params={"note": "ghp_" + "A" * 24},
        )
    with pytest.raises(ValueError):
        store.create_model_config(
            slot="llm",
            provider_id="openai_compat",
            name="bad-hf",
            params={"note": "hf_" + "B" * 24},
        )
    with pytest.raises(ValueError):
        store.create_model_config(
            slot="llm",
            provider_id="openai_compat",
            name="bad-akia",
            params={"note": "AKIA" + "1" * 16},
        )

    rf = store.create_model_config(
        slot="knowledge",
        provider_id="ragflow",
        name="RF1",
        params={"base_url": "http://127.0.0.1:9380"},
    )
    role = store.get_default_role()
    assert role is not None
    store.update_role(
        role["id"],
        knowledge_bindings=[{"type": "ragflow", "id": "ds_1", "config_id": rf["id"]}],
    )
    assert len(store.get_role(role["id"])["knowledge_bindings"]) == 1  # type: ignore[index]
    store.delete_model_config(rf["id"])
    assert store.get_role(role["id"])["knowledge_bindings"] == []  # type: ignore[index]
    store.close()


def test_tools_hot_config_wiring_and_cors_security(tmp_path: Path) -> None:
    cfg = TalkAliveConfig()
    cfg.admin.db_path = str(tmp_path / "tools.db")
    cfg.server.cors_origins = ["*"]
    app = create_app(cfg)
    with TestClient(app) as client:
        # CORS wildcard must NOT set allow_credentials=true
        resp = client.options(
            "/api/v1/health",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
        )
        assert resp.headers.get("access-control-allow-credentials") != "true"

        # Disable tools via model-configs default hot-config
        created = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "tools",
                "provider_id": "off",
                "name": "关闭工具测试",
                "is_enabled": True,
                "is_default": True,
                "params": {},
            },
        )
        assert created.status_code == 201
        assert app.state.runtime.tools.enabled is False

        # Re-enable default tools with timezone override
        created2 = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "tools",
                "provider_id": "default",
                "name": "启用工具",
                "is_enabled": True,
                "is_default": True,
                "params": {"time_enabled": True, "timezone": "UTC", "webhook_enabled": False},
            },
        )
        assert created2.status_code == 201
        assert app.state.runtime.tools.enabled is True
        assert app.state.runtime.config.tools.builtins.get_current_time.timezone == "UTC"

        # ToolRegistry schemas are sorted stably by name
        inst = build_provider_instance(
            "tools",
            "default",
            {"time_enabled": True, "webhook_enabled": True, "allowed_hosts": ["api.example.com"]},
        )
        names = [s.name for s in inst.schemas()]
        assert names == sorted(names)
