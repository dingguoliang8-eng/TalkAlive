###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Uses HuggingFace transformers WhisperModel directly without vendored assets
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

import os

import numpy as np
import torch
from transformers import AutoFeatureExtractor, WhisperModel

from utils.device import initialize_device

device = initialize_device()
_force_fp32 = os.environ.get("MT_DTYPE", "").strip().lower() == "fp32"
weight_dtype = (
    torch.float16 if (device.type in ("cuda", "mps") and not _force_fp32) else torch.float32
)


class Audio2Feature:
    def __init__(self, whisper_model_type="tiny", model_path="./models/whisper"):
        self.whisper_model_type = whisper_model_type
        self.feature_extractor = AutoFeatureExtractor.from_pretrained(model_path)
        self.whisper = WhisperModel.from_pretrained(model_path)
        self.whisper = self.whisper.to(device=device, dtype=weight_dtype).eval()
        self.whisper.requires_grad_(False)

    def audio2feat(self, wav_data: np.ndarray) -> np.ndarray:
        input_feature = self.feature_extractor(
            wav_data,
            return_tensors="pt",
            sampling_rate=16000,
        ).input_features
        input_feature = input_feature.to(device).to(weight_dtype)
        whisper_feature = self.whisper.encoder(
            input_feature, output_hidden_states=True
        ).hidden_states
        whisper_feature = torch.stack(whisper_feature, dim=2)
        return whisper_feature.squeeze(0).cpu().numpy()
