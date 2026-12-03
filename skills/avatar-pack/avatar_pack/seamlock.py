from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .align import align_and_normalize_frames
from .errors import InputError
from .media import DEFAULT_CRF, read_frames, write_frames


DEFAULT_BLEND_FRAMES = 10
DEFAULT_MAX_COLOR_SHIFT = 12.0


def cosine_weights(blend_frames: int) -> np.ndarray:
    if blend_frames < 1:
        return np.zeros((0,), dtype=np.float32)
    if blend_frames == 1:
        return np.ones((1,), dtype=np.float32)
    i = np.arange(blend_frames, dtype=np.float32)
    return 0.5 * (1.0 + np.cos(np.pi * i / (blend_frames - 1)))


def _align_endpoint_color(
    frames: list[np.ndarray],
    anchor: np.ndarray,
    *,
    blend_frames: int,
    max_color_shift: float = DEFAULT_MAX_COLOR_SHIFT,
) -> list[np.ndarray]:
    """Gently align head/tail per-channel color & brightness toward anchor before spatial blending."""
    n = len(frames)
    if n < 2 or blend_frames < 1 or max_color_shift <= 0:
        return [frame.copy() for frame in frames]

    k = max(1, min(blend_frames, n // 2))
    align_span = min(max(k * 2, 16), n // 2)
    if align_span < 1:
        return [frame.copy() for frame in frames]

    anchor_mean = anchor.astype(np.float32).mean(axis=(0, 1))
    head_mean = np.mean([f.astype(np.float32).mean(axis=(0, 1)) for f in frames[:k]], axis=0)
    tail_mean = np.mean([f.astype(np.float32).mean(axis=(0, 1)) for f in frames[-k:]], axis=0)

    delta_head = np.clip(anchor_mean - head_mean, -max_color_shift, max_color_shift).astype(np.float32)
    delta_tail = np.clip(anchor_mean - tail_mean, -max_color_shift, max_color_shift).astype(np.float32)

    out = [frame.copy() for frame in frames]
    taper = cosine_weights(align_span)
    if np.max(np.abs(delta_head)) > 1e-3:
        for i, w in enumerate(taper):
            if w > 0:
                out[i] = np.clip(out[i].astype(np.float32) + w * delta_head, 0, 255).astype(np.uint8)
    if np.max(np.abs(delta_tail)) > 1e-3:
        for i, w in enumerate(taper):
            if w > 0:
                j = n - 1 - i
                out[j] = np.clip(out[j].astype(np.float32) + w * delta_tail, 0, 255).astype(np.uint8)
    return out


def seamlock_frames(
    frames: list[np.ndarray],
    anchor: np.ndarray,
    *,
    blend_frames: int = DEFAULT_BLEND_FRAMES,
    max_color_shift: float = DEFAULT_MAX_COLOR_SHIFT,
    align_geometry: bool = False,
    normalize_color: bool = False,
    per_frame_exposure: bool = True,
    lock_background: bool = False,
    matting_model: str | Path | None = None,
    face_lock: bool = False,
    face_id_model_root: str | Path | None = None,
    swapper_model: str | Path | None = None,
) -> list[np.ndarray]:
    if not frames:
        raise InputError("cannot seamlock zero frames")
    if anchor.shape[:2] != frames[0].shape[:2]:
        anchor = cv2.resize(
            anchor, (frames[0].shape[1], frames[0].shape[0]), interpolation=cv2.INTER_LANCZOS4
        )
    working = frames
    if align_geometry or normalize_color or lock_background or face_lock:
        working, _ = align_and_normalize_frames(
            frames,
            anchor,
            align_geometry=align_geometry,
            normalize_color=normalize_color,
            per_frame_exposure=per_frame_exposure,
            lock_background=lock_background,
            matting_model=matting_model,
            face_lock=face_lock,
            face_id_model_root=face_id_model_root,
            swapper_model=swapper_model,
        )
    n = len(working)
    k = min(blend_frames, n // 2)
    weights = cosine_weights(k)
    out = _align_endpoint_color(
        working,
        anchor,
        blend_frames=blend_frames,
        max_color_shift=max_color_shift,
    )
    anchor_f = anchor.astype(np.float32)
    for i, alpha in enumerate(weights):
        out[i] = (
            (alpha * anchor_f + (1.0 - alpha) * out[i].astype(np.float32))
            .clip(0, 255)
            .astype(np.uint8)
        )
        j = n - 1 - i
        out[j] = (
            (alpha * anchor_f + (1.0 - alpha) * out[j].astype(np.float32))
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
    blend_frames: int = DEFAULT_BLEND_FRAMES,
    max_color_shift: float = DEFAULT_MAX_COLOR_SHIFT,
    align_geometry: bool = False,
    normalize_color: bool = False,
    per_frame_exposure: bool = True,
    lock_background: bool = False,
    matting_model: str | Path | None = None,
    face_lock: bool = False,
    face_id_model_root: str | Path | None = None,
    swapper_model: str | Path | None = None,
    preset: str = "medium",
    fps: int = 24,
    crf: int = DEFAULT_CRF,
) -> dict:
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read anchor: {anchor_path}")
    frames = read_frames(src)
    align_metrics: dict = {}
    working = frames
    if align_geometry or normalize_color or lock_background or face_lock:
        working, align_metrics = align_and_normalize_frames(
            frames,
            anchor,
            align_geometry=align_geometry,
            normalize_color=normalize_color,
            per_frame_exposure=per_frame_exposure,
            lock_background=lock_background,
            matting_model=matting_model,
            face_lock=face_lock,
            face_id_model_root=face_id_model_root,
            swapper_model=swapper_model,
        )
    locked = seamlock_frames(
        working,
        anchor,
        blend_frames=blend_frames,
        max_color_shift=max_color_shift,
        align_geometry=False,
        normalize_color=False,
        lock_background=False,
        face_lock=False,
    )
    path = write_frames(locked, out, fps=fps, preset=preset, crf=crf)
    return {
        "path": str(path),
        "frames": len(locked),
        "blend_frames": blend_frames,
        "crf": crf,
        "align_geometry": align_geometry,
        "normalize_color": normalize_color,
        "lock_background": lock_background,
        "face_lock": face_lock,
        "alignment": align_metrics,
    }
