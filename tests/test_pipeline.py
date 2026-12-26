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
from runtime.providers.llm.base import LLMInterrupted
from runtime.providers.tools.base import ToolRegistry
from runtime.providers.tts.off import OffTTSProvider


class ScriptedLLM:
    """Deterministic multi-round scripted LLM for pipeline testing."""

    def __init__(self, rounds: list[list[LLMEvent]]) -> None:
        self._rounds = list(rounds)
        self.received_messages: list[list[dict[str, Any]]] = []
        self.received_request_ids: list[str | None] = []
        self.interrupted_ids: list[str | None] = []

    async def interrupt(self, request_id: str | None = None) -> int:
        self.interrupted_ids.append(request_id)
        return 1

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        deadline: float | None = None,
        *,
        request_id: str | None = None,
    ) -> AsyncIterator[LLMEvent]:
        self.received_messages.append(messages)
        self.received_request_ids.append(request_id)
        events = self._rounds.pop(0)
        for ev in events:
            await asyncio.sleep(0)
            yield ev


async def test_pipeline_streams_emotions_strips_emoji_and_updates_lipsync():
    base_profile = load_emotion_profile()
    # Disable switch throttle explicitly so this test verifies full multi-emotion forwarding.
    profile = base_profile.model_copy(
        update={
            "policy": base_profile.policy.model_copy(
                update={
                    "min_hold_ms": 0,
                    "min_switch_interval_ms": 0,
                    "same_emo_cooldown_ms": 0,
                }
            )
        }
    )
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


async def test_pipeline_barge_in_calls_llm_interrupt_by_turn_id():
    profile = load_emotion_profile()
    started = asyncio.Event()
    interrupted = asyncio.Event()

    class BlockingLLM:
        def __init__(self) -> None:
            self.interrupted_ids: list[str | None] = []

        async def interrupt(self, request_id: str | None = None) -> int:
            self.interrupted_ids.append(request_id)
            interrupted.set()
            return 1

        async def stream(
            self,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]] | None = None,
            deadline: float | None = None,
            *,
            request_id: str | None = None,
        ) -> AsyncIterator[LLMEvent]:
            yield LLMEvent(kind="delta", text="[emo:explain] 正在长篇讲解，")
            started.set()
            await interrupted.wait()
            raise LLMInterrupted(f"interrupted {request_id}")

    llm = BlockingLLM()
    lipsync = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    pipeline = TurnPipeline(
        llm=llm,
        tts_factory=lambda: OffTTSProvider(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )

    collected = []

    async def run():
        req = AgentRequest(session_id="s-barge", turn_id="turn-42", text="讲详细点")
        async for ev in pipeline.run_turn(req, lipsync_session=lipsync):
            collected.append(ev)

    task = asyncio.create_task(run())
    await asyncio.wait_for(started.wait(), timeout=2.0)

    await pipeline.barge_in("s-barge", lipsync_session=lipsync)
    await asyncio.wait_for(task, timeout=2.0)

    assert "turn-42" in llm.interrupted_ids
    assert all(ev.kind != "error" for ev in collected)
    assert all(ev.kind != "completed" for ev in collected)
    assert lipsync.current_avatar_id == profile.idle_avatar_id
    assert lipsync.last_immediate is True


async def test_pipeline_default_thinking_trigger_zero_does_not_auto_interrupt_slow_tool():
    profile = load_emotion_profile()
    assert profile.policy.thinking_trigger_ms == 0
    tools = ToolRegistry(enabled=True)

    async def slow_lookup(args: dict[str, Any]) -> str:
        await asyncio.sleep(0.06)
        return "ok"

    tools.register(ToolSchema(name="slow_lookup", description="Slow lookup"), slow_lookup)
    llm = ScriptedLLM(
        [
            [
                LLMEvent(kind="tool_call", tool_call=ToolCall(id="tc1", name="slow_lookup", arguments={})),
                LLMEvent(kind="completed"),
            ],
            [
                LLMEvent(kind="delta", text="[emo:nod] 查好了。"),
                LLMEvent(kind="completed"),
            ],
        ]
    )
    pipeline = TurnPipeline(
        llm=llm,
        tts_factory=lambda: OffTTSProvider(),
        knowledge=None,
        tools=tools,
        emotion_profile=profile,
    )
    events = [ev async for ev in pipeline.run_turn(AgentRequest(session_id="s-z", turn_id="tz", text="查一下"))]
    assert not any(e.kind == "avatar.emotion" and e.metadata.get("source") == "tool" for e in events)
    assert any(e.kind == "tool.end" and e.metadata["thinking_triggered"] is False for e in events)


async def test_pipeline_streams_multiple_sentences_in_single_continuous_pcm_turn():
    """Sentences within one turn must flow into one continuous PCM stream without mid-turn pcm.end gaps."""
    from runtime.contracts import AudioChunk, PCMFormat

    class StubTTS:
        def __init__(self) -> None:
            self.format = PCMFormat()

        async def synthesize(self, text: str, voice: str = ""):
            yield AudioChunk(data=b"\x01\x00" * 320, format=self.format, seq=0, final=True)

    class RecordingLipSync:
        def __init__(self) -> None:
            self.session_id = "rec-1"
            self.current_avatar_id = "demo_idle"
            self.events: list[tuple[str, Any]] = []

        async def push_pcm(self, frame: AudioChunk) -> None:
            self.events.append(("pcm", (len(frame.data), frame.final)))

        async def set_avatar(self, avatar_id: str, *, immediate: bool = False, seq: int | None = None) -> None:
            self.current_avatar_id = avatar_id
            self.events.append(("avatar", (avatar_id, immediate)))

        async def cancel(self) -> None:
            pass

        async def close(self) -> None:
            pass

    base_profile = load_emotion_profile()
    # Disable switch throttle explicitly so this test verifies multi-emotion ordering inside one PCM turn.
    profile = base_profile.model_copy(
        update={
            "policy": base_profile.policy.model_copy(
                update={
                    "min_hold_ms": 0,
                    "min_switch_interval_ms": 0,
                    "same_emo_cooldown_ms": 0,
                }
            )
        }
    )
    llm = ScriptedLLM(
        [
            [
                LLMEvent(kind="delta", text="[emo:welcome] 你好！"),
                LLMEvent(kind="delta", text="[emo:explain] 架构很清晰。"),
                LLMEvent(kind="delta", text="[emo:happy] 欢迎体验！"),
                LLMEvent(kind="completed"),
            ]
        ]
    )
    lipsync = RecordingLipSync()
    pipeline = TurnPipeline(
        llm=llm,
        tts_factory=lambda: StubTTS(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )

    events = [
        ev
        async for ev in pipeline.run_turn(
            AgentRequest(session_id="s-cont", turn_id="t-cont", text="介绍一下"),
            lipsync_session=lipsync,
        )
    ]
    assert events[-1].kind == "completed"
    pcm_events = [payload for kind, payload in lipsync.events if kind == "pcm"]
    # Exactly 3 non-final data pushes followed by 1 turn-level final=True flush
    assert [final for _, final in pcm_events] == [False, False, False, True]
    avatar_events = [payload for kind, payload in lipsync.events if kind == "avatar"]
    assert avatar_events[0][0] == "demo_welcome"
    assert avatar_events[0][1] is True
    assert avatar_events[1][1] is False
    assert avatar_events[2][1] is False


async def test_pipeline_default_emotion_throttle_blocks_rapid_switches():
    """Production default policy must throttle rapid back-to-back switches and pre-audio duplicates."""
    from runtime.contracts import AudioChunk, PCMFormat

    class StubTTS:
        def __init__(self) -> None:
            self.format = PCMFormat()

        async def synthesize(self, text: str, voice: str = ""):
            yield AudioChunk(data=b"\x01\x00" * 320, format=self.format, seq=0, final=True)

    profile = load_emotion_profile()
    assert profile.policy.min_switch_interval_ms >= 1000
    lipsync = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    llm = ScriptedLLM(
        [
            [
                LLMEvent(kind="delta", text="[emo:welcome][emo:happy] 你好！"),
                LLMEvent(kind="delta", text="[emo:explain] 架构很清晰。"),
                LLMEvent(kind="delta", text="[emo:happy] 欢迎体验！"),
                LLMEvent(kind="completed"),
            ]
        ]
    )
    pipeline = TurnPipeline(
        llm=llm,
        tts_factory=lambda: StubTTS(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )
    events = [
        ev
        async for ev in pipeline.run_turn(
            AgentRequest(session_id="s-thr", turn_id="t-thr", text="介绍一下"),
            lipsync_session=lipsync,
        )
    ]
    assert events[-1].kind == "completed"
    # Only the onset emotion should be dispatched to lipsync under default 1000ms throttle
    assert lipsync.avatar_history == [profile.idle_avatar_id, "demo_welcome"]


async def test_pipeline_knowledge_timeout_and_error_degrade(caplog: pytest.LogCaptureFixture):
    class SlowKnowledge:
        async def aretrieve(self, query: str, top_k: int = 3):
            await asyncio.sleep(0.5)
            return []

    class FailingKnowledge:
        async def aretrieve(self, query: str, top_k: int = 3):
            raise RuntimeError("RAGFlow unreachable")

    profile = load_emotion_profile()
    secret_query = "SECRET_USER_PROMPT_9911"

    # 1. Timeout degrades cleanly with kb_timeout
    pipe_timeout = TurnPipeline(
        llm=ScriptedLLM([[LLMEvent(kind="delta", text="[emo:nod] 没关系，我继续回答。"), LLMEvent(kind="completed")]]),
        tts_factory=lambda: OffTTSProvider(),
        knowledge=SlowKnowledge(),
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
        knowledge_timeout_s=0.05,
    )
    with caplog.at_level("INFO", logger="runtime.pipeline"):
        events = [ev async for ev in pipe_timeout.run_turn(AgentRequest(session_id="s-kb1", turn_id="t-kb1", text=secret_query))]
    assert events[-1].kind == "completed"
    metrics = events[-1].metadata["metrics"]
    assert metrics["error_code"] == "kb_timeout"
    assert metrics["kb_ms"] is not None and metrics["kb_ms"] >= 40.0
    assert metrics["total_ms"] >= metrics["kb_ms"]
    assert secret_query not in caplog.text

    # 2. Exception degrades cleanly with kb_error
    pipe_err = TurnPipeline(
        llm=ScriptedLLM([[LLMEvent(kind="delta", text="[emo:nod] 继续解答。"), LLMEvent(kind="completed")]]),
        tts_factory=lambda: OffTTSProvider(),
        knowledge=FailingKnowledge(),
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
        knowledge_timeout_s=0.5,
    )
    events_err = [ev async for ev in pipe_err.run_turn(AgentRequest(session_id="s-kb2", turn_id="t-kb2", text="测试报错"))]
    assert events_err[-1].kind == "completed"
    assert events_err[-1].metadata["metrics"]["error_code"] == "kb_error"
    assert events_err[-1].metadata["metrics"]["kb_ms"] is not None


async def test_pipeline_turn_metrics_happy_path_and_no_sensitive_text(caplog: pytest.LogCaptureFixture):
    from runtime.contracts import AudioChunk, PCMFormat

    class FastTTS:
        async def synthesize(self, text: str, voice: str = ""):
            await asyncio.sleep(0.01)
            yield AudioChunk(data=b"\x01\x00" * 160, format=PCMFormat(), seq=0, final=True)

    profile = load_emotion_profile()
    lipsync = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    secret_user = "USER_SECRET_PHRASE_42"
    secret_answer = "ANSWER_SECRET_PHRASE_84"
    pipe = TurnPipeline(
        llm=ScriptedLLM([[LLMEvent(kind="delta", text=f"[emo:explain] {secret_answer}"), LLMEvent(kind="completed")]]),
        tts_factory=lambda: FastTTS(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )
    with caplog.at_level("INFO", logger="runtime.pipeline"):
        events = [
            ev
            async for ev in pipe.run_turn(
                AgentRequest(session_id="s-m", turn_id="t-m", text=secret_user),
                lipsync_session=lipsync,
            )
        ]
    assert events[-1].kind == "completed"
    m = events[-1].metadata["metrics"]
    assert m["kb_ms"] is None
    assert m["llm_ttft_ms"] is not None and m["llm_ttft_ms"] >= 0.0
    assert m["tts_ttfb_ms"] is not None and m["tts_ttfb_ms"] >= 0.0
    assert m["total_ms"] >= 0.0
    assert m["error_code"] is None
    assert "turn.metrics" in caplog.text
    assert secret_user not in caplog.text
    assert secret_answer not in caplog.text


async def test_pipeline_true_streaming_pushes_first_chunk_before_second_chunk_generated():
    from runtime.contracts import AudioChunk, PCMFormat

    chunk1_pushed = asyncio.Event()
    allow_chunk2 = asyncio.Event()
    chunk2_yielded = False

    class TwoChunkStreamingTTS:
        async def synthesize(self, text: str, voice: str = ""):
            nonlocal chunk2_yielded
            yield AudioChunk(data=b"\x01\x00" * 160, format=PCMFormat(), seq=0, final=False)
            await asyncio.wait_for(allow_chunk2.wait(), timeout=2.0)
            chunk2_yielded = True
            yield AudioChunk(data=b"\x02\x00" * 160, format=PCMFormat(), seq=1, final=True)

    class RecordingLipSync:
        def __init__(self) -> None:
            self.session_id = "stream-1"
            self.current_avatar_id = "demo_idle"
            self.events: list[tuple[str, Any]] = []

        async def push_pcm(self, frame: AudioChunk) -> None:
            self.events.append(("pcm", (frame.data[:2], frame.seq, frame.final)))
            if frame.data and not frame.final and not chunk1_pushed.is_set():
                chunk1_pushed.set()

        async def set_avatar(self, avatar_id: str, *, immediate: bool = False, seq: int | None = None) -> None:
            self.current_avatar_id = avatar_id
            self.events.append(("avatar", (avatar_id, immediate)))

        async def cancel(self) -> None:
            pass

        async def close(self) -> None:
            pass

    profile = load_emotion_profile()
    llm = ScriptedLLM(
        [[LLMEvent(kind="delta", text="[emo:welcome] 第一句马上开始播放。"), LLMEvent(kind="completed")]]
    )
    lipsync = RecordingLipSync()
    pipeline = TurnPipeline(
        llm=llm,
        tts_factory=lambda: TwoChunkStreamingTTS(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )

    events: list[Any] = []

    async def run() -> None:
        async for ev in pipeline.run_turn(
            AgentRequest(session_id="s-stream", turn_id="t-stream", text="测试真流式"),
            lipsync_session=lipsync,
        ):
            events.append(ev)

    task = asyncio.create_task(run())
    try:
        # Must push chunk 1 BEFORE chunk 2 is allowed to be produced
        await asyncio.wait_for(chunk1_pushed.wait(), timeout=1.0)
        assert chunk2_yielded is False
        assert lipsync.events[0] == ("avatar", ("demo_welcome", True))
        assert lipsync.events[1] == ("pcm", (b"\x01\x00", 0, False))
    finally:
        allow_chunk2.set()

    await asyncio.wait_for(task, timeout=2.0)
    assert chunk2_yielded is True
    assert events[-1].kind == "completed"
    assert events[-1].metadata["metrics"]["tts_ttfb_ms"] is not None
    assert lipsync.events == [
        ("avatar", ("demo_welcome", True)),
        ("pcm", (b"\x01\x00", 0, False)),
        ("pcm", (b"\x02\x00", 1, False)),
        ("pcm", (b"", 0, True)),
    ]


async def test_pipeline_prefetches_next_sentence_without_reordering():
    from runtime.contracts import AudioChunk, PCMFormat

    release_s1 = asyncio.Event()
    s2_synthesized = asyncio.Event()

    class OutOfOrderTTS:
        async def synthesize(self, text: str, voice: str = ""):
            if "第一句" in text:
                await asyncio.wait_for(release_s1.wait(), timeout=2.0)
                yield AudioChunk(data=b"11" * 80, format=PCMFormat(), seq=0, final=False)
                yield AudioChunk(data=b"12" * 80, format=PCMFormat(), seq=1, final=True)
            else:
                yield AudioChunk(data=b"21" * 80, format=PCMFormat(), seq=0, final=True)
                s2_synthesized.set()

    class RecordingLipSync:
        def __init__(self) -> None:
            self.session_id = "ord-1"
            self.current_avatar_id = "demo_idle"
            self.chunks: list[bytes] = []

        async def push_pcm(self, frame: AudioChunk) -> None:
            if frame.data:
                self.chunks.append(frame.data[:2])

        async def set_avatar(self, avatar_id: str, *, immediate: bool = False, seq: int | None = None) -> None:
            self.current_avatar_id = avatar_id

        async def cancel(self) -> None:
            pass

        async def close(self) -> None:
            pass

    profile = load_emotion_profile()
    llm = ScriptedLLM(
        [
            [
                LLMEvent(kind="delta", text="[emo:explain] 这是第一句。"),
                LLMEvent(kind="delta", text="这是第二句。"),
                LLMEvent(kind="completed"),
            ]
        ]
    )
    lipsync = RecordingLipSync()
    pipeline = TurnPipeline(
        llm=llm,
        tts_factory=lambda: OutOfOrderTTS(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )

    task = asyncio.create_task(
        _collect_turn(
            pipeline,
            AgentRequest(session_id="s-ord", turn_id="t-ord", text="顺序测试"),
            lipsync,
        )
    )
    try:
        # Sentence 2 must be prefetched concurrently while sentence 1 is still waiting
        await asyncio.wait_for(s2_synthesized.wait(), timeout=1.0)
        assert lipsync.chunks == []
    finally:
        release_s1.set()

    events = await asyncio.wait_for(task, timeout=2.0)
    assert events[-1].kind == "completed"
    assert lipsync.chunks == [b"11", b"12", b"21"]


async def _collect_turn(pipeline: TurnPipeline, req: AgentRequest, lipsync: Any) -> list[Any]:
    return [ev async for ev in pipeline.run_turn(req, lipsync_session=lipsync)]


async def test_pipeline_first_clause_split_respects_threshold_and_numeric_punctuation():
    from runtime.contracts import AudioChunk, PCMFormat

    def make_recording_tts(calls: list[str]):
        class RecordingTTS:
            async def synthesize(self, text: str, voice: str = ""):
                calls.append(text)
                yield AudioChunk(data=b"\x01\x00" * 80, format=PCMFormat(), seq=0, final=True)

        return RecordingTTS

    profile = load_emotion_profile()

    # 1. Default threshold (8): first clause >= 8 chars splits at Chinese comma; subsequent commas stay intact.
    calls_a: list[str] = []
    pipe_a = TurnPipeline(
        llm=ScriptedLLM(
            [
                [
                    LLMEvent(kind="delta", text="[emo:welcome] 欢迎来到 TalkAlive，"),
                    LLMEvent(kind="delta", text="今天我们来聊聊架构，以及流式语音。"),
                    LLMEvent(kind="completed"),
                ]
            ]
        ),
        tts_factory=lambda: make_recording_tts(calls_a)(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )
    lipsync_a = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    events_a = await _collect_turn(
        pipe_a,
        AgentRequest(session_id="s-fc-a", turn_id="t-fc-a", text="首句分片"),
        lipsync_a,
    )
    assert events_a[-1].kind == "completed"
    assert calls_a == ["欢迎来到 TalkAlive，", "今天我们来聊聊架构，以及流式语音。"]

    # 2. Short first clause (< 8 chars) waits until accumulated clause reaches threshold.
    calls_b: list[str] = []
    pipe_b = TurnPipeline(
        llm=ScriptedLLM(
            [
                [
                    LLMEvent(kind="delta", text="[emo:welcome] 你好，"),
                    LLMEvent(kind="delta", text="今天天气真好，"),
                    LLMEvent(kind="delta", text="适合出门。"),
                    LLMEvent(kind="completed"),
                ]
            ]
        ),
        tts_factory=lambda: make_recording_tts(calls_b)(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )
    lipsync_b = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    await _collect_turn(
        pipe_b,
        AgentRequest(session_id="s-fc-b", turn_id="t-fc-b", text="短分句"),
        lipsync_b,
    )
    assert calls_b == ["你好，今天天气真好，", "适合出门。"]

    # 3. Numeric punctuation (1,000 / 12:30 / 3.14) must NEVER split even across chunk boundaries.
    calls_c: list[str] = []
    pipe_c = TurnPipeline(
        llm=ScriptedLLM(
            [
                [
                    LLMEvent(kind="delta", text="[emo:explain] 价格是 1,"),
                    LLMEvent(kind="delta", text="000 元，现在 12:"),
                    LLMEvent(kind="delta", text="30 圆周率 3."),
                    LLMEvent(kind="delta", text="14。下一句 3."),
                    LLMEvent(kind="delta", text="14 很好，不拆开。"),
                    LLMEvent(kind="completed"),
                ]
            ]
        ),
        tts_factory=lambda: make_recording_tts(calls_c)(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )
    lipsync_c = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    await _collect_turn(
        pipe_c,
        AgentRequest(session_id="s-fc-c", turn_id="t-fc-c", text="数字标点"),
        lipsync_c,
    )
    assert calls_c == [
        "价格是 1,000 元，",
        "现在 12:30 圆周率 3.14。",
        "下一句 3.14 很好，不拆开。",
    ]

    # 4. English weak punctuation requires following whitespace; custom threshold is honored.
    calls_d: list[str] = []
    pipe_d = TurnPipeline(
        llm=ScriptedLLM(
            [
                [
                    LLMEvent(kind="delta", text="[emo:explain] Hello world, how are you; fine today."),
                    LLMEvent(kind="completed"),
                ]
            ]
        ),
        tts_factory=lambda: make_recording_tts(calls_d)(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
        first_clause_min_chars=8,
    )
    lipsync_d = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    await _collect_turn(
        pipe_d,
        AgentRequest(session_id="s-fc-d", turn_id="t-fc-d", text="english"),
        lipsync_d,
    )
    assert calls_d == ["Hello world,", "how are you; fine today."]

    calls_e: list[str] = []
    pipe_e = TurnPipeline(
        llm=ScriptedLLM(
            [
                [
                    LLMEvent(kind="delta", text="[emo:welcome] 欢迎来到 TalkAlive，今天聊聊。"),
                    LLMEvent(kind="completed"),
                ]
            ]
        ),
        tts_factory=lambda: make_recording_tts(calls_e)(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
        first_clause_min_chars=20,
    )
    lipsync_e = await MockLipSyncProvider().open_session(profile.idle_avatar_id)
    await _collect_turn(
        pipe_e,
        AgentRequest(session_id="s-fc-e", turn_id="t-fc-e", text="高阈值"),
        lipsync_e,
    )
    assert calls_e == ["欢迎来到 TalkAlive，今天聊聊。"]


async def test_pipeline_barge_in_cancels_inflight_stream_and_leaks_no_tasks():
    from runtime.contracts import AudioChunk, PCMFormat

    first_chunk_pushed = asyncio.Event()
    never_release = asyncio.Event()
    s1_cancelled = False
    s2_cancelled = False
    s2_started = asyncio.Event()
    llm_wait = asyncio.Event()

    class BlockingStreamingLLM:
        async def interrupt(self, request_id: str | None = None) -> int:
            llm_wait.set()
            return 1

        async def stream(
            self,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]] | None = None,
            deadline: float | None = None,
            *,
            request_id: str | None = None,
        ) -> AsyncIterator[LLMEvent]:
            yield LLMEvent(kind="delta", text="[emo:explain] 第一句已经开始了。")
            yield LLMEvent(kind="delta", text="第二句绝不能被推送。")
            await llm_wait.wait()
            raise LLMInterrupted("barge-in")

    class SlowStreamingTTS:
        async def synthesize(self, text: str, voice: str = ""):
            nonlocal s1_cancelled, s2_cancelled
            try:
                if "第一句" in text:
                    yield AudioChunk(data=b"A1" * 80, format=PCMFormat(), seq=0, final=False)
                    await never_release.wait()
                    yield AudioChunk(data=b"A2" * 80, format=PCMFormat(), seq=1, final=True)
                else:
                    s2_started.set()
                    await never_release.wait()
                    yield AudioChunk(data=b"B1" * 80, format=PCMFormat(), seq=0, final=True)
            except asyncio.CancelledError:
                if "第一句" in text:
                    s1_cancelled = True
                else:
                    s2_cancelled = True
                raise

    class RecordingLipSync:
        def __init__(self) -> None:
            self.session_id = "bi-1"
            self.current_avatar_id = "demo_idle"
            self.pushed: list[tuple[bytes, bool]] = []
            self.cancelled_count = 0

        async def push_pcm(self, frame: AudioChunk) -> None:
            self.pushed.append((frame.data[:2], frame.final))
            if frame.data[:2] == b"A1":
                first_chunk_pushed.set()

        async def set_avatar(self, avatar_id: str, *, immediate: bool = False, seq: int | None = None) -> None:
            self.current_avatar_id = avatar_id

        async def cancel(self) -> None:
            self.cancelled_count += 1

        async def close(self) -> None:
            pass

    profile = load_emotion_profile()
    lipsync = RecordingLipSync()
    pipeline = TurnPipeline(
        llm=BlockingStreamingLLM(),
        tts_factory=lambda: SlowStreamingTTS(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )

    baseline_tasks = set(asyncio.all_tasks())
    req = AgentRequest(session_id="s-bi", turn_id="t-bi", text="讲一个很长的故事")
    turn_task = asyncio.create_task(_collect_turn(pipeline, req, lipsync))

    await asyncio.wait_for(first_chunk_pushed.wait(), timeout=1.0)
    await asyncio.wait_for(s2_started.wait(), timeout=1.0)

    await pipeline.barge_in("s-bi", lipsync_session=lipsync)
    # Immediately after barge_in returns, both synth tasks must already be cancelled and no extra PCM pushed
    assert s1_cancelled is True
    assert s2_cancelled is True
    assert lipsync.pushed == [(b"A1", False)]

    events = await asyncio.wait_for(turn_task, timeout=1.0)
    assert all(ev.kind != "completed" for ev in events)
    assert lipsync.pushed == [(b"A1", False)]
    assert lipsync.current_avatar_id == profile.idle_avatar_id
    assert lipsync.cancelled_count == 1
    leaked = set(asyncio.all_tasks()) - baseline_tasks
    assert leaked == set(), f"Unexpected leaked tasks: {leaked}"


async def test_pipeline_tts_error_mid_stream_does_not_hang_consumer():
    from runtime.contracts import AudioChunk, PCMFormat

    class ExplodingMidStreamTTS:
        async def synthesize(self, text: str, voice: str = ""):
            if "第一句" in text:
                yield AudioChunk(data=b"OK" * 80, format=PCMFormat(), seq=0, final=False)
                raise RuntimeError("boom mid-stream")
            yield AudioChunk(data=b"S2" * 80, format=PCMFormat(), seq=0, final=True)

    class RecordingLipSync:
        def __init__(self) -> None:
            self.session_id = "err-1"
            self.current_avatar_id = "demo_idle"
            self.pushed: list[tuple[bytes, bool]] = []

        async def push_pcm(self, frame: AudioChunk) -> None:
            self.pushed.append((frame.data[:2], frame.final))

        async def set_avatar(self, avatar_id: str, *, immediate: bool = False, seq: int | None = None) -> None:
            self.current_avatar_id = avatar_id

        async def cancel(self) -> None:
            pass

        async def close(self) -> None:
            pass

    profile = load_emotion_profile()
    lipsync = RecordingLipSync()
    pipeline = TurnPipeline(
        llm=ScriptedLLM(
            [
                [
                    LLMEvent(kind="delta", text="[emo:explain] 这是第一句。"),
                    LLMEvent(kind="delta", text="这是第二句。"),
                    LLMEvent(kind="completed"),
                ]
            ]
        ),
        tts_factory=lambda: ExplodingMidStreamTTS(),
        knowledge=None,
        tools=ToolRegistry(enabled=False),
        emotion_profile=profile,
    )

    events = await asyncio.wait_for(
        _collect_turn(
            pipeline,
            AgentRequest(session_id="s-mid-err", turn_id="t-mid-err", text="异常不死锁"),
            lipsync,
        ),
        timeout=1.5,
    )
    assert events[-1].kind == "completed"
    assert events[-1].metadata["metrics"]["error_code"] == "tts_error"
    assert lipsync.pushed == [(b"OK", False), (b"S2", False), (b"", True)]
