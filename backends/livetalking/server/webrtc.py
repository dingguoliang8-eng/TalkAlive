###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Integrated PCM v1 cursor feedback hook (pcm_cursor -> stream.consume)
#    - Hardened track stop and bounded queue teardown on WebRTC disconnect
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
import fractions
import queue
import threading
import time
from typing import Optional, Set, Tuple, Union

from aiortc import MediaStreamTrack
from aiortc.mediastreams import MediaStreamError
from av import AudioFrame, VideoFrame
from av.frame import Frame
from av.packet import Packet

from utils.logger import logger as mylogger

AUDIO_PTIME = 0.020  # 20 ms audio packetization
VIDEO_CLOCK_RATE = 90000
VIDEO_PTIME = 0.040  # 25 fps
VIDEO_TIME_BASE = fractions.Fraction(1, VIDEO_CLOCK_RATE)
SAMPLE_RATE = 16000
AUDIO_TIME_BASE = fractions.Fraction(1, SAMPLE_RATE)


class PlayerStreamTrack(MediaStreamTrack):
    """WebRTC outgoing audio/video track backed by a bounded queue."""

    def __init__(self, player, kind: str):
        super().__init__()
        self.kind = kind
        self._player = player
        self._queue: queue.Queue = queue.Queue(maxsize=100)
        self._queue_closed = threading.Event()
        self.timelist = []
        self.current_frame_count = 0
        if self.kind == "video":
            self.framecount = 0
            self.lasttime = time.perf_counter()
            self.totaltime = 0.0

    _start: float
    _timestamp: int

    async def next_timestamp(self) -> Tuple[int, fractions.Fraction]:
        if self.readyState != "live" or self._queue_closed.is_set():
            raise MediaStreamError

        if self.kind == "video":
            if hasattr(self, "_timestamp"):
                self._timestamp += int(VIDEO_PTIME * VIDEO_CLOCK_RATE)
                self.current_frame_count += 1
                wait = self._start + self.current_frame_count * VIDEO_PTIME - time.time()
                if wait > 0:
                    await asyncio.sleep(wait)
            else:
                self._start = time.time()
                self._timestamp = 0
                self.timelist.append(self._start)
                mylogger.info("video start:%f", self._start)
            return self._timestamp, VIDEO_TIME_BASE

        if hasattr(self, "_timestamp"):
            self._timestamp += int(AUDIO_PTIME * SAMPLE_RATE)
            self.current_frame_count += 1
            wait = self._start + self.current_frame_count * AUDIO_PTIME - time.time()
            if wait > 0:
                await asyncio.sleep(wait)
        else:
            self._start = time.time()
            self._timestamp = 0
            self.timelist.append(self._start)
            mylogger.info("audio start:%f", self._start)
        return self._timestamp, AUDIO_TIME_BASE

    async def recv(self) -> Union[Frame, Packet]:
        player = self._player
        if player is None or self._queue_closed.is_set():
            raise MediaStreamError

        player._start(self)
        loop = asyncio.get_running_loop()
        while not self._queue_closed.is_set():
            try:
                frame, eventpoint = await loop.run_in_executor(
                    None, self._queue.get, True, 0.1
                )
                break
            except queue.Empty:
                continue
        else:
            raise MediaStreamError

        if frame is None:
            self.stop()
            raise MediaStreamError

        pts, time_base = await self.next_timestamp()
        frame.pts = pts
        frame.time_base = time_base
        if eventpoint:
            player.notify(eventpoint)

        if self.kind == "video":
            self.totaltime += time.perf_counter() - self.lasttime
            self.framecount += 1
            self.lasttime = time.perf_counter()
            if self.framecount == 100:
                mylogger.info("actual avg final fps: %.4f", self.framecount / self.totaltime)
                self.framecount = 0
                self.totaltime = 0.0
        return frame

    def _enqueue(self, frame, eventpoint=None):
        while not self._queue_closed.is_set():
            try:
                self._queue.put((frame, eventpoint), timeout=0.05)
            except queue.Full:
                continue
            if self._queue_closed.is_set():
                self._close_queue()
            return

    def _close_queue(self):
        self._queue_closed.set()
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    def stop(self):
        self._close_queue()
        super().stop()
        player, self._player = self._player, None
        if player is not None:
            player._stop(self)


def player_worker_thread(quit_event, container):
    container.render(quit_event)


class HumanPlayer:
    def __init__(self, avatar_session):
        self.__thread: Optional[threading.Thread] = None
        self.__thread_quit = threading.Event()
        self.__started: Set[PlayerStreamTrack] = set()
        self.__audio = PlayerStreamTrack(self, kind="audio")
        self.__video = PlayerStreamTrack(self, kind="video")
        self.__container = avatar_session
        if hasattr(self.__container, "output") and self.__container.output is not None:
            self.__container.output._player = self

    def push_video(self, frame):
        new_frame = VideoFrame.from_ndarray(frame, format="bgr24")
        self.__video._enqueue(new_frame)

    def push_audio(self, frame, eventpoint=None):
        new_frame = AudioFrame(format="s16", layout="mono", samples=frame.shape[0])
        new_frame.planes[0].update(frame.tobytes())
        new_frame.sample_rate = SAMPLE_RATE
        self.__audio._enqueue(new_frame, eventpoint)

    def get_buffer_size(self) -> int:
        return self.__video._queue.qsize()

    def notify(self, eventpoint):
        if self.__container is not None:
            cursor = eventpoint.get("pcm_cursor")
            if cursor is not None:
                stream = getattr(self.__container, "_pcm_stream", None)
                if stream is not None:
                    stream.consume(cursor)
                return
            self.__container.notify(eventpoint)

    @property
    def audio(self) -> MediaStreamTrack:
        return self.__audio

    @property
    def video(self) -> MediaStreamTrack:
        return self.__video

    def _start(self, track: PlayerStreamTrack) -> None:
        if self.__thread_quit.is_set():
            raise MediaStreamError
        self.__started.add(track)
        if self.__thread is None:
            mylogger.debug("HumanPlayer starting worker thread")
            self.__thread = threading.Thread(
                name="media-player",
                target=player_worker_thread,
                args=(self.__thread_quit, self.__container),
            )
            self.__thread.start()

    def _stop(self, track: PlayerStreamTrack) -> None:
        self.__started.discard(track)
        if self.__started or self.__thread_quit.is_set():
            return
        mylogger.debug("HumanPlayer stopping worker thread")
        self.__thread_quit.set()
        self.__audio._close_queue()
        self.__video._close_queue()
        self.__container = None
