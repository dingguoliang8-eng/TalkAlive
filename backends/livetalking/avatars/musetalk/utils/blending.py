###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Added image-bound clamping (clamp_crop_box) so mask crop boxes always
#      remain sliceable within frame bounds during offline MuseTalk baking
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

import cv2
import numpy as np
from PIL import Image


def get_crop_box(box: list[int] | tuple[int, int, int, int], expand: float):
    x, y, x1, y1 = [int(v) for v in box]
    x_c, y_c = (x + x1) // 2, (y + y1) // 2
    w, h = x1 - x, y1 - y
    s = int(max(w, h) // 2 * expand)
    crop_box = [x_c - s, y_c - s, x_c + s, y_c + s]
    return crop_box, s


def clamp_crop_box(
    box: list[int] | tuple[int, int, int, int],
    expand: float,
    width: int,
    height: int,
) -> tuple[list[int], int]:
    x, y, x1, y1 = [int(v) for v in box]
    x_c, y_c = (x + x1) // 2, (y + y1) // 2
    s = int(max(x1 - x, y1 - y) // 2 * expand)
    return [
        max(0, x_c - s),
        max(0, y_c - s),
        min(width, x_c + s),
        min(height, y_c + s),
    ], s


def face_seg(image: Image.Image, mode: str = "raw", fp=None) -> Image.Image | None:
    seg_image = fp(image, mode=mode)
    if seg_image is None:
        return None
    return seg_image.resize(image.size)


def get_image_prepare_material(
    image: np.ndarray,
    face_box: list[int] | tuple[int, int, int, int],
    upper_boundary_ratio: float = 0.5,
    expand: float = 1.5,
    fp=None,
    mode: str = "raw",
) -> tuple[np.ndarray, list[int]]:
    """Build blurred lower-face blending mask and clamped crop box for MuseTalk."""
    body = Image.fromarray(image[:, :, ::-1])
    x, y, x1, y1 = [int(v) for v in face_box]
    crop_box, _ = clamp_crop_box(face_box, expand, image.shape[1], image.shape[0])
    x_s, y_s, _x_e, _y_e = crop_box

    face_large = body.crop(tuple(crop_box))
    ori_shape = face_large.size

    mask_image = face_seg(face_large, mode=mode, fp=fp)
    if mask_image is None:
        raise RuntimeError("FaceParsing returned no mask")
    mask_small = mask_image.crop((x - x_s, y - y_s, x1 - x_s, y1 - y_s))
    full_mask = Image.new("L", ori_shape, 0)
    full_mask.paste(mask_small, (x - x_s, y - y_s, x1 - x_s, y1 - y_s))

    width, height = full_mask.size
    top_boundary = int(height * upper_boundary_ratio)
    modified = Image.new("L", ori_shape, 0)
    modified.paste(full_mask.crop((0, top_boundary, width, height)), (0, top_boundary))

    blur_kernel_size = int(0.1 * ori_shape[0] // 2 * 2) + 1
    mask_array = cv2.GaussianBlur(
        np.array(modified),
        (blur_kernel_size, blur_kernel_size),
        0,
    )
    return mask_array, crop_box
