###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Applied frame-anchor seamless avatar transition patch (/set_avatar
#      immediate flag, resting-pose frame-0 start, atomic N-1 -> 0 switch)
#    - Added on_speech_state_changed and on_avatar_switched hooks for QuickTalk
#    - Decoupled optional internal TTS / audio file dependencies for PCM v1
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

from __future__ import annotations

import glob
import importlib
import json
import os
import queue
import subprocess
import time
from dataclasses import dataclass, field
from io import BytesIO
from queue import Queue
from threading import Event, RLock, Thread

import cv2
import numpy as np
from numpy.typing import NDArray

import registry
from avatars.auto_choreography import AutoAvatarChoreographer
from utils.image import mirror_index, read_imgs
from utils.logger import logger

RESTING_POSES = ("nod", "thinking", "serious", "apologetic")


@dataclass
class AudioFrameData:
    data: NDArray[np.float32]
    type: int = 0  # 0: speaking PCM, 1: silence, >1: custom audio
    userdata: dict = field(default_factory=dict)


class _NoopTTS:
    """Default no-op TTS holder when TalkAlive drives audio via PCM v1 WebSocket."""

    def put_msg_txt(self, msg, datainfo: dict | None = None) -> None:
        logger.debug("NoopTTS ignored text message: %s", str(msg)[:80])

    def flush_talk(self) -> None:
        pass

    def render(self, quit_event) -> None:
        pass


def _fit_to_canvas(frame: np.ndarray, target_hw: tuple[int, int] | None) -> np.ndarray:
    """Fit an avatar or custom-action frame onto the session base canvas size."""
    if target_hw is None:
        return frame
    th, tw = target_hw
    if th <= 0 or tw <= 0:
        return frame
    fh, fw = frame.shape[:2]
    if (fh, fw) == (th, tw):
        return frame
    src_ratio = fw / max(1, fh)
    dst_ratio = tw / max(1, th)
    if abs(src_ratio - dst_ratio) < 0.02:
        return cv2.resize(frame, (tw, th), interpolation=cv2.INTER_AREA)
    scale = min(tw / max(1, fw), th / max(1, fh))
    nw = max(2, int(round(fw * scale)))
    nh = max(2, int(round(fh * scale)))
    resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = np.full((th, tw, 3), (10, 10, 15), dtype=np.uint8)
    y0 = (th - nh) // 2
    x0 = (tw - nw) // 2
    canvas[y0 : y0 + nh, x0 : x0 + nw] = resized
    return canvas


class BaseAvatar:
    def __init__(self, opt):
        self.opt = opt
        self.sample_rate = 16000
        self.chunk = self.sample_rate // (opt.fps * 2)  # 320 samples per 20ms frame
        self.sessionid = getattr(opt, "sessionid", "0")

        self.speaking = False
        self.recording = False
        self._record_video_pipe = None
        self._record_audio_pipe = None
        self.width = self.height = 0

        self.custom_audiotype = 0
        self.custom_img_cycle = {}
        self.custom_audio_cycle = {}
        self.custom_audio_index = {}
        self.custom_index = {}
        self.msgqueues = []

        self._avatar_lock = RLock()
        self._default_avatar_id = getattr(opt, "avatar_id", "")
        self._active_avatar_id = self._default_avatar_id
        self._avatar_bundles = {}
        self._avatar_loader = None
        self._auto_avatars = AutoAvatarChoreographer()
        self._manual_avatar_override = False
        self._auto_choreography_enabled = True
        self._reset_index_pending = False
        self._pending_avatar_target = None
        self._idle_reset_seconds = max(0.0, float(os.environ.get("IDLE_RESET_SECONDS", "0.4")))
        self._idle_reset_deadline = None
        self._base_frame_hw = None
        self.__loadcustom()

        self.batch_size = opt.batch_size
        self.res_frame_queue: Queue = Queue(self.batch_size * 2)
        self.render_event = Event()
        self.tts = _NoopTTS()
        self.output = None

        _output_modules = {
            "webrtc": "streamout.webrtc",
            "rtcpush": "streamout.webrtc",
        }
        transport = getattr(opt, "transport", "webrtc")
        if transport in _output_modules:
            try:
                importlib.import_module(_output_modules[transport])
                self.output = registry.create("streamout", transport, opt=opt, parent=self)
            except ModuleNotFoundError:
                logger.warning("Output transport module %s not found.", _output_modules[transport])

    def put_msg_txt(self, msg, datainfo: dict | None = None):
        if hasattr(self, "tts") and self.tts is not None:
            self.tts.put_msg_txt(msg, datainfo or {})

    def put_audio_frame(self, audio_chunk: NDArray[np.float32], datainfo: dict | None = None):
        if hasattr(self, "asr") and self.asr is not None:
            self.asr.put_audio_frame(audio_chunk, datainfo or {})

    def put_audio_file(self, filebyte, datainfo: dict | None = None):
        input_stream = BytesIO(filebyte)
        stream = self.__create_bytes_stream(input_stream)
        self._push_pcm_stream(stream, datainfo or {})

    def put_audio_filepath(self, filepath, datainfo: dict | None = None):
        stream = self.__create_bytes_stream(filepath)
        self._push_pcm_stream(stream, datainfo or {})

    def _push_pcm_stream(self, stream: np.ndarray, datainfo: dict) -> None:
        streamlen = stream.shape[0]
        idx = 0
        first = True
        while streamlen >= self.chunk:
            eventpoint = {}
            if first:
                eventpoint = {"status": "start"}
                first = False
            if streamlen - self.chunk < self.chunk:
                eventpoint = {"status": "end"}
            eventpoint.update(**datainfo)
            self.put_audio_frame(stream[idx : idx + self.chunk], eventpoint)
            streamlen -= self.chunk
            idx += self.chunk

    def __create_bytes_stream(self, byte_stream):
        import resampy
        import soundfile as sf

        stream, sample_rate = sf.read(byte_stream)
        stream = stream.astype(np.float32)
        if stream.ndim > 1:
            stream = stream[:, 0]
        if sample_rate != self.sample_rate and stream.shape[0] > 0:
            stream = resampy.resample(x=stream, sr_orig=sample_rate, sr_new=self.sample_rate)
        return stream

    def flush_talk(self):
        if hasattr(self, "tts") and hasattr(self.tts, "flush_talk"):
            self.tts.flush_talk()
        if hasattr(self, "asr") and hasattr(self.asr, "flush_talk"):
            self.asr.flush_talk()
        self.custom_audiotype = 0
        with self._avatar_lock:
            self._manual_avatar_override = False
            self._auto_avatars.cancel()
            self._pending_avatar_target = None
            self._apply_avatar_locked("")
            self._reset_index_pending = True
            self._idle_reset_deadline = None

    def is_speaking(self) -> bool:
        return self.speaking

    def __loadcustom(self):
        if not hasattr(self.opt, "customopt") or not self.opt.customopt:
            return
        for item in self.opt.customopt:
            if not isinstance(item, dict):
                continue
            imgpath = str(item.get("imgpath") or "").strip()
            if not imgpath or not os.path.isdir(imgpath):
                continue
            input_img_list = glob.glob(os.path.join(imgpath, "*.[jpJP][pnPN]*[gG]"))
            if not input_img_list:
                continue
            input_img_list = sorted(
                input_img_list, key=lambda x: int(os.path.splitext(os.path.basename(x))[0])
            )
            imgs = read_imgs(input_img_list)
            if not imgs:
                continue
            atype = int(item.get("audiotype", 2))
            self.custom_img_cycle[atype] = imgs
            samples = max(1, len(imgs)) * (self.sample_rate // max(1, getattr(self.opt, "fps", 25)))
            self.custom_audio_cycle[atype] = np.zeros(samples, dtype=np.float32)
            self.custom_audio_index[atype] = 0
            self.custom_index[atype] = 0

    def configure_multi_avatar(self, default_id: str, default_bundle, loader=None):
        with self._avatar_lock:
            self._default_avatar_id = default_id
            if not self._active_avatar_id:
                self._active_avatar_id = default_id
            self._avatar_bundles[default_id] = default_bundle
            if loader is not None:
                self._avatar_loader = loader
            if self._base_frame_hw is None and default_bundle and default_bundle[0]:
                frame0 = default_bundle[0][0]
                if hasattr(frame0, "shape"):
                    self._base_frame_hw = frame0.shape[:2]

    def preload_sub_avatar(self, avatar_id: str):
        aid = (avatar_id or "").strip()
        if not aid or aid == "main":
            return
        with self._avatar_lock:
            if aid in self._avatar_bundles:
                return
            loader = self._avatar_loader
        if loader is not None:
            bundle = loader(aid)
            with self._avatar_lock:
                self._avatar_bundles[aid] = bundle

    def configure_auto_avatars(self, avatar_ids) -> None:
        with self._avatar_lock:
            configured = AutoAvatarChoreographer(avatar_ids)
            self._auto_avatars = configured
            self._manual_avatar_override = False
        logger.info("[AutoAvatar] configured sequence: %s", list(configured.avatar_ids))

    def begin_auto_choreography(self) -> None:
        with self._avatar_lock:
            if (
                not self._auto_choreography_enabled
                or not self._auto_avatars.has_sequence
                or self._manual_avatar_override
            ):
                if not self._auto_choreography_enabled or not self._auto_avatars.has_sequence:
                    self._auto_avatars.cancel()
                return
            self._auto_avatars.begin_turn()
        logger.info("[AutoAvatar] new speaking turn: %s", list(self._auto_avatars.avatar_ids))

    def set_auto_choreography(self, enabled: bool = True) -> None:
        with self._avatar_lock:
            self._auto_choreography_enabled = bool(enabled)
            if not self._auto_choreography_enabled:
                self._auto_avatars.cancel()
                self._idle_reset_deadline = None

    def _apply_avatar_locked(self, avatar_id: str) -> str:
        aid = (avatar_id or "").strip()
        if not aid or aid == "main":
            target = self._default_avatar_id
        else:
            if aid not in self._avatar_bundles:
                loader = self._avatar_loader
                if loader is None:
                    raise ValueError(f"Avatar not loaded: {aid}")
                self._avatar_bundles[aid] = loader(aid)
            target = aid
        self._active_avatar_id = target
        self.opt.avatar_id = target
        return target

    def _is_idle_avatar(self, avatar_id: str) -> bool:
        aid = (avatar_id or "").strip()
        if not aid or aid == "main" or aid == self._default_avatar_id:
            return True
        return aid == "idle" or aid.endswith("_idle")

    def _resolve_avatar_id(self, avatar_id: str) -> str:
        aid = (avatar_id or "").strip()
        if not aid or aid == "main":
            return self._default_avatar_id
        return aid

    def on_speech_state_changed(self, speaking: bool) -> None:
        pass

    def on_avatar_switched(self, avatar_id: str, immediate: bool) -> None:
        pass

    def _avatar_batch_start(self, index: int):
        # Read the reset flag and its corresponding bundle under the same lock.
        switched_id = None
        with self._avatar_lock:
            if self._reset_index_pending:
                self._reset_index_pending = False
                index = 0
                switched_id = self._active_avatar_id
            bundle = self.get_current_bundle()
        if switched_id is not None:
            self.on_avatar_switched(switched_id, True)
        return index, bundle

    def _schedule_avatar_transition_locked(
        self, avatar_id: str, immediate: bool = False
    ) -> tuple[str, bool]:
        """Start speech from a resting pose at frame 0; otherwise keep the N-1 anchor unless forced."""
        target = self._resolve_avatar_id(avatar_id)
        if target not in self._avatar_bundles and self._avatar_loader is not None:
            self._avatar_bundles[target] = self._avatar_loader(target)
        active = self._active_avatar_id
        if target == active and not immediate:
            self._pending_avatar_target = None
            return target, False
        resting_to_speech = not self._is_idle_avatar(target) and (
            self._is_idle_avatar(active)
            or active in RESTING_POSES
            or bool(active and active.endswith(tuple(f"_{pose}" for pose in RESTING_POSES)))
        )
        if immediate or resting_to_speech:
            self._pending_avatar_target = None
            applied = self._apply_avatar_locked(target)
            self._reset_index_pending = True
            return applied, True
        self._pending_avatar_target = target
        return target, False

    def _commit_pending_avatar_locked(self) -> str | None:
        target = self._pending_avatar_target
        if not target or self._reset_index_pending:
            return None
        self._pending_avatar_target = None
        return self._apply_avatar_locked(target)

    def set_active_avatar(self, avatar_id: str, immediate: bool = False) -> str:
        """Apply an explicit user-selected avatar with frame-anchor transition."""
        aid = (avatar_id or "").strip()
        if aid and aid != "main":
            self.preload_sub_avatar(aid)
        with self._avatar_lock:
            self._manual_avatar_override = True
            self._auto_avatars.cancel()
            target, switched_now = self._schedule_avatar_transition_locked(aid, immediate=immediate)
            if self._auto_choreography_enabled or target == self._default_avatar_id:
                self._idle_reset_deadline = None
            else:
                self._idle_reset_deadline = time.monotonic() + self._idle_reset_seconds
        logger.info(
            "[AutoAvatar] manual override -> %s (%s)",
            target,
            "immediate->frame0" if switched_now else "wait->N-1",
        )
        return target

    def _start_auto_speech(self) -> bool:
        with self._avatar_lock:
            if (
                not self._auto_choreography_enabled
                or self._manual_avatar_override
                or not self._auto_avatars.has_sequence
            ):
                return False
            target = self._auto_avatars.on_speech_started()
            if target is None or target == self._active_avatar_id:
                return False
            self._apply_avatar_locked(target)
        return True

    def _advance_auto_speech(self, frame_count: int, step_frame_count: int) -> bool:
        with self._avatar_lock:
            if (
                not self._auto_choreography_enabled
                or self._manual_avatar_override
                or not self._auto_avatars.has_sequence
            ):
                return False
            previous = self._active_avatar_id
            target = self._auto_avatars.on_speech_frames(frame_count, step_frame_count)
            if target == previous:
                return False
            if target is None and previous == self._default_avatar_id:
                return False
            self._apply_avatar_locked(target or "")
        return True

    def _reset_auto_speech(self) -> bool:
        with self._avatar_lock:
            self._auto_avatars.on_silence()
            if (
                not self._auto_choreography_enabled
                or self._manual_avatar_override
                or not self._auto_avatars.has_sequence
            ):
                return False
            previous = self._active_avatar_id
            target, switched_now = self._schedule_avatar_transition_locked("", immediate=False)
            changed = switched_now and (target != previous)
        return changed

    def _arm_idle_reset(self) -> None:
        if self._auto_choreography_enabled:
            self._idle_reset_deadline = None
        else:
            self._idle_reset_deadline = time.monotonic() + self._idle_reset_seconds

    def _maybe_auto_idle_reset(self) -> None:
        deadline = self._idle_reset_deadline
        if deadline is None or time.monotonic() < deadline:
            return
        with self._avatar_lock:
            self._idle_reset_deadline = None
            if self._auto_choreography_enabled or self.speaking:
                return
            if self._active_avatar_id == self._default_avatar_id:
                return
            self._manual_avatar_override = False
            self._schedule_avatar_transition_locked("", immediate=False)

    _PINGPONG_AVATAR_IDS = frozenset(
        x.strip() for x in os.environ.get("PINGPONG_AVATAR_IDS", "").split(",") if x.strip()
    )

    def _loop_index(self, size: int, index: int) -> int:
        if size <= 0:
            return 0
        if self._PINGPONG_AVATAR_IDS:
            with self._avatar_lock:
                aid = self._active_avatar_id
            if aid in self._PINGPONG_AVATAR_IDS:
                return mirror_index(size, index)
        return index % size

    def get_current_bundle(self):
        with self._avatar_lock:
            return self._avatar_bundles.get(self._active_avatar_id)

    def init_customindex(self):
        self.custom_audiotype = 0
        for key in self.custom_audio_index:
            self.custom_audio_index[key] = 0
        for key in self.custom_index:
            self.custom_index[key] = 0

    def add_msgqueue(self, msgqueue):
        self.msgqueues.append(msgqueue)

    def send_msg(self, msg):
        for q in self.msgqueues:
            q.put(msg)

    def notify(self, eventpoint: dict):
        if eventpoint and eventpoint.get("status"):
            logger.info("notify:%s", eventpoint)
            self.send_msg(json.dumps(eventpoint))

    def start_recording(self):
        if self.recording:
            return
        command = [
            "ffmpeg", "-y", "-an", "-f", "rawvideo", "-vcodec", "rawvideo",
            "-pix_fmt", "bgr24", "-s", f"{self.width}x{self.height}",
            "-r", "25", "-i", "-", "-pix_fmt", "yuv420p", "-vcodec", "h264",
            f"temp{self.opt.sessionid}.mp4",
        ]
        self._record_video_pipe = subprocess.Popen(command, shell=False, stdin=subprocess.PIPE)
        acommand = [
            "ffmpeg", "-y", "-vn", "-f", "s16le", "-ac", "1", "-ar", "16000",
            "-i", "-", "-acodec", "aac", f"temp{self.opt.sessionid}.aac",
        ]
        self._record_audio_pipe = subprocess.Popen(acommand, shell=False, stdin=subprocess.PIPE)
        self.recording = True

    def record_video_data(self, image):
        if self.width == 0:
            self.height, self.width, _ = image.shape
        if self.recording and self._record_video_pipe and self._record_video_pipe.stdin:
            self._record_video_pipe.stdin.write(image.tobytes())

    def record_audio_data(self, frame):
        if self.recording and self._record_audio_pipe and self._record_audio_pipe.stdin:
            self._record_audio_pipe.stdin.write(frame.tobytes())

    def stop_recording(self):
        if not self.recording:
            return
        self.recording = False
        self._record_video_pipe.stdin.close()
        self._record_video_pipe.wait()
        self._record_audio_pipe.stdin.close()
        self._record_audio_pipe.wait()
        record_path = os.path.join("data", "record")
        os.makedirs(record_path, exist_ok=True)
        output_file = os.path.join(record_path, f"{self.opt.sessionid}.mp4")
        temp_aac = f"temp{self.opt.sessionid}.aac"
        temp_mp4 = f"temp{self.opt.sessionid}.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-i", temp_aac, "-i", temp_mp4, "-c:v", "copy", "-c:a", "copy", output_file],
            check=False,
        )
        for p in (temp_aac, temp_mp4):
            try:
                os.remove(p)
            except OSError:
                pass

    def get_custom_audio_stream(self, audiotype):
        idx = self.custom_audio_index[audiotype]
        stream = self.custom_audio_cycle[audiotype][idx : idx + self.chunk]
        if stream.shape[0] < self.chunk:
            stream = np.pad(stream, (0, self.chunk - stream.shape[0])).astype(np.float32)
        self.custom_audio_index[audiotype] += self.chunk
        if self.custom_audio_index[audiotype] >= self.custom_audio_cycle[audiotype].shape[0]:
            self.custom_audiotype = 1
        return stream

    def get_avatar_length(self):
        if hasattr(self, "frame_list_cycle"):
            return len(self.frame_list_cycle)
        return 1

    def inference(self, quit_event):
        length = self.get_avatar_length()
        index = 0
        count = 0
        counttime = 0.0
        last_speaking = False

        logger.info("start inference")
        while not quit_event.is_set():
            try:
                audiofeat_batch = self.asr.feat_queue.get(block=True, timeout=1)
            except queue.Empty:
                self._maybe_auto_idle_reset()
                continue

            is_all_silence = True
            audio_frames: list[AudioFrameData] = []
            for _ in range(self.batch_size * 2):
                audioframe: AudioFrameData = self.asr.output_queue.get()
                if audioframe.type == 0:
                    is_all_silence = False
                audio_frames.append(audioframe)

            current_speaking = not is_all_silence
            if current_speaking != last_speaking:
                self.on_speech_state_changed(current_speaking)
            if current_speaking and not last_speaking:
                self._idle_reset_deadline = None
                if self._start_auto_speech():
                    index = 0
            elif not current_speaking and last_speaking:
                self._arm_idle_reset()
                if self._reset_auto_speech():
                    index = 0

            self._maybe_auto_idle_reset()

            index, bundle = self._avatar_batch_start(index)
            cur_length = len(bundle[0]) if bundle else length
            if is_all_silence:
                for i in range(self.batch_size):
                    idx = self._loop_index(cur_length, index)
                    self.res_frame_queue.put((None, audio_frames[i * 2 : i * 2 + 2], (idx, bundle)))
                    index += 1
                    if idx == cur_length - 1:
                        with self._avatar_lock:
                            switched = self._commit_pending_avatar_locked()
                            if switched:
                                bundle = self.get_current_bundle()
                        if switched:
                            index = 0
                            cur_length = len(bundle[0]) if bundle else length
                            self.on_avatar_switched(switched, False)
                            logger.info(
                                "[AutoAvatar] frame-anchor switch -> %s (silence N-1=%d -> frame 0)",
                                switched,
                                idx,
                            )
            else:
                if current_speaking and not last_speaking and self.custom_index.get(1) is not None:
                    index = 0
                t = time.perf_counter()
                with self._avatar_lock:
                    has_pending = self._pending_avatar_target is not None
                cur_idx = self._loop_index(cur_length, index)
                rem_to_end = (cur_length - 1) - cur_idx
                if has_pending and 0 <= rem_to_end < self.batch_size:
                    first_n = rem_to_end + 1
                    pred1 = (
                        self.inference_batch(index, audiofeat_batch[:first_n], bundle=bundle)
                        if bundle is not None
                        else self.inference_batch(index, audiofeat_batch[:first_n])
                    )
                    for i, res_frame in enumerate(pred1):
                        idx = self._loop_index(cur_length, index)
                        self.res_frame_queue.put(
                            (res_frame, audio_frames[i * 2 : i * 2 + 2], (idx, bundle))
                        )
                        index += 1
                    with self._avatar_lock:
                        switched = self._commit_pending_avatar_locked()
                        if switched:
                            bundle = self.get_current_bundle()
                    if switched:
                        index = 0
                        cur_length = len(bundle[0]) if bundle else length
                        self.on_avatar_switched(switched, False)
                        logger.info(
                            "[AutoAvatar] frame-anchor switch -> %s (speak N-1=%d -> frame 0)",
                            switched,
                            cur_idx + first_n - 1,
                        )
                    if first_n < self.batch_size:
                        pred2 = (
                            self.inference_batch(index, audiofeat_batch[first_n:], bundle=bundle)
                            if bundle is not None
                            else self.inference_batch(index, audiofeat_batch[first_n:])
                        )
                        for j, res_frame in enumerate(pred2):
                            k = first_n + j
                            idx = self._loop_index(cur_length, index)
                            self.res_frame_queue.put(
                                (res_frame, audio_frames[k * 2 : k * 2 + 2], (idx, bundle))
                            )
                            index += 1
                else:
                    pred = (
                        self.inference_batch(index, audiofeat_batch, bundle=bundle)
                        if bundle is not None
                        else self.inference_batch(index, audiofeat_batch)
                    )
                    for i, res_frame in enumerate(pred):
                        self.res_frame_queue.put(
                            (
                                res_frame,
                                audio_frames[i * 2 : i * 2 + 2],
                                (self._loop_index(cur_length, index), bundle),
                            )
                        )
                        index += 1

                counttime += time.perf_counter() - t
                count += self.batch_size
                if count >= 100:
                    logger.info("actual avg infer fps: %.4f", count / max(counttime, 1e-6))
                    count = 0
                    counttime = 0.0
                if self._advance_auto_speech(self.batch_size, cur_length):
                    index = 0

            if current_speaking != last_speaking:
                last_speaking = current_speaking
        logger.info("baseavatar inference thread stop")

    def process_frames(self, quit_event):
        if self.output is not None:
            self.output.start()

        while not quit_event.is_set():
            try:
                res_frame, audio_frames, idx_info = self.res_frame_queue.get(block=True, timeout=1)
            except queue.Empty:
                continue
            if isinstance(idx_info, tuple):
                idx, frame_bundle = idx_info
            else:
                idx, frame_bundle = idx_info, None

            if audio_frames[0].type != 0 and audio_frames[1].type != 0:
                self.speaking = False
                audiotype = audio_frames[0].type
                if self.custom_index.get(audiotype) is not None:
                    mirindex = self.custom_index[audiotype] % len(self.custom_img_cycle[audiotype])
                    combine_frame = self.custom_img_cycle[audiotype][mirindex]
                    self.custom_index[audiotype] += 1
                elif frame_bundle is not None:
                    combine_frame = frame_bundle[0][idx]
                else:
                    combine_frame = self.frame_list_cycle[idx]
            else:
                self.speaking = True
                try:
                    combine_frame = (
                        self.paste_back_frame(res_frame, idx, bundle=frame_bundle)
                        if frame_bundle is not None
                        else self.paste_back_frame(res_frame, idx)
                    )
                except Exception as exc:
                    logger.warning("paste_back_frame error: %s", exc)
                    continue

            if self._base_frame_hw is None:
                self._base_frame_hw = combine_frame.shape[:2]
            combine_frame = _fit_to_canvas(combine_frame, self._base_frame_hw)

            if not getattr(self.opt, "no_watermark", False):
                cv2.putText(
                    combine_frame,
                    "LiveTalking",
                    (10, 20),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.3,
                    (128, 128, 128),
                    1,
                )

            if self.output is not None:
                self.output.push_video_frame(combine_frame)
            self.record_video_data(combine_frame)

            for audio_frame in audio_frames:
                frame = (audio_frame.data * 32767).astype(np.int16)
                if self.output is not None:
                    self.output.push_audio_frame(frame, audio_frame.userdata)
                self.record_audio_data(frame)

        if self.output is not None:
            self.output.stop()
        logger.info("baseavatar process_frames thread stop")

    def render(self, quit_event):
        self.quit_event = quit_event
        self.init_customindex()
        if self.tts is not None:
            self.tts.render(quit_event)

        infer_quit_event = Event()
        infer_thread = Thread(target=self.inference, args=(infer_quit_event,))
        infer_thread.start()

        process_quit_event = Event()
        process_thread = Thread(target=self.process_frames, args=(process_quit_event,))
        process_thread.start()

        while not quit_event.is_set():
            self.asr.run_step()
            buffer_size = (
                self.output.get_buffer_size()
                if self.output is not None and hasattr(self.output, "get_buffer_size")
                else 0
            )
            if buffer_size >= 5:
                time.sleep(0.04 * buffer_size * 0.8)

        infer_quit_event.set()
        infer_thread.join()
        process_quit_event.set()
        process_thread.join()
