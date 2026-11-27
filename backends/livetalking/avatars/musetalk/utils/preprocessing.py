###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Lazy detector initialization (safe CPU/test import with zero side effects)
#    - Parameterized models_dir and device for S3FD checkpoint resolution
#    - Graceful landmark fallback: face_recognition (68pt) -> S3FD face bbox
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
import torch
from tqdm import tqdm

from avatars.wav2lip.face_detection import FaceAlignment, LandmarksType

COORD_PLACEHOLDER = (0.0, 0.0, 0.0, 0.0)


def read_imgs(img_list: list[str]) -> list[np.ndarray]:
    frames: list[np.ndarray] = []
    for img_path in tqdm(img_list, desc="Reading frames", leave=False):
        frame = cv2.imread(img_path)
        if frame is None:
            raise RuntimeError(f"Failed to read frame image: {img_path}")
        frames.append(frame)
    return frames


def _extract_68_landmarks(img_bgr: np.ndarray) -> np.ndarray | None:
    try:
        import face_recognition  # type: ignore[import-not-found]
    except ImportError:
        return None
    img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    landmarks_list = face_recognition.face_landmarks(img_rgb)
    if not landmarks_list:
        return None
    lm = landmarks_list[0]
    return np.array(
        lm["chin"]
        + lm["left_eyebrow"]
        + lm["right_eyebrow"]
        + lm["nose_bridge"]
        + lm["nose_tip"]
        + lm["left_eye"]
        + lm["right_eye"]
        + lm["top_lip"]
        + lm["bottom_lip"],
        dtype=np.int32,
    )


def get_landmark_and_bbox(
    img_list: list[str],
    upperbondrange: int = 0,
    *,
    models_dir: str | Path = "models",
    device: str | None = None,
    detector: FaceAlignment | None = None,
) -> tuple[list[tuple[int, int, int, int] | tuple[float, float, float, float]], list[np.ndarray]]:
    """Extract per-frame face bounding boxes for MuseTalk offline baking."""
    frames = read_imgs(img_list)
    resolved_device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    s3fd_path = Path(models_dir) / "s3fd" / "s3fd.pth"
    fa = detector or FaceAlignment(
        LandmarksType._2D,
        flip_input=False,
        device=resolved_device,
        path_to_detector=str(s3fd_path) if s3fd_path.is_file() else None,
    )

    coords_list: list[tuple[int, int, int, int] | tuple[float, float, float, float]] = []
    for frame in tqdm(frames, desc="Detecting faces", leave=False):
        face_landmark = _extract_68_landmarks(frame)
        bboxes = fa.get_detections_for_batch(np.asarray([frame]))
        f = bboxes[0] if bboxes else None
        if f is None:
            coords_list.append(COORD_PLACEHOLDER)
            continue

        if face_landmark is not None and face_landmark.shape[0] >= 68:
            half_face_coord = face_landmark[29].copy()
            if upperbondrange != 0:
                half_face_coord[1] = upperbondrange + half_face_coord[1]
            half_face_dist = int(np.max(face_landmark[:, 1]) - half_face_coord[1])
            upper_bond = max(0, int(half_face_coord[1] - half_face_dist))
            x1 = int(np.min(face_landmark[:, 0]))
            y1 = int(upper_bond)
            x2 = int(np.max(face_landmark[:, 0]))
            y2 = int(np.max(face_landmark[:, 1]))
            if y2 - y1 > 0 and x2 - x1 > 0 and x1 >= 0:
                coords_list.append((x1, y1, x2, y2))
                continue

        # Fallback directly to S3FD bbox (also shift top bound if requested)
        fx1, fy1, fx2, fy2 = [int(v) for v in f]
        if upperbondrange != 0:
            fy1 = max(0, fy1 + upperbondrange)
        coords_list.append((fx1, fy1, fx2, fy2))

    return coords_list, frames
