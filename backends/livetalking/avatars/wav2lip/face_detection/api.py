###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Parameterized S3FD checkpoint path (path_to_detector) and device selection
#    - Removed unused FAN / 3D landmark dependencies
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

from enum import Enum

import numpy as np
import torch


class LandmarksType(Enum):
    _2D = 1
    _2halfD = 2
    _3D = 3


class NetworkSize(Enum):
    LARGE = 4

    def __new__(cls, value):
        member = object.__new__(cls)
        member._value_ = value
        return member

    def __int__(self):
        return self.value


class FaceAlignment:
    def __init__(
        self,
        landmarks_type: LandmarksType = LandmarksType._2D,
        network_size: NetworkSize = NetworkSize.LARGE,
        device: str = "cuda",
        flip_input: bool = False,
        face_detector: str = "sfd",
        verbose: bool = False,
        path_to_detector: str | None = None,
    ) -> None:
        self.device = str(device)
        self.flip_input = flip_input
        self.landmarks_type = landmarks_type
        self.verbose = verbose
        _ = int(network_size)

        if "cuda" in self.device and torch.cuda.is_available():
            torch.backends.cudnn.benchmark = True

        face_detector_module = __import__(
            "avatars.wav2lip.face_detection.detection." + face_detector,
            globals(),
            locals(),
            [face_detector],
            0,
        )
        kwargs = {"device": self.device, "verbose": verbose}
        if path_to_detector is not None:
            kwargs["path_to_detector"] = path_to_detector
        self.face_detector = face_detector_module.FaceDetector(**kwargs)

    def get_detections_for_batch(self, images: np.ndarray) -> list[tuple[int, int, int, int] | None]:
        images = images[..., ::-1]
        detected_faces = self.face_detector.detect_from_batch(images.copy())
        results: list[tuple[int, int, int, int] | None] = []
        for dets in detected_faces:
            if len(dets) == 0:
                results.append(None)
                continue
            d = np.clip(dets[0], 0, None)
            x1, y1, x2, y2 = map(int, d[:-1])
            results.append((x1, y1, x2, y2))
        return results
