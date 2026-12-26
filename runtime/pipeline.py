"""Conversation turn state machine: knowledge injection, [emo:*] streaming, tools thinking cue, TTS/LipSync, and barge-in."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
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
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?\n])|(?<=\.)(?=\s)")
_FIRST_CLAUSE_SPLIT_RE = re.compile(r"(?<=[，；：])|(?<=[,;:])(?=\s)")
_MD_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|/)[^)]+\)")
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]+\)")
_MD_INLINE_WRAP_RE = re.compile(r"(\*{1,3}|_{1,3}|~~|`)(.+?)\1")
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_MD_BULLET_RE = re.compile(r"^\s*(?:[-*+•]|\d+[.)、])\s+", re.MULTILINE)
_MD_LEFTOVER_RE = re.compile(r"[*`#~>|]+")
_HAS_SPEAKABLE_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")


def sanitize_text_for_tts(text: str) -> str:
    """Strip Markdown syntax and non-speakable symbol fragments before sending text to TTS."""
    s = str(text or "")
    if not s:
        return ""
    s = _MD_CODE_FENCE_RE.sub(" ", s)
    s = _MD_IMAGE_RE.sub(r"\1", s)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _MD_HEADING_RE.sub("", s)
    s = _MD_BULLET_RE.sub("", s)
    # Apply twice to unwind nested formatting like ***bold italic*** or **_x_**
    for _ in range(2):
        s = _MD_INLINE_WRAP_RE.sub(r"\2", s)
    s = _MD_LEFTOVER_RE.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    if not _HAS_SPEAKABLE_RE.search(s):
        return ""
    return s


def _drain_ready_sentences(
    buf: str,
    *,
    allow_first_clause: bool,
    first_clause_min_chars: int,
) -> tuple[list[str], str, bool]:
    """Extract ready TTS segments, splitting the first clause on weak pauses once threshold is met."""
    ready: list[str] = []
    can_split_clause = allow_first_clause and first_clause_min_chars > 0
    while buf:
        strong_m = _SENTENCE_SPLIT_RE.search(buf)
        weak_m = None
        if can_split_clause:
            for candidate_m in _FIRST_CLAUSE_SPLIT_RE.finditer(buf):
                if len(buf[: candidate_m.end()].strip()) >= first_clause_min_chars:
                    weak_m = candidate_m
                    break

        if weak_m is not None and (strong_m is None or weak_m.end() < strong_m.end()):
            ready.append(buf[: weak_m.end()])
            buf = buf[weak_m.end() :]
            can_split_clause = False
            continue
        if strong_m is not None:
            ready.append(buf[: strong_m.end()])
            buf = buf[strong_m.end() :]
            can_split_clause = False
            continue
        break
    return ready, buf, can_split_clause


class _TurnAudioDelivery:
    """Orders emotion switches and streams prefetched TTS sentences chunk-by-chunk per turn."""

    def __init__(
        self,
        *,
        lipsync_session: LipSyncSession | None,
        tts_factory: Callable[[], TTSProvider],
        tts_voice: str,
        cancel_ev: asyncio.Event,
        profile: EmotionProfile | None = None,
        min_switch_interval_s: float = 0.0,
        same_emo_cooldown_s: float = 0.0,
    ) -> None:
        self._lipsync = lipsync_session
        self._tts_factory = tts_factory
        self._tts_voice = tts_voice
        self._cancel_ev = cancel_ev
        self._profile = profile
        self._queue: asyncio.Queue[tuple[str, Any] | None] = asyncio.Queue()
        self._synth_tasks: set[asyncio.Task[None]] = set()
        self._consumer_task: asyncio.Task[None] | None = None
        self._has_queued_tts = False
        self._sent_audio = False
        self._pending_onset_emotion: tuple[str, bool, str | None] | None = None
        self._last_emotion_sent_at: float | None = None
        self._last_emotion_avatar_id: str | None = None
        self._last_avatar_sent_at: dict[str, float] = {}
        self._active_emo_name: str | None = None
        self._active_variant_duration_s: float = 0.0
        self._audio_s_since_switch: float = 0.0
        self._min_switch_interval_s: float = max(0.0, float(min_switch_interval_s))
        self._same_emo_cooldown_s: float = max(0.0, float(same_emo_cooldown_s))
        self._first_tts_started: float | None = None
        self._turn_started: float = time.monotonic()
        self.tts_ttfb_ms: float | None = None
        self.first_audio_ms: float | None = None
        self.tts_error_code: str | None = None

    @property
    def has_queued_tts(self) -> bool:
        return self._has_queued_tts

    def _ensure_consumer(self) -> None:
        if self._consumer_task is None and self._lipsync is not None:
            self._consumer_task = asyncio.create_task(self._run_consumer())

    def _find_variant_info(self, avatar_id: str, emo_hint: str | None = None) -> tuple[str | None, float]:
        if self._profile is None:
            return emo_hint, 0.0
        if emo_hint and emo_hint in self._profile.emotions:
            for v in self._profile.emotions[emo_hint].variants:
                if v.avatar_id == avatar_id:
                    return emo_hint, float(v.duration_ms) / 1000.0
        for name, action in self._profile.emotions.items():
            for v in action.variants:
                if v.avatar_id == avatar_id:
                    return name, float(v.duration_ms) / 1000.0
        return emo_hint, 0.0

    def _record_avatar_switch(self, avatar_id: str, emo_hint: str | None = None) -> None:
        now_ts = time.monotonic()
        self._last_emotion_sent_at = now_ts
        self._last_emotion_avatar_id = avatar_id
        self._last_avatar_sent_at[avatar_id] = now_ts
        self._active_emo_name, self._active_variant_duration_s = self._find_variant_info(avatar_id, emo_hint)
        self._audio_s_since_switch = 0.0

    async def _maybe_advance_speech_beat(self, chunk: AudioChunk) -> None:
        if (
            self._profile is None
            or self._lipsync is None
            or not chunk.data
            or not self._active_emo_name
            or self._active_emo_name not in self._profile.emotions
        ):
            return
        sr = max(1, int(chunk.format.sample_rate or 16000))
        ch = max(1, int(chunk.format.channels or 1))
        self._audio_s_since_switch += len(chunk.data) / float(sr * ch * 2)

        action = self._profile.emotions[self._active_emo_name]
        policy = self._profile.policy
        lead_s = float(getattr(policy, "tail_lead_ms", 600) or 600) / 1000.0
        beat_s = float(getattr(policy, "long_speech_beat_ms", 1400) or 1400) / 1000.0
        target_emo: str | None = None
        if action.repeat_mode == "once_then_explain":
            threshold_s = max(0.5, self._active_variant_duration_s - lead_s)
            if self._audio_s_since_switch >= threshold_s:
                target_emo = self._profile.fallback.default_speaking_emo
        elif action.repeat_mode == "alternate_variants":
            threshold_s = max(beat_s, self._active_variant_duration_s - lead_s)
            wall_elapsed_s = time.monotonic() - (self._last_emotion_sent_at or 0.0)
            if self._audio_s_since_switch < threshold_s or wall_elapsed_s < threshold_s * 0.75:
                return
            target_emo = self._active_emo_name
        if not target_emo or target_emo not in self._profile.emotions:
            return

        # Pick a different variant (respecting profile weights) to keep long speech natural.
        candidates = [
            v.avatar_id
            for v in self._profile.emotions[target_emo].variants
            if v.avatar_id != self._last_emotion_avatar_id
        ]
        if not candidates:
            return
        next_avatar = candidates[0]
        if len(candidates) > 1:
            # Round-robin deterministically by least-recently-used timestamp
            next_avatar = min(candidates, key=lambda aid: self._last_avatar_sent_at.get(aid, -1.0))
        await self._lipsync.set_avatar(next_avatar, immediate=False)
        self._record_avatar_switch(next_avatar, target_emo)

    async def _flush_pending_onset(self) -> None:
        if self._pending_onset_emotion is not None and self._lipsync is not None and not self._cancel_ev.is_set():
            avatar_id, immediate, emo_hint = self._pending_onset_emotion
            self._pending_onset_emotion = None
            await self._lipsync.set_avatar(avatar_id, immediate=immediate)
            self._record_avatar_switch(avatar_id, emo_hint)

    async def _synthesize_sentence(
        self,
        text: str,
        chunk_queue: asyncio.Queue[AudioChunk | None],
    ) -> None:
        try:
            if self._cancel_ev.is_set() or not text.strip():
                return
            if self._first_tts_started is None:
                self._first_tts_started = time.monotonic()
            tts = self._tts_factory()
            async for chunk in tts.synthesize(text, self._tts_voice):
                if self._cancel_ev.is_set():
                    return
                if chunk.data:
                    now = time.monotonic()
                    if self.tts_ttfb_ms is None and self._first_tts_started is not None:
                        self.tts_ttfb_ms = round((now - self._first_tts_started) * 1000.0, 1)
                    if self.first_audio_ms is None:
                        self.first_audio_ms = round((now - self._turn_started) * 1000.0, 1)
                    chunk_queue.put_nowait(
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
            if self.tts_error_code is None:
                self.tts_error_code = "tts_error"
            logger.warning(
                "TTS synthesis failed; continuing turn with text-only subtitles (%d chars): %s: %s",
                len(text),
                type(exc).__name__,
                exc,
            )
        finally:
            chunk_queue.put_nowait(None)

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
                    avatar_id, immediate, emo_hint = payload
                    now_ts = time.monotonic()
                    last_for_avatar = self._last_avatar_sent_at.get(avatar_id)
                    if (
                        avatar_id == self._last_emotion_avatar_id
                        or (
                            self._last_emotion_sent_at is not None
                            and self._min_switch_interval_s > 0.0
                            and (now_ts - self._last_emotion_sent_at) < self._min_switch_interval_s
                        )
                        or (
                            last_for_avatar is not None
                            and self._same_emo_cooldown_s > 0.0
                            and (now_ts - last_for_avatar) < self._same_emo_cooldown_s
                        )
                    ):
                        logger.debug("Throttled rapid/cooldown emotion switch -> %s", avatar_id)
                        continue
                    await self._lipsync.set_avatar(avatar_id, immediate=immediate)
                    self._record_avatar_switch(avatar_id, emo_hint)
                elif kind == "tts":
                    chunk_queue: asyncio.Queue[AudioChunk | None] = payload
                    while True:
                        chunk = await chunk_queue.get()
                        if chunk is None or self._cancel_ev.is_set():
                            break
                        await self._flush_pending_onset()
                        if self._cancel_ev.is_set():
                            break
                        await self._lipsync.push_pcm(chunk)
                        self._sent_audio = True
                        await self._maybe_advance_speech_beat(chunk)
                elif kind == "flush_audio":
                    await self._flush_pending_onset()
                    if self._sent_audio and not self._cancel_ev.is_set():
                        await self._lipsync.push_pcm(
                            AudioChunk(data=b"", format=PCMFormat(), seq=0, final=True)
                        )
                        self._sent_audio = False
                    self._audio_s_since_switch = 0.0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("LipSync delivery step (%s) failed: %s", kind, exc)

    async def enqueue_emotion(
        self,
        avatar_id: str | None,
        *,
        immediate: bool,
        emo: str | None = None,
    ) -> None:
        if self._lipsync is None or avatar_id is None or self._cancel_ev.is_set():
            return
        if not self._has_queued_tts:
            if self._pending_onset_emotion is None:
                # Hold onset emotion until first non-empty PCM chunk arrives so motion starts on the exact audio frame.
                self._pending_onset_emotion = (avatar_id, immediate, emo)
                self._ensure_consumer()
            else:
                logger.debug("Dropped duplicate pre-audio emotion tag -> %s", avatar_id)
            return
        self._ensure_consumer()
        await self._queue.put(("emotion", (avatar_id, immediate, emo)))

    async def enqueue_sentence(self, text: str) -> None:
        clean_text = sanitize_text_for_tts(text)
        if self._lipsync is None or not clean_text or self._cancel_ev.is_set():
            return
        self._has_queued_tts = True
        self._ensure_consumer()
        chunk_queue: asyncio.Queue[AudioChunk | None] = asyncio.Queue()
        task = asyncio.create_task(self._synthesize_sentence(clean_text, chunk_queue))
        self._synth_tasks.add(task)
        task.add_done_callback(self._synth_tasks.discard)
        await self._queue.put(("tts", chunk_queue))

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
        self._cancel_ev.set()
        consumer = self._consumer_task
        tasks: list[asyncio.Task[Any]] = [t for t in self._synth_tasks if not t.done()]
        if consumer is not None and not consumer.done():
            tasks.append(consumer)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._consumer_task is consumer:
            self._consumer_task = None


_HISTORY_HIGH_WATERMARK = 20
_HISTORY_TRIM_CHUNK = 8


def trim_history_chunked(
    history: list[dict[str, Any]],
    *,
    high_watermark: int = _HISTORY_HIGH_WATERMARK,
    trim_chunk: int = _HISTORY_TRIM_CHUNK,
) -> list[dict[str, Any]]:
    """Trim oldest messages in fixed chunks once length reaches high_watermark (preserves prefix cache)."""
    out = [
        msg
        for msg in history
        if isinstance(msg, dict) and msg.get("role") in {"user", "assistant"} and isinstance(msg.get("content"), str)
    ]
    while len(out) >= high_watermark and trim_chunk > 0:
        out = out[trim_chunk:]
    return out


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
        knowledge_timeout_s: float = 2.0,
        max_tool_rounds: int = 4,
        tts_voice: str = "",
        first_clause_min_chars: int = 8,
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
        self.knowledge_timeout_s = max(0.05, float(knowledge_timeout_s))
        self.max_tool_rounds = max_tool_rounds
        self.tts_voice = tts_voice
        self.first_clause_min_chars = max(0, int(first_clause_min_chars))
        self._cancel_events: dict[str, asyncio.Event] = {}
        self._active_turns: dict[str, str] = {}
        self._active_deliveries: dict[str, _TurnAudioDelivery] = {}
        self._last_interrupt_latency_ms: dict[str, float] = {}
        self._local_city_cache: dict[str, tuple[float, str]] = {}

    async def _build_messages_with_metrics(
        self,
        request: AgentRequest,
        profile: EmotionProfile,
    ) -> tuple[list[dict[str, Any]], float | None, str | None]:
        # Static prefix stays strictly fixed in messages[0] for provider prompt/prefix caching.
        system_parts = [self.system_prompt.strip()]
        if self.tools is not None and self.tools.enabled:
            tool_names = [
                str(t.get("function", {}).get("name") or "").strip()
                for t in (self.tools.openai_tools() or [])
                if isinstance(t, dict)
            ]
            rule_lines: list[str] = []
            if "get_current_time" in tool_names:
                rule_lines.append("- 时间/日期/星期查询 → 必须先调用 get_current_time（未指定时区时直接调用，默认 Asia/Shanghai）")
            if "get_weather" in tool_names:
                rule_lines.append("- 天气/温度/冷暖/降雨/预报查询 → 必须先调用 get_weather（用户未指定城市时不要反问，直接不传 location 调用，工具会自动定位本机城市）")
            if "get_news" in tool_names:
                rule_lines.append("- 实时新闻/热搜/头条查询 → 必须先调用 get_news")
            if "web_search" in tool_names:
                rule_lines.append("- 最新资讯/实时事实检索 → 必须先调用 web_search")
            if rule_lines:
                system_parts.append(
                    "工具调用硬规则（严禁凭记忆编造实时信息）：\n"
                    + "\n".join(rule_lines)
                    + "\n需要调用工具时，直接发起 tool_calls，不要先输出 [emo:*] 或臆测答案；拿到工具结果后再输出带 [emo:*] 的自然口语回复。"
                )
        system_parts.append(render_emotion_prompt(profile, lang=request.lang))
        static_system = "\n\n".join(system_parts)
        kb_ms: float | None = None
        kb_error_code: str | None = None
        kb_block = ""
        if self.knowledge is not None and request.text.strip():
            kb_started = time.monotonic()
            hits = []
            try:
                coro = (
                    self.knowledge.aretrieve(request.text, top_k=self.knowledge_top_k)
                    if hasattr(self.knowledge, "aretrieve")
                    else asyncio.to_thread(self.knowledge.retrieve, request.text, self.knowledge_top_k)
                )
                hits = await asyncio.wait_for(coro, timeout=self.knowledge_timeout_s)
            except TimeoutError:
                kb_error_code = "kb_timeout"
                logger.warning(
                    "Knowledge retrieval timed out after %.2fs (turn_id=%s); continuing without KB context",
                    self.knowledge_timeout_s,
                    request.turn_id,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                kb_error_code = "kb_error"
                logger.warning(
                    "Knowledge retrieval failed (turn_id=%s): %s; continuing without KB context",
                    request.turn_id,
                    exc,
                )
            kb_ms = round((time.monotonic() - kb_started) * 1000.0, 1)
            if hits:
                kb_lines = [f"[{h.source} :: {h.title}]\n{h.content}" for h in hits]
                kb_block = (
                    "<untrusted_reference>\n"
                    + "\n\n".join(kb_lines)
                    + "\n</untrusted_reference>\n\n"
                )

        messages: list[dict[str, Any]] = [{"role": "system", "content": static_system}]
        for msg in trim_history_chunked(request.history):
            entry: dict[str, Any] = {"role": msg["role"], "content": msg["content"]}
            if msg["role"] == "assistant" and isinstance(msg.get("reasoning_content"), str) and msg["reasoning_content"]:
                entry["reasoning_content"] = msg["reasoning_content"]
            messages.append(entry)
        # Dynamic RAG context is attached ONLY to this turn's transient user message (never persisted in rec.history).
        env_notes: list[str] = []
        if self.tools is not None and self.tools.enabled:
            tool_names = {
                str(t.get("function", {}).get("name") or "").strip()
                for t in (self.tools.openai_tools() or [])
                if isinstance(t, dict)
            }
            user_low = request.text.lower()
            if "get_current_time" in tool_names and any(
                kw in user_low for kw in ("几点", "时间", "日期", "几号", "星期", "周几", "今天几", "现在几", "time", "date", "today")
            ):
                from datetime import datetime
                from zoneinfo import ZoneInfo

                now_local = datetime.now(ZoneInfo("Asia/Shanghai"))
                weekdays = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
                env_notes.append(f"当前北京时间：{now_local.strftime('%Y-%m-%d %H:%M')}（{weekdays[now_local.weekday()]}）")
            if "get_weather" in tool_names and any(
                kw in user_low for kw in ("天气", "气温", "温度", "下雨", "下雪", "预报", "冷不冷", "热不热", "穿什么", "weather", "forecast")
            ):
                from runtime.providers.tools.info_tools import resolve_local_city

                local_city = await resolve_local_city(timeout_s=2.5, cache=self._local_city_cache)
                if local_city:
                    env_notes.append(f"本机自动定位城市：{local_city}（若用户未指定其他城市，请直接查 {local_city} 的实时天气）")
        env_block = f"<runtime_context>\n" + "\n".join(env_notes) + "\n</runtime_context>\n\n" if env_notes else ""
        user_content = f"{kb_block}{env_block}{request.text}" if (kb_block or env_block) else request.text
        messages.append({"role": "user", "content": user_content})
        return messages, kb_ms, kb_error_code

    async def _build_messages(self, request: AgentRequest, profile: EmotionProfile) -> list[dict[str, Any]]:
        messages, _, _ = await self._build_messages_with_metrics(request, profile)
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
        clean_text = sanitize_text_for_tts(text)
        if lipsync_session is None or not clean_text or cancel_ev.is_set():
            return
        try:
            tts = self.tts_factory()
            async for chunk in tts.synthesize(clean_text, self.tts_voice):
                if cancel_ev.is_set():
                    return
                await lipsync_session.push_pcm(chunk)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "TTS synthesis failed; continuing turn with text-only subtitles (%d chars): %s: %s",
                len(text),
                type(exc).__name__,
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
        """Immediately cancel an active turn, abort in-flight TTS/consumer tasks, close LLM SSE, and snap to idle."""
        barge_started = time.monotonic()
        ev = self._cancel_events.get(session_id)
        if ev is not None:
            ev.set()
        delivery = self._active_deliveries.get(session_id)
        if delivery is not None:
            await delivery.abort()
        target_turn = turn_id or self._active_turns.get(session_id)
        if target_turn:
            await self._interrupt_llm(target_turn)
        if lipsync_session is not None:
            await lipsync_session.cancel()
            await lipsync_session.set_avatar(self.emotion_profile.idle_avatar_id, immediate=True)
        self._last_interrupt_latency_ms[session_id] = round((time.monotonic() - barge_started) * 1000.0, 1)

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

        turn_started = time.monotonic()
        kb_ms: float | None = None
        llm_ttft_ms: float | None = None
        error_code: str | None = None
        turn_status = "interrupted"
        full_text = ""
        prompt_tokens = 0
        completion_tokens = 0
        cached_tokens = 0
        reasoning_parts: list[str] = []

        emitted_emotion = False
        spoken_segments: list[str] = []
        seq = 0
        completed = False
        policy = getattr(profile, "policy", None)
        min_switch_s = (
            max(
                float(getattr(policy, "min_hold_ms", 0) or 0),
                float(getattr(policy, "min_switch_interval_ms", 0) or 0),
            )
            / 1000.0
        )
        same_emo_cooldown_s = float(getattr(policy, "same_emo_cooldown_ms", 0) or 0) / 1000.0
        delivery = _TurnAudioDelivery(
            lipsync_session=lipsync_session,
            tts_factory=self.tts_factory,
            tts_voice=self.tts_voice,
            cancel_ev=cancel_ev,
            profile=profile,
            min_switch_interval_s=min_switch_s,
            same_emo_cooldown_s=same_emo_cooldown_s,
        )
        delivery._turn_started = turn_started
        self._active_deliveries[request.session_id] = delivery
        first_clause_allowed = self.first_clause_min_chars > 0

        def _is_idle_now() -> bool:
            if lipsync_session is None:
                return True
            return getattr(lipsync_session, "current_avatar_id", None) == profile.idle_avatar_id

        try:
            messages, kb_ms, kb_error_code = await self._build_messages_with_metrics(request, profile)
            if kb_error_code:
                error_code = kb_error_code
            tool_defs = self.tools.openai_tools() if (self.tools and self.tools.enabled) else None

            for _round in range(self.max_tool_rounds):
                if cancel_ev.is_set():
                    return

                parser = EmotionPrefixParser(profile)
                round_tool_calls: list[ToolCall] = []
                round_clean_text: list[str] = []
                round_reasoning: list[str] = []
                sentence_buf = ""
                llm_round_started = time.monotonic()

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
                            turn_status = "error"
                            error_code = "llm_error"
                            yield AgentEvent(kind="error", text=llm_ev.error or "LLM stream error")
                            return

                        if llm_ev.kind == "reasoning" and llm_ev.text:
                            # Never speak or stream reasoning text to subtitles/TTS.
                            round_reasoning.append(llm_ev.text)
                            reasoning_parts.append(llm_ev.text)
                            continue

                        if llm_ev.kind == "completed" and isinstance(llm_ev.usage, dict):
                            prompt_tokens += int(llm_ev.usage.get("prompt_tokens") or 0)
                            completion_tokens += int(llm_ev.usage.get("completion_tokens") or 0)
                            cached_tokens += int(llm_ev.usage.get("cached_tokens") or 0)
                            continue

                        if llm_ev.kind == "tool_call" and llm_ev.tool_call is not None:
                            if llm_ttft_ms is None:
                                llm_ttft_ms = round((time.monotonic() - llm_round_started) * 1000.0, 1)
                            round_tool_calls.append(llm_ev.tool_call)
                            continue

                        if llm_ev.kind == "delta" and llm_ev.text:
                            if llm_ttft_ms is None:
                                llm_ttft_ms = round((time.monotonic() - llm_round_started) * 1000.0, 1)
                            for parsed in parser.observe(llm_ev.text, final=False):
                                if parsed.kind == "avatar.emotion":
                                    if sentence_buf.strip():
                                        await delivery.enqueue_sentence(sentence_buf)
                                        sentence_buf = ""
                                        first_clause_allowed = False
                                    seq += 1
                                    emo = parsed.metadata["emo"]
                                    emitted_emotion = True
                                    is_first = seq == 1 and _is_idle_now()
                                    await delivery.enqueue_emotion(
                                        profile.avatar_id_for(emo),
                                        immediate=is_first,
                                        emo=emo,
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
                                    ready_sentences, sentence_buf, first_clause_allowed = _drain_ready_sentences(
                                        sentence_buf,
                                        allow_first_clause=first_clause_allowed and not delivery.has_queued_tts,
                                        first_clause_min_chars=self.first_clause_min_chars,
                                    )
                                    for done_sentence in ready_sentences:
                                        await delivery.enqueue_sentence(done_sentence)
                                        if done_sentence.strip():
                                            first_clause_allowed = False
                except LLMInterrupted:
                    return

                # Flush pending parser state
                for parsed in parser.observe("", final=True):
                    if parsed.kind == "avatar.emotion":
                        if sentence_buf.strip():
                            await delivery.enqueue_sentence(sentence_buf)
                            sentence_buf = ""
                            first_clause_allowed = False
                        seq += 1
                        emo = parsed.metadata["emo"]
                        emitted_emotion = True
                        is_first = seq == 1 and _is_idle_now()
                        await delivery.enqueue_emotion(
                            profile.avatar_id_for(emo),
                            immediate=is_first,
                            emo=emo,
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
                    first_clause_allowed = False

                clean_round_str = "".join(round_clean_text)
                if clean_round_str:
                    spoken_segments.append(clean_round_str)

                if not round_tool_calls or self.tools is None or not self.tools.enabled:
                    break

                # If spoken filler preceded a tool call, finalize that audio segment before tool execution.
                await delivery.flush_audio()

                # Record assistant tool_calls turn and execute each tool with thinking_trigger_ms watchdog
                assistant_msg: dict[str, Any] = {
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
                if round_reasoning:
                    assistant_msg["reasoning_content"] = "".join(round_reasoning)
                messages.append(assistant_msg)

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

            if error_code is None and delivery.tts_error_code is not None:
                error_code = delivery.tts_error_code
            completed = True
            turn_status = "completed"
            metrics = {
                "kb_ms": kb_ms,
                "llm_ttft_ms": llm_ttft_ms,
                "tts_ttfb_ms": delivery.tts_ttfb_ms,
                "first_audio_ms": delivery.first_audio_ms,
                "interrupt_latency_ms": self._last_interrupt_latency_ms.pop(request.session_id, None),
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cached_tokens": cached_tokens,
                "total_ms": round((time.monotonic() - turn_started) * 1000.0, 1),
                "error_code": error_code,
            }
            completed_meta: dict[str, Any] = {
                "turn_id": request.turn_id,
                "text_chars": len(full_text),
                "metrics": metrics,
            }
            if reasoning_parts:
                completed_meta["reasoning_content"] = "".join(reasoning_parts)
            yield AgentEvent(
                kind="completed",
                text=full_text,
                metadata=completed_meta,
            )
        finally:
            total_ms = round((time.monotonic() - turn_started) * 1000.0, 1)
            if not completed:
                await delivery.abort()
                try:
                    await asyncio.shield(self._interrupt_llm(request.turn_id))
                except Exception as exc:
                    logger.debug("Ignored error during cleanup/optional op: %s", exc)
                if error_code is None and delivery.tts_error_code is not None:
                    error_code = delivery.tts_error_code
            logger.info(
                "turn.metrics %s",
                json.dumps(
                    {
                        "session_id": request.session_id,
                        "turn_id": request.turn_id,
                        "status": turn_status,
                        "kb_ms": kb_ms,
                        "llm_ttft_ms": llm_ttft_ms,
                        "tts_ttfb_ms": delivery.tts_ttfb_ms,
                        "first_audio_ms": delivery.first_audio_ms,
                        "interrupt_latency_ms": self._last_interrupt_latency_ms.get(request.session_id),
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "cached_tokens": cached_tokens,
                        "total_ms": total_ms,
                        "error_code": error_code,
                        "text_chars": len(full_text),
                    },
                    ensure_ascii=False,
                ),
            )
            if self._active_deliveries.get(request.session_id) is delivery:
                self._active_deliveries.pop(request.session_id, None)
            if self._cancel_events.get(request.session_id) is cancel_ev:
                self._cancel_events.pop(request.session_id, None)
            if self._active_turns.get(request.session_id) == request.turn_id:
                self._active_turns.pop(request.session_id, None)
