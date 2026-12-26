"""Boundary tests for provider SSRF guards, model_configs routes, TurnPipeline degradation, and EmotionPrefixParser."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from runtime.config import load_config
from runtime.contracts import AgentRequest, AudioChunk, KnowledgeHit, LLMEvent, PCMFormat
from runtime.emotions import EmotionPrefixParser, EmotionTextFilter, load_emotion_profile
from runtime.pipeline import TurnPipeline, _drain_ready_sentences, sanitize_text_for_tts
from runtime.providers.base import (
    URLValidationError,
    validate_http_url,
    validate_safe_http_url,
    validate_ws_url,
)
from runtime.providers.lipsync.mock import MockLipSyncProvider
from runtime.providers.llm.base import BaseLLMProvider
from runtime.providers.tts.base import BaseTTSProvider
from runtime.server import create_app


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://0251.0376.0251.0376/latest/meta-data/",
        "http://0xa9fea9fe/latest/meta-data/",
        "http://2852039166/latest/meta-data/",
        "http://[::ffff:169.254.169.254]/",
        "http://0.0.0.0:8000/",
        "http://[::]:8000/",
        "http://224.0.0.1/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://user:pass@api.example.com/v1",
        "ftp://api.example.com/file",
    ],
)
def test_validate_http_url_blocks_obfuscated_metadata_and_disallowed_ips(bad_url: str) -> None:
    with pytest.raises(ValueError):
        validate_http_url(bad_url)


def test_validate_safe_http_url_and_ws_url_fail_closed_on_dns_and_private_ips() -> None:
    # DNS rebinding to RFC1918 or metadata IP blocked
    for rebind_ip in ("10.0.0.5", "127.0.0.1", "169.254.169.254", "::1", "::ffff:127.0.0.1"):
        with pytest.raises(URLValidationError) as exc:
            validate_safe_http_url(
                "https://rebind.example.com/api",
                resolve_host=lambda _h, ip=rebind_ip: [ip],
            )
        assert exc.value.code == "ssrf_blocked"

    # DNS failure / empty answer -> fail closed
    def _dns_fail(_h: str) -> list[str]:
        raise OSError("nxdomain")

    with pytest.raises(URLValidationError) as exc_dns:
        validate_safe_http_url("https://missing.example.com/api", resolve_host=_dns_fail)
    assert exc_dns.value.code == "ssrf_blocked"

    with pytest.raises(URLValidationError):
        validate_safe_http_url("https://empty.example.com/api", resolve_host=lambda _h: [])

    # Valid public IP passes
    assert (
        validate_safe_http_url(
            "https://api.example.com/v1/",
            resolve_host=lambda _h: ["93.184.216.34"],
        )
        == "https://api.example.com/v1"
    )

    # WebSocket URL validator blocks loopback/private by default, allows when allow_private_hosts=True
    with pytest.raises(URLValidationError):
        validate_ws_url("ws://127.0.0.1:10095/ws")
    with pytest.raises(URLValidationError):
        validate_ws_url("ws://localhost:10095/ws")
    assert validate_ws_url("ws://127.0.0.1:10095/ws", allow_private_hosts=True) == "ws://127.0.0.1:10095/ws"
    # Even with allow_private_hosts=True, cloud metadata MUST stay blocked
    with pytest.raises(URLValidationError):
        validate_ws_url("ws://169.254.169.254/ws", allow_private_hosts=True)


def test_model_configs_routes_enforce_ssrf_quicktalk_gate_and_knowledge_mutex(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("ENABLE_QUICKTALK", raising=False)
    cfg = load_config()
    cfg.admin.db_path = str(tmp_path / "studio.db")
    cfg.lipsync.backend = "mock"
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"

    app = create_app(cfg)
    with TestClient(app) as client:
        # 1. QuickTalk blocked without ENABLE_QUICKTALK=1 -> 403
        r_qt = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "lipsync",
                "provider_id": "livetalking",
                "name": "QT Blocked",
                "params": {"backend": "quicktalk", "base_url": "http://127.0.0.1:8010"},
            },
        )
        assert r_qt.status_code == 403

        # 2. Tools searxng_url / news_rss_url pointing to loopback/private blocked -> 422
        for bad_param in (
            {"searxng_url": "http://127.0.0.1:8888"},
            {"searxng_url": "http://localhost:8888"},
            {"news_rss_url": "http://10.0.0.9/feed.xml"},
        ):
            r_ssrf = client.post(
                "/api/v1/admin/model-configs",
                json={"slot": "tools", "provider_id": "default", "name": "BadTool", "params": bad_param},
            )
            assert r_ssrf.status_code == 422, f"{bad_param}: {r_ssrf.text}"

        # 3. Knowledge mutex: enabling local_docs and ragflow simultaneously -> 409 KNOWLEDGE_MUTEX
        r_local = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "knowledge",
                "provider_id": "local_docs",
                "name": "LocalKB",
                "params": {},
                "is_enabled": True,
            },
        )
        assert r_local.status_code == 201
        r_rf = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "knowledge",
                "provider_id": "ragflow",
                "name": "RAGFlowKB",
                "params": {"base_url": "http://127.0.0.1:9380"},
                "is_enabled": True,
            },
        )
        assert r_rf.status_code == 409
        assert r_rf.json()["code"] == "KNOWLEDGE_MUTEX"


def test_pipeline_tts_sanitizer_and_sentence_splitter_boundaries() -> None:
    # Nested Markdown, code fences, links, images, pure punctuation
    raw = "```python\nprint(1)\n```\n### 标题\n- ***重点*** 看 [文档](https://example.com) ![图](a.png)"
    assert sanitize_text_for_tts(raw) == "标题 重点 看 文档 图"
    assert sanitize_text_for_tts("```code only``` *** --- !!!") == ""
    assert sanitize_text_for_tts("") == ""

    # First-clause weak-comma split respects min_chars, subsequent clauses split only on strong punctuation
    ready, rem, allow = _drain_ready_sentences("你好，世界，这是第二句。尾段", allow_first_clause=True, first_clause_min_chars=3)
    assert ready == ["你好，", "世界，这是第二句。"]
    assert rem == "尾段"
    assert allow is False

    # Short first clause (< min_chars) waits for next comma or strong boundary
    ready2, rem2, _ = _drain_ready_sentences("嗯，再等等，这就来。", allow_first_clause=True, first_clause_min_chars=5)
    assert ready2 == ["嗯，再等等，", "这就来。"]
    assert rem2 == ""

    # Decimal number 3.14 must NOT split mid-number, while period + space DOES split
    ready3, rem3, _ = _drain_ready_sentences("Pi is 3.14 approx. Next", allow_first_clause=False, first_clause_min_chars=0)
    assert ready3 == ["Pi is 3.14 approx."]
    assert rem3 == " Next"


@pytest.mark.asyncio
async def test_pipeline_kb_timeout_and_tts_failure_graceful_degradation() -> None:
    class _SlowKB:
        async def aretrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
            await asyncio.sleep(0.5)
            return []

    class _BoomTTS(BaseTTSProvider):
        provider_id = "boom_tts"

        async def synthesize(self, text: str, voice: str = "") -> AsyncIterator[AudioChunk]:
            raise RuntimeError("upstream TTS 503")
            yield AudioChunk(data=b"", format=PCMFormat())  # pragma: no cover

    class _SimpleLLM(BaseLLMProvider):
        provider_id = "simple_llm"

        async def stream(self, messages, tools=None, deadline=None, *, request_id=None):
            yield LLMEvent(kind="delta", text="[emo:happy] 即使知识库超时、TTS 失败，字幕依然完整输出。")
            yield LLMEvent(kind="completed")

    profile = load_emotion_profile()
    ls_sess = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    try:
        # Case A: KB timeout -> error_code == "kb_timeout", turn still completes
        pipe_kb = TurnPipeline(
            llm=_SimpleLLM(),
            tts_factory=lambda: _BoomTTS(),
            knowledge=_SlowKB(),  # type: ignore[arg-type]
            tools=None,
            emotion_profile=profile,
            knowledge_timeout_s=0.05,
        )
        evs_kb = [
            ev
            async for ev in pipe_kb.run_turn(
                AgentRequest(session_id="s-deg-1", turn_id="t-deg-1", text="hi"),
                lipsync_session=ls_sess,
            )
        ]
        done_kb = [e for e in evs_kb if e.kind == "completed"][-1]
        assert done_kb.metadata["metrics"]["error_code"] == "kb_timeout"
        assert "字幕依然完整输出" in done_kb.text

        # Case B: KB None + TTS failure -> error_code == "tts_error", turn still completes
        pipe_tts = TurnPipeline(
            llm=_SimpleLLM(),
            tts_factory=lambda: _BoomTTS(),
            knowledge=None,
            tools=None,
            emotion_profile=profile,
        )
        evs_tts = [
            ev
            async for ev in pipe_tts.run_turn(
                AgentRequest(session_id="s-deg-2", turn_id="t-deg-2", text="hi"),
                lipsync_session=ls_sess,
            )
        ]
        done_tts = [e for e in evs_tts if e.kind == "completed"][-1]
        assert done_tts.metadata["metrics"]["error_code"] == "tts_error"
        assert "字幕依然完整输出" in done_tts.text
    finally:
        await ls_sess.close()


def test_emotion_prefix_parser_char_by_char_mismatched_brackets_and_128_cap() -> None:
    profile = load_emotion_profile()
    parser = EmotionPrefixParser(profile)
    # 1. Char-by-char streaming across [emo:welcome], (emo:happy), mismatched [emo:nod), and >128-char malformed tag
    stream = (
        "[emo:welcome] 你好😊"
        "(emo:happy)开心"
        "[emo:nod)继续"
        "[emo:" + "z" * 135 + "tail]恢复"
        "[普通标注]第1\ufe0f\u20e3名第2名"
    )
    emos: list[str] = []
    texts: list[str] = []
    for ch in stream:
        for ev in parser.observe(ch, final=False):
            if ev.kind == "avatar.emotion":
                emos.append(ev.metadata["emo"])
            elif ev.kind == "delta":
                texts.append(ev.text)
    for ev in parser.observe("", final=True):
        if ev.kind == "avatar.emotion":
            emos.append(ev.metadata["emo"])
        elif ev.kind == "delta":
            texts.append(ev.text)

    # Mismatched [emo:nod) is stripped from text WITHOUT emitting 'nod' cue
    assert emos == ["welcome", "happy"]
    assert "".join(texts) == "你好开心继续恢复[普通标注]第名第2名"

    # 2. Malformed >128-char tag terminated by newline preserves subsequent line
    flt = EmotionTextFilter()
    out = flt.feed("[emo:" + "a" * 140) + flt.feed("more\n下一行") + flt.finish()
    assert out == "\n下一行"
