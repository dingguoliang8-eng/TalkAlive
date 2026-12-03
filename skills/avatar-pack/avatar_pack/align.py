from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .errors import InputError
from .media import DEFAULT_CRF, read_frames, write_frames
from .vision import detect_faces, is_mediapipe_available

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
    min_side = max(32, int(min(h, w) * 0.08))
    alt2, default = _get_haar_cascades()
    for cascade in (alt2, default):
        if cascade.empty():
            continue
        boxes = cascade.detectMultiScale(
            gray,
            scaleFactor=1.08,
            minNeighbors=3,
            minSize=(min_side, min_side),
        )
        if len(boxes) > 0:
            # Prefer largest face in upper 65% of the portrait frame
            candidates = []
            for x, y, bw, bh in boxes:
                cy = y + bh / 2.0
                weight = (bw * bh) * (1.2 if cy < h * 0.65 else 0.7)
                candidates.append((weight, (int(x), int(y), int(x + bw), int(y + bh))))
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


def align_and_normalize_frames(
    frames: list[np.ndarray],
    anchor: np.ndarray,
    *,
    align_geometry: bool = True,
    normalize_color: bool = True,
) -> tuple[list[np.ndarray], dict[str, Any]]:
    """Run clip-wide geometric affine alignment and Lab color/background normalization."""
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

    if normalize_color:
        out, color_meta = normalize_clip_color_lab(out, anchor)
        metrics["color"] = color_meta
    else:
        metrics["color"] = {"applied": False, "method": "skipped"}

    return out, metrics


def align_clip(
    src: str | Path,
    anchor_path: str | Path,
    out: str | Path,
    *,
    align_geometry: bool = True,
    normalize_color: bool = True,
    preset: str = "medium",
    fps: int = 24,
    crf: int = DEFAULT_CRF,
) -> dict[str, Any]:
    """Align a clip's geometry and Lab color to a canonical anchor and encode to out."""
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read anchor: {anchor_path}")
    frames = read_frames(src)
    aligned, metrics = align_and_normalize_frames(
        frames,
        anchor,
        align_geometry=align_geometry,
        normalize_color=normalize_color,
    )
    path = write_frames(aligned, out, fps=fps, preset=preset, crf=crf)
    return {
        "path": str(path),
        "frames": len(aligned),
        "metrics": metrics,
    }
