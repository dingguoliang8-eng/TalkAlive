from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .errors import InputError
from .media import DEFAULT_CRF, format_fps_ratio, normalize_fps_value, read_frames, video_info, write_frames


DEFAULT_BLEND_FRAMES = 3
# Note: For clips that have already naturally returned to the anchor pose, callers may pass
# blend_frames=10 (seam_lock_frames=10) for a softer transition. Never force mid-raise or
# unreturned gestures into a 0.4s tail blend.
DEFAULT_MAX_COLOR_SHIFT = 12.0
DEFAULT_MOTION_GATE_LOW_DIFF = 8.0
DEFAULT_MOTION_GATE_HIGH_DIFF = 28.0


def _foreground_mask(image: np.ndarray, *, bg_threshold: int = 15) -> np.ndarray | None:
    """Return foreground mask when image has a significant pure-black backdrop, else None."""
    max_c = image.max(axis=2)
    black_ratio = float((max_c <= 10).mean())
    if black_ratio <= 0.05:
        return None
    fg = max_c > bg_threshold
    if float(fg.mean()) < 0.01:
        return None
    return fg


def _dark_bg_protect_weight(frame: np.ndarray, *, has_black_bg: bool) -> np.ndarray | float:
    """Protect pure-black (#000000) backdrop pixels from brightness lift during color alignment."""
    if not has_black_bg:
        return 1.0
    max_c = frame.max(axis=2).astype(np.float32)
    t = np.clip((max_c - 8.0) / 16.0, 0.0, 1.0)
    smooth = t * t * (3.0 - 2.0 * t)
    return smooth[:, :, None]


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
    """Gently align head/tail foreground color & brightness toward anchor without lifting pure-black backdrops."""
    n = len(frames)
    if n < 2 or blend_frames < 1 or max_color_shift <= 0:
        return [frame.copy() for frame in frames]

    k = max(1, min(blend_frames, n // 2))
    sample_k = max(1, min(max(k, 3), n // 2))
    align_span = min(max(k * 4, 16), n // 2)
    if align_span < 1:
        return [frame.copy() for frame in frames]

    fg_mask = _foreground_mask(anchor)
    has_black_bg = fg_mask is not None
    if fg_mask is not None:
        anchor_mean = anchor[fg_mask].astype(np.float32).mean(axis=0)
        head_mean = np.mean([f[fg_mask].astype(np.float32).mean(axis=0) for f in frames[:sample_k]], axis=0)
        tail_mean = np.mean([f[fg_mask].astype(np.float32).mean(axis=0) for f in frames[-sample_k:]], axis=0)
    else:
        anchor_mean = anchor.astype(np.float32).mean(axis=(0, 1))
        head_mean = np.mean([f.astype(np.float32).mean(axis=(0, 1)) for f in frames[:sample_k]], axis=0)
        tail_mean = np.mean([f.astype(np.float32).mean(axis=(0, 1)) for f in frames[-sample_k:]], axis=0)

    delta_head = np.clip(anchor_mean - head_mean, -max_color_shift, max_color_shift).astype(np.float32)
    delta_tail = np.clip(anchor_mean - tail_mean, -max_color_shift, max_color_shift).astype(np.float32)

    out = [frame.copy() for frame in frames]
    taper = cosine_weights(align_span)
    if np.max(np.abs(delta_head)) > 1e-3:
        for i, w in enumerate(taper):
            if w > 0:
                protect = _dark_bg_protect_weight(out[i], has_black_bg=has_black_bg)
                out[i] = np.clip(out[i].astype(np.float32) + (w * protect) * delta_head, 0, 255).astype(np.uint8)
    if np.max(np.abs(delta_tail)) > 1e-3:
        for i, w in enumerate(taper):
            if w > 0:
                j = n - 1 - i
                protect = _dark_bg_protect_weight(out[j], has_black_bg=has_black_bg)
                out[j] = np.clip(out[j].astype(np.float32) + (w * protect) * delta_tail, 0, 255).astype(np.uint8)
    return out


def _effective_alpha(base_alpha: float, frame: np.ndarray, anchor_f: np.ndarray, fg_mask: np.ndarray | None) -> float:
    """Attenuate spatial cross-fade alpha when a frame still has large foreground spatial offset from anchor."""
    if base_alpha <= 0.0 or base_alpha >= 1.0:
        return base_alpha
    if fg_mask is not None:
        mad = float(np.abs(frame[fg_mask].astype(np.float32) - anchor_f[fg_mask]).mean())
    else:
        mad = float(np.abs(frame.astype(np.float32) - anchor_f).mean())
    if mad <= 10.0:
        return base_alpha
    # Smoothly damp mid-transition alpha to suppress double-contour ghosting on unreturned motion.
    damp = max(0.15, min(1.0, 10.0 / mad))
    return float(base_alpha * damp)


def _pixel_motion_gated_alpha(
    base_alpha: float,
    frame: np.ndarray,
    anchor_f: np.ndarray,
    *,
    has_black_bg: bool,
    low_diff: float = DEFAULT_MOTION_GATE_LOW_DIFF,
    high_diff: float = DEFAULT_MOTION_GATE_HIGH_DIFF,
) -> np.ndarray | None:
    """Compute a per-pixel motion-gated blend alpha map `(H, W, 1)`.

    Prevents double-limb ghosting on non-black backgrounds where a large static backdrop
    pulls the global frame MAD down even while an arm has not returned to the anchor pose.
    Static/converged pixels (`diff <= low_diff`) receive full `base_alpha`; unreturned
    moving pixels (`diff >= high_diff`) are damped to `0.0` while pure-black backdrop
    protection continues to guard `#000000` pixels from brightness lift.
    """
    if base_alpha <= 0.0:
        return None
    if base_alpha >= 1.0:
        return np.ones((*frame.shape[:2], 1), dtype=np.float32)
    diff = np.abs(frame.astype(np.float32) - anchor_f).mean(axis=2)
    span = max(1e-3, high_diff - low_diff)
    t = np.clip((diff - low_diff) / span, 0.0, 1.0)
    smooth = t * t * (3.0 - 2.0 * t)
    damp = 1.0 - smooth
    alpha_map = (float(base_alpha) * damp)[:, :, None]
    if has_black_bg:
        protect = _dark_bg_protect_weight(frame, has_black_bg=True)
        alpha_map = alpha_map * protect
    return alpha_map


def seamlock_frames(
    frames: list[np.ndarray],
    anchor: np.ndarray,
    *,
    blend_frames: int = DEFAULT_BLEND_FRAMES,
    max_color_shift: float = DEFAULT_MAX_COLOR_SHIFT,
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
    fg_mask = _foreground_mask(anchor)
    has_black_bg = fg_mask is not None
    out = _align_endpoint_color(
        frames,
        anchor,
        blend_frames=blend_frames,
        max_color_shift=max_color_shift,
    )
    anchor_f = anchor.astype(np.float32)
    for i, base_alpha in enumerate(weights):
        alpha_head = _pixel_motion_gated_alpha(
            float(base_alpha), out[i], anchor_f, has_black_bg=has_black_bg
        )
        if alpha_head is not None:
            out[i] = (
                (alpha_head * anchor_f + (1.0 - alpha_head) * out[i].astype(np.float32))
                .clip(0, 255)
                .astype(np.uint8)
            )
        j = n - 1 - i
        alpha_tail = _pixel_motion_gated_alpha(
            float(base_alpha), out[j], anchor_f, has_black_bg=has_black_bg
        )
        if alpha_tail is not None:
            out[j] = (
                (alpha_tail * anchor_f + (1.0 - alpha_tail) * out[j].astype(np.float32))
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
    preset: str = "medium",
    fps: int | float | None = None,
    crf: int = DEFAULT_CRF,
) -> dict:
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read anchor: {anchor_path}")
    resolved_fps: int | float
    if fps is None:
        src_info = video_info(src)
        resolved_fps = normalize_fps_value(src_info.fps_num, src_info.fps_den, default=24)
    else:
        resolved_fps = fps
    frames = read_frames(src)
    locked = seamlock_frames(
        frames,
        anchor,
        blend_frames=blend_frames,
        max_color_shift=max_color_shift,
    )
    path = write_frames(locked, out, fps=resolved_fps, preset=preset, crf=crf)
    return {
        "path": str(path),
        "frames": len(locked),
        "fps": format_fps_ratio(resolved_fps),
        "blend_frames": blend_frames,
        "crf": crf,
    }
