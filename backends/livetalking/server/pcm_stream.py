###############################################################################
#  Copyright (C) 2026 TalkAlive Contributors
#  Derived from LiveTalking PCM v1 streaming integration (Apache-2.0)
#    - /api/pcm_stream WebSocket ingest: 20 ms / 320-sample frames, big-endian
#      uint32 (>I) sequence header, 32,000-sample sliding backpressure window
#    - Control & feedback events: pcm.ready, pcm.begin, pcm.end, pcm.cancel,
#      pcm.progress, pcm.drained
#    - Supports wav2lip, musetalk, and quicktalk (optional PCM_ALLOWED_MODELS
#      and PCM_ALLOWED_AVATAR_PREFIXES env filters)
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
###############################################################################

import asyncio
import json
import logging
import os
import re
import struct
import time

import numpy as np
from aiohttp import WSMsgType, web

logger = logging.getLogger(__name__)
PCM_VERSION = 1
FRAME_SAMPLES = 320
WINDOW_SAMPLES = 32_000
# A finalized turn whose audio was flushed may never consume every submitted
# sample. Report drained after this bounded wait so the runtime does not have to
# fall back to its longer (15s) cancel timeout.
FINAL_DRAIN_TIMEOUT_SECONDS = 5.0
ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,100}")
DEFAULT_PCM_MODELS = ("wav2lip", "musetalk", "quicktalk")


def allowed_pcm_models() -> tuple[str, ...]:
    raw = os.getenv("PCM_ALLOWED_MODELS", "").strip()
    if not raw:
        return DEFAULT_PCM_MODELS
    parsed = tuple(m.strip().lower() for m in raw.split(",") if m.strip())
    return parsed or DEFAULT_PCM_MODELS


def supports_pcm(version, avatar_id, model) -> bool:
    if not (
        type(version) is int
        and version == PCM_VERSION
        and isinstance(model, str)
        and model in allowed_pcm_models()
        and isinstance(avatar_id, str)
        and ID_PATTERN.fullmatch(avatar_id)
    ):
        return False
    prefixes = tuple(
        prefix
        for value in os.getenv("PCM_ALLOWED_AVATAR_PREFIXES", "").split(",")
        if (prefix := value.strip())
    )
    return not prefixes or avatar_id.startswith(prefixes)


class PcmTurn:
    def __init__(self, turn_id: str, stream_id: int):
        self.turn_id = turn_id
        self.stream_id = stream_id
        self.sequence = self.consumed_sequence = 0
        self.submitted = self.consumed = self.reported = 0
        self.first_samples = self.first_frame_ms = 0
        self.first_frame_at = 0.0
        self.final = self.partial = False
        self.finalized_at: float | None = None

    def event(self, kind: str, count: int, first_frame_ms: int | None = None) -> dict:
        event = {
            "type": kind,
            "turn_id": self.turn_id,
            "stream_id": self.stream_id,
            "consumed_samples": count,
        }
        if first_frame_ms is not None:
            event["first_frame_ms"] = first_frame_ms
        return event


class PcmStream:
    def __init__(self, avatar):
        self.avatar = avatar
        self.cancel_supported = callable(getattr(avatar, "flush_talk", None))
        self.changed = asyncio.Event()
        self.active: PcmTurn | None = None
        self.last_stream_id = 0
        self.closed = False
        # Feedback queued by control frames (e.g. drained for a superseded turn),
        # flushed by feedback() in order with normal progress events.
        self.reports: list[dict] = []

    def _queue_report(self, report: dict) -> None:
        self.reports.append(report)
        self.changed.set()

    async def reject(self, socket, error: Exception) -> None:
        """Reject one invalid event without tearing down the WebSocket or RTC session."""
        logger.warning("LiveTalking PCM event rejected: %s", error)
        await socket.send_json({"type": "pcm.rejected", "reason": str(error)})

    def control(self, raw: str) -> None:
        event = json.loads(raw)
        if not isinstance(event, dict):
            raise TypeError("invalid PCM control")
        turn_id = event.get("turn_id")
        stream_id = event.get("stream_id")
        if (
            not isinstance(turn_id, str)
            or not ID_PATTERN.fullmatch(turn_id)
            or type(stream_id) is not int
            or not 0 < stream_id <= 2**32 - 1
        ):
            raise ValueError("invalid PCM stream identity")

        if event.get("type") == "pcm.begin":
            if (
                set(event) != {"type", "turn_id", "stream_id"}
                or stream_id <= self.last_stream_id
            ):
                raise ValueError("invalid PCM stream identity or expired stream_id")
            if self.active is not None:
                previous = self.active
                if not previous.final:
                    # Genuine overlap: reject this begin, but leave the lease intact.
                    raise ValueError("PCM stream already active or expired")
                # The previous turn ended but has not drained yet. Retire it with a
                # drained report so the runtime never waits on a stream we replaced,
                # then hand the lease over instead of rejecting the socket.
                self._queue_report(previous.event("pcm.drained", previous.consumed))
                self.active = None
                if self.cancel_supported:
                    self.avatar.flush_talk()
                self.changed.set()
            self.active = PcmTurn(turn_id, stream_id)
            self.last_stream_id = stream_id
            if getattr(self.avatar, "_pcm_auto_choreography", True) and hasattr(
                self.avatar, "begin_auto_choreography"
            ):
                self.avatar.begin_auto_choreography()
        elif event.get("type") == "pcm.cancel":
            if (
                not self.cancel_supported
                or set(event) != {"type", "turn_id", "stream_id"}
                or stream_id > self.last_stream_id
            ):
                raise ValueError("invalid PCM cancel")
            turn = self.active
            if turn is not None and (turn_id, stream_id) == (turn.turn_id, turn.stream_id):
                self.active = None
                # Ordered after buffered PCM and before any new pcm.begin on this lease.
                self.avatar.flush_talk()
                self.changed.set()
        elif event.get("type") == "pcm.end":
            turn = self.active
            total = event.get("total_samples")
            if (
                set(event) != {"type", "turn_id", "stream_id", "total_samples"}
                or turn is None
                or (turn_id, stream_id) != (turn.turn_id, turn.stream_id)
                or turn.final
                or type(total) is not int
                or not total
            ):
                raise ValueError("invalid PCM end")
            if total != turn.submitted:
                # Runtime/worker counters may diverge when frames were dropped by a
                # flush. The worker's received-sample count is authoritative; keep
                # the turn recoverable instead of killing the shared RTC session.
                logger.warning(
                    "PCM end count mismatch on stream %s: declared=%d received=%d",
                    stream_id,
                    total,
                    turn.submitted,
                )
            turn.final = True
            turn.finalized_at = time.monotonic()
            self.changed.set()
        else:
            raise ValueError("unknown PCM control")

    def frame(self, data: bytes) -> None:
        turn = self.active
        if (
            turn is None
            or turn.final
            or turn.partial
            or not 6 <= len(data) <= 4 + FRAME_SAMPLES * 2
            or len(data) % 2
        ):
            raise ValueError("invalid PCM frame size or state")
        (sequence,) = struct.unpack_from(">I", data)
        count = (len(data) - 4) // 2
        if sequence != turn.sequence or turn.submitted + count - turn.consumed > WINDOW_SAMPLES:
            raise ValueError("PCM frame out of sequence or above playback window")

        samples = np.zeros(FRAME_SAMPLES, dtype=np.float32)
        samples[:count] = np.frombuffer(data, dtype="<i2", offset=4) / 32768.0
        turn.sequence += 1
        turn.submitted += count
        turn.partial = count < FRAME_SAMPLES
        if sequence == 0:
            turn.first_frame_at = time.monotonic()
        self.avatar.put_audio_frame(
            samples,
            {"pcm_cursor": (turn.stream_id, sequence, turn.submitted)},
        )

    def consume(self, cursor: tuple[int, int, int]) -> None:
        # Called on the RTC event loop after timestamp pacing in the outgoing audio track.
        turn = self.active
        stream_id, sequence, samples = cursor
        if self.closed or turn is None or stream_id != turn.stream_id:
            return
        if sequence != turn.consumed_sequence or not turn.consumed < samples <= turn.submitted:
            logger.error("Out-of-order PCM at the outgoing LiveTalking track")
            self.stop()
            return
        turn.consumed = samples
        turn.consumed_sequence += 1
        if sequence == 0:
            turn.first_samples = samples
            turn.first_frame_ms = round((time.monotonic() - turn.first_frame_at) * 1000)
        self.changed.set()

    def stop(self) -> None:
        self.closed = True
        self.changed.set()

    async def feedback(self, socket) -> None:
        next_progress = 0.0
        while not self.closed:
            self.changed.clear()
            while self.reports:
                await socket.send_json(self.reports.pop(0))
            turn = self.active
            if turn is not None:
                if turn.first_samples and not turn.reported:
                    await socket.send_json(
                        turn.event("pcm.progress", turn.first_samples, turn.first_frame_ms)
                    )
                    if self.active is not turn:
                        continue
                    turn.reported = turn.first_samples
                    next_progress = time.monotonic() + 0.1
                if turn.final and turn.consumed == turn.submitted:
                    self.active = None
                    await socket.send_json(turn.event("pcm.drained", turn.consumed))
                    continue
                if (
                    turn.final
                    and turn.finalized_at is not None
                    and time.monotonic() - turn.finalized_at >= FINAL_DRAIN_TIMEOUT_SECONDS
                ):
                    # Flushed/unplayed samples will never be consumed: close out
                    # the lease so the next turn can start without a client cancel.
                    self.active = None
                    await socket.send_json(turn.event("pcm.drained", turn.consumed))
                    continue
                if turn.consumed > turn.reported:
                    delay = next_progress - time.monotonic()
                    if delay <= 0:
                        turn.reported = turn.consumed
                        await socket.send_json(turn.event("pcm.progress", turn.reported))
                        next_progress = time.monotonic() + 0.1
                        continue
                    try:
                        await asyncio.wait_for(self.changed.wait(), delay)
                    except TimeoutError:
                        pass
                    continue
            if turn is not None and turn.final and turn.finalized_at is not None:
                remaining = FINAL_DRAIN_TIMEOUT_SECONDS - (time.monotonic() - turn.finalized_at)
                if remaining > 0:
                    try:
                        await asyncio.wait_for(self.changed.wait(), remaining)
                    except TimeoutError:
                        pass
                    continue
            await self.changed.wait()


async def pcm_stream(request):
    # Import lazily so streaming state can be tested without loading GPU models.
    from server.session_manager import session_manager

    sessionid = request.query.get("sessionid", "")
    avatar = session_manager.get_session(sessionid)
    if avatar is None or not getattr(avatar, "_pcm_stream_allowed", False):
        raise web.HTTPNotFound()
    if getattr(avatar, "_pcm_stream", None) is not None:
        raise web.HTTPConflict()

    socket = web.WebSocketResponse(max_msg_size=1024, heartbeat=20, compress=False)
    stream = avatar._pcm_stream = PcmStream(avatar)

    async def receive():
        async for msg in socket:
            try:
                if msg.type == WSMsgType.TEXT:
                    stream.control(msg.data)
                elif msg.type == WSMsgType.BINARY:
                    stream.frame(msg.data)
            except (KeyError, TypeError, ValueError) as exc:
                # One bad event must not close the socket or recycle the RTC peer.
                await stream.reject(socket, exc)

    tasks = set()
    try:
        await socket.prepare(request)
        await socket.send_json({"type": "pcm.ready", "cancel_supported": stream.cancel_supported})
        tasks = {asyncio.create_task(receive()), asyncio.create_task(stream.feedback(socket))}
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except OSError:
        pass
    finally:
        stream.stop()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if socket.prepared:
            try:
                await asyncio.wait_for(socket.close(), 1)
            except (OSError, TimeoutError):
                pass
        # The media may still contain old PCM; the stream and its RTC peer share a lifetime.
        rtc_mgr = request.app.get("rtc_manager")
        if rtc_mgr is not None:
            await rtc_mgr.close_session(sessionid)
    return socket
