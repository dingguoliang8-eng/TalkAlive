from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .errors import InputError
from .face_id import (
    analyze_primary_face,
    cosine_similarity,
    extract_face_square_crop,
    get_face_analyzer,
)
from .media import (
    concat_copy,
    keyframe_indices,
    read_frames,
    sha256_file,
    video_info,
    write_frames,
)
from .spec import SPLICE_SEQUENCE, STATE_ORDER
from .vision import (
    contact_sheet,
    detect_faces,
    detect_hands,
    is_mediapipe_available,
    mad_rgb,
    mouth_occluded,
    ssim_rgb,
)

# --- Lip-sync CV thresholds (optional [cv] extra) ---
INNER_LIP_IDS = [
    78, 191, 80, 81, 82, 13, 312, 311, 310, 415,
    308, 324, 318, 402, 317, 14, 87, 178, 88, 95,
]
BASE_MAR_LIMIT = 0.08
BASE_MAR_HARD_LIMIT = 0.12
BASE_TEETH_LIMIT = 0.05
YAW_LIMIT = 16.0
PITCH_LIMIT = 20.0
ROLL_LIMIT = 35.0

# --- Mechanical seam-lock thresholds (includes CRF=8 dynamic-GOP quantization tolerance) ---
SSIM_THRESHOLD = 0.990
MAD_THRESHOLD = 0.65

# --- Gate 1: Mid-clip face sharpness (anti clear->blur->clear flicker) ---
MID_SHARPNESS_MIN_RATIO = 0.85
SEAM_SHARPNESS_FLOOR_RATIO = 0.55
SEAM_SHARPNESS_MARGIN_FRAMES = 10

# --- Gate 2: Transition +/-12f ghosting & pixel residual ---
TRANSITION_WINDOW_FRAMES = 12
GHOSTING_DOUBLE_EDGE_LIMIT = 0.30
GHOSTING_LINEARITY_ERR_LIMIT = 0.32
GHOSTING_STEP_MAD_LIMIT = 8.0
GHOSTING_NEAR_CUT_MAD_LIMIT = 10.0
GHOSTING_WINDOW_MAD_LIMIT = 22.0

# --- Gate 3: Cross-clip full-body appearance + read-only ArcFace Face-ID ---
FACE_ID_CROSS_CLIP_THRESHOLD = 0.80
FACE_ID_ANCHOR_MEAN_THRESHOLD = 0.72
FACE_ID_ANCHOR_MIN_THRESHOLD = 0.60
FACE_ID_COSINE_THRESHOLD = FACE_ID_CROSS_CLIP_THRESHOLD
HEURISTIC_FACE_ID_COSINE_THRESHOLD = 0.72
FACE_EMBEDDING_DIM = 896  # 16 cells * 8 HOG bins (128) + 16*16*3 Lab (768)
SILHOUETTE_BOUNDARY_IOU_MIN = 0.85
SILHOUETTE_MIN_IOU = 0.65
GARMENT_DELTA_E_LIMIT = 8.0
GARMENT_TEXTURE_SIM_MIN = 0.75
WRIST_P95_DELTA_E_LIMIT = 12.0
WRIST_DIFF_AREA_RATIO_LIMIT = 0.08
WRIST_MID_P95_DELTA_E_LIMIT = 35.0

# --- Gate 4: Endpoint pose return (shoulder / head / hand return to idle anchor) ---
POSE_RETURN_BOUNDARY_SSIM_MIN = 0.90
POSE_HEAD_CENTER_SHIFT_PCT_LIMIT = 2.5
POSE_HEAD_SCALE_DIFF_PCT_LIMIT = 4.0
POSE_SHOULDER_SHIFT_PCT_LIMIT = 2.5
POSE_SHOULDER_IOU_MIN = 0.85
POSE_HAND_ZONE_IOU_MIN = 0.85
POSE_HAND_ZONE_MAD_LIMIT = 8.0

_HAAR_CASCADE: cv2.CascadeClassifier | None = None


def _get_haar_cascade() -> cv2.CascadeClassifier | None:
    global _HAAR_CASCADE
    if _HAAR_CASCADE is None:
        xml = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        if xml.is_file():
            clf = cv2.CascadeClassifier(str(xml))
            if not clf.empty():
                _HAAR_CASCADE = clf
    return _HAAR_CASCADE


def _detect_face_bbox(bgr: np.ndarray) -> tuple[int, int, int, int] | None:
    """Lightweight offline face bbox detector (Haar cascade, no model download)."""
    clf = _get_haar_cascade()
    if clf is None or bgr is None or bgr.size == 0:
        return None
    h, w = bgr.shape[:2]
    scale = min(1.0, 480.0 / max(1, max(h, w)))
    small = (
        cv2.resize(bgr, (max(32, int(round(w * scale))), max(32, int(round(h * scale)))), interpolation=cv2.INTER_AREA)
        if scale < 1.0
        else bgr
    )
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    faces = clf.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(32, 32))
    if len(faces) == 0:
        return None
    x, y, fw, fh = max(faces, key=lambda r: int(r[2]) * int(r[3]))
    inv = 1.0 / scale
    x1 = max(0, int(round(x * inv)))
    y1 = max(0, int(round(y * inv)))
    x2 = min(w, int(round((x + fw) * inv)))
    y2 = min(h, int(round((y + fh) * inv)))
    if x2 - x1 < 16 or y2 - y1 < 16:
        return None
    return (x1, y1, x2, y2)


def _default_head_roi(shape: tuple[int, ...]) -> tuple[int, int, int, int]:
    """Deterministic upper-center portrait head ROI fallback when no real face is present."""
    h, w = shape[:2]
    return (int(w * 0.30), int(h * 0.12), int(w * 0.70), int(h * 0.42))


def _bgr_to_cie_lab(bgr: np.ndarray) -> np.ndarray:
    """Convert uint8 BGR to float32 CIE L*a*b* (L in [0,100], a/b centered at 0)."""
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    lab[..., 0] = lab[..., 0] * (100.0 / 255.0)
    lab[..., 1] = lab[..., 1] - 128.0
    lab[..., 2] = lab[..., 2] - 128.0
    return lab


def _bg_region_mean_lab(cie_lab: np.ndarray) -> np.ndarray:
    h, w = cie_lab.shape[:2]
    bh = max(8, h // 6)
    bw = max(8, w // 6)
    patches = [
        cie_lab[:bh, :bw].reshape(-1, 3),
        cie_lab[:bh, w - bw :].reshape(-1, 3),
        cie_lab[bh : min(h, bh * 2), : max(4, bw // 2)].reshape(-1, 3),
        cie_lab[bh : min(h, bh * 2), w - max(4, bw // 2) :].reshape(-1, 3),
    ]
    return np.concatenate(patches, axis=0).mean(axis=0)


def _foreground_mask(bgr: np.ndarray, bg_ref_lab: np.ndarray) -> np.ndarray:
    """Estimate foreground subject silhouette mask relative to studio border background."""
    cie_lab = _bgr_to_cie_lab(bgr)
    dist = np.linalg.norm(cie_lab - bg_ref_lab[None, None, :], axis=-1)
    mask = dist > 10.0
    coverage = float(mask.mean())
    if coverage < 0.03 or coverage > 0.95:
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(gray, 50, 150)
        kernel = np.ones((9, 9), np.uint8)
        mask = cv2.dilate(edges, kernel, iterations=2) > 0
    return mask


def _mask_iou(mask_a: np.ndarray, mask_b: np.ndarray) -> float:
    inter = int(np.logical_and(mask_a, mask_b).sum())
    union = int(np.logical_or(mask_a, mask_b).sum())
    if union == 0:
        return 1.0
    return float(inter / union)


def _face_laplacian_var(bgr: np.ndarray, bbox: tuple[int, int, int, int]) -> float:
    h, w = bgr.shape[:2]
    x1, y1, x2, y2 = bbox
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    crop = bgr[y1:y2, x1:x2]
    if crop.size == 0:
        return 0.0
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _face_identity_embedding(bgr: np.ndarray, bbox: tuple[int, int, int, int]) -> np.ndarray:
    """Offline heuristic face descriptor (HOG + normalized Lab) for synthetic unit tests only."""
    h, w = bgr.shape[:2]
    x1, y1, x2, y2 = bbox
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    crop = bgr[y1:y2, x1:x2]
    if crop.size == 0:
        return np.zeros((FACE_EMBEDDING_DIM,), dtype=np.float32)

    roi = cv2.resize(crop, (64, 64), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag, ang = cv2.cartToPolar(gx, gy, angleInDegrees=True)
    bins = (np.floor((ang % 180.0) / 22.5).astype(np.int32)) % 8

    hog_cells: list[np.ndarray] = []
    for r in range(0, 64, 16):
        for c in range(0, 64, 16):
            cell_mag = mag[r : r + 16, c : c + 16].ravel()
            cell_bin = bins[r : r + 16, c : c + 16].ravel()
            hist = np.bincount(cell_bin, weights=cell_mag, minlength=8).astype(np.float32)
            hog_cells.append(hist)
    hog_vec = np.concatenate(hog_cells, axis=0)
    hog_norm = float(np.linalg.norm(hog_vec))
    if hog_norm > 1e-6:
        hog_vec /= hog_norm

    lab_small = _bgr_to_cie_lab(cv2.resize(roi, (16, 16), interpolation=cv2.INTER_AREA)).reshape(-1)
    lab_small = lab_small - float(lab_small.mean())
    lab_norm = float(np.linalg.norm(lab_small))
    if lab_norm > 1e-6:
        lab_small /= lab_norm

    feat = np.concatenate([hog_vec * 0.7, lab_small * 0.3], axis=0).astype(np.float32)
    norm = float(np.linalg.norm(feat))
    return feat / norm if norm > 1e-6 else feat


def _dense_sample_indices(n: int, *, include_endpoints: bool = False) -> list[int]:
    step = max(1, n // 12)
    indices = set(range(1, max(2, n - 1), step))
    indices.update({1, n // 4, n // 2, (3 * n) // 4, max(1, n - 2)})
    if include_endpoints:
        indices.update({0, n - 1})
    return sorted(i for i in indices if 0 <= i < n)


# =============================================================================
# Hard Gate 1: Mid-Clip Face Sharpness (>= 85% of endpoint anchor sharpness)
# =============================================================================
def check_mid_sharpness_gate(
    frames: list[np.ndarray],
    anchor_ref: np.ndarray,
    *,
    face_bbox: tuple[int, int, int, int] | None = None,
    min_ratio_threshold: float = MID_SHARPNESS_MIN_RATIO,
    seam_floor_ratio: float = SEAM_SHARPNESS_FLOOR_RATIO,
    seam_margin_frames: int = SEAM_SHARPNESS_MARGIN_FRAMES,
) -> dict[str, Any]:
    """Gate 1: Mid-clip face Laplacian variance must stay >= 85% of anchor_ref sharpness.

    Anchoring the reference to `anchor_ref` prevents sharper native 1080p I2V frames from
    penalizing themselves, while separating the seamlock transition margin (`>= 55%` floor)
    from the interior body (`>= 85%` hard gate) blocks mid-clip 'sharp -> blurry -> sharp'
    flicker without false-failing valid cosine seam-locked transitions.
    """
    n = len(frames)
    if n < 2:
        raise InputError("Gate 1 (mid_sharpness) requires at least 2 frames")
    if anchor_ref.shape[:2] != frames[0].shape[:2]:
        anchor_ref = cv2.resize(
            anchor_ref,
            (frames[0].shape[1], frames[0].shape[0]),
            interpolation=cv2.INTER_LANCZOS4,
        )

    roi = face_bbox if face_bbox is not None else (_detect_face_bbox(anchor_ref) or _default_head_roi(anchor_ref.shape))
    anchor_lap = _face_laplacian_var(anchor_ref, roi)
    margin = min(seam_margin_frames, max(1, n // 4)) if n > 6 else 0
    mid_start = margin
    mid_end = n - margin if margin > 0 else n

    ratios: list[float] = []
    lap_values: list[float] = []
    below_mid_frames: list[int] = []
    below_seam_frames: list[int] = []
    for idx, frame in enumerate(frames):
        lv = _face_laplacian_var(frame, roi)
        lap_values.append(lv)
        ratio = 1.0 if anchor_lap < 1e-3 else (lv / anchor_lap)
        ratios.append(ratio)
        if mid_start <= idx < mid_end:
            if ratio < min_ratio_threshold:
                below_mid_frames.append(idx)
        else:
            if ratio < seam_floor_ratio:
                below_seam_frames.append(idx)

    mid_indices = list(range(mid_start, mid_end)) if mid_end > mid_start else list(range(n))
    worst_mid_idx = min(mid_indices, key=lambda i: ratios[i])
    worst_all_idx = int(np.argmin(ratios))
    min_mid_ratio = float(ratios[worst_mid_idx])
    min_all_ratio = float(ratios[worst_all_idx])
    min_mid_lap = float(lap_values[worst_mid_idx])
    passed = (min_mid_ratio >= min_ratio_threshold) and (min_all_ratio >= seam_floor_ratio)
    return {
        "gate": "mid_sharpness",
        "passed": passed,
        "threshold": min_ratio_threshold,
        "seam_floor_ratio": seam_floor_ratio,
        "seam_margin_frames": margin,
        "face_roi": list(roi),
        "anchor_lap_var": round(anchor_lap, 3),
        "min_lap_var": round(min_mid_lap, 3),
        "min_ratio": round(min_mid_ratio, 4),
        "min_all_ratio": round(min_all_ratio, 4),
        "worst_frame": worst_mid_idx,
        "worst_all_frame": worst_all_idx,
        "below_threshold_frames": sorted(set(below_mid_frames + below_seam_frames)),
    }


# =============================================================================
# Hard Gate 2: Transition +/-12f Ghosting & Pixel Residual
# =============================================================================
def _sobel_magnitude(bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    return cv2.magnitude(gx, gy)


def _double_edge_ghost_score(
    frame: np.ndarray,
    anchor_grad: np.ndarray,
    far_grad: np.ndarray,
    edge_thr: float,
) -> float:
    """Measure semi-transparent cross-fade ghosting between anchor and a displaced far frame.

    When frame F is an alpha-blend of anchor A and displaced pose E, F carries residual
    gradients on BOTH mutually-exclusive edge sets (only_A and only_E) simultaneously.
    Natural rigid/articulated motion does not leave ghost edges on both sets at once.
    """
    kernel = np.ones((5, 5), np.uint8)
    mask_a = anchor_grad > edge_thr
    mask_e = far_grad > edge_thr
    dil_a = cv2.dilate(mask_a.astype(np.uint8), kernel, iterations=1) > 0
    dil_e = cv2.dilate(mask_e.astype(np.uint8), kernel, iterations=1) > 0

    only_a = mask_a & (~dil_e)
    only_e = mask_e & (~dil_a)
    if int(only_a.sum()) < 24 or int(only_e.sum()) < 24:
        return 0.0

    frame_grad = _sobel_magnitude(frame)
    resp_a = float(frame_grad[only_a].mean()) / (float(anchor_grad[only_a].mean()) + 1e-6)
    resp_e = float(frame_grad[only_e].mean()) / (float(far_grad[only_e].mean()) + 1e-6)
    return float(min(resp_a, resp_e))


def _crossfade_ghost_score(
    frame: np.ndarray,
    anchor_ref: np.ndarray,
    far_frame: np.ndarray,
    anchor_grad: np.ndarray,
    far_grad: np.ndarray,
    edge_thr: float,
    *,
    linearity_err_limit: float = GHOSTING_LINEARITY_ERR_LIMIT,
) -> float:
    """Distinguish true semi-transparent cross-fade ghosting from natural continuous motion.

    A cross-fade frame F = alpha*A + (1-alpha)*E satisfies BOTH:
      1. Pixel-level collinearity between A and E (alpha in [0.15, 0.85] and low
         normalized linear residual `MAD(F, blend_pred) / MAD(A, E) <= linearity_err_limit`).
         Natural motion places the moving limb at an intermediate spatial position, so its
         linear residual is high (> 0.37).
      2. Simultaneous double-edge gradient presence on mutually-exclusive edge sets of A and E.
    """
    a_f = anchor_ref.astype(np.float32)
    e_f = far_frame.astype(np.float32)
    diff_ae = a_f - e_f
    mad_ae = float(np.mean(np.abs(diff_ae)))
    if mad_ae < 1.5:
        return 0.0
    denom = float(np.sum(diff_ae * diff_ae)) + 1e-6
    f_f = frame.astype(np.float32)
    alpha = float(np.clip(np.sum((f_f - e_f) * diff_ae) / denom, 0.0, 1.0))
    if not (0.15 <= alpha <= 0.85):
        return 0.0
    pred = alpha * a_f + (1.0 - alpha) * e_f
    lin_err = float(np.mean(np.abs(f_f - pred))) / (mad_ae + 1e-6)
    if lin_err > linearity_err_limit:
        return 0.0
    return _double_edge_ghost_score(frame, anchor_grad, far_grad, edge_thr)


def check_transition_ghosting_gate(
    tail_frames: list[np.ndarray],
    head_frames: list[np.ndarray],
    anchor_ref: np.ndarray,
    *,
    window_frames: int = TRANSITION_WINDOW_FRAMES,
    double_edge_limit: float = GHOSTING_DOUBLE_EDGE_LIMIT,
    linearity_err_limit: float = GHOSTING_LINEARITY_ERR_LIMIT,
    step_mad_limit: float = GHOSTING_STEP_MAD_LIMIT,
    near_cut_mad_limit: float = GHOSTING_NEAR_CUT_MAD_LIMIT,
    window_mad_limit: float = GHOSTING_WINDOW_MAD_LIMIT,
) -> dict[str, Any]:
    """Gate 2: Inspect +/-12 frames around a splice cut for cross-fade ghosting and pixel residuals."""
    if not tail_frames or not head_frames:
        raise InputError("Gate 2 (transition_ghosting) requires non-empty tail and head frames")
    if anchor_ref.shape[:2] != tail_frames[0].shape[:2]:
        anchor_ref = cv2.resize(
            anchor_ref,
            (tail_frames[0].shape[1], tail_frames[0].shape[0]),
            interpolation=cv2.INTER_LANCZOS4,
        )

    w = max(1, min(window_frames, len(tail_frames), len(head_frames)))
    tail = tail_frames[-w:]
    head = head_frames[:w]
    segment = list(tail) + list(head)

    cut_ssim = float(ssim_rgb(tail[-1], head[0]))
    cut_mad = float(mad_rgb(tail[-1], head[0]))
    cut_ok = cut_ssim >= SSIM_THRESHOLD and cut_mad <= MAD_THRESHOLD

    step_mads = [float(mad_rgb(segment[i], segment[i + 1])) for i in range(len(segment) - 1)]
    max_step_mad = max(step_mads, default=0.0)
    step_ok = max_step_mad <= step_mad_limit

    anchor_mads = [float(mad_rgb(f, anchor_ref)) for f in segment]
    max_window_mad = max(anchor_mads, default=0.0)
    near_span = min(3, w)
    near_frames = tail[-near_span:] + head[:near_span]
    max_near_cut_mad = max((float(mad_rgb(f, anchor_ref)) for f in near_frames), default=0.0)
    residual_ok = max_near_cut_mad <= near_cut_mad_limit and max_window_mad <= window_mad_limit

    anchor_grad = _sobel_magnitude(anchor_ref)
    edge_thr = max(25.0, float(np.percentile(anchor_grad, 92)))
    tail_far = tail[0]
    head_far = head[-1]
    tail_far_grad = _sobel_magnitude(tail_far)
    head_far_grad = _sobel_magnitude(head_far)

    ghost_scores: list[tuple[int, float]] = []
    for idx, f in enumerate(tail[1:-1], start=1):
        ghost_scores.append(
            (
                idx - w,
                _crossfade_ghost_score(
                    f, anchor_ref, tail_far, anchor_grad, tail_far_grad, edge_thr,
                    linearity_err_limit=linearity_err_limit,
                ),
            )
        )
    for idx, f in enumerate(head[1:-1], start=1):
        ghost_scores.append(
            (
                idx,
                _crossfade_ghost_score(
                    f, anchor_ref, head_far, anchor_grad, head_far_grad, edge_thr,
                    linearity_err_limit=linearity_err_limit,
                ),
            )
        )

    if ghost_scores:
        worst_offset, max_ghost_score = max(ghost_scores, key=lambda item: item[1])
    else:
        worst_offset, max_ghost_score = 0, 0.0
    ghost_ok = max_ghost_score <= double_edge_limit

    passed = cut_ok and step_ok and residual_ok and ghost_ok
    return {
        "gate": "transition_ghosting",
        "passed": passed,
        "window_frames": w,
        "cut_ssim": round(cut_ssim, 6),
        "cut_mad": round(cut_mad, 5),
        "cut_ok": cut_ok,
        "max_step_mad": round(max_step_mad, 4),
        "step_ok": step_ok,
        "max_near_cut_mad": round(max_near_cut_mad, 4),
        "max_window_mad": round(max_window_mad, 4),
        "residual_ok": residual_ok,
        "max_ghost_score": round(max_ghost_score, 4),
        "worst_ghost_offset": worst_offset,
        "ghost_ok": ghost_ok,
    }


# =============================================================================
# Hard Gate 3: Cross-Clip Full-Body Appearance + Read-Only ArcFace Face-ID
# =============================================================================
def _garment_roi(shape: tuple[int, ...], face_bbox: tuple[int, int, int, int] | None) -> tuple[int, int, int, int]:
    h, w = shape[:2]
    if face_bbox is not None:
        fh = max(1, face_bbox[3] - face_bbox[1])
        y1 = min(int(h * 0.75), int(round(face_bbox[3] + fh * 0.20)))
    else:
        y1 = int(h * 0.44)
    y2 = int(h * 0.84)
    x1 = int(w * 0.30)
    x2 = int(w * 0.70)
    return (max(0, x1), max(0, y1), min(w, max(x1 + 8, x2)), min(h, max(y1 + 8, y2)))


def _garment_texture_descriptor(bgr: np.ndarray, roi: tuple[int, int, int, int]) -> np.ndarray:
    x1, y1, x2, y2 = roi
    crop = bgr[y1:y2, x1:x2]
    if crop.size == 0:
        return np.zeros((48,), dtype=np.float32)
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    hist_g = cv2.calcHist([gray], [0], None, [32], [0, 256]).ravel().astype(np.float32)
    mag = _sobel_magnitude(crop)
    hist_m = np.histogram(mag, bins=16, range=(0.0, 256.0))[0].astype(np.float32)
    vec = np.concatenate([hist_g / (float(hist_g.sum()) + 1e-6), hist_m / (float(hist_m.sum()) + 1e-6)], axis=0)
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm > 1e-6 else vec


def _wrist_rois(shape: tuple[int, ...]) -> list[tuple[int, int, int, int]]:
    h, w = shape[:2]
    return [
        (int(w * 0.14), int(h * 0.56), int(w * 0.34), int(h * 0.86)),
        (int(w * 0.66), int(h * 0.56), int(w * 0.86), int(h * 0.86)),
    ]


def _wide_arm_wrist_rois(shape: tuple[int, ...]) -> list[tuple[int, int, int, int]]:
    """Wider mid-clip forearm/wrist motion zones to catch added watches/bracelets during raised gestures."""
    h, w = shape[:2]
    return [
        (int(w * 0.10), int(h * 0.45), int(w * 0.40), int(h * 0.86)),
        (int(w * 0.60), int(h * 0.45), int(w * 0.90), int(h * 0.86)),
    ]


def _wrist_diff_metrics(
    frame_lab: np.ndarray,
    ref_lab: np.ndarray,
    rois: list[tuple[int, int, int, int]],
) -> tuple[float, float]:
    """Return (max_p95_delta_e, max_diff_area_ratio) across left/right wrist ROIs."""
    max_p95 = 0.0
    max_area = 0.0
    for x1, y1, x2, y2 in rois:
        patch_f = frame_lab[y1:y2, x1:x2]
        patch_r = ref_lab[y1:y2, x1:x2]
        if patch_f.size == 0:
            continue
        de = np.linalg.norm(patch_f - patch_r, axis=-1)
        p95 = float(np.percentile(de, 95))
        area_ratio = float((de > 15.0).mean())
        if p95 > max_p95:
            max_p95 = p95
        if area_ratio > max_area:
            max_area = area_ratio
    return max_p95, max_area


def check_cross_clip_appearance_gate(
    clips_frames: dict[str, list[np.ndarray]],
    anchor_ref: np.ndarray,
    *,
    allow_heuristic_face: bool = False,
    face_id_model_root: str | Path | None = None,
    analyzer: Any | None = None,
    face_id_cosine_threshold: float | None = None,
    face_id_anchor_mean_threshold: float | None = None,
    face_id_anchor_min_threshold: float | None = None,
    silhouette_boundary_iou_min: float = SILHOUETTE_BOUNDARY_IOU_MIN,
    silhouette_min_iou: float = SILHOUETTE_MIN_IOU,
    garment_delta_e_limit: float = GARMENT_DELTA_E_LIMIT,
    garment_texture_sim_min: float = GARMENT_TEXTURE_SIM_MIN,
    wrist_p95_delta_e_limit: float = WRIST_P95_DELTA_E_LIMIT,
    wrist_diff_area_ratio_limit: float = WRIST_DIFF_AREA_RATIO_LIMIT,
    wrist_mid_p95_delta_e_limit: float = WRIST_MID_P95_DELTA_E_LIMIT,
) -> dict[str, Any]:
    """Gate 3: Cross-clip full-body silhouette, garment color/texture, wrist accessory (boundary + mid), and ArcFace Face-ID."""
    if not clips_frames:
        raise InputError("Gate 3 (cross_clip_appearance) requires at least one clip")

    first_clip = next(iter(clips_frames.values()))
    if not first_clip:
        raise InputError("Gate 3 received empty clip frames")
    if anchor_ref.shape[:2] != first_clip[0].shape[:2]:
        anchor_ref = cv2.resize(
            anchor_ref,
            (first_clip[0].shape[1], first_clip[0].shape[0]),
            interpolation=cv2.INTER_LANCZOS4,
        )

    face_analyzer = analyzer
    if not allow_heuristic_face:
        if face_analyzer is None:
            face_analyzer = get_face_analyzer(model_root=face_id_model_root)
        face_backend = "insightface_arcface"
        eff_cross_thr = (
            FACE_ID_CROSS_CLIP_THRESHOLD if face_id_cosine_threshold is None else float(face_id_cosine_threshold)
        )
        eff_anchor_mean_thr = (
            FACE_ID_ANCHOR_MEAN_THRESHOLD
            if face_id_anchor_mean_threshold is None
            else float(face_id_anchor_mean_threshold)
        )
        eff_anchor_min_thr = (
            FACE_ID_ANCHOR_MIN_THRESHOLD
            if face_id_anchor_min_threshold is None
            else float(face_id_anchor_min_threshold)
        )
        ref_det = analyze_primary_face(anchor_ref, analyzer=face_analyzer)
        ref_bbox = ref_det.bbox if ref_det is not None else None
        ref_emb = ref_det.embedding if ref_det is not None else None
    else:
        face_backend = "heuristic_hog_lab"
        eff_cross_thr = (
            HEURISTIC_FACE_ID_COSINE_THRESHOLD
            if face_id_cosine_threshold is None
            else float(face_id_cosine_threshold)
        )
        eff_anchor_mean_thr = (
            HEURISTIC_FACE_ID_COSINE_THRESHOLD
            if face_id_anchor_mean_threshold is None
            else float(face_id_anchor_mean_threshold)
        )
        eff_anchor_min_thr = (
            FACE_ID_ANCHOR_MIN_THRESHOLD
            if face_id_anchor_min_threshold is None
            else float(face_id_anchor_min_threshold)
        )
        ref_bbox = _detect_face_bbox(anchor_ref)
        ref_emb = _face_identity_embedding(anchor_ref, ref_bbox) if ref_bbox is not None else None

    ref_lab = _bgr_to_cie_lab(anchor_ref)
    ref_bg_lab = _bg_region_mean_lab(ref_lab)
    ref_mask = _foreground_mask(anchor_ref, ref_bg_lab)
    ref_has_fg = bool(ref_mask.any())

    g_roi = _garment_roi(anchor_ref.shape, ref_bbox)
    gx1, gy1, gx2, gy2 = g_roi
    ref_garment_lab = ref_lab[gy1:gy2, gx1:gx2].reshape(-1, 3).mean(axis=0)
    ref_garment_tex = _garment_texture_descriptor(anchor_ref, g_roi)
    w_rois = _wrist_rois(anchor_ref.shape)
    w_mid_rois = _wide_arm_wrist_rois(anchor_ref.shape)

    per_state: dict[str, dict[str, Any]] = {}
    state_mean_embs: dict[str, np.ndarray] = {}
    state_garment_labs: dict[str, np.ndarray] = {}
    state_boundary_masks: dict[str, np.ndarray] = {}

    for state, frames in clips_frames.items():
        n = len(frames)
        if n < 3:
            raise InputError(f"Gate 3 requires at least 3 frames for state={state}")
        sample_idx = _dense_sample_indices(n)
        boundary_idx = sorted({i for i in (1, 2, n - 3, n - 2) if 0 < i < n - 1})

        sil_ious: dict[int, float] = {}
        garment_des: list[float] = []
        garment_tex_sims: list[float] = []
        garment_labs: list[np.ndarray] = []
        wrist_p95s: list[float] = []
        wrist_areas: list[float] = []
        wrist_mid_p95s: list[float] = []
        face_cosines: list[float] = []
        face_embs: list[np.ndarray] = []
        face_miss = 0
        per_frame_face: list[dict[str, Any]] = []

        for idx in sample_idx:
            frame = frames[idx]
            f_lab = _bgr_to_cie_lab(frame)
            cur_mask = _foreground_mask(frame, ref_bg_lab)
            sil_ious[idx] = _mask_iou(cur_mask, ref_mask) if ref_has_fg else 1.0

            cur_g_lab = f_lab[gy1:gy2, gx1:gx2].reshape(-1, 3).mean(axis=0)
            garment_labs.append(cur_g_lab)
            garment_des.append(float(np.linalg.norm(cur_g_lab - ref_garment_lab)))
            cur_g_tex = _garment_texture_descriptor(frame, g_roi)
            garment_tex_sims.append(cosine_similarity(ref_garment_tex, cur_g_tex))

            mid_p95, _ = _wrist_diff_metrics(f_lab, ref_lab, w_mid_rois)
            wrist_mid_p95s.append(mid_p95)

            if ref_bbox is not None and ref_emb is not None:
                if not allow_heuristic_face:
                    det = analyze_primary_face(frame, analyzer=face_analyzer)
                    fbox = det.bbox if det is not None else None
                    emb = det.embedding if det is not None else None
                else:
                    fbox = _detect_face_bbox(frame)
                    emb = _face_identity_embedding(frame, fbox) if fbox is not None else None
                if fbox is None or emb is None:
                    face_miss += 1
                    per_frame_face.append({"frame": idx, "bbox": None, "face_id_cosine": None, "ok": False})
                else:
                    sim = cosine_similarity(ref_emb, emb)
                    face_cosines.append(sim)
                    face_embs.append(emb)
                    per_frame_face.append(
                        {"frame": idx, "bbox": list(fbox), "face_id_cosine": round(sim, 4), "ok": sim >= eff_anchor_min_thr}
                    )

        for bidx in boundary_idx:
            f_lab = _bgr_to_cie_lab(frames[bidx])
            p95, area = _wrist_diff_metrics(f_lab, ref_lab, w_rois)
            wrist_p95s.append(p95)
            wrist_areas.append(area)
            if bidx == boundary_idx[0]:
                state_boundary_masks[state] = _foreground_mask(frames[bidx], ref_bg_lab)

        b_iou_keys = [k for k in (1, n - 2) if k in sil_ious] or [sample_idx[0], sample_idx[-1]]
        sil_boundary_iou = min(sil_ious[k] for k in b_iou_keys)
        sil_min_iou = min(sil_ious.values())
        silhouette_ok = sil_boundary_iou >= silhouette_boundary_iou_min and sil_min_iou >= silhouette_min_iou

        garment_de_max = max(garment_des, default=0.0)
        garment_tex_min = min(garment_tex_sims, default=1.0)
        garment_ok = garment_de_max <= garment_delta_e_limit and garment_tex_min >= garment_texture_sim_min
        state_garment_labs[state] = np.mean(garment_labs, axis=0)

        wrist_p95_max = max(wrist_p95s, default=0.0)
        wrist_area_max = max(wrist_areas, default=0.0)
        wrist_mid_p95_max = max(wrist_mid_p95s, default=0.0)
        wrist_boundary_ok = (
            wrist_p95_max <= wrist_p95_delta_e_limit and wrist_area_max <= wrist_diff_area_ratio_limit
        )
        wrist_mid_ok = wrist_mid_p95_max <= wrist_mid_p95_delta_e_limit
        wrist_ok = wrist_boundary_ok and wrist_mid_ok

        if ref_bbox is not None and ref_emb is not None:
            face_id_min = min(face_cosines) if face_cosines else 0.0
            face_id_mean = float(np.mean(face_cosines)) if face_cosines else 0.0
            face_ok = (
                len(face_cosines) > 0
                and face_miss <= 1
                and face_id_mean >= eff_anchor_mean_thr
                and face_id_min >= eff_anchor_min_thr
            )
            if face_embs:
                mean_emb = np.mean(face_embs, axis=0)
                nrm = float(np.linalg.norm(mean_emb))
                state_mean_embs[state] = mean_emb / nrm if nrm > 1e-6 else mean_emb
        else:
            face_id_min = None
            face_id_mean = None
            face_ok = True

        state_passed = silhouette_ok and garment_ok and wrist_ok and face_ok
        per_state[state] = {
            "passed": state_passed,
            "silhouette_boundary_iou": round(sil_boundary_iou, 4),
            "silhouette_min_iou": round(sil_min_iou, 4),
            "silhouette_ok": silhouette_ok,
            "garment_delta_e_max": round(garment_de_max, 3),
            "garment_texture_sim_min": round(garment_tex_min, 4),
            "garment_ok": garment_ok,
            "wrist_p95_delta_e_max": round(wrist_p95_max, 3),
            "wrist_diff_area_ratio_max": round(wrist_area_max, 4),
            "wrist_mid_p95_delta_e_max": round(wrist_mid_p95_max, 3),
            "wrist_boundary_ok": wrist_boundary_ok,
            "wrist_mid_ok": wrist_mid_ok,
            "wrist_ok": wrist_ok,
            "face_backend": face_backend,
            "face_detected": ref_bbox is not None,
            "face_miss": face_miss,
            "face_id_cosine_min": round(face_id_min, 4) if face_id_min is not None else None,
            "face_id_cosine_mean": round(face_id_mean, 4) if face_id_mean is not None else None,
            "face_ok": face_ok,
            "per_frame_face": per_frame_face,
        }

    # Cross-clip pairwise comparison across all clips
    state_names = list(clips_frames.keys())
    cross_face_min: float | None = None
    cross_garment_de_max = 0.0
    cross_sil_iou_min = 1.0
    for i in range(len(state_names)):
        for j in range(i + 1, len(state_names)):
            sa, sb = state_names[i], state_names[j]
            if sa in state_mean_embs and sb in state_mean_embs:
                sim = cosine_similarity(state_mean_embs[sa], state_mean_embs[sb])
                cross_face_min = sim if cross_face_min is None else min(cross_face_min, sim)
            de = float(np.linalg.norm(state_garment_labs[sa] - state_garment_labs[sb]))
            if de > cross_garment_de_max:
                cross_garment_de_max = de
            if ref_has_fg and sa in state_boundary_masks and sb in state_boundary_masks:
                iou = _mask_iou(state_boundary_masks[sa], state_boundary_masks[sb])
                if iou < cross_sil_iou_min:
                    cross_sil_iou_min = iou

    cross_face_ok = cross_face_min is None or cross_face_min >= eff_cross_thr
    cross_garment_ok = cross_garment_de_max <= garment_delta_e_limit
    cross_sil_ok = cross_sil_iou_min >= silhouette_boundary_iou_min
    cross_ok = cross_face_ok and cross_garment_ok and cross_sil_ok
    all_passed = cross_ok and all(v["passed"] for v in per_state.values())

    return {
        "gate": "cross_clip_appearance",
        "passed": all_passed,
        "face_backend": face_backend,
        "face_id_cross_clip_threshold": eff_cross_thr,
        "face_id_anchor_mean_threshold": eff_anchor_mean_thr,
        "face_id_anchor_min_threshold": eff_anchor_min_thr,
        "ref_bbox": list(ref_bbox) if ref_bbox is not None else None,
        "cross_clip": {
            "passed": cross_ok,
            "min_pairwise_face_cosine": round(cross_face_min, 4) if cross_face_min is not None else None,
            "max_pairwise_garment_delta_e": round(cross_garment_de_max, 3),
            "min_pairwise_silhouette_iou": round(cross_sil_iou_min, 4),
            "face_ok": cross_face_ok,
            "garment_ok": cross_garment_ok,
            "silhouette_ok": cross_sil_ok,
        },
        "states": per_state,
    }


# =============================================================================
# Hard Gate 4: Endpoint Pose Return (shoulder / head / hand return to anchor)
# =============================================================================
def _shoulder_top_y(mask: np.ndarray, y1: int, y2: int) -> float | None:
    """Estimate shoulder line height from left/right outer shoulder bands (excluding center head/neck)."""
    h, w = mask.shape[:2]
    band = mask[y1:y2, :]
    if not band.any():
        return None
    lx1, lx2 = int(w * 0.12), int(w * 0.40)
    rx1, rx2 = int(w * 0.60), int(w * 0.88)
    outer = np.concatenate([band[:, lx1:lx2], band[:, rx1:rx2]], axis=1)
    has_fg = outer.any(axis=0)
    if int(has_fg.sum()) < 6:
        has_fg = band.any(axis=0)
        if int(has_fg.sum()) < 6:
            return None
        top_ys = np.argmax(band[:, has_fg], axis=0) + y1
        return float(np.median(top_ys))
    top_ys = np.argmax(outer[:, has_fg], axis=0) + y1
    return float(np.median(top_ys))


def check_pose_return_gate(
    frames: list[np.ndarray],
    anchor_ref: np.ndarray,
    *,
    allow_heuristic_face: bool = False,
    face_id_model_root: str | Path | None = None,
    analyzer: Any | None = None,
    boundary_ssim_min: float = POSE_RETURN_BOUNDARY_SSIM_MIN,
    head_center_shift_pct_limit: float = POSE_HEAD_CENTER_SHIFT_PCT_LIMIT,
    head_scale_diff_pct_limit: float = POSE_HEAD_SCALE_DIFF_PCT_LIMIT,
    shoulder_shift_pct_limit: float = POSE_SHOULDER_SHIFT_PCT_LIMIT,
    shoulder_iou_min: float = POSE_SHOULDER_IOU_MIN,
    hand_zone_iou_min: float = POSE_HAND_ZONE_IOU_MIN,
    hand_zone_mad_limit: float = POSE_HAND_ZONE_MAD_LIMIT,
) -> dict[str, Any]:
    """Gate 4: Verify head position, shoulder line, and hand position naturally return to anchor."""
    n = len(frames)
    if n < 4:
        raise InputError("Gate 4 (pose_return) requires at least 4 frames")
    if anchor_ref.shape[:2] != frames[0].shape[:2]:
        anchor_ref = cv2.resize(
            anchor_ref,
            (frames[0].shape[1], frames[0].shape[0]),
            interpolation=cv2.INTER_LANCZOS4,
        )

    h, w = anchor_ref.shape[:2]
    head_ssim = float(ssim_rgb(frames[1], anchor_ref))
    tail_ssim = float(ssim_rgb(frames[-2], anchor_ref))
    boundary_ssim_ok = head_ssim >= boundary_ssim_min and tail_ssim >= boundary_ssim_min

    # Evaluate near-endpoint return frames (excluding hard-locked f[0] / f[-1])
    check_indices = sorted({i for i in (1, 2, n - 3, n - 2) if 0 < i < n - 1})

    # Head position check
    face_analyzer = analyzer
    if not allow_heuristic_face and face_analyzer is None:
        face_analyzer = get_face_analyzer(model_root=face_id_model_root)

    if not allow_heuristic_face:
        ref_det = analyze_primary_face(anchor_ref, analyzer=face_analyzer)
        ref_face = ref_det.bbox if ref_det is not None else None
    else:
        ref_face = _detect_face_bbox(anchor_ref)

    max_head_shift_pct = 0.0
    max_head_scale_pct = 0.0
    head_miss = 0
    if ref_face is not None:
        rcx = 0.5 * (ref_face[0] + ref_face[2])
        rcy = 0.5 * (ref_face[1] + ref_face[3])
        rw = max(1.0, float(ref_face[2] - ref_face[0]))
        rh = max(1.0, float(ref_face[3] - ref_face[1]))
        for idx in check_indices:
            if not allow_heuristic_face:
                det = analyze_primary_face(frames[idx], analyzer=face_analyzer)
                fbox = det.bbox if det is not None else None
            else:
                fbox = _detect_face_bbox(frames[idx])
            if fbox is None:
                head_miss += 1
                continue
            fcx = 0.5 * (fbox[0] + fbox[2])
            fcy = 0.5 * (fbox[1] + fbox[3])
            fw = max(1.0, float(fbox[2] - fbox[0]))
            fh = max(1.0, float(fbox[3] - fbox[1]))
            shift_pct = float(np.hypot(fcx - rcx, fcy - rcy)) / max(1.0, float(min(w, h))) * 100.0
            scale_pct = abs(0.5 * (fw / rw + fh / rh) - 1.0) * 100.0
            max_head_shift_pct = max(max_head_shift_pct, shift_pct)
            max_head_scale_pct = max(max_head_scale_pct, scale_pct)
        head_ok = (
            head_miss == 0
            and max_head_shift_pct <= head_center_shift_pct_limit
            and max_head_scale_pct <= head_scale_diff_pct_limit
        )
    else:
        head_ok = True

    # Shoulder line & hand zone return checks
    ref_lab = _bgr_to_cie_lab(anchor_ref)
    ref_bg_lab = _bg_region_mean_lab(ref_lab)
    ref_mask = _foreground_mask(anchor_ref, ref_bg_lab)
    ref_has_fg = bool(ref_mask.any())

    if ref_face is not None:
        fh = max(1, ref_face[3] - ref_face[1])
        sh_y1 = min(h - 8, max(0, int(round(ref_face[3] - fh * 0.10))))
        sh_y2 = min(h, max(sh_y1 + 8, int(round(ref_face[3] + fh * 0.75))))
    else:
        sh_y1, sh_y2 = int(h * 0.22), int(h * 0.50)
    hand_y1, hand_y2 = int(h * 0.48), int(h * 0.92)

    ref_sh_y = _shoulder_top_y(ref_mask, sh_y1, sh_y2) if ref_has_fg else None
    ref_sh_band = ref_mask[sh_y1:sh_y2, :]
    ref_hand_band = ref_mask[hand_y1:hand_y2, :]
    ref_hand_bgr = anchor_ref[hand_y1:hand_y2, :]

    max_sh_shift_pct = 0.0
    min_sh_iou = 1.0
    min_hand_iou = 1.0
    max_hand_mad = 0.0

    for idx in check_indices:
        cur_mask = _foreground_mask(frames[idx], ref_bg_lab)
        if ref_has_fg:
            cur_sh_y = _shoulder_top_y(cur_mask, sh_y1, sh_y2)
            if ref_sh_y is not None and cur_sh_y is not None:
                sh_shift_pct = abs(cur_sh_y - ref_sh_y) / max(1.0, float(h)) * 100.0
                max_sh_shift_pct = max(max_sh_shift_pct, sh_shift_pct)
            min_sh_iou = min(min_sh_iou, _mask_iou(cur_mask[sh_y1:sh_y2, :], ref_sh_band))
            min_hand_iou = min(min_hand_iou, _mask_iou(cur_mask[hand_y1:hand_y2, :], ref_hand_band))
        max_hand_mad = max(max_hand_mad, float(mad_rgb(frames[idx][hand_y1:hand_y2, :], ref_hand_bgr)))

    shoulder_ok = max_sh_shift_pct <= shoulder_shift_pct_limit and min_sh_iou >= shoulder_iou_min
    hand_ok = min_hand_iou >= hand_zone_iou_min and max_hand_mad <= hand_zone_mad_limit

    passed = boundary_ssim_ok and head_ok and shoulder_ok and hand_ok
    return {
        "gate": "pose_return",
        "passed": passed,
        "checked_frames": check_indices,
        "head_boundary_ssim": round(head_ssim, 6),
        "tail_boundary_ssim": round(tail_ssim, 6),
        "boundary_ssim_ok": boundary_ssim_ok,
        "head_detected": ref_face is not None,
        "head_miss": head_miss,
        "head_center_shift_pct_max": round(max_head_shift_pct, 3),
        "head_scale_diff_pct_max": round(max_head_scale_pct, 3),
        "head_ok": head_ok,
        "shoulder_shift_pct_max": round(max_sh_shift_pct, 3),
        "shoulder_iou_min": round(min_sh_iou, 4),
        "shoulder_ok": shoulder_ok,
        "hand_zone_iou_min": round(min_hand_iou, 4),
        "hand_zone_mad_max": round(max_hand_mad, 4),
        "hand_ok": hand_ok,
    }


# =============================================================================
# Visual Audit Sheet & Mechanical / Lip-Sync Helpers
# =============================================================================
def render_face_audit_sheet(
    anchor: np.ndarray,
    anchor_bbox: tuple[int, int, int, int] | None,
    tiles: list[dict[str, Any]],
    out_path: str | Path,
    *,
    tile_size: int = 256,
    cols: int = 6,
) -> Path:
    """Render a 1:1 face close-up audit sheet with Face-ID and mid-sharpness annotations."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    footer_h = 44
    cell_w = tile_size
    cell_h = tile_size + footer_h
    pad = 8

    all_entries: list[dict[str, Any]] = [
        {"label": "ANCHOR", "frame": anchor, "bbox": anchor_bbox, "is_anchor": True, "ok": True}
    ] + list(tiles)

    n = len(all_entries)
    cols = max(1, min(cols, n))
    rows = (n + cols - 1) // cols
    canvas = np.full(
        (rows * (cell_h + pad) + pad, cols * (cell_w + pad) + pad, 3),
        (18, 20, 24),
        dtype=np.uint8,
    )

    for idx, entry in enumerate(all_entries):
        r, c = divmod(idx, cols)
        y0 = pad + r * (cell_h + pad)
        x0 = pad + c * (cell_w + pad)

        crop = extract_face_square_crop(
            entry["frame"],
            tuple(entry["bbox"]) if entry.get("bbox") else anchor_bbox,
            size=tile_size,
        )
        tile = np.full((cell_h, cell_w, 3), (26, 28, 34), dtype=np.uint8)
        tile[:tile_size, :tile_size] = crop

        is_anchor = bool(entry.get("is_anchor"))
        ok = bool(entry.get("ok", True))
        border_color = (220, 175, 40) if is_anchor else ((46, 196, 80) if ok else (46, 46, 232))
        cv2.rectangle(tile, (0, 0), (cell_w - 1, cell_h - 1), border_color, 3)

        label = str(entry.get("label", ""))
        if is_anchor:
            line1 = f"{label} (1080p anchor)"
            line2 = "ID:1.000  Sharp:100%"
        else:
            sim = entry.get("face_id_cosine")
            sharp = entry.get("sharpness_ratio")
            sim_s = f"{sim:.3f}" if sim is not None else "N/A"
            sharp_s = f"{sharp * 100:.0f}%" if sharp is not None else "-"
            tag = "OK" if ok else "FAIL"
            line1 = f"{label} [{tag}]"
            line2 = f"ID:{sim_s}  Sharp:{sharp_s}"

        cv2.putText(
            tile,
            line1[:34],
            (6, tile_size + 16),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.40,
            (240, 244, 248) if ok or is_anchor else (120, 140, 255),
            1,
            cv2.LINE_AA,
        )
        cv2.putText(
            tile,
            line2[:36],
            (6, tile_size + 34),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.38,
            (190, 200, 210),
            1,
            cv2.LINE_AA,
        )
        canvas[y0 : y0 + cell_h, x0 : x0 + cell_w] = tile

    cv2.imwrite(str(out), canvas)
    return out


def splice_boundaries_are_keyframes(keyframes: list[int], frames: int, segment_count: int) -> bool:
    if frames <= 0 or segment_count <= 0:
        return False
    boundaries = {index * frames for index in range(segment_count)}
    return boundaries.issubset(set(keyframes))


def _find_clip(pack_dir: Path, state: str, prefix: str | None) -> Path:
    candidates = []
    if prefix:
        candidates.append(pack_dir / "clips" / f"{prefix}_{state}.mp4")
    candidates.extend([pack_dir / "clips" / f"{state}.mp4", pack_dir / "clips" / f"{state}.MP4"])
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise InputError(f"missing clip for state {state} under {pack_dir / 'clips'}")


def _codec_checks(info, frames: int, *, width: int = 1080, height: int = 1920) -> dict[str, bool]:
    return {
        "resolution": [info.width, info.height] == [width, height],
        "fps": (info.fps_num, info.fps_den) == (24, 1),
        "frame_count": info.nb_frames == frames,
        "audio_absent": info.audio_streams == 0,
        "codec_h264": info.codec == "h264",
        "profile_high": info.profile.lower().startswith("high"),
        "pix_fmt_yuv420p": info.pix_fmt == "yuv420p",
        "color_bt709": info.color_space == "bt709",
        "no_b_frames": info.has_b_frames == 0,
    }


def _codec_reference(anchor: np.ndarray, qa_dir: Path, *, preset: str = "medium") -> np.ndarray:
    tmp_video = qa_dir / "anchor_codec_ref.mp4"
    try:
        write_frames([anchor, anchor], tmp_video, fps=24, preset=preset)
        reference = read_frames(tmp_video)[0]
    finally:
        if tmp_video.is_file():
            tmp_video.unlink()
    cv2.imwrite(str(qa_dir / "anchor_codec_ref.png"), reference)
    return reference


def _mouth_pixels(frame: np.ndarray, face) -> tuple[float, float]:
    points = np.array([face.landmarks[i] for i in INNER_LIP_IDS], dtype=np.int32)
    hull = cv2.convexHull(points).reshape(-1, 2)
    mask = np.zeros(frame.shape[:2], dtype=np.uint8)
    cv2.fillPoly(mask, [hull], 255)
    selected = mask > 0
    if int(selected.sum()) < 12:
        return 0.0, 0.0
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    saturation = hsv[..., 1][selected]
    value = hsv[..., 2][selected]
    teeth = float(((value > 150) & (saturation < 60)).mean())
    cavity = float((value < 60).mean())
    return teeth, cavity


def lipsync_metrics(frames: list[np.ndarray], state: str) -> dict[str, Any]:
    face_miss = 0
    min_face_h = 10**9
    min_face_w = 10**9
    mar_values: list[float] = []
    yaw_values: list[float] = []
    pitch_values: list[float] = []
    roll_values: list[float] = []
    teeth_values: list[float] = []
    cavity_values: list[float] = []
    mouth_open_frames = 0
    occluded = False

    step = max(1, len(frames) // 16)
    for frame in frames[::step]:
        faces = detect_faces(frame)
        if len(faces) != 1:
            face_miss += 1
            continue
        face = faces[0]
        min_face_h = min(min_face_h, face.height)
        min_face_w = min(min_face_w, face.width)
        mar_values.append(face.mar)
        yaw_values.append(abs(face.yaw))
        pitch_values.append(abs(face.pitch))
        roll_values.append(abs(face.roll))
        teeth, cavity = _mouth_pixels(frame, face)
        teeth_values.append(teeth)
        cavity_values.append(cavity)
        if face.mar > BASE_MAR_HARD_LIMIT or (face.mar > BASE_MAR_LIMIT and teeth > BASE_TEETH_LIMIT):
            mouth_open_frames += 1
        hands = detect_hands(frame)
        if mouth_occluded(face, hands):
            occluded = True

    max_mar = max(mar_values, default=0.0)
    max_teeth = max(teeth_values, default=0.0)
    max_cavity = max(cavity_values, default=0.0)
    max_yaw = max(yaw_values, default=0.0)
    max_pitch = max(pitch_values, default=0.0)
    max_roll = max(roll_values, default=0.0)
    pose_ok = max_yaw <= YAW_LIMIT and max_pitch <= PITCH_LIMIT and max_roll <= ROLL_LIMIT
    face_floor_ok = face_miss == 0 and min_face_h >= 160
    mouth_ok = mouth_open_frames == 0 and not occluded
    ready = face_floor_ok and pose_ok and mouth_ok
    return {
        "state": state,
        "face_miss": face_miss,
        "min_face_w": 0 if min_face_w == 10**9 else min_face_w,
        "min_face_h": 0 if min_face_h == 10**9 else min_face_h,
        "max_mar": round(max_mar, 4),
        "max_teeth_ratio": round(max_teeth, 4),
        "max_cavity_ratio": round(max_cavity, 4),
        "mouth_open_frames": mouth_open_frames,
        "max_abs_yaw": round(max_yaw, 2),
        "pose_ok": pose_ok,
        "face_floor_ok": face_floor_ok,
        "mouth_unoccluded": not occluded,
        "lipsync_ready": ready,
    }


def verify_pack(
    pack_dir: str | Path,
    *,
    anchor_path: str | Path | None = None,
    prefix: str | None = None,
    frames: int = 96,
    width: int = 1080,
    height: int = 1920,
    skip_lipsync_cv: bool = False,
    allow_heuristic_face: bool = False,
    face_id_model_root: str | Path | None = None,
    make_demo: bool = False,
    preset: str = "medium",
) -> dict[str, Any]:
    """Verify a 9-state 1080p I2V avatar pack against mechanical specs and 4 hard quality gates."""
    pack_dir = Path(pack_dir).expanduser().resolve()
    qa_dir = pack_dir / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)
    anchor_path = Path(anchor_path) if anchor_path else pack_dir / "anchors" / "common_anchor.png"
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read common anchor: {anchor_path}")
    anchor_ref = _codec_reference(anchor, qa_dir, preset=preset)

    face_analyzer = None
    if not allow_heuristic_face:
        face_analyzer = get_face_analyzer(model_root=face_id_model_root)

    clips: dict[str, Path] = {}
    decoded_by_state: dict[str, list[np.ndarray]] = {}
    codec_by_state: dict[str, dict[str, bool]] = {}
    info_by_state: dict[str, Any] = {}
    kf_by_state: dict[str, list[int]] = {}
    run_cv = (not skip_lipsync_cv) and is_mediapipe_available()

    for state in STATE_ORDER:
        clip = _find_clip(pack_dir, state, prefix)
        clips[state] = clip
        info = video_info(clip)
        kf = keyframe_indices(clip)
        codec = _codec_checks(info, frames, width=width, height=height)
        codec["first_and_last_keyframe"] = kf == [0, frames - 1]
        decoded = read_frames(clip)
        if not decoded:
            raise InputError(f"clip decoded zero frames: {clip}")
        decoded_by_state[state] = decoded
        codec_by_state[state] = codec
        info_by_state[state] = info
        kf_by_state[state] = kf

    # Gate 3: Cross-clip full-body appearance + read-only ArcFace Face-ID
    gate3_report = check_cross_clip_appearance_gate(
        decoded_by_state,
        anchor_ref,
        allow_heuristic_face=allow_heuristic_face,
        face_id_model_root=face_id_model_root,
        analyzer=face_analyzer,
    )
    ref_bbox = tuple(gate3_report["ref_bbox"]) if gate3_report.get("ref_bbox") else None

    per_state: dict[str, dict[str, Any]] = {}
    failed_states: list[str] = []
    audit_tiles: list[dict[str, Any]] = []

    for state in STATE_ORDER:
        clip = clips[state]
        decoded = decoded_by_state[state]
        codec = codec_by_state[state]
        info = info_by_state[state]
        kf = kf_by_state[state]

        ssim_first = round(ssim_rgb(decoded[0], anchor_ref), 6)
        ssim_last = round(ssim_rgb(decoded[-1], anchor_ref), 6)
        mad_first = round(mad_rgb(decoded[0], anchor_ref), 5)
        mad_last = round(mad_rgb(decoded[-1], anchor_ref), 5)
        seam_ok = (
            ssim_first >= SSIM_THRESHOLD
            and ssim_last >= SSIM_THRESHOLD
            and mad_first <= MAD_THRESHOLD
            and mad_last <= MAD_THRESHOLD
        )

        # Gate 1: Mid-clip sharpness
        gate1 = check_mid_sharpness_gate(decoded, anchor_ref, face_bbox=ref_bbox)
        # Gate 3 (per-state slice)
        gate3_state = gate3_report["states"][state]
        # Gate 4: Endpoint pose return
        gate4 = check_pose_return_gate(
            decoded,
            anchor_ref,
            allow_heuristic_face=allow_heuristic_face,
            face_id_model_root=face_id_model_root,
            analyzer=face_analyzer,
        )

        if run_cv:
            lip = lipsync_metrics(decoded, state)
        else:
            lip = {
                "state": state,
                "skipped": True,
                "pose_ok": True,
                "face_floor_ok": True,
                "mouth_unoccluded": True,
                "mouth_open_frames": 0,
                "max_mar": 0.0,
                "max_teeth_ratio": 0.0,
                "max_cavity_ratio": 0.0,
                "max_abs_yaw": 0.0,
                "lipsync_ready": True,
            }

        passed = (
            all(codec.values())
            and seam_ok
            and bool(gate1["passed"])
            and bool(gate3_state["passed"])
            and bool(gate4["passed"])
            and bool(lip.get("lipsync_ready"))
        )
        if not passed:
            failed_states.append(state)

        worst_idx = int(gate1["worst_frame"])
        audit_tiles.append(
            {
                "label": f"{state}:f{worst_idx}",
                "frame": decoded[worst_idx],
                "bbox": ref_bbox,
                "face_id_cosine": gate3_state.get("face_id_cosine_min"),
                "sharpness_ratio": gate1["min_ratio"],
                "ok": passed,
            }
        )

        per_state[state] = {
            "path": str(clip),
            "sha256": sha256_file(clip),
            "frame_count": info.nb_frames,
            "keyframes": kf,
            "codec": codec,
            "anchor_ssim_first": ssim_first,
            "anchor_ssim_last": ssim_last,
            "anchor_mad_first": mad_first,
            "anchor_mad_last": mad_last,
            "seam_ok": seam_ok,
            "gates": {
                "mid_sharpness": gate1,
                "appearance": gate3_state,
                "pose_return": gate4,
            },
            "lipsync": lip,
            "status": "PASS" if passed else "FAIL",
        }

    # Gate 2: 12-segment lossless splice + +/-12f transition ghosting & residual check
    splice_path = qa_dir / "splice_verify.mp4"
    sequence = [clips[s] for s in SPLICE_SEQUENCE]
    try:
        concat_copy(sequence, splice_path)
        splice_info = video_info(splice_path)
        splice_keyframes = keyframe_indices(splice_path)
        boundary_keyframes_ok = splice_boundaries_are_keyframes(
            splice_keyframes, frames, len(SPLICE_SEQUENCE)
        )
        cut_metrics = []
        for i in range(len(SPLICE_SEQUENCE) - 1):
            sa = SPLICE_SEQUENCE[i]
            sb = SPLICE_SEQUENCE[i + 1]
            g2 = check_transition_ghosting_gate(
                decoded_by_state[sa],
                decoded_by_state[sb],
                anchor_ref,
                window_frames=TRANSITION_WINDOW_FRAMES,
            )
            cut_metrics.append({"from": sa, "to": sb, **g2})

        cut_ssims = [c["cut_ssim"] for c in cut_metrics]
        splice_report: dict[str, Any] = {
            "path": str(splice_path),
            "frame_count": splice_info.nb_frames,
            "expected_frames": len(SPLICE_SEQUENCE) * frames,
            "keyframes": len(splice_keyframes),
            "keyframe_indices": splice_keyframes,
            "boundary_keyframes_ok": boundary_keyframes_ok,
            "cuts": cut_metrics,
            "min_cut_ssim": min(cut_ssims) if cut_ssims else 0.0,
            "max_cut_mad": max((c["cut_mad"] for c in cut_metrics), default=0.0),
            "max_ghost_score": max((c["max_ghost_score"] for c in cut_metrics), default=0.0),
            "lossless_concat_ok": (
                splice_info.nb_frames == len(SPLICE_SEQUENCE) * frames and boundary_keyframes_ok
            ),
            "cut_gate_ok": all(bool(c["passed"]) for c in cut_metrics),
        }
    except Exception as exc:
        splice_report = {"status": "FAIL", "error": str(exc), "lossless_concat_ok": False, "cut_gate_ok": False}

    items = [(state, decoded_by_state[state][frames // 2]) for state in STATE_ORDER]
    sheet_path = contact_sheet(items, qa_dir / "seam_contact_sheet.png")
    face_audit_path = render_face_audit_sheet(
        anchor_ref,
        ref_bbox,
        audit_tiles,
        qa_dir / "face_audit_sheet.png",
    )

    gate1_ok = all(bool(v["gates"]["mid_sharpness"]["passed"]) for v in per_state.values())
    gate2_ok = bool(splice_report.get("cut_gate_ok"))
    gate3_ok = bool(gate3_report["passed"])
    gate4_ok = all(bool(v["gates"]["pose_return"]["passed"]) for v in per_state.values())

    failed_gates: list[str] = []
    if not gate1_ok:
        failed_gates.append("gate1_mid_sharpness")
    if not gate2_ok:
        failed_gates.append("gate2_transition_ghosting")
    if not gate3_ok:
        failed_gates.append("gate3_cross_clip_appearance")
    if not gate4_ok:
        failed_gates.append("gate4_pose_return")

    all_ok = (
        not failed_states
        and not failed_gates
        and bool(splice_report.get("lossless_concat_ok"))
    )
    report: dict[str, Any] = {
        "schema_version": "2.0",
        "status": "PASS" if all_ok else "FAIL",
        "pack_dir": str(pack_dir),
        "anchor": {"path": str(anchor_path), "sha256": sha256_file(anchor_path)},
        "anchor_codec_ref": str(qa_dir / "anchor_codec_ref.png"),
        "media_spec": {
            "width": width,
            "height": height,
            "fps": "24/1",
            "frame_count": frames,
            "codec": "h264",
            "profile": "high",
            "pix_fmt": "yuv420p",
            "color_space": "bt709",
            "has_audio": False,
            "b_frames": 0,
        },
        "hard_gates": {
            "gate1_mid_sharpness": {"passed": gate1_ok, "threshold": MID_SHARPNESS_MIN_RATIO},
            "gate2_transition_ghosting": {
                "passed": gate2_ok,
                "window_frames": TRANSITION_WINDOW_FRAMES,
                "max_ghost_score": splice_report.get("max_ghost_score"),
            },
            "gate3_cross_clip_appearance": {
                "passed": gate3_ok,
                "face_backend": gate3_report["face_backend"],
                "cross_clip": gate3_report["cross_clip"],
            },
            "gate4_pose_return": {"passed": gate4_ok},
        },
        "failed_gates": failed_gates,
        "states": per_state,
        "failed_states": failed_states,
        "splice": splice_report,
        "contact_sheet": str(sheet_path),
        "face_audit_sheet": str(face_audit_path),
        "transition_demo": str(splice_path) if make_demo and splice_path.is_file() else None,
        "summary": {
            "min_anchor_ssim": min(
                min(v["anchor_ssim_first"], v["anchor_ssim_last"]) for v in per_state.values()
            ),
            "min_mid_sharpness_ratio": min(
                v["gates"]["mid_sharpness"]["min_ratio"] for v in per_state.values()
            ),
            "max_transition_ghost_score": splice_report.get("max_ghost_score"),
            "face_id_backend": gate3_report["face_backend"],
            "min_face_id_cosine": min(
                (
                    v["gates"]["appearance"]["face_id_cosine_min"]
                    for v in per_state.values()
                    if v["gates"]["appearance"]["face_id_cosine_min"] is not None
                ),
                default=None,
            ),
            "gate1_mid_sharpness_ok": gate1_ok,
            "gate2_transition_ghosting_ok": gate2_ok,
            "gate3_cross_clip_appearance_ok": gate3_ok,
            "gate4_pose_return_ok": gate4_ok,
            "min_cut_ssim": splice_report.get("min_cut_ssim"),
            "max_cut_mad": splice_report.get("max_cut_mad"),
            "lossless_concat_ok": splice_report.get("lossless_concat_ok"),
            "lipsync_ready": all(v["lipsync"]["lipsync_ready"] for v in per_state.values()),
        },
    }
    (qa_dir / "qa_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return report
