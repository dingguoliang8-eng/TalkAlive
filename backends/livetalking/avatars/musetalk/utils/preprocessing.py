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

import gc
import logging
from pathlib import Path

import cv2
import numpy as np
import torch
from tqdm import tqdm

from avatars.wav2lip.face_detection import FaceAlignment, LandmarksType
from utils.device import initialize_device

logger = logging.getLogger(__name__)

COORD_PLACEHOLDER = (0.0, 0.0, 0.0, 0.0)
S3FD_MAX_LONG_SIDE = 960
DEFAULT_S3FD_BATCH_SIZE = 8


def _empty_device_cache() -> None:
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    if hasattr(torch, "mps") and hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        torch.mps.empty_cache()


def _resize_for_detection(
    frame: np.ndarray, max_long_side: int = S3FD_MAX_LONG_SIDE
) -> tuple[np.ndarray, float, float]:
    """Downscale frames whose long side exceeds max_long_side using INTER_AREA."""
    h, w = frame.shape[:2]
    long_side = max(h, w)
    if max_long_side <= 0 or long_side <= max_long_side:
        return frame, 1.0, 1.0
    scale = float(max_long_side) / float(long_side)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    resized = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_AREA)
    return resized, w / float(new_w), h / float(new_h)


def _map_bbox_to_frame(
    bbox: tuple[int, int, int, int] | list[int] | np.ndarray,
    scale_x: float,
    scale_y: float,
    width: int,
    height: int,
) -> tuple[int, int, int, int]:
    """Scale a detected bbox back to original frame pixels and clamp to frame bounds."""
    bx1, by1, bx2, by2 = bbox[:4]
    x1 = max(0, min(width, int(round(float(bx1) * scale_x))))
    y1 = max(0, min(height, int(round(float(by1) * scale_y))))
    x2 = max(0, min(width, int(round(float(bx2) * scale_x))))
    y2 = max(0, min(height, int(round(float(by2) * scale_y))))
    return x1, y1, x2, y2


def _create_s3fd_detector(
    device: str,
    s3fd_path: Path,
) -> tuple[FaceAlignment, str]:
    path_arg = str(s3fd_path) if s3fd_path.is_file() else None
    try:
        return (
            FaceAlignment(
                LandmarksType._2D,
                flip_input=False,
                device=device,
                path_to_detector=path_arg,
            ),
            device,
        )
    except (RuntimeError, ValueError, NotImplementedError) as exc:
        if not device.startswith("mps"):
            raise
        logger.warning("S3FD initialization on %s failed (%s); falling back to CPU.", device, exc)
        return (
            FaceAlignment(
                LandmarksType._2D,
                flip_input=False,
                device="cpu",
                path_to_detector=path_arg,
            ),
            "cpu",
        )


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
    skip_dlib: bool = True,
    max_detect_size: int = S3FD_MAX_LONG_SIDE,
    batch_size: int = DEFAULT_S3FD_BATCH_SIZE,
) -> tuple[list[tuple[int, int, int, int] | tuple[float, float, float, float]], list[np.ndarray]]:
    """Extract per-frame face bounding boxes for MuseTalk offline baking.

    Skips the slow dlib/face_recognition 68-pt path by default (`skip_dlib=True`),
    downscales frames with long side > `max_detect_size` before batched S3FD inference,
    maps boxes back to native coordinates, and releases detector + GPU/MPS cache on exit.
    """
    frames = read_imgs(img_list)
    resolved_device = str(device) if device else str(initialize_device())
    s3fd_path = Path(models_dir) / "s3fd" / "s3fd.pth"
    owns_detector = detector is None
    if detector is not None:
        fa = detector
        detector_device = resolved_device
    else:
        fa, detector_device = _create_s3fd_detector(resolved_device, s3fd_path)

    coords_list: list[tuple[int, int, int, int] | tuple[float, float, float, float]] = []
    try:
        prepared: list[tuple[np.ndarray, float, float, int, int]] = []
        for frame in frames:
            h, w = frame.shape[:2]
            det_img, scale_x, scale_y = _resize_for_detection(frame, max_long_side=max_detect_size)
            prepared.append((det_img, scale_x, scale_y, w, h))

        raw_bboxes: list[tuple[int, int, int, int] | None] = []
        bs = max(1, int(batch_size))
        idx = 0
        total = len(prepared)
        with tqdm(total=total, desc="Detecting faces", leave=False) as pbar:
            while idx < total:
                ref_shape = prepared[idx][0].shape
                end = idx + 1
                while end < total and (end - idx) < bs and prepared[end][0].shape == ref_shape:
                    end += 1
                batch_arr = np.asarray([prepared[j][0] for j in range(idx, end)])
                try:
                    batch_out = fa.get_detections_for_batch(batch_arr)
                except (RuntimeError, NotImplementedError) as exc:
                    if end - idx > 1:
                        bs = max(1, (end - idx) // 2)
                        logger.warning(
                            "S3FD batch detection failed at batch_size=%d (%s); retrying with batch_size=%d.",
                            end - idx,
                            exc,
                            bs,
                        )
                        _empty_device_cache()
                        continue
                    if owns_detector and detector_device.startswith("mps"):
                        logger.warning(
                            "S3FD inference on %s failed at batch_size=1 (%s); falling back to CPU.",
                            detector_device,
                            exc,
                        )
                        del fa
                        gc.collect()
                        _empty_device_cache()
                        fa, detector_device = _create_s3fd_detector("cpu", s3fd_path)
                        continue
                    raise

                raw_bboxes.extend(batch_out)
                pbar.update(end - idx)
                idx = end

        for frame, (_, scale_x, scale_y, w, h), f in zip(frames, prepared, raw_bboxes):
            face_landmark = None if skip_dlib else _extract_68_landmarks(frame)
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

            fx1, fy1, fx2, fy2 = _map_bbox_to_frame(f, scale_x, scale_y, w, h)
            if upperbondrange != 0:
                fy1 = max(0, min(h, fy1 + upperbondrange))
            coords_list.append((fx1, fy1, fx2, fy2))
    finally:
        if owns_detector:
            del fa
            gc.collect()
            _empty_device_cache()

    return coords_list, frames
