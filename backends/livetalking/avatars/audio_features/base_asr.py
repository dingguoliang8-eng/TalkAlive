###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Removed unused torch.multiprocessing import for lightweight testing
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

import queue
from queue import Queue

import numpy as np
from numpy.typing import NDArray

from avatars.base_avatar import AudioFrameData, BaseAvatar


class BaseASR:
    def __init__(self, opt, parent: BaseAvatar | None = None):
        self.opt = opt
        self.parent = parent
        self.fps = opt.fps
        self.sample_rate = 16000
        self.chunk = self.sample_rate // (opt.fps * 2)  # 320 samples (20 ms)
        self.queue: Queue[AudioFrameData] = Queue()
        self.output_queue: Queue[AudioFrameData] = Queue()
        self.batch_size = opt.batch_size
        self.frames: list[NDArray[np.float32]] = []
        self.stride_left_size = opt.l
        self.stride_right_size = opt.r
        self.feat_queue: Queue = Queue(maxsize=2)

    def flush_talk(self):
        self.queue.queue.clear()

    def put_audio_frame(self, audio_chunk: NDArray[np.float32], datainfo: dict):
        self.queue.put(AudioFrameData(data=audio_chunk, type=0, userdata=datainfo))

    def get_audio_frame(self) -> AudioFrameData:
        try:
            if self.parent and self.parent.custom_audiotype > 1:
                frame = self.parent.get_custom_audio_stream(self.parent.custom_audiotype)
                return AudioFrameData(data=frame, type=self.parent.custom_audiotype, userdata={})
            return self.queue.get(block=True, timeout=0.01)
        except queue.Empty:
            frame = np.zeros(self.chunk, dtype=np.float32)
            return AudioFrameData(data=frame, type=1, userdata={})

    def get_audio_out(self) -> AudioFrameData:
        return self.output_queue.get()

    def warm_up(self):
        for _ in range(self.stride_left_size + self.stride_right_size):
            audio_frame = self.get_audio_frame()
            self.frames.append(audio_frame.data)
            self.output_queue.put(audio_frame)
        for _ in range(self.stride_left_size):
            self.output_queue.get()

    def run_step(self):
        pass

    def get_next_feat(self, block, timeout):
        return self.feat_queue.get(block, timeout)

    def _get_sliced_feature(
        self,
        feature_array,
        vid_idx,
        audio_feat_win,
        feature_idx_multiplier=1.0,
    ):
        length = feature_array.shape[0]
        selected_feature = []
        selected_idx = []
        center_idx = int(vid_idx * feature_idx_multiplier)
        left = int(center_idx - audio_feat_win[0] * feature_idx_multiplier)
        right = int(center_idx + audio_feat_win[1] * feature_idx_multiplier)
        for idx in range(left, right):
            idx = max(0, min(length - 1, idx))
            selected_feature.append(feature_array[idx])
            selected_idx.append(idx)
        return np.asarray(selected_feature), selected_idx

    def _feature2chunks(
        self,
        feature_array,
        batch_size,
        audio_feat_win=[8, 8],
        start=0,
        feature_idx_multiplier=1.0,
    ):
        feature_chunks = []
        for i in range(batch_size):
            selected_feature, _ = self._get_sliced_feature(
                feature_array=feature_array,
                vid_idx=i + start,
                audio_feat_win=audio_feat_win,
                feature_idx_multiplier=feature_idx_multiplier,
            )
            feature_chunks.append(selected_feature)
        return feature_chunks
