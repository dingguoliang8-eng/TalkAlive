from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .errors import InputError
from .media import DEFAULT_CRF, read_frames, write_frames


def cosine_weights(blend_frames: int) -> np.ndarray:
    if blend_frames < 1:
        return np.zeros((0,), dtype=np.float32)
    if blend_frames == 1:
        return np.ones((1,), dtype=np.float32)
    i = np.arange(blend_frames, dtype=np.float32)
    return 0.5 * (1.0 + np.cos(np.pi * i / (blend_frames - 1)))


def seamlock_frames(
    frames: list[np.ndarray],
    anchor: np.ndarray,
    *,
    blend_frames: int = 6,
) -> list[np.ndarray]:
    if not frames:
        raise InputError("cannot seamlock zero frames")
    if anchor.shape[:2] != frames[0].shape[:2]:
        anchor = cv2.resize(
            anchor, (frames[0].shape[1], frames[0].shape[0]), interpolation=cv2.INTER_LANCZOS4
        )
    n = len(frames)
    k = min(blend_frames, n // 2)
    weights = cosine_weights(k)
    out = [frame.copy() for frame in frames]
    for i, alpha in enumerate(weights):
        out[i] = (
            (alpha * anchor.astype(np.float32) + (1.0 - alpha) * out[i].astype(np.float32))
            .clip(0, 255)
            .astype(np.uint8)
        )
        j = n - 1 - i
        out[j] = (
            (alpha * anchor.astype(np.float32) + (1.0 - alpha) * out[j].astype(np.float32))
            .clip(0, 255)
            .astype(np.uint8)
        )
    out[0] = anchor.copy()
    out[-1] = anchor.copy()
    return out


def seamlock_clip(
    src: str | Path,
    anchor_path: str | Path,
    out: str | Path,
    *,
    blend_frames: int = 6,
    preset: str = "medium",
    fps: int = 24,
    crf: int = DEFAULT_CRF,
) -> dict:
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read anchor: {anchor_path}")
    frames = read_frames(src)
    locked = seamlock_frames(frames, anchor, blend_frames=blend_frames)
    path = write_frames(locked, out, fps=fps, preset=preset, crf=crf)
    return {"path": str(path), "frames": len(locked), "blend_frames": blend_frames, "crf": crf}
