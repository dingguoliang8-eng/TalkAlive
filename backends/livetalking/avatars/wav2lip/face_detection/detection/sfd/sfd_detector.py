###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Parameterized S3FD checkpoint lookup (explicit path, S3FD_MODEL_PATH,
#      models/s3fd/s3fd.pth, local directory, or upstream URL fallback)
#    - Added map_location="cpu" before .to(device) for safe CPU/GPU loading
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
import os
from pathlib import Path

import torch
from torch.utils.model_zoo import load_url

from ..core import FaceDetector
from .bbox import nms
from .detect import batch_detect, detect
from .net_s3fd import s3fd

logger = logging.getLogger(__name__)

MODELS_URLS = {
    "s3fd": "https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth",
}


def resolve_s3fd_checkpoint(path_to_detector: str | os.PathLike | None = None) -> Path | None:
    candidates: list[Path] = []
    if path_to_detector:
        candidates.append(Path(path_to_detector))
    env_path = os.environ.get("S3FD_MODEL_PATH")
    if env_path:
        candidates.append(Path(env_path))
    candidates.extend(
        [
            Path("models") / "s3fd" / "s3fd.pth",
            Path(__file__).resolve().parent / "s3fd.pth",
        ]
    )
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


class SFDDetector(FaceDetector):
    def __init__(
        self,
        device: str,
        path_to_detector: str | os.PathLike | None = None,
        verbose: bool = False,
    ) -> None:
        super().__init__(device, verbose)

        resolved = resolve_s3fd_checkpoint(path_to_detector)
        if resolved is not None:
            model_weights = torch.load(str(resolved), map_location="cpu", weights_only=False)
        else:
            model_weights = load_url(MODELS_URLS["s3fd"], map_location="cpu")

        self.face_detector = s3fd()
        self.face_detector.load_state_dict(model_weights)
        try:
            self.face_detector.to(self.device)
        except (RuntimeError, NotImplementedError) as exc:
            if "mps" not in self.device:
                raise
            logger.warning("S3FD failed to move weights to %s (%s); falling back to CPU.", self.device, exc)
            self.device = "cpu"
            self.face_detector.to("cpu")
        self.face_detector.eval()

    def _fallback_to_cpu(self, exc: Exception) -> None:
        logger.warning("S3FD inference failed on %s (%s); falling back to CPU.", self.device, exc)
        self.device = "cpu"
        self.face_detector.to("cpu")
        if hasattr(torch, "mps") and hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            torch.mps.empty_cache()

    def detect_from_image(self, tensor_or_path):
        image = self.tensor_or_path_to_ndarray(tensor_or_path)
        try:
            bboxlist = detect(self.face_detector, image, device=self.device)
        except (RuntimeError, NotImplementedError) as exc:
            if "mps" not in self.device:
                raise
            self._fallback_to_cpu(exc)
            bboxlist = detect(self.face_detector, image, device=self.device)
        keep = nms(bboxlist, 0.3)
        bboxlist = bboxlist[keep, :]
        return [x for x in bboxlist if x[-1] > 0.5]

    def detect_from_batch(self, images):
        try:
            bboxlists = batch_detect(self.face_detector, images, device=self.device)
        except (RuntimeError, NotImplementedError) as exc:
            if "mps" not in self.device or len(images) > 1:
                raise
            self._fallback_to_cpu(exc)
            bboxlists = batch_detect(self.face_detector, images, device=self.device)
        keeps = [nms(bboxlists[:, i, :], 0.3) for i in range(bboxlists.shape[1])]
        bboxlists = [bboxlists[keep, i, :] for i, keep in enumerate(keeps)]
        return [[x for x in bboxlist if x[-1] > 0.5] for bboxlist in bboxlists]

    @property
    def reference_scale(self):
        return 195

    @property
    def reference_x_shift(self):
        return 0

    @property
    def reference_y_shift(self):
        return 0
