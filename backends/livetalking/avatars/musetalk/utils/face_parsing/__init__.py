###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Parameterized models_dir and device selection (no hardcoded paths)
#    - Safe CPU/GPU torch.load with map_location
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

from pathlib import Path

import cv2
import numpy as np
from PIL import Image
import torch
import torchvision.transforms as transforms

from .model import BiSeNet
from utils.device import initialize_device


class FaceParsing:
    def __init__(
        self,
        left_cheek_width: int = 80,
        right_cheek_width: int = 80,
        *,
        models_dir: str | Path = "models",
        device: str | torch.device | None = None,
    ) -> None:
        self.models_dir = Path(models_dir)
        self.device = (
            torch.device(device)
            if device is not None
            else initialize_device()
        )
        self.net = self.model_init(
            resnet_path=self.models_dir / "face-parse-bisent" / "resnet18-5c106cde.pth",
            model_pth=self.models_dir / "face-parse-bisent" / "79999_iter.pth",
        )
        self.preprocess = self.image_preprocess()

        cone_height = 21
        tail_height = 12
        total_size = cone_height + tail_height
        kernel = np.zeros((total_size, total_size), dtype=np.uint8)
        center_x = total_size // 2

        for row in range(cone_height):
            if row < cone_height // 2:
                continue
            width = int(2 * (row - cone_height // 2) + 1)
            start = int(center_x - (width // 2))
            end = int(center_x + (width // 2) + 1)
            kernel[row, start:end] = 1

        base_width = int(kernel[cone_height - 1].sum()) if cone_height > 0 else 1
        for row in range(cone_height, total_size):
            start = max(0, int(center_x - (base_width // 2)))
            end = min(total_size, int(center_x + (base_width // 2) + 1))
            kernel[row, start:end] = 1
        self.kernel = kernel

        self.cheek_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (35, 3))
        self.cheek_mask = self._create_cheek_mask(
            left_cheek_width=left_cheek_width,
            right_cheek_width=right_cheek_width,
        )

    def _create_cheek_mask(self, left_cheek_width: int = 80, right_cheek_width: int = 80) -> np.ndarray:
        mask = np.zeros((512, 512), dtype=np.uint8)
        center = 512 // 2
        cv2.rectangle(mask, (0, 0), (center - left_cheek_width, 512), 255, -1)
        cv2.rectangle(mask, (center + right_cheek_width, 0), (512, 512), 255, -1)
        return mask

    def model_init(
        self,
        resnet_path: str | Path,
        model_pth: str | Path,
    ) -> BiSeNet:
        resnet_path = Path(resnet_path)
        model_pth = Path(model_pth)
        if not resnet_path.is_file():
            raise FileNotFoundError(f"FaceParsing ResNet18 weight not found: {resnet_path}")
        if not model_pth.is_file():
            raise FileNotFoundError(f"FaceParsing BiSeNet weight not found: {model_pth}")
        net = BiSeNet(str(resnet_path))
        state = torch.load(str(model_pth), map_location="cpu", weights_only=False)
        net.load_state_dict(state)
        net.to(self.device)
        net.eval()
        return net

    def image_preprocess(self):
        return transforms.Compose(
            [
                transforms.ToTensor(),
                transforms.Normalize((0.485, 0.456, 0.406), (0.229, 0.224, 0.225)),
            ]
        )

    def __call__(self, image: str | Image.Image, size: tuple[int, int] = (512, 512), mode: str = "raw") -> Image.Image:
        if isinstance(image, str):
            image = Image.open(image)

        with torch.no_grad():
            resized = image.resize(size, Image.BILINEAR)
            img = self.preprocess(resized).unsqueeze(0).to(self.device)
            out = self.net(img)[0]
            parsing = out.squeeze(0).cpu().numpy().argmax(0)

            if mode == "neck":
                parsing[np.isin(parsing, [1, 11, 12, 13, 14])] = 255
                parsing[np.where(parsing != 255)] = 0
            elif mode == "jaw":
                face_region = (np.isin(parsing, [1]) * 255).astype(np.uint8)
                original_dilated = cv2.dilate(face_region, self.kernel, iterations=1)
                eroded = cv2.erode(original_dilated, self.cheek_kernel, iterations=2)
                face_region = cv2.bitwise_and(eroded, self.cheek_mask)
                face_region = cv2.bitwise_or(
                    face_region,
                    cv2.bitwise_and(original_dilated, ~self.cheek_mask),
                )
                parsing[(face_region == 255) & (~np.isin(parsing, [10]))] = 255
                parsing[np.isin(parsing, [11, 12, 13])] = 255
                parsing[np.where(parsing != 255)] = 0
            else:
                parsing[np.isin(parsing, [1, 11, 12, 13])] = 255
                parsing[np.where(parsing != 255)] = 0

        return Image.fromarray(parsing.astype(np.uint8))
