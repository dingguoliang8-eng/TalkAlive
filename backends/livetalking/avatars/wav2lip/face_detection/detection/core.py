###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Cleaned base FaceDetector class for TalkAlive offline baking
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

import logging

import cv2
import numpy as np
import torch


class FaceDetector:
    """Abstract face detector base class."""

    def __init__(self, device: str, verbose: bool = False) -> None:
        self.device = str(device)
        self.verbose = verbose

        if verbose and "cpu" in self.device:
            logging.getLogger(__name__).warning("Detection running on CPU; this may be slow.")

        if not any(tag in self.device for tag in ("cpu", "cuda", "mps")):
            raise ValueError(
                f"Expected device containing 'cpu', 'cuda', or 'mps', got: {self.device}"
            )

    def detect_from_image(self, tensor_or_path):
        raise NotImplementedError

    def detect_from_batch(self, images):
        raise NotImplementedError

    @property
    def reference_scale(self):
        raise NotImplementedError

    @property
    def reference_x_shift(self):
        raise NotImplementedError

    @property
    def reference_y_shift(self):
        raise NotImplementedError

    @staticmethod
    def tensor_or_path_to_ndarray(tensor_or_path, rgb: bool = True):
        if isinstance(tensor_or_path, str):
            img = cv2.imread(tensor_or_path)
            return img[..., ::-1] if rgb else img
        if torch.is_tensor(tensor_or_path):
            arr = tensor_or_path.cpu().numpy()
            return arr if rgb else arr[..., ::-1].copy()
        if isinstance(tensor_or_path, np.ndarray):
            return tensor_or_path if rgb else tensor_or_path[..., ::-1].copy()
        raise TypeError(f"Unsupported input type: {type(tensor_or_path)!r}")
