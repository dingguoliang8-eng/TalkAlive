from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d

from .errors import InputError
from .media import DEFAULT_CRF, read_frames, write_frames
from .vision import detect_faces, is_mediapipe_available

MATTING_MODEL_ENV = "TALKALIVE_MATTING_MODEL"
_SEGMENTER_CACHE: dict[str, Any] = {}

_HAAR_ALT2: cv2.CascadeClassifier | None = None
_HAAR_DEFAULT: cv2.CascadeClassifier | None = None


def _get_haar_cascades() -> tuple[cv2.CascadeClassifier, cv2.CascadeClassifier]:
    global _HAAR_ALT2, _HAAR_DEFAULT
    if _HAAR_ALT2 is None:
        _HAAR_ALT2 = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_alt2.xml"
        )
    if _HAAR_DEFAULT is None:
        _HAAR_DEFAULT = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        )
    return _HAAR_ALT2, _HAAR_DEFAULT


def detect_face_bbox(bgr: np.ndarray) -> tuple[int, int, int, int] | None:
    """Detect the primary face bounding box (x1, y1, x2, y2).

    Prefers MediaPipe FaceMesh when installed and confident, and falls back to
    OpenCV built-in Haar cascades (zero external model downloads) so stylized or
    anime-like avatars and lightweight CPU environments still align reliably.
    """
    if is_mediapipe_available():
        try:
            faces = detect_faces(bgr)
            if faces:
                best = max(faces, key=lambda f: f.width * f.height)
                return best.bbox
        except Exception:
            pass

    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape[:2]
    scale = 1.0
    if max(h, w) > 480:
        scale = 480.0 / float(max(h, w))
        gray_small = cv2.resize(
            gray,
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        gray_small = gray
    sh, sw = gray_small.shape[:2]
    min_side = max(24, int(min(sh, sw) * 0.08))
    alt2, default = _get_haar_cascades()
    inv_scale = 1.0 / scale
    for cascade in (alt2, default):
        if cascade.empty():
            continue
        boxes = cascade.detectMultiScale(
            gray_small,
            scaleFactor=1.08,
            minNeighbors=3,
            minSize=(min_side, min_side),
        )
        if len(boxes) > 0:
            # Prefer largest face in upper 65% of the portrait frame
            candidates = []
            for x, y, bw, bh in boxes:
                ox1 = max(0, int(round(x * inv_scale)))
                oy1 = max(0, int(round(y * inv_scale)))
                ox2 = min(w, int(round((x + bw) * inv_scale)))
                oy2 = min(h, int(round((y + bh) * inv_scale)))
                cy = 0.5 * (oy1 + oy2)
                weight = max(1, (ox2 - ox1) * (oy2 - oy1)) * (1.2 if cy < h * 0.65 else 0.7)
                candidates.append((weight, (ox1, oy1, ox2, oy2)))
            candidates.sort(key=lambda item: item[0], reverse=True)
            return candidates[0][1]
    return None


@dataclass(frozen=True)
class AlignmentTransform:
    matrix: np.ndarray
    scale: float
    dx: float
    dy: float
    method: str
    ref_bbox: tuple[int, int, int, int] | None
    src_bbox: tuple[int, int, int, int] | None
    scale_diff_pct: float
    center_shift_pct: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "scale": round(self.scale, 5),
            "dx": round(self.dx, 2),
            "dy": round(self.dy, 2),
            "ref_bbox": list(self.ref_bbox) if self.ref_bbox else None,
            "src_bbox": list(self.src_bbox) if self.src_bbox else None,
            "scale_diff_pct": round(self.scale_diff_pct, 3),
            "center_shift_pct": round(self.center_shift_pct, 3),
        }


def _bbox_center_size(bbox: tuple[int, int, int, int]) -> tuple[float, float, float, float]:
    x1, y1, x2, y2 = bbox
    return (x1 + x2) / 2.0, (y1 + y2) / 2.0, float(x2 - x1), float(y2 - y1)


def _median_face_bbox(
    frames: list[np.ndarray], sample_indices: list[int]
) -> tuple[int, int, int, int] | None:
    boxes = []
    for idx in sample_indices:
        if 0 <= idx < len(frames):
            box = detect_face_bbox(frames[idx])
            if box is not None:
                boxes.append(box)
    if not boxes:
        return None
    arr = np.median(np.array(boxes, dtype=np.float64), axis=0)
    return (int(round(arr[0])), int(round(arr[1])), int(round(arr[2])), int(round(arr[3])))


def _estimate_ecc_translation(
    src_frame: np.ndarray,
    anchor: np.ndarray,
    *,
    max_shift_ratio: float = 0.12,
) -> tuple[float, float] | None:
    """Fallback rigid translation estimate on the upper-body/head region."""
    h, w = anchor.shape[:2]
    roi_h = max(32, int(h * 0.40))
    g_ref = cv2.cvtColor(anchor[:roi_h, :], cv2.COLOR_BGR2GRAY).astype(np.float32)
    g_src = cv2.cvtColor(src_frame[:roi_h, :], cv2.COLOR_BGR2GRAY).astype(np.float32)
    if float(g_ref.std()) < 2.0 or float(g_src.std()) < 2.0:
        return None
    warp = np.eye(2, 3, dtype=np.float32)
    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-4)
    try:
        cc, warp = cv2.findTransformECC(
            g_ref, g_src, warp, cv2.MOTION_TRANSLATION, criteria
        )
    except cv2.error:
        return None
    if cc < 0.70:
        return None
    # findTransformECC maps template(ref) -> input(src); invert sign to warp src -> ref
    dx = -float(warp[0, 2])
    dy = -float(warp[1, 2])
    if abs(dx) > w * max_shift_ratio or abs(dy) > h * max_shift_ratio:
        return None
    return dx, dy


def estimate_face_alignment(
    frames: list[np.ndarray],
    anchor: np.ndarray,
    *,
    max_scale_deviation: float = 0.18,
    max_shift_ratio: float = 0.12,
) -> AlignmentTransform:
    """Estimate a single clip-wide similarity (scale + translation) warp to anchor."""
    if not frames:
        raise InputError("cannot estimate alignment on zero frames")
    h, w = anchor.shape[:2]
    n = len(frames)
    identity = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)

    # Sample boundary-biased + evenly spaced frames for stable clip-level face framing
    sample_indices = sorted(
        {
            0,
            min(1, n - 1),
            min(4, n - 1),
            n // 4,
            n // 2,
            (3 * n) // 4,
            max(0, n - 5),
            max(0, n - 2),
            n - 1,
        }
    )

    ref_box = detect_face_bbox(anchor)
    src_box = _median_face_bbox(frames, sample_indices) if ref_box is not None else None

    if ref_box is not None and src_box is not None:
        rcx, rcy, rw, rh = _bbox_center_size(ref_box)
        scx, scy, sw, sh = _bbox_center_size(src_box)
        if sw > 1e-3 and sh > 1e-3:
            raw_scale = 0.5 * (rw / sw + rh / sh)
            scale = float(
                np.clip(raw_scale, 1.0 - max_scale_deviation, 1.0 + max_scale_deviation)
            )
            dx = float(rcx - scale * scx)
            dy = float(rcy - scale * scy)
            dx = float(np.clip(dx, -w * max_shift_ratio, w * max_shift_ratio))
            dy = float(np.clip(dy, -h * max_shift_ratio, h * max_shift_ratio))
            matrix = np.array([[scale, 0.0, dx], [0.0, scale, dy]], dtype=np.float32)
            scale_diff_pct = abs(raw_scale - 1.0) * 100.0
            center_shift_pct = (
                float(np.hypot(rcx - scx, rcy - scy)) / max(1.0, float(min(w, h))) * 100.0
            )
            return AlignmentTransform(
                matrix=matrix,
                scale=scale,
                dx=dx,
                dy=dy,
                method="face_bbox_affine",
                ref_bbox=ref_box,
                src_bbox=src_box,
                scale_diff_pct=scale_diff_pct,
                center_shift_pct=center_shift_pct,
            )

    # Fallback: upper-region ECC translation if face was not detected
    ecc = _estimate_ecc_translation(frames[0], anchor, max_shift_ratio=max_shift_ratio)
    if ecc is not None:
        dx, dy = ecc
        if abs(dx) >= 0.5 or abs(dy) >= 0.5:
            matrix = np.array([[1.0, 0.0, dx], [0.0, 1.0, dy]], dtype=np.float32)
            shift_pct = float(np.hypot(dx, dy)) / max(1.0, float(min(w, h))) * 100.0
            return AlignmentTransform(
                matrix=matrix,
                scale=1.0,
                dx=dx,
                dy=dy,
                method="ecc_translation",
                ref_bbox=ref_box,
                src_bbox=src_box,
                scale_diff_pct=0.0,
                center_shift_pct=shift_pct,
            )

    return AlignmentTransform(
        matrix=identity,
        scale=1.0,
        dx=0.0,
        dy=0.0,
        method="identity",
        ref_bbox=ref_box,
        src_bbox=src_box,
        scale_diff_pct=0.0,
        center_shift_pct=0.0,
    )


def apply_affine_alignment(
    frames: list[np.ndarray],
    transform: AlignmentTransform,
    *,
    target_size: tuple[int, int] | None = None,
) -> list[np.ndarray]:
    """Warp all frames with a single clip-wide affine transform."""
    if not frames:
        return []
    h, w = frames[0].shape[:2]
    out_w, out_h = target_size if target_size else (w, h)
    if (
        transform.method == "identity"
        and (out_w, out_h) == (w, h)
    ):
        return [f.copy() for f in frames]
    return [
        cv2.warpAffine(
            f,
            transform.matrix,
            (out_w, out_h),
            flags=cv2.INTER_LANCZOS4,
            borderMode=cv2.BORDER_REPLICATE,
        )
        for f in frames
    ]


def _background_pixels_lab(lab: np.ndarray) -> np.ndarray:
    """Sample border/corner background patches (top-left, top-right, upper-side strips)."""
    h, w = lab.shape[:2]
    bh = max(8, h // 6)
    bw = max(8, w // 6)
    patches = [
        lab[:bh, :bw].reshape(-1, 3),
        lab[:bh, w - bw :].reshape(-1, 3),
        lab[bh : min(h, bh * 2), : max(4, bw // 2)].reshape(-1, 3),
        lab[bh : min(h, bh * 2), w - max(4, bw // 2) :].reshape(-1, 3),
    ]
    return np.concatenate(patches, axis=0)


def normalize_clip_color_lab(
    frames: list[np.ndarray],
    anchor: np.ndarray,
    *,
    sample_count: int = 16,
    max_l_shift: float = 24.0,
    max_ab_shift: float = 14.0,
    gain_clip: tuple[float, float] = (0.90, 1.12),
    bg_weight: float = 0.65,
) -> tuple[list[np.ndarray], dict[str, Any]]:
    """Apply a single clip-wide CIELAB luminance & chroma alignment toward anchor.

    Combines background-border Lab statistics and global Lab statistics so both
    studio background luminance/tint and subject tone match the canonical anchor
    without introducing intra-clip breathing or flicker.
    """
    if not frames:
        raise InputError("cannot color-normalize zero frames")
    n = len(frames)
    step = max(1, n // max(1, sample_count))
    sampled = frames[::step]

    ref_lab = cv2.cvtColor(anchor, cv2.COLOR_BGR2LAB).astype(np.float32)
    ref_global_mean = ref_lab.mean(axis=(0, 1))
    ref_global_std = ref_lab.std(axis=(0, 1))
    ref_bg_mean = _background_pixels_lab(ref_lab).mean(axis=0)

    src_global_means = []
    src_global_stds = []
    src_bg_means = []
    for frame in sampled:
        lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB).astype(np.float32)
        src_global_means.append(lab.mean(axis=(0, 1)))
        src_global_stds.append(lab.std(axis=(0, 1)))
        src_bg_means.append(_background_pixels_lab(lab).mean(axis=0))

    src_global_mean = np.mean(src_global_means, axis=0)
    src_global_std = np.mean(src_global_stds, axis=0)
    src_bg_mean = np.mean(src_bg_means, axis=0)

    # Weighted target shift: prioritize matching background stability while respecting global exposure
    delta_bg = ref_bg_mean - src_bg_mean
    delta_global = ref_global_mean - src_global_mean
    delta = bg_weight * delta_bg + (1.0 - bg_weight) * delta_global
    delta[0] = float(np.clip(delta[0], -max_l_shift, max_l_shift))
    delta[1] = float(np.clip(delta[1], -max_ab_shift, max_ab_shift))
    delta[2] = float(np.clip(delta[2], -max_ab_shift, max_ab_shift))

    # Gentle L-channel contrast matching (clipped to avoid blowing highlights)
    if src_global_std[0] > 5.0 and ref_global_std[0] > 5.0:
        l_gain = float(np.clip(ref_global_std[0] / src_global_std[0], gain_clip[0], gain_clip[1]))
    else:
        l_gain = 1.0

    # Skip unnecessary round-trip if already tightly aligned
    if float(np.max(np.abs(delta))) < 0.25 and abs(l_gain - 1.0) < 0.01:
        return [f.copy() for f in frames], {
            "applied": False,
            "delta_lab": [round(float(x), 3) for x in delta],
            "l_gain": round(l_gain, 4),
            "bg_delta_e_before": round(float(np.linalg.norm(delta_bg)), 3),
        }

    pivot_l = float(src_global_mean[0])
    out: list[np.ndarray] = []
    for frame in frames:
        lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB).astype(np.float32)
        lab[..., 0] = np.clip((lab[..., 0] - pivot_l) * l_gain + pivot_l + delta[0], 0.0, 255.0)
        lab[..., 1] = np.clip(lab[..., 1] + delta[1], 0.0, 255.0)
        lab[..., 2] = np.clip(lab[..., 2] + delta[2], 0.0, 255.0)
        bgr = cv2.cvtColor(lab.astype(np.uint8), cv2.COLOR_LAB2BGR)
        out.append(bgr)

    return out, {
        "applied": True,
        "delta_lab": [round(float(x), 3) for x in delta],
        "l_gain": round(l_gain, 4),
        "bg_delta_e_before": round(float(np.linalg.norm(delta_bg)), 3),
    }


def resolve_matting_model_path(matting_model: str | Path | None = None) -> Path:
    """Resolve local portrait segmentation model (MediaPipe selfie_segmenter.tflite)."""
    if matting_model is not None:
        return Path(matting_model).expanduser().resolve()
    env_val = os.environ.get(MATTING_MODEL_ENV, "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()
    return (Path.home() / ".cache" / "talkalive" / "models" / "selfie_segmenter.tflite").resolve()


def _get_portrait_segmenter(matting_model: str | Path | None = None) -> Any:
    model_path = resolve_matting_model_path(matting_model)
    if not model_path.is_file():
        raise InputError(
            f"Portrait matting model not found at {model_path}. "
            f"Download selfie_segmenter.tflite (Apache-2.0) to {model_path} or set {MATTING_MODEL_ENV}.",
            details={"expected_path": str(model_path)},
        )
    key = str(model_path)
    if key in _SEGMENTER_CACHE:
        return _SEGMENTER_CACHE[key]
    try:
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision as mp_vision
    except Exception as exc:
        raise InputError(
            "mediapipe is required for per-frame static background locking.",
            details={"import_error": f"{type(exc).__name__}: {exc}"},
        ) from exc

    base_opts = mp_python.BaseOptions(model_asset_path=key)
    seg_opts = mp_vision.ImageSegmenterOptions(
        base_options=base_opts,
        output_confidence_masks=True,
    )
    seg = mp_vision.ImageSegmenter.create_from_options(seg_opts)
    _SEGMENTER_CACHE[key] = (mp, seg)
    return _SEGMENTER_CACHE[key]


def _segment_foreground_alpha(bgr: np.ndarray, segmenter_bundle: Any) -> np.ndarray:
    mp, seg = segmenter_bundle
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    res = seg.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
    masks = res.confidence_masks
    fg = (masks[1].numpy_view() if len(masks) > 1 else masks[0].numpy_view()).squeeze()
    return np.clip(np.asarray(fg, dtype=np.float32), 0.0, 1.0)


def _fallback_lab_foreground_alpha(bgr: np.ndarray, bg_ref_lab: np.ndarray) -> np.ndarray:
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    dist = np.linalg.norm(lab - bg_ref_lab[None, None, :], axis=-1)
    alpha = np.clip((dist - 8.0) / 14.0, 0.0, 1.0).astype(np.float32)
    return cv2.GaussianBlur(alpha, (5, 5), 0)


def _smoothstep(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    t = np.clip((x - lo) / max(1e-6, hi - lo), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _build_clean_static_background(anchor: np.ndarray, anchor_alpha: np.ndarray) -> np.ndarray:
    """Create a clean static studio background from anchor by inpainting behind the subject."""
    fg_mask = (anchor_alpha > 0.15).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (37, 37))
    fg_dilated = cv2.dilate(fg_mask, kernel, iterations=1)
    inpainted = cv2.inpaint(anchor, fg_dilated, 11, cv2.INPAINT_TELEA)
    # Keep exact anchor pixels wherever anchor is pure background outside the dilated halo
    keep_anchor = (fg_dilated == 0).astype(np.float32)
    keep_anchor = cv2.GaussianBlur(keep_anchor, (11, 11), 0)[..., None]
    bg = keep_anchor * anchor.astype(np.float32) + (1.0 - keep_anchor) * inpainted.astype(np.float32)
    return np.clip(bg, 0.0, 255.0).astype(np.uint8)


def lock_static_background_frames(
    frames: list[np.ndarray],
    anchor: np.ndarray,
    *,
    matting_model: str | Path | None = None,
    temporal_sigma: float = 1.2,
    feather_ksize: int = 5,
    allow_fallback_matte: bool = False,
) -> tuple[list[np.ndarray], dict[str, Any]]:
    """Lock non-foreground background pixels to canonical_anchor with temporally smoothed matting."""
    if not frames:
        raise InputError("cannot lock static background on zero frames")
    if anchor.shape[:2] != frames[0].shape[:2]:
        anchor = cv2.resize(
            anchor, (frames[0].shape[1], frames[0].shape[0]), interpolation=cv2.INTER_LANCZOS4
        )

    use_fallback = False
    seg_bundle = None
    try:
        seg_bundle = _get_portrait_segmenter(matting_model)
    except InputError:
        if not allow_fallback_matte:
            raise
        use_fallback = True

    if use_fallback:
        ref_lab = cv2.cvtColor(anchor, cv2.COLOR_BGR2LAB).astype(np.float32)
        bg_ref_lab = _background_pixels_lab(ref_lab).mean(axis=0)
        anchor_alpha = _fallback_lab_foreground_alpha(anchor, bg_ref_lab)
        raw_alphas = np.stack(
            [_fallback_lab_foreground_alpha(f, bg_ref_lab) for f in frames], axis=0
        )
        backend = "fallback_lab_matte"
    else:
        anchor_alpha = _segment_foreground_alpha(anchor, seg_bundle)
        raw_alphas = np.stack(
            [_segment_foreground_alpha(f, seg_bundle) for f in frames], axis=0
        )
        backend = "mediapipe_selfie_segmenter"

    # Temporal smoothing along frame axis suppresses per-frame matte flicker
    if len(frames) > 2 and temporal_sigma > 0.0:
        smoothed = gaussian_filter1d(raw_alphas, sigma=temporal_sigma, axis=0, mode="nearest")
    else:
        smoothed = raw_alphas

    static_bg = _build_clean_static_background(anchor, anchor_alpha).astype(np.float32)
    fk = max(3, int(feather_ksize) | 1)
    out: list[np.ndarray] = []
    fg_coverages: list[float] = []
    for frame, raw_a in zip(frames, smoothed):
        alpha = _smoothstep(raw_a, 0.22, 0.78)
        alpha = cv2.GaussianBlur(alpha, (fk, fk), 0)
        fg_coverages.append(float(alpha.mean()))
        a3 = alpha[..., None]
        comp = a3 * frame.astype(np.float32) + (1.0 - a3) * static_bg
        out.append(np.clip(comp, 0.0, 255.0).astype(np.uint8))

    return out, {
        "applied": True,
        "backend": backend,
        "temporal_sigma": round(float(temporal_sigma), 3),
        "feather_ksize": fk,
        "mean_fg_coverage": round(float(np.mean(fg_coverages)), 4),
    }


def _face_skin_roi_stats(
    lab: np.ndarray, bbox: tuple[int, int, int, int]
) -> tuple[np.ndarray, float]:
    h, w = lab.shape[:2]
    x1, y1, x2, y2 = bbox
    bw, bh = max(4, x2 - x1), max(4, y2 - y1)
    ix1 = max(0, int(round(x1 + bw * 0.18)))
    ix2 = min(w, int(round(x2 - bw * 0.18)))
    iy1 = max(0, int(round(y1 + bh * 0.20)))
    iy2 = min(h, int(round(y2 - bh * 0.15)))
    crop = lab[iy1:iy2, ix1:ix2]
    if crop.size == 0:
        return lab.mean(axis=(0, 1)), float(lab[..., 0].std())
    return crop.mean(axis=(0, 1)), float(crop[..., 0].std())


def normalize_per_frame_exposure_lab(
    frames: list[np.ndarray],
    anchor: np.ndarray,
    *,
    smooth_sigma: float = 3.0,
    max_l_shift: float = 28.0,
    max_ab_shift: float = 14.0,
    gain_clip: tuple[float, float] = (0.72, 1.22),
    face_weight: float = 0.75,
) -> tuple[list[np.ndarray], dict[str, Any]]:
    """Temporally smoothed per-frame skin/exposure alignment toward canonical anchor.

    Tracks per-frame face skin & foreground Lab mean/contrast relative to anchor,
    smooths the correction curves with a 1D Gaussian filter to prevent flicker, and
    applies both exposure shift and highlight-contrast matching so mid-clip overexposure
    and color-temperature drift are flattened smoothly.
    """
    if not frames:
        raise InputError("cannot exposure-normalize zero frames")
    if anchor.shape[:2] != frames[0].shape[:2]:
        anchor = cv2.resize(
            anchor, (frames[0].shape[1], frames[0].shape[0]), interpolation=cv2.INTER_LANCZOS4
        )

    ref_lab = cv2.cvtColor(anchor, cv2.COLOR_BGR2LAB).astype(np.float32)
    ref_global_mean = ref_lab.mean(axis=(0, 1))
    ref_global_std = float(ref_lab[..., 0].std())
    ref_bg_mean = _background_pixels_lab(ref_lab).mean(axis=0)
    ref_face_box = detect_face_bbox(anchor)
    if ref_face_box is not None:
        ref_face_mean, ref_face_std = _face_skin_roi_stats(ref_lab, ref_face_box)
    else:
        ref_face_mean, ref_face_std = ref_global_mean, ref_global_std

    n = len(frames)
    deltas = np.zeros((n, 3), dtype=np.float32)
    gains = np.ones((n,), dtype=np.float32)
    pivots = np.full((n,), float(ref_global_mean[0]), dtype=np.float32)
    bg_deltas_before: list[float] = []

    last_box = ref_face_box
    for i, frame in enumerate(frames):
        lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB).astype(np.float32)
        cur_bg_mean = _background_pixels_lab(lab).mean(axis=0)
        bg_deltas_before.append(float(np.linalg.norm(ref_bg_mean - cur_bg_mean)))

        if ref_face_box is not None:
            box = detect_face_bbox(frame) if (i % 2 == 0 or last_box is None) else last_box
            if box is not None:
                last_box = box
            use_box = last_box or ref_face_box
            cur_face_mean, cur_face_std = _face_skin_roi_stats(lab, use_box)
            d_face = ref_face_mean - cur_face_mean
            d_bg = ref_bg_mean - cur_bg_mean
            d = face_weight * d_face + (1.0 - face_weight) * d_bg
            pivots[i] = float(cur_face_mean[0])
            if cur_face_std > 4.0 and ref_face_std > 4.0:
                gains[i] = float(np.clip(ref_face_std / cur_face_std, gain_clip[0], gain_clip[1]))
        else:
            cur_global_mean = lab.mean(axis=(0, 1))
            cur_global_std = float(lab[..., 0].std())
            d = 0.65 * (ref_bg_mean - cur_bg_mean) + 0.35 * (ref_global_mean - cur_global_mean)
            pivots[i] = float(cur_global_mean[0])
            if cur_global_std > 4.0 and ref_global_std > 4.0:
                gains[i] = float(np.clip(ref_global_std / cur_global_std, gain_clip[0], gain_clip[1]))

        deltas[i, 0] = float(np.clip(d[0], -max_l_shift, max_l_shift))
        deltas[i, 1] = float(np.clip(d[1], -max_ab_shift, max_ab_shift))
        deltas[i, 2] = float(np.clip(d[2], -max_ab_shift, max_ab_shift))

    if n > 2 and smooth_sigma > 0.0:
        deltas = gaussian_filter1d(deltas, sigma=smooth_sigma, axis=0, mode="nearest")
        gains = gaussian_filter1d(gains, sigma=smooth_sigma, axis=0, mode="nearest")
        pivots = gaussian_filter1d(pivots, sigma=smooth_sigma, axis=0, mode="nearest")

    max_delta = float(np.max(np.abs(deltas)))
    max_gain_dev = float(np.max(np.abs(gains - 1.0)))
    if max_delta < 0.25 and max_gain_dev < 0.01:
        return [f.copy() for f in frames], {
            "applied": False,
            "mode": "per_frame_smoothed_lab",
            "max_delta_lab": [round(float(x), 3) for x in np.max(np.abs(deltas), axis=0)],
            "gain_range": [round(float(gains.min()), 4), round(float(gains.max()), 4)],
            "bg_delta_e_before": round(max(bg_deltas_before, default=0.0), 3),
        }

    is_dark_bg = float(ref_bg_mean[0]) < 110.0
    out: list[np.ndarray] = []
    for i, frame in enumerate(frames):
        lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB).astype(np.float32)
        p = float(pivots[i])
        g = float(gains[i])
        d = deltas[i]
        l_ch = lab[..., 0]
        # Shadow-preserving luminance weight: protect dark suits/hair (L<=95) from
        # highlight-pivot gain lift/compression (and from bright-BG exposure shifts).
        w_lum = _smoothstep(l_ch, 95.0, 145.0)
        w_shift = 1.0 if is_dark_bg else w_lum
        if g < 1.0:
            # Soft-knee highlight-only compression: pull down highlights above skin pivot
            # without lifting dark clothing or flattening dark eye/brow contrast.
            excess = np.maximum(l_ch - p, 0.0)
            l_new = l_ch - (1.0 - g) * excess * w_lum + d[0] * w_shift
        else:
            l_new = l_ch + (l_ch - p) * (g - 1.0) * w_lum + d[0] * w_shift
        lab[..., 0] = np.clip(l_new, 0.0, 255.0)
        lab[..., 1] = np.clip(lab[..., 1] + d[1] * w_shift, 0.0, 255.0)
        lab[..., 2] = np.clip(lab[..., 2] + d[2] * w_shift, 0.0, 255.0)
        out.append(cv2.cvtColor(lab.astype(np.uint8), cv2.COLOR_LAB2BGR))

    return out, {
        "applied": True,
        "mode": "per_frame_smoothed_lab",
        "smooth_sigma": round(float(smooth_sigma), 2),
        "max_delta_lab": [round(float(x), 3) for x in np.max(np.abs(deltas), axis=0)],
        "gain_range": [round(float(gains.min()), 4), round(float(gains.max()), 4)],
        "bg_delta_e_before": round(max(bg_deltas_before, default=0.0), 3),
    }


def align_and_normalize_frames(
    frames: list[np.ndarray],
    anchor: np.ndarray,
    *,
    align_geometry: bool = True,
    normalize_color: bool = True,
    per_frame_exposure: bool = True,
    lock_background: bool = False,
    matting_model: str | Path | None = None,
    allow_fallback_matte: bool = False,
    face_lock: bool = False,
    face_id_model_root: str | Path | None = None,
    swapper_model: str | Path | None = None,
) -> tuple[list[np.ndarray], dict[str, Any]]:
    """Run Plan B consistency post-processing: geometry -> Face-ID lock -> exposure -> static BG lock."""
    if not frames:
        raise InputError("cannot align zero frames")
    if anchor.shape[:2] != frames[0].shape[:2]:
        anchor = cv2.resize(
            anchor, (frames[0].shape[1], frames[0].shape[0]), interpolation=cv2.INTER_LANCZOS4
        )

    out = [f.copy() for f in frames]
    metrics: dict[str, Any] = {}

    if align_geometry:
        transform = estimate_face_alignment(out, anchor)
        out = apply_affine_alignment(out, transform)
        metrics["geometry"] = transform.to_dict()
    else:
        metrics["geometry"] = {"method": "skipped"}

    if face_lock:
        from .face_lock import lock_face_identity_frames

        out, face_lock_meta = lock_face_identity_frames(
            out,
            anchor,
            model_root=face_id_model_root,
            swapper_model=swapper_model,
        )
        metrics["face_lock"] = face_lock_meta
    else:
        metrics["face_lock"] = {"applied": False, "method": "skipped"}

    if normalize_color:
        if per_frame_exposure:
            out, color_meta = normalize_per_frame_exposure_lab(out, anchor)
        else:
            out, color_meta = normalize_clip_color_lab(out, anchor)
        metrics["color"] = color_meta
    else:
        metrics["color"] = {"applied": False, "method": "skipped"}

    if lock_background:
        out, bg_meta = lock_static_background_frames(
            out,
            anchor,
            matting_model=matting_model,
            allow_fallback_matte=allow_fallback_matte,
        )
        metrics["background_lock"] = bg_meta
    else:
        metrics["background_lock"] = {"applied": False, "method": "skipped"}

    return out, metrics


def align_clip(
    src: str | Path,
    anchor_path: str | Path,
    out: str | Path,
    *,
    align_geometry: bool = True,
    normalize_color: bool = True,
    per_frame_exposure: bool = True,
    lock_background: bool = False,
    matting_model: str | Path | None = None,
    face_lock: bool = False,
    face_id_model_root: str | Path | None = None,
    swapper_model: str | Path | None = None,
    preset: str = "medium",
    fps: int = 24,
    crf: int = DEFAULT_CRF,
) -> dict[str, Any]:
    """Align a clip's geometry, Face-ID, exposure/skin, and static BG to canonical anchor."""
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read anchor: {anchor_path}")
    frames = read_frames(src)
    aligned, metrics = align_and_normalize_frames(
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
    path = write_frames(aligned, out, fps=fps, preset=preset, crf=crf)
    return {
        "path": str(path),
        "frames": len(aligned),
        "metrics": metrics,
    }
