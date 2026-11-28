"""Conversation turn state machine: knowledge injection, [emo:*] streaming, tools thinking cue, TTS/LipSync, and barge-in."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Callable
from typing import Any

from runtime.contracts import AgentEvent, AgentRequest, AudioChunk, PCMFormat, ToolCall
from runtime.emotions import EmotionPrefixParser, EmotionProfile, render_emotion_prompt
from runtime.providers.knowledge.base import KnowledgeProvider
from runtime.providers.lipsync.base import LipSyncSession
from runtime.providers.llm.base import LLMInterrupted, LLMProvider
from runtime.providers.tools.base import ToolRegistry
from runtime.providers.tts.base import TTSProvider

logger = logging.getLogger(__name__)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？.!?\n])")


class _TurnAudioDelivery:
    """Orders emotion switches and prefetched TTS sentences into one continuous PCM stream per turn."""

    def __init__(
        self,
        *,
        lipsync_session: LipSyncSession | None,
        tts_factory: Callable[[], TTSProvider],
        tts_voice: str,
        cancel_ev: asyncio.Event,
    ) -> None:
        self._lipsync = lipsync_session
        self._tts_factory = tts_factory
        self._tts_voice = tts_voice
        self._cancel_ev = cancel_ev
        self._queue: asyncio.Queue[tuple[str, Any] | None] = asyncio.Queue()
        self._synth_tasks: set[asyncio.Task[list[AudioChunk]]] = set()
        self._consumer_task: asyncio.Task[None] | None = None
        self._has_queued_tts = False
        self._sent_audio = False
        self._pending_onset_emotion: tuple[str, bool] | None = None

    def _ensure_consumer(self) -> None:
        if self._consumer_task is None and self._lipsync is not None:
            self._consumer_task = asyncio.create_task(self._run_consumer())

    async def _flush_pending_onset(self) -> None:
        if self._pending_onset_emotion is not None and self._lipsync is not None and not self._cancel_ev.is_set():
            avatar_id, immediate = self._pending_onset_emotion
            self._pending_onset_emotion = None
            await self._lipsync.set_avatar(avatar_id, immediate=immediate)

    async def _synthesize_sentence(self, text: str) -> list[AudioChunk]:
        if self._cancel_ev.is_set() or not text.strip():
            return []
        chunks: list[AudioChunk] = []
        try:
            tts = self._tts_factory()
            async for chunk in tts.synthesize(text, self._tts_voice):
                if self._cancel_ev.is_set():
                    return []
                if chunk.data:
                    chunks.append(
                        AudioChunk(
                            data=chunk.data,
                            format=chunk.format,
                            seq=chunk.seq,
                            final=False,
                        )
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "TTS synthesis failed; continuing turn with text-only subtitles (%d chars): %s",
                len(text),
                exc,
            )
        return chunks

    async def _run_consumer(self) -> None:
        assert self._lipsync is not None
        while True:
            item = await self._queue.get()
            if item is None:
                return
            if self._cancel_ev.is_set():
                continue
            kind, payload = item
            try:
                if kind == "emotion":
                    await self._flush_pending_onset()
                    avatar_id, immediate = payload
                    await self._lipsync.set_avatar(avatar_id, immediate=immediate)
                elif kind == "tts":
                    synth_task: asyncio.Task[list[AudioChunk]] = payload
                    chunks = await synth_task
                    if self._cancel_ev.is_set():
                        continue
                    await self._flush_pending_onset()
                    for chunk in chunks:
                        if self._cancel_ev.is_set():
                            break
                        await self._lipsync.push_pcm(chunk)
                        self._sent_audio = True
                elif kind == "flush_audio":
                    await self._flush_pending_onset()
                    if self._sent_audio and not self._cancel_ev.is_set():
                        await self._lipsync.push_pcm(
                            AudioChunk(data=b"", format=PCMFormat(), seq=0, final=True)
                        )
                        self._sent_audio = False
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("LipSync delivery step (%s) failed: %s", kind, exc)

    async def enqueue_emotion(self, avatar_id: str | None, *, immediate: bool) -> None:
        if self._lipsync is None or avatar_id is None or self._cancel_ev.is_set():
            return
        if not self._has_queued_tts and self._pending_onset_emotion is None:
            # Hold onset emotion until first TTS sentence finishes synthesizing so motion starts on the exact audio frame.
            self._pending_onset_emotion = (avatar_id, immediate)
            self._ensure_consumer()
            return
        self._ensure_consumer()
        await self._queue.put(("emotion", (avatar_id, immediate)))

    async def enqueue_sentence(self, text: str) -> None:
        if self._lipsync is None or not text.strip() or self._cancel_ev.is_set():
            return
        self._has_queued_tts = True
        self._ensure_consumer()
        task = asyncio.create_task(self._synthesize_sentence(text))
        self._synth_tasks.add(task)
        task.add_done_callback(self._synth_tasks.discard)
        await self._queue.put(("tts", task))

    async def flush_audio(self) -> None:
        if self._lipsync is None or not self._has_queued_tts or self._cancel_ev.is_set():
            return
        self._ensure_consumer()
        await self._queue.put(("flush_audio", None))

    async def finish(self) -> None:
        if self._consumer_task is None:
            return
        await self._queue.put(("flush_audio", None))
        await self._queue.put(None)
        cancel_waiter = asyncio.create_task(self._cancel_ev.wait())
        try:
            done, _ = await asyncio.wait(
                {self._consumer_task, cancel_waiter},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancel_waiter in done and not self._consumer_task.done():
                await self.abort()
            elif self._consumer_task.done():
                await self._consumer_task
        finally:
            cancel_waiter.cancel()
            try:
                await cancel_waiter
            except asyncio.CancelledError:
                pass

    async def abort(self) -> None:
        tasks: list[asyncio.Task[Any]] = list(self._synth_tasks)
        if self._consumer_task is not None and not self._consumer_task.done():
            tasks.append(self._consumer_task)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._synth_tasks.clear()
        self._consumer_task = None


class TurnPipeline:
    """Orchestrates a single user turn across Knowledge -> LLM -> [emo:*] -> Tools -> TTS -> LipSync."""

    def __init__(
        self,
        *,
        llm: LLMProvider,
        tts_factory: Callable[[], TTSProvider],
        knowledge: KnowledgeProvider | None,
        tools: ToolRegistry | None,
        emotion_profile: EmotionProfile,
        system_prompt: str = (
            "You are TalkAlive, a helpful, concise, real-time digital human assistant. "
            "Respond naturally in conversational speech."
        ),
        thinking_trigger_ms: int | None = None,
        knowledge_top_k: int = 3,
        max_tool_rounds: int = 4,
        tts_voice: str = "",
    ) -> None:
        self.llm = llm
        self.tts_factory = tts_factory
        self.knowledge = knowledge
        self.tools = tools
        self.emotion_profile = emotion_profile
        self.system_prompt = system_prompt
        self.thinking_trigger_ms = (
            thinking_trigger_ms
            if thinking_trigger_ms is not None
            else emotion_profile.policy.thinking_trigger_ms
        )
        self.knowledge_top_k = knowledge_top_k
        self.max_tool_rounds = max_tool_rounds
        self.tts_voice = tts_voice
        self._cancel_events: dict[str, asyncio.Event] = {}
        self._active_turns: dict[str, str] = {}

    def _build_messages(self, request: AgentRequest, profile: EmotionProfile) -> list[dict[str, Any]]:
        parts = [self.system_prompt.strip(), render_emotion_prompt(profile)]
        if self.knowledge is not None and request.text.strip():
            hits = self.knowledge.retrieve(request.text, top_k=self.knowledge_top_k)
            if hits:
                kb_lines = [f"[{h.source} :: {h.title}]\n{h.content}" for h in hits]
                parts.append("Reference knowledge:\n" + "\n\n".join(kb_lines))

        messages: list[dict[str, Any]] = [{"role": "system", "content": "\n\n".join(parts)}]
        for msg in request.history[-12:]:
            if msg.get("role") in {"user", "assistant"} and isinstance(msg.get("content"), str):
                messages.append({"role": msg["role"], "content": msg["content"]})
        messages.append({"role": "user", "content": request.text})
        return messages

    async def _apply_lipsync_emotion(
        self,
        lipsync_session: LipSyncSession | None,
        profile: EmotionProfile,
        emo: str,
        *,
        immediate: bool = False,
    ) -> None:
        if lipsync_session is None:
            return
        avatar_id = profile.avatar_id_for(emo)
        if avatar_id is None:
            return
        await lipsync_session.set_avatar(avatar_id, immediate=immediate)

    async def _push_tts_text(
        self,
        text: str,
        lipsync_session: LipSyncSession | None,
        cancel_ev: asyncio.Event,
    ) -> None:
        if lipsync_session is None or not text.strip() or cancel_ev.is_set():
            return
        try:
            tts = self.tts_factory()
            async for chunk in tts.synthesize(text, self.tts_voice):
                if cancel_ev.is_set():
                    return
                await lipsync_session.push_pcm(chunk)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "TTS synthesis failed; continuing turn with text-only subtitles (%d chars): %s",
                len(text),
                exc,
            )

    async def _interrupt_llm(self, turn_id: str | None) -> int:
        interrupt = getattr(self.llm, "interrupt", None)
        if interrupt is None or not turn_id:
            return 0
        return int(await interrupt(turn_id))

    async def barge_in(
        self,
        session_id: str,
        *,
        turn_id: str | None = None,
        lipsync_session: LipSyncSession | None = None,
    ) -> None:
        """Immediately cancel an active turn, close upstream LLM SSE, and snap avatar back to idle."""
        ev = self._cancel_events.get(session_id)
        if ev is not None:
            ev.set()
        target_turn = turn_id or self._active_turns.get(session_id)
        if target_turn:
            await self._interrupt_llm(target_turn)
        if lipsync_session is not None:
            await lipsync_session.cancel()
            await lipsync_session.set_avatar(self.emotion_profile.idle_avatar_id, immediate=True)

    async def run_turn(
        self,
        request: AgentRequest,
        *,
        lipsync_session: LipSyncSession | None = None,
    ) -> AsyncIterator[AgentEvent]:
        profile: EmotionProfile = request.emotion_profile or self.emotion_profile
        cancel_ev = asyncio.Event()
        self._cancel_events[request.session_id] = cancel_ev
        self._active_turns[request.session_id] = request.turn_id

        messages = self._build_messages(request, profile)
        tool_defs = self.tools.openai_tools() if (self.tools and self.tools.enabled) else None

        emitted_emotion = False
        spoken_segments: list[str] = []
        seq = 0
        completed = False
        delivery = _TurnAudioDelivery(
            lipsync_session=lipsync_session,
            tts_factory=self.tts_factory,
            tts_voice=self.tts_voice,
            cancel_ev=cancel_ev,
        )

        def _is_idle_now() -> bool:
            if lipsync_session is None:
                return True
            return getattr(lipsync_session, "current_avatar_id", None) == profile.idle_avatar_id

        try:
            for _round in range(self.max_tool_rounds):
                if cancel_ev.is_set():
                    return

                parser = EmotionPrefixParser(profile)
                round_tool_calls: list[ToolCall] = []
                round_clean_text: list[str] = []
                sentence_buf = ""

                try:
                    async for llm_ev in self.llm.stream(
                        messages,
                        tools=tool_defs,
                        deadline=request.deadline,
                        request_id=request.turn_id,
                    ):
                        if cancel_ev.is_set():
                            await self._interrupt_llm(request.turn_id)
                            return

                        if llm_ev.kind == "error":
                            yield AgentEvent(kind="error", text=llm_ev.error or "LLM stream error")
                            return

                        if llm_ev.kind == "tool_call" and llm_ev.tool_call is not None:
                            round_tool_calls.append(llm_ev.tool_call)
                            continue

                        if llm_ev.kind == "delta" and llm_ev.text:
                            for parsed in parser.observe(llm_ev.text, final=False):
                                if parsed.kind == "avatar.emotion":
                                    if sentence_buf.strip():
                                        await delivery.enqueue_sentence(sentence_buf)
                                        sentence_buf = ""
                                    seq += 1
                                    emo = parsed.metadata["emo"]
                                    emitted_emotion = True
                                    is_first = seq == 1 and _is_idle_now()
                                    await delivery.enqueue_emotion(
                                        profile.avatar_id_for(emo),
                                        immediate=is_first,
                                    )
                                    yield AgentEvent(
                                        kind="avatar.emotion",
                                        metadata={
                                            **parsed.metadata,
                                            "seq": seq,
                                            "turn_id": request.turn_id,
                                            "avatar_id": profile.avatar_id_for(emo),
                                        },
                                    )
                                elif parsed.kind == "delta" and parsed.text:
                                    round_clean_text.append(parsed.text)
                                    sentence_buf += parsed.text
                                    yield AgentEvent(
                                        kind="delta",
                                        text=parsed.text,
                                        metadata={"turn_id": request.turn_id},
                                    )
                                    parts = _SENTENCE_SPLIT_RE.split(sentence_buf)
                                    if len(parts) > 1:
                                        for done_sentence in parts[:-1]:
                                            await delivery.enqueue_sentence(done_sentence)
                                        sentence_buf = parts[-1]
                except LLMInterrupted:
                    return

                # Flush pending parser state
                for parsed in parser.observe("", final=True):
                    if parsed.kind == "avatar.emotion":
                        if sentence_buf.strip():
                            await delivery.enqueue_sentence(sentence_buf)
                            sentence_buf = ""
                        seq += 1
                        emo = parsed.metadata["emo"]
                        emitted_emotion = True
                        is_first = seq == 1 and _is_idle_now()
                        await delivery.enqueue_emotion(
                            profile.avatar_id_for(emo),
                            immediate=is_first,
                        )
                        yield AgentEvent(
                            kind="avatar.emotion",
                            metadata={
                                **parsed.metadata,
                                "seq": seq,
                                "turn_id": request.turn_id,
                                "avatar_id": profile.avatar_id_for(emo),
                            },
                        )
                    elif parsed.kind == "delta" and parsed.text:
                        round_clean_text.append(parsed.text)
                        sentence_buf += parsed.text
                        yield AgentEvent(
                            kind="delta",
                            text=parsed.text,
                            metadata={"turn_id": request.turn_id},
                        )

                if sentence_buf.strip():
                    await delivery.enqueue_sentence(sentence_buf)
                    sentence_buf = ""

                clean_round_str = "".join(round_clean_text)
                if clean_round_str:
                    spoken_segments.append(clean_round_str)

                if not round_tool_calls or self.tools is None or not self.tools.enabled:
                    break

                # If spoken filler preceded a tool call, finalize that audio segment before tool execution.
                await delivery.flush_audio()

                # Record assistant tool_calls turn and execute each tool with thinking_trigger_ms watchdog
                messages.append(
                    {
                        "role": "assistant",
                        "content": clean_round_str or None,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                                },
                            }
                            for tc in round_tool_calls
                        ],
                    }
                )

                for tc in round_tool_calls:
                    if cancel_ev.is_set():
                        return
                    yield AgentEvent(
                        kind="tool.start",
                        metadata={
                            "turn_id": request.turn_id,
                            "tool_call_id": tc.id,
                            "name": tc.name,
                            "arguments": tc.arguments,
                        },
                    )

                    exec_task = asyncio.create_task(
                        self.tools.execute(
                            tc.name,
                            tc.arguments,
                            deadline=request.deadline,
                            tool_call_id=tc.id,
                        )
                    )
                    thinking_sent = False
                    if self.thinking_trigger_ms > 0:
                        done, _ = await asyncio.wait(
                            {exec_task},
                            timeout=self.thinking_trigger_ms / 1000.0,
                        )
                        if not done and not cancel_ev.is_set():
                            thinking_sent = True
                            thinking_emo = profile.fallback.tool_only_emo
                            seq += 1
                            await self._apply_lipsync_emotion(
                                lipsync_session,
                                profile,
                                thinking_emo,
                                immediate=False,
                            )
                            yield AgentEvent(
                                kind="avatar.emotion",
                                metadata={
                                    "emo": thinking_emo,
                                    "source": "tool",
                                    "seq": seq,
                                    "turn_id": request.turn_id,
                                    "tool": tc.name,
                                    "avatar_id": profile.avatar_id_for(thinking_emo),
                                },
                            )

                    tool_res = await exec_task
                    if cancel_ev.is_set():
                        return

                    yield AgentEvent(
                        kind="tool.end",
                        text=tool_res.content,
                        metadata={
                            "turn_id": request.turn_id,
                            "tool_call_id": tc.id,
                            "name": tc.name,
                            "ok": tool_res.ok,
                            "duration_ms": tool_res.duration_ms,
                            "thinking_triggered": thinking_sent,
                        },
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "name": tc.name,
                            "content": tool_res.content,
                        }
                    )

            full_text = "".join(spoken_segments).strip()
            if full_text and not emitted_emotion:
                fallback_emo = (
                    profile.keyword_emotion(full_text)
                    or profile.keyword_emotion(request.text)
                    or profile.fallback.default_speaking_emo
                )
                seq += 1
                await delivery.enqueue_emotion(
                    profile.avatar_id_for(fallback_emo),
                    immediate=_is_idle_now(),
                )
                yield AgentEvent(
                    kind="avatar.emotion",
                    metadata={
                        "emo": fallback_emo,
                        "source": "fallback",
                        "seq": seq,
                        "turn_id": request.turn_id,
                        "avatar_id": profile.avatar_id_for(fallback_emo),
                    },
                )

            await delivery.finish()
            if cancel_ev.is_set():
                return

            completed = True
            yield AgentEvent(
                kind="completed",
                text=full_text,
                metadata={"turn_id": request.turn_id, "text_chars": len(full_text)},
            )
        finally:
            if not completed:
                await delivery.abort()
                try:
                    await asyncio.shield(self._interrupt_llm(request.turn_id))
                except Exception:
                    pass
            if self._cancel_events.get(request.session_id) is cancel_ev:
                self._cancel_events.pop(request.session_id, None)
            if self._active_turns.get(request.session_id) == request.turn_id:
                self._active_turns.pop(request.session_id, None)
