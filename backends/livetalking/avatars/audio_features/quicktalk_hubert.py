###############################################################################
#  Copyright (C) 2026 TalkAlive Contributors
#  Licensed under the Apache License, Version 2.0.
###############################################################################
"""Streaming HuBERT feature extractor for QuickTalk (20ms PCM -> 10x1024 chunks)."""

from __future__ import annotations

import os

import numpy as np

from avatars.audio_features.base_asr import BaseASR
from avatars.quicktalk.engine import QuickTalkEngine


class QuickTalkHubertASR(BaseASR):
    def __init__(self, opt, parent, engine: QuickTalkEngine):
        super().__init__(opt, parent)
        self.engine = engine
        self.last_is_silence = True
        self.sync_offset = int(os.environ.get("QUICKTALK_SYNC_OFFSET", "0"))

    def flush_talk(self):
        super().flush_talk()
        self.last_is_silence = True

    def _feature2chunks(self, feature_array: np.ndarray, batch_size: int) -> list[np.ndarray]:
        """Slice (T_feat, 1024) into batch_size chunks of shape (10, 1024)."""
        rep_step = 10
        seq_len = feature_array.shape[0]
        if seq_len < rep_step:
            feature_array = np.pad(
                feature_array, ((0, rep_step - seq_len), (0, 0)), mode="constant"
            )
            seq_len = feature_array.shape[0]

        chunks: list[np.ndarray] = []
        base = self.stride_left_size
        for i in range(batch_size):
            start = max(0, min(base + 2 * i + self.sync_offset, seq_len - rep_step))
            chunks.append(feature_array[start : start + rep_step].astype(np.float32, copy=False))
        return chunks

    def run_step(self):
        is_all_silence = True
        for _ in range(self.batch_size * 2):
            audio_frame = self.get_audio_frame()
            if audio_frame.type == 0:
                is_all_silence = False
            self.frames.append(audio_frame.data)
            self.output_queue.put(audio_frame)

        if len(self.frames) <= self.stride_left_size + self.stride_right_size:
            return

        if is_all_silence and self.last_is_silence:
            rep_chunks = [np.zeros((10, 1024), dtype=np.float32) for _ in range(self.batch_size)]
        else:
            inputs = np.concatenate(self.frames)
            feat = self.engine.extract_hubert(inputs)
            rep_chunks = self._feature2chunks(feat, self.batch_size)

        self.feat_queue.put(rep_chunks)
        self.frames = self.frames[-(self.stride_left_size + self.stride_right_size) :]
        self.last_is_silence = is_all_silence
