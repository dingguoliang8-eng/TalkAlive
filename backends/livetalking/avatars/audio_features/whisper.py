###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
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

import numpy as np

from avatars.audio_features.base_asr import BaseASR
from avatars.musetalk.whisper.audio2feature import Audio2Feature


class WhisperASR(BaseASR):
    def __init__(self, opt, parent, audio_processor: Audio2Feature):
        super().__init__(opt, parent)
        self.audio_processor = audio_processor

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
            feature_chunks.append(selected_feature.reshape(-1, 384))
        return feature_chunks

    def run_step(self):
        for _ in range(self.batch_size * 2):
            audio_frame = self.get_audio_frame()
            self.frames.append(audio_frame.data)
            self.output_queue.put(audio_frame)

        if len(self.frames) <= self.stride_left_size + self.stride_right_size:
            return

        inputs = np.concatenate(self.frames)
        whisper_feature = self.audio_processor.audio2feat(inputs)
        whisper_chunks = self._feature2chunks(
            feature_array=whisper_feature,
            batch_size=self.batch_size,
            audio_feat_win=[2, 3],
            start=self.stride_left_size / 2,
            feature_idx_multiplier=2,
        )
        self.feat_queue.put(whisper_chunks)
        self.frames = self.frames[-(self.stride_left_size + self.stride_right_size) :]
