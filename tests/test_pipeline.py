"""Tests for TurnPipeline: streaming [emo:*], tool thinking trigger, fallback, and barge-in."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest

from runtime.contracts import AgentRequest, LLMEvent, ToolCall, ToolSchema
from runtime.emotions import load_emotion_profile
from runtime.pipeline import TurnPipeline
from runtime.providers.knowledge.local_docs import LocalDocsKnowledge
from runtime.providers.lipsync.mock import MockLipSyncProvider
from runtime.providers.tools.base import ToolRegistry
from runtime.providers.tts.off import OffTTSProvider


class ScriptedLLM:
    """Deterministic multi-round scripted LLM for pipeline testing."""

    def __init__(self, rounds: list[list[LLMEvent]]) -> None:
        self._rounds = list(rounds)
        self.received_messages: list[list[dict[str, Any]]] = []

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        deadline: float | None = None,
    ) -> AsyncIterator[LLMEvent]:
        self.received_messages.append(messages)
        events = self._rounds.pop(0)
        for ev in events:
            await asyncio.sleep(0)
            yield ev


async def test_pipeline_streams_emotions_strips_emoji_and_updates_lipsync():
    profile = load_emotion_profile()
    llm = ScriptedLLM(
        [
            [
                LLMEvent(kind="delta", text="[emo:welcome] 你好😊！"),
                LLMEvent(kind="delta", text="(emo:happy) 欢迎来到 TalkAlive🎉"),
                LLMEvent(kind="completed"),
            ]
        ]
    )
    lipsync = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    pipeline = TurnPipeline(
        llm=llm,
        tts_factory=lambda: OffTTSProvider(),
        knowledge=LocalDocsKnowledge(),
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )

    req = AgentRequest(session_id="s1", turn_id="t1", text="你好，介绍一下 TalkAlive")
    events = [ev async for ev in pipeline.run_turn(req, lipsync_session=lipsync)]

    emos = [e.metadata["emo"] for e in events if e.kind == "avatar.emotion"]
    text = "".join(e.text for e in events if e.kind == "delta")

    assert emos == ["welcome", "happy"]
    assert text == "你好！ 欢迎来到 TalkAlive"
    assert "😊" not in text and "[emo:" not in text
    assert events[-1].kind == "completed"
    # Verify LipSync received avatar updates
    assert "demo_welcome" in lipsync.avatar_history
    assert "demo_happy" in lipsync.avatar_history


async def test_pipeline_emits_thinking_when_tool_exceeds_thinking_trigger_ms():
    profile = load_emotion_profile()
    tools = ToolRegistry(enabled=True)

    async def slow_lookup(args: dict[str, Any]) -> str:
        await asyncio.sleep(0.12)
        return "2026-11-26 20:00:00"

    tools.register(
        ToolSchema(name="slow_time", description="Slow time lookup"),
        slow_lookup,
    )

    llm = ScriptedLLM(
        [
            [
                LLMEvent(kind="tool_call", tool_call=ToolCall(id="tc1", name="slow_time", arguments={})),
                LLMEvent(kind="completed"),
            ],
            [
                LLMEvent(kind="delta", text="[emo:nod] 现在是晚上八点。"),
                LLMEvent(kind="completed"),
            ],
        ]
    )
    lipsync = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    pipeline = TurnPipeline(
        llm=llm,
        tts_factory=lambda: OffTTSProvider(),
        knowledge=None,
        tools=tools,
        emotion_profile=profile,
        thinking_trigger_ms=40,
    )

    req = AgentRequest(session_id="s1", turn_id="t2", text="现在几点了？")
    events = [ev async for ev in pipeline.run_turn(req, lipsync_session=lipsync)]

    tool_thinking = [
        e for e in events if e.kind == "avatar.emotion" and e.metadata.get("source") == "tool"
    ]
    assert len(tool_thinking) == 1
    assert tool_thinking[0].metadata["emo"] == "thinking"
    assert any(e.kind == "tool.start" and e.metadata["name"] == "slow_time" for e in events)
    assert any(e.kind == "tool.end" and e.metadata["ok"] is True for e in events)
    assert "demo_thinking" in lipsync.avatar_history


async def test_pipeline_applies_fallback_emotion_when_llm_omits_tag():
    profile = load_emotion_profile()
    llm = ScriptedLLM(
        [
            [
                LLMEvent(kind="delta", text="太好了，谢谢你的支持！"),
                LLMEvent(kind="completed"),
            ]
        ]
    )
    lipsync = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    pipeline = TurnPipeline(
        llm=llm,
        tts_factory=lambda: OffTTSProvider(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )

    req = AgentRequest(session_id="s1", turn_id="t3", text="你真棒")
    events = [ev async for ev in pipeline.run_turn(req, lipsync_session=lipsync)]

    emo_events = [e for e in events if e.kind == "avatar.emotion"]
    assert len(emo_events) == 1
    assert emo_events[0].metadata["emo"] == "happy"
    assert emo_events[0].metadata["source"] == "fallback"


async def test_pipeline_barge_in_cancels_and_returns_to_idle_immediately():
    profile = load_emotion_profile()
    lipsync = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    await lipsync.set_avatar("demo_happy", immediate=False)
    assert lipsync.current_avatar_id == "demo_happy"

    pipeline = TurnPipeline(
        llm=ScriptedLLM([]),
        tts_factory=lambda: OffTTSProvider(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )

    await pipeline.barge_in("s1", lipsync_session=lipsync)

    assert lipsync.cancelled_count == 1
    assert lipsync.current_avatar_id == profile.idle_avatar_id
    assert lipsync.last_immediate is True


async def test_pipeline_gracefully_degrades_to_subtitles_when_tts_fails(caplog: pytest.LogCaptureFixture):
    class FailingTTSProvider:
        name = "failing_tts"

        async def synthesize(self, text: str, voice: str = ""):
            raise ConnectionError(f"TTS network unreachable for: {text}")
            yield  # pragma: no cover

    profile = load_emotion_profile()
    llm = ScriptedLLM(
        [
            [
                LLMEvent(kind="delta", text="[emo:welcome] 你好！"),
                LLMEvent(kind="delta", text="即使离线也能继续文字对话。"),
                LLMEvent(kind="completed"),
            ]
        ]
    )
    lipsync = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    pipeline = TurnPipeline(
        llm=llm,
        tts_factory=lambda: FailingTTSProvider(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )

    req = AgentRequest(session_id="s-offline", turn_id="t-offline", text="离线测试")
    with caplog.at_level("WARNING", logger="runtime.pipeline"):
        events = [ev async for ev in pipeline.run_turn(req, lipsync_session=lipsync)]

    text = "".join(e.text for e in events if e.kind == "delta")
    assert text == "你好！即使离线也能继续文字对话。"
    assert any(e.kind == "avatar.emotion" and e.metadata["emo"] == "welcome" for e in events)
    assert events[-1].kind == "completed"
    assert events[-1].text == "你好！即使离线也能继续文字对话。"
    assert "TTS synthesis failed" in caplog.text
