"""Tests for TalkAlive domain contracts and explicit allowlist Registry[T]."""

from __future__ import annotations

import pytest

from runtime.contracts import (
    AgentEvent,
    AgentRequest,
    AudioChunk,
    KnowledgeHit,
    LLMEvent,
    PCMFormat,
    ToolCall,
    ToolResult,
    Transcript,
)
from runtime.registry import Registry, RuntimeRegistries


def test_pcm_format_defaults_and_frame_math():
    fmt = PCMFormat()
    assert fmt.sample_rate == 16000
    assert fmt.channels == 1
    assert fmt.sample_width == 2
    assert fmt.frame_size == 2
    assert fmt.bytes_per_second == 32000
    assert fmt.frame_bytes(20) == 640
    assert fmt.samples_for_ms(20) == 320


def test_audio_chunk_validates_whole_samples():
    fmt = PCMFormat(sample_rate=16000, channels=1, sample_width=2)
    chunk = AudioChunk(data=b"\x00\x01" * 320, format=fmt, seq=1)
    assert chunk.sample_count == 320
    assert chunk.duration_ms == pytest.approx(20.0)

    with pytest.raises(ValueError, match="whole sample"):
        AudioChunk(data=b"\x00\x01\x02", format=fmt)


def test_agent_request_and_event_contracts():
    req = AgentRequest(
        session_id="sess-1",
        turn_id="turn-1",
        text="Hello TalkAlive",
        input_mode="text",
    )
    assert req.session_id == "sess-1"
    assert req.input_mode == "text"

    ev = AgentEvent(kind="avatar.emotion", metadata={"emo": "welcome", "source": "llm"})
    assert ev.kind == "avatar.emotion"
    assert ev.text == ""
    assert ev.metadata["emo"] == "welcome"

    tr = Transcript(text="hello", is_final=True)
    assert tr.text == "hello"

    hit = KnowledgeHit(source="faq.md", title="FAQ", content="TalkAlive", score=1.5)
    assert hit.score == 1.5

    tc = ToolCall(id="call_1", name="get_current_time", arguments={})
    llm_ev = LLMEvent(kind="tool_call", tool_call=tc)
    assert llm_ev.tool_call is not None and llm_ev.tool_call.name == "get_current_time"

    res = ToolResult(tool_call_id="call_1", name="get_current_time", content="2026-11-26T12:00:00+08:00")
    assert res.ok is True


def test_registry_explicit_allowlist_and_fresh_instances():
    reg: Registry[object] = Registry()
    reg.register("alpha", lambda: object(), implemented=True)
    reg.register("beta", lambda: object(), implemented=False)

    assert reg.available("alpha") is True
    assert reg.available("beta") is False
    assert reg.list_providers() == {"alpha": True, "beta": False}

    # Fresh instance per create()
    a1 = reg.create("alpha")
    a2 = reg.create("alpha")
    assert a1 is not a2

    # Unimplemented raises NotImplementedError on create()
    with pytest.raises(NotImplementedError):
        reg.create("beta")

    # Duplicate registration fails loudly
    with pytest.raises(ValueError, match="already registered"):
        reg.register("alpha", lambda: object())

    # Unknown name fails loudly
    with pytest.raises(ValueError, match="Unknown provider"):
        reg.create("unknown")


def test_runtime_registries_lifecycle_per_turn_vs_singleton():
    regs = RuntimeRegistries()
    regs.asr.register("mock_asr", lambda: object())
    regs.tts.register("mock_tts", lambda: object())
    regs.llm.register("mock_llm", lambda: object())
    regs.knowledge.register("mock_kb", lambda: object())
    regs.tools.register("mock_tools", lambda: object())

    # ASR & TTS are per-turn fresh instances
    assert regs.create_asr("mock_asr") is not regs.create_asr("mock_asr")
    assert regs.create_tts("mock_tts") is not regs.create_tts("mock_tts")

    # LLM, Knowledge, Tools are singletons
    assert regs.get_llm("mock_llm") is regs.get_llm("mock_llm")
    assert regs.get_knowledge("mock_kb") is regs.get_knowledge("mock_kb")
    assert regs.get_tools("mock_tools") is regs.get_tools("mock_tools")
