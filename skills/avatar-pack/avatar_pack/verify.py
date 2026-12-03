from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .align import detect_face_bbox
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
SSIM_THRESHOLD = 0.993
MAD_THRESHOLD = 0.45
PRE_OVERWRITE_SSIM_THRESHOLD = 0.90
FACE_ID_COSINE_THRESHOLD = 0.80
HEURISTIC_FACE_ID_COSINE_THRESHOLD = 0.72
FACE_LAB_DELTA_L_LIMIT = 4.5
FACE_HIGHLIGHT_DELTA_L_LIMIT = 4.0
FACE_LAB_DELTA_E_LIMIT = 6.0
FACE_ASPECT_DIFF_PCT_LIMIT = 8.0
BOUNDARY_FACE_SCALE_DIFF_PCT_LIMIT = 4.0
BOUNDARY_FACE_CENTER_SHIFT_PCT_LIMIT = 2.5
BG_LAB_DELTA_L_LIMIT = 4.0
BG_LAB_DELTA_E_LIMIT = 5.0
BG_P95_DELTA_E_LIMIT = 5.5
TORSO_LAB_DELTA_E_LIMIT = 12.0
SILHOUETTE_IOU_BOUNDARY_THRESHOLD = 0.85
SILHOUETTE_IOU_MIN_THRESHOLD = 0.65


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


def _torso_region_mean_lab(cie_lab: np.ndarray) -> np.ndarray:
    h, w = cie_lab.shape[:2]
    y1, y2 = int(h * 0.45), int(h * 0.85)
    x1, x2 = int(w * 0.30), int(w * 0.70)
    patch = cie_lab[max(0, y1) : max(y1 + 1, y2), max(0, x1) : max(x1 + 1, x2)]
    return patch.reshape(-1, 3).mean(axis=0)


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


FACE_EMBEDDING_DIM = 896  # 16 cells * 8 HOG bins (128) + 16*16*3 Lab (768)


def _face_identity_embedding(bgr: np.ndarray, bbox: tuple[int, int, int, int]) -> np.ndarray:
    """Lightweight deterministic face identity descriptor (HOG + normalized Lab appearance).

    Requires zero external model downloads; combines spatial gradient orientation
    histograms (structure/features) with zero-mean Lab appearance cues.
    """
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


def _face_skin_lab_stats(
    bgr: np.ndarray, bbox: tuple[int, int, int, int]
) -> tuple[np.ndarray, float]:
    """Return (mean CIE Lab, p90 L highlight) inside the central face skin ROI."""
    h, w = bgr.shape[:2]
    x1, y1, x2, y2 = bbox
    bw = max(4, x2 - x1)
    bh = max(4, y2 - y1)
    ix1 = max(0, int(round(x1 + bw * 0.18)))
    ix2 = min(w, int(round(x2 - bw * 0.18)))
    iy1 = max(0, int(round(y1 + bh * 0.20)))
    iy2 = min(h, int(round(y2 - bh * 0.15)))
    crop = bgr[iy1:iy2, ix1:ix2]
    if crop.size == 0:
        return np.zeros((3,), dtype=np.float32), 0.0
    lab = _bgr_to_cie_lab(crop)
    return lab.mean(axis=(0, 1)), float(np.percentile(lab[..., 0], 90))


def _bg_pixel_p95_delta_e(
    frame_lab: np.ndarray,
    ref_lab: np.ndarray,
    joint_bg_mask: np.ndarray,
) -> float:
    """95th-percentile per-pixel CIELAB Delta-E over static background pixels."""
    if int(joint_bg_mask.sum()) >= 64:
        diff = np.linalg.norm(frame_lab[joint_bg_mask] - ref_lab[joint_bg_mask], axis=-1)
        return float(np.percentile(diff, 95))
    h, w = frame_lab.shape[:2]
    bh, bw = max(8, h // 6), max(8, w // 6)
    patches = [
        np.linalg.norm(frame_lab[:bh, :bw] - ref_lab[:bh, :bw], axis=-1).ravel(),
        np.linalg.norm(frame_lab[:bh, w - bw :] - ref_lab[:bh, w - bw :], axis=-1).ravel(),
    ]
    return float(np.percentile(np.concatenate(patches, axis=0), 95))


def _dense_sample_indices(n: int, *, include_endpoints: bool = False) -> list[int]:
    """Dense interior + boundary sampling (covers head, middle, and tail)."""
    step = max(1, n // 12)
    indices = set(range(1, max(2, n - 1), step))
    indices.update({1, n // 4, n // 2, (3 * n) // 4, max(1, n - 2)})
    if include_endpoints:
        indices.update({0, n - 1})
    return sorted(i for i in indices if 0 <= i < n)


def consistency_metrics(
    frames: list[np.ndarray],
    anchor_ref: np.ndarray,
    *,
    allow_heuristic_face: bool = False,
    face_id_model_root: str | Path | None = None,
    sample_indices: list[int] | None = None,
    pre_overwrite_ssim_threshold: float = PRE_OVERWRITE_SSIM_THRESHOLD,
    face_id_cosine_threshold: float | None = None,
    face_lab_delta_l_limit: float = FACE_LAB_DELTA_L_LIMIT,
    face_highlight_delta_l_limit: float = FACE_HIGHLIGHT_DELTA_L_LIMIT,
    face_lab_delta_e_limit: float = FACE_LAB_DELTA_E_LIMIT,
    face_aspect_diff_pct_limit: float = FACE_ASPECT_DIFF_PCT_LIMIT,
    boundary_scale_diff_pct_limit: float = BOUNDARY_FACE_SCALE_DIFF_PCT_LIMIT,
    boundary_center_shift_pct_limit: float = BOUNDARY_FACE_CENTER_SHIFT_PCT_LIMIT,
    bg_delta_l_limit: float = BG_LAB_DELTA_L_LIMIT,
    bg_delta_e_limit: float = BG_LAB_DELTA_E_LIMIT,
    bg_p95_delta_e_limit: float = BG_P95_DELTA_E_LIMIT,
    torso_delta_e_limit: float = TORSO_LAB_DELTA_E_LIMIT,
    silhouette_iou_boundary_threshold: float = SILHOUETTE_IOU_BOUNDARY_THRESHOLD,
    silhouette_iou_min_threshold: float = SILHOUETTE_IOU_MIN_THRESHOLD,
    analyzer: Any | None = None,
) -> dict[str, Any]:
    """Anti-cheat character consistency gate across boundary and dense interior frames.

    Checks:
    1. Pre-overwrite boundary frames (f[1], f[-2]) vs anchor SSIM.
    2. Real Face-ID (InsightFace ArcFace by default; never silently degrades when weights
       are missing unless allow_heuristic_face=True) + face geometry/aspect ratio drift.
    3. Per-frame face skin/exposure drift (mean dL, p90 highlight dL, mean dE).
    4. Per-frame background luminance, color, and p95 spatial gradient drift + torso dE.
    5. Foreground silhouette IoU at boundaries and interior frames.
    """
    n = len(frames)
    if n < 3:
        raise InputError("consistency check requires at least 3 frames")
    if anchor_ref.shape[:2] != frames[0].shape[:2]:
        anchor_ref = cv2.resize(
            anchor_ref,
            (frames[0].shape[1], frames[0].shape[0]),
            interpolation=cv2.INTER_LANCZOS4,
        )

    # Strictly enforce real Face-ID model availability unless caller explicitly opts in to heuristic fallback
    face_analyzer = analyzer
    if not allow_heuristic_face:
        if face_analyzer is None:
            face_analyzer = get_face_analyzer(model_root=face_id_model_root)
        face_backend = "insightface_arcface"
        effective_face_threshold = (
            FACE_ID_COSINE_THRESHOLD
            if face_id_cosine_threshold is None
            else float(face_id_cosine_threshold)
        )
    else:
        face_backend = "heuristic_hog_lab"
        effective_face_threshold = (
            HEURISTIC_FACE_ID_COSINE_THRESHOLD
            if face_id_cosine_threshold is None
            else float(face_id_cosine_threshold)
        )

    h, w = anchor_ref.shape[:2]
    pre_ssim_head = round(ssim_rgb(frames[1], anchor_ref), 6)
    pre_ssim_tail = round(ssim_rgb(frames[-2], anchor_ref), 6)
    pre_overwrite_ok = (
        pre_ssim_head >= pre_overwrite_ssim_threshold
        and pre_ssim_tail >= pre_overwrite_ssim_threshold
    )

    indices = (
        sorted({i for i in sample_indices if 0 <= i < n})
        if sample_indices is not None
        else _dense_sample_indices(n)
    )
    if not indices:
        indices = _dense_sample_indices(n)

    ref_lab = _bgr_to_cie_lab(anchor_ref)
    ref_bg_lab = _bg_region_mean_lab(ref_lab)
    ref_torso_lab = _torso_region_mean_lab(ref_lab)
    ref_mask = _foreground_mask(anchor_ref, ref_bg_lab)
    ref_has_foreground = bool(ref_mask.any())

    bg_deltas_l: list[float] = []
    bg_deltas_e: list[float] = []
    bg_p95_deltas_e: list[float] = []
    torso_deltas: list[float] = []
    ious: dict[int, float] = {}
    per_frame_bg: dict[int, tuple[float, float, float]] = {}

    for idx in indices:
        frame = frames[idx]
        f_lab = _bgr_to_cie_lab(frame)
        cur_bg_lab = _bg_region_mean_lab(f_lab)
        bdl = abs(float(cur_bg_lab[0] - ref_bg_lab[0]))
        bde = float(np.linalg.norm(cur_bg_lab - ref_bg_lab))
        cur_mask = _foreground_mask(frame, ref_bg_lab)
        joint_bg = (~ref_mask) & (~cur_mask)
        bp95 = _bg_pixel_p95_delta_e(f_lab, ref_lab, joint_bg)
        bg_deltas_l.append(bdl)
        bg_deltas_e.append(bde)
        bg_p95_deltas_e.append(bp95)
        per_frame_bg[idx] = (bdl, bde, bp95)
        torso_deltas.append(float(np.linalg.norm(_torso_region_mean_lab(f_lab) - ref_torso_lab)))
        if ref_has_foreground:
            ious[idx] = _mask_iou(cur_mask, ref_mask)
        else:
            ious[idx] = 1.0

    bg_delta_l_max = round(max(bg_deltas_l, default=0.0), 3)
    bg_delta_e_max = round(max(bg_deltas_e, default=0.0), 3)
    bg_p95_delta_e_max = round(max(bg_p95_deltas_e, default=0.0), 3)
    torso_delta_e_max = round(max(torso_deltas, default=0.0), 3)
    bg_ok = (
        bg_delta_l_max <= bg_delta_l_limit
        and bg_delta_e_max <= bg_delta_e_limit
        and bg_p95_delta_e_max <= bg_p95_delta_e_limit
    )
    color_ok = bg_ok and torso_delta_e_max <= torso_delta_e_limit

    boundary_iou_keys = [k for k in (1, n - 2) if k in ious]
    if not boundary_iou_keys:
        boundary_iou_keys = [indices[0], indices[-1]]
    silhouette_iou_boundary = round(min(ious[k] for k in boundary_iou_keys), 4)
    silhouette_iou_min = round(min(ious.values()), 4)
    silhouette_ok = (
        silhouette_iou_boundary >= silhouette_iou_boundary_threshold
        and silhouette_iou_min >= silhouette_iou_min_threshold
    )

    if not allow_heuristic_face:
        ref_det = analyze_primary_face(anchor_ref, analyzer=face_analyzer)
        ref_face = ref_det.bbox if ref_det is not None else None
        ref_emb = ref_det.embedding if ref_det is not None else None
    else:
        ref_face = detect_face_bbox(anchor_ref)
        ref_emb = _face_identity_embedding(anchor_ref, ref_face) if ref_face is not None else None

    per_frame_records: list[dict[str, Any]] = []
    if ref_face is not None and ref_emb is not None:
        rcx = (ref_face[0] + ref_face[2]) / 2.0
        rcy = (ref_face[1] + ref_face[3]) / 2.0
        rw = max(1.0, float(ref_face[2] - ref_face[0]))
        rh = max(1.0, float(ref_face[3] - ref_face[1]))
        ref_aspect = rw / rh
        ref_face_lab, ref_face_p90_l = _face_skin_lab_stats(anchor_ref, ref_face)

        cosines: list[float] = []
        face_dls: list[float] = []
        face_p90_dls: list[float] = []
        face_des: list[float] = []
        aspect_diffs: list[float] = []
        boundary_scale_diffs: list[float] = []
        boundary_center_shifts: list[float] = []
        all_scale_diffs: list[float] = []
        all_center_shifts: list[float] = []
        face_miss = 0

        for idx in indices:
            bdl, bde, bp95 = per_frame_bg[idx]
            if not allow_heuristic_face:
                det = analyze_primary_face(frames[idx], analyzer=face_analyzer)
                fbox = det.bbox if det is not None else None
                emb = det.embedding if det is not None else None
            else:
                fbox = detect_face_bbox(frames[idx])
                emb = _face_identity_embedding(frames[idx], fbox) if fbox is not None else None

            if fbox is None or emb is None:
                face_miss += 1
                per_frame_records.append(
                    {
                        "frame": idx,
                        "bbox": None,
                        "face_id_cosine": None,
                        "face_lab_delta_l": None,
                        "face_highlight_delta_l": None,
                        "face_lab_delta_e": None,
                        "face_aspect_diff_pct": None,
                        "bg_lab_delta_l": round(bdl, 3),
                        "bg_lab_delta_e": round(bde, 3),
                        "bg_p95_delta_e": round(bp95, 3),
                        "frame_ok": False,
                    }
                )
                continue

            sim = cosine_similarity(ref_emb, emb)
            cosines.append(sim)
            fcx = (fbox[0] + fbox[2]) / 2.0
            fcy = (fbox[1] + fbox[3]) / 2.0
            fw = max(1.0, float(fbox[2] - fbox[0]))
            fh = max(1.0, float(fbox[3] - fbox[1]))
            scale_diff = abs(0.5 * (fw / rw + fh / rh) - 1.0) * 100.0
            center_shift = float(np.hypot(fcx - rcx, fcy - rcy)) / max(1.0, float(min(w, h))) * 100.0
            aspect_diff = ((fw / fh) / ref_aspect - 1.0) * 100.0
            all_scale_diffs.append(scale_diff)
            all_center_shifts.append(center_shift)
            aspect_diffs.append(abs(aspect_diff))
            if idx in (1, n - 2):
                boundary_scale_diffs.append(scale_diff)
                boundary_center_shifts.append(center_shift)

            f_lab, f_p90_l = _face_skin_lab_stats(frames[idx], fbox)
            fdl_signed = float(f_lab[0] - ref_face_lab[0])
            fp90_signed = float(f_p90_l - ref_face_p90_l)
            fde = float(np.linalg.norm(f_lab - ref_face_lab))
            face_dls.append(abs(fdl_signed))
            face_p90_dls.append(abs(fp90_signed))
            face_des.append(fde)

            frame_ok = (
                sim >= effective_face_threshold
                and abs(fdl_signed) <= face_lab_delta_l_limit
                and abs(fp90_signed) <= face_highlight_delta_l_limit
                and fde <= face_lab_delta_e_limit
                and abs(aspect_diff) <= face_aspect_diff_pct_limit
                and bdl <= bg_delta_l_limit
                and bde <= bg_delta_e_limit
                and bp95 <= bg_p95_delta_e_limit
            )
            per_frame_records.append(
                {
                    "frame": idx,
                    "bbox": list(fbox),
                    "face_id_cosine": round(sim, 4),
                    "face_lab_delta_l": round(fdl_signed, 3),
                    "face_highlight_delta_l": round(fp90_signed, 3),
                    "face_lab_delta_e": round(fde, 3),
                    "face_aspect_diff_pct": round(aspect_diff, 3),
                    "bg_lab_delta_l": round(bdl, 3),
                    "bg_lab_delta_e": round(bde, 3),
                    "bg_p95_delta_e": round(bp95, 3),
                    "frame_ok": frame_ok,
                }
            )

        face_id_min = round(min(cosines), 4) if cosines else 0.0
        face_id_mean = round(float(np.mean(cosines)), 4) if cosines else 0.0
        face_dl_max = round(max(face_dls, default=0.0), 3)
        face_p90_dl_max = round(max(face_p90_dls, default=0.0), 3)
        face_de_max = round(max(face_des, default=0.0), 3)
        face_aspect_max = round(max(aspect_diffs, default=0.0), 3)
        max_b_scale = round(max(boundary_scale_diffs, default=0.0), 3)
        max_b_shift = round(max(boundary_center_shifts, default=0.0), 3)
        max_all_scale = round(max(all_scale_diffs, default=0.0), 3)
        max_all_shift = round(max(all_center_shifts, default=0.0), 3)

        face_exposure_ok = (
            face_dl_max <= face_lab_delta_l_limit
            and face_p90_dl_max <= face_highlight_delta_l_limit
            and face_de_max <= face_lab_delta_e_limit
        )
        face_geometry_ok = (
            face_aspect_max <= face_aspect_diff_pct_limit
            and max_b_scale <= boundary_scale_diff_pct_limit
            and max_b_shift <= boundary_center_shift_pct_limit
        )
        face_ok = (
            len(cosines) > 0
            and face_miss <= 1
            and face_id_min >= effective_face_threshold
            and face_exposure_ok
            and face_geometry_ok
        )
        face_report: dict[str, Any] = {
            "backend": face_backend,
            "face_id_cosine_threshold": effective_face_threshold,
            "face_detected": True,
            "ref_bbox": list(ref_face),
            "sampled_frames": indices,
            "face_miss": face_miss,
            "face_id_cosine_min": face_id_min,
            "face_id_cosine_mean": face_id_mean,
            "face_lab_delta_l_max": face_dl_max,
            "face_highlight_delta_l_max": face_p90_dl_max,
            "face_lab_delta_e_max": face_de_max,
            "face_aspect_diff_pct_max": face_aspect_max,
            "boundary_face_scale_diff_pct": max_b_scale,
            "boundary_face_center_shift_pct": max_b_shift,
            "max_face_scale_diff_pct": max_all_scale,
            "max_face_center_shift_pct": max_all_shift,
            "face_exposure_ok": face_exposure_ok,
            "face_geometry_ok": face_geometry_ok,
            "face_ok": face_ok,
        }
    else:
        for idx in indices:
            bdl, bde, bp95 = per_frame_bg[idx]
            per_frame_records.append(
                {
                    "frame": idx,
                    "bbox": None,
                    "face_id_cosine": None,
                    "face_lab_delta_l": None,
                    "face_highlight_delta_l": None,
                    "face_lab_delta_e": None,
                    "face_aspect_diff_pct": None,
                    "bg_lab_delta_l": round(bdl, 3),
                    "bg_lab_delta_e": round(bde, 3),
                    "bg_p95_delta_e": round(bp95, 3),
                    "frame_ok": (
                        bdl <= bg_delta_l_limit
                        and bde <= bg_delta_e_limit
                        and bp95 <= bg_p95_delta_e_limit
                    ),
                }
            )
        face_report = {
            "backend": face_backend,
            "face_id_cosine_threshold": effective_face_threshold,
            "face_detected": False,
            "ref_bbox": None,
            "sampled_frames": indices,
            "face_miss": 0,
            "face_id_cosine_min": None,
            "face_id_cosine_mean": None,
            "face_lab_delta_l_max": 0.0,
            "face_highlight_delta_l_max": 0.0,
            "face_lab_delta_e_max": 0.0,
            "face_aspect_diff_pct_max": 0.0,
            "boundary_face_scale_diff_pct": 0.0,
            "boundary_face_center_shift_pct": 0.0,
            "max_face_scale_diff_pct": 0.0,
            "max_face_center_shift_pct": 0.0,
            "face_exposure_ok": True,
            "face_geometry_ok": True,
            "face_ok": True,
        }

    consistency_ok = pre_overwrite_ok and color_ok and silhouette_ok and bool(face_report["face_ok"])
    return {
        "pre_overwrite_ssim_head": pre_ssim_head,
        "pre_overwrite_ssim_tail": pre_ssim_tail,
        "pre_overwrite_ok": pre_overwrite_ok,
        "bg_lab_delta_l_max": bg_delta_l_max,
        "bg_lab_delta_e_max": bg_delta_e_max,
        "bg_p95_delta_e_max": bg_p95_delta_e_max,
        "bg_ok": bg_ok,
        "torso_lab_delta_e_max": torso_delta_e_max,
        "color_ok": color_ok,
        "silhouette_iou_boundary": silhouette_iou_boundary,
        "silhouette_iou_min": silhouette_iou_min,
        "silhouette_ok": silhouette_ok,
        "face": face_report,
        "per_frame": per_frame_records,
        "consistency_ok": consistency_ok,
    }


def render_face_audit_sheet(
    anchor: np.ndarray,
    anchor_bbox: tuple[int, int, int, int] | None,
    tiles: list[dict[str, Any]],
    out_path: str | Path,
    *,
    tile_size: int = 256,
    cols: int = 6,
) -> Path:
    """Render a 1:1 face close-up audit contact sheet with per-frame ID/dL/dE/BG overlays."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    footer_h = 44
    cell_w = tile_size
    cell_h = tile_size + footer_h
    pad = 8

    all_entries: list[dict[str, Any]] = [
        {
            "label": "ANCHOR",
            "frame": anchor,
            "bbox": anchor_bbox,
            "is_anchor": True,
            "ok": True,
        }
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
            line1 = f"{label} (canonical ref)"
            line2 = "ID:1.000  dL:0.0  dE:0.0"
        else:
            sim = entry.get("face_id_cosine")
            ar = entry.get("face_aspect_diff_pct")
            dl = entry.get("face_lab_delta_l")
            p90 = entry.get("face_highlight_delta_l")
            de = entry.get("face_lab_delta_e")
            bg = entry.get("bg_p95_delta_e")
            sim_s = f"{sim:.3f}" if sim is not None else "MISS"
            ar_s = f"{ar:+.1f}%" if ar is not None else "-"
            dl_s = f"{dl:+.1f}" if dl is not None else "-"
            p90_s = f"{p90:+.1f}" if p90 is not None else "-"
            de_s = f"{de:.1f}" if de is not None else "-"
            bg_s = f"{bg:.1f}" if bg is not None else "-"
            tag = "OK" if ok else "FAIL"
            line1 = f"{label} [{tag}] ID:{sim_s} AR:{ar_s}"
            line2 = f"dL:{dl_s} p90:{p90_s} dE:{de_s} BG:{bg_s}"

        cv2.putText(
            tile,
            line1[:34],
            (6, tile_size + 16),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.39,
            (240, 244, 248) if ok or is_anchor else (120, 140, 255),
            1,
            cv2.LINE_AA,
        )
        cv2.putText(
            tile,
            line2[:36],
            (6, tile_size + 34),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.37,
            (190, 200, 210),
            1,
            cv2.LINE_AA,
        )
        canvas[y0 : y0 + cell_h, x0 : x0 + cell_w] = tile

    cv2.imwrite(str(out), canvas)
    return out


def audit_video_consistency(
    video_path: str | Path,
    anchor_path: str | Path | None,
    audit_sheet_out: str | Path,
    *,
    sample_indices: list[int] | None = None,
    allow_heuristic_face: bool = False,
    face_id_model_root: str | Path | None = None,
) -> dict[str, Any]:
    """Run real Face-ID + exposure/BG consistency gate on any video and write 1:1 audit sheet."""
    frames = read_frames(video_path)
    if len(frames) < 3:
        raise InputError(f"video has fewer than 3 frames: {video_path}")
    if anchor_path is not None:
        anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
        if anchor is None:
            raise InputError(f"cannot read anchor: {anchor_path}")
    else:
        anchor = frames[0].copy()

    indices = (
        sorted({i for i in sample_indices if 0 <= i < len(frames)})
        if sample_indices is not None
        else _dense_sample_indices(len(frames), include_endpoints=True)
    )
    cons = consistency_metrics(
        frames,
        anchor,
        allow_heuristic_face=allow_heuristic_face,
        face_id_model_root=face_id_model_root,
        sample_indices=indices,
    )
    ref_bbox = cons["face"].get("ref_bbox")
    tiles = []
    for rec in cons["per_frame"]:
        fidx = int(rec["frame"])
        tiles.append(
            {
                "label": f"f{fidx}",
                "frame": frames[fidx],
                "bbox": rec.get("bbox"),
                "face_id_cosine": rec.get("face_id_cosine"),
                "face_lab_delta_l": rec.get("face_lab_delta_l"),
                "face_highlight_delta_l": rec.get("face_highlight_delta_l"),
                "face_lab_delta_e": rec.get("face_lab_delta_e"),
                "face_aspect_diff_pct": rec.get("face_aspect_diff_pct"),
                "bg_p95_delta_e": rec.get("bg_p95_delta_e"),
                "ok": bool(rec.get("frame_ok")),
            }
        )
    sheet = render_face_audit_sheet(
        anchor,
        tuple(ref_bbox) if ref_bbox else None,
        tiles,
        audit_sheet_out,
    )
    return {
        "status": "PASS" if cons["consistency_ok"] else "FAIL",
        "video": str(Path(video_path).resolve()),
        "anchor": str(Path(anchor_path).resolve()) if anchor_path else "frame_0",
        "frame_count": len(frames),
        "face_audit_sheet": str(sheet.resolve()),
        "consistency": cons,
    }


def splice_boundaries_are_keyframes(
    keyframes: list[int], frames: int, segment_count: int
) -> bool:
    """True when every concatenated segment starts on a keyframe.

    ffmpeg versions differ on whether an already-keyframed final source frame is
    re-marked after `-c copy` concat. The lossless-concat invariant is that each
    segment boundary is seekable, not a fixed number of keyframes per segment.
    """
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
    skip_consistency: bool = False,
    allow_heuristic_face: bool = False,
    face_id_model_root: str | Path | None = None,
    make_demo: bool = False,
    preset: str = "medium",
) -> dict[str, Any]:
    pack_dir = Path(pack_dir).expanduser().resolve()
    qa_dir = pack_dir / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)
    anchor_path = Path(anchor_path) if anchor_path else pack_dir / "anchors" / "common_anchor.png"
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read common anchor: {anchor_path}")
    anchor_ref = _codec_reference(anchor, qa_dir, preset=preset)

    face_analyzer = None
    if not skip_consistency and not allow_heuristic_face:
        face_analyzer = get_face_analyzer(model_root=face_id_model_root)

    clips: dict[str, Path] = {}
    per_state: dict[str, dict[str, Any]] = {}
    failed_states: list[str] = []
    audit_tiles: list[dict[str, Any]] = []
    anchor_ref_bbox: tuple[int, int, int, int] | None = None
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
        if skip_consistency:
            consistency = {"skipped": True, "consistency_ok": True}
            mid_idx = len(decoded) // 2
            audit_tiles.append(
                {
                    "label": f"{state}:f{mid_idx}",
                    "frame": decoded[mid_idx],
                    "bbox": None,
                    "ok": True,
                }
            )
        else:
            consistency = consistency_metrics(
                decoded,
                anchor_ref,
                allow_heuristic_face=allow_heuristic_face,
                face_id_model_root=face_id_model_root,
                analyzer=face_analyzer,
            )
            if anchor_ref_bbox is None and consistency["face"].get("ref_bbox"):
                anchor_ref_bbox = tuple(consistency["face"]["ref_bbox"])
            pf = consistency.get("per_frame", [])
            if pf:
                # Pick head, worst/mid, and tail sampled frames for 1:1 visual audit
                pick_indices = [0, len(pf) // 2, len(pf) - 1]
                # Also include worst ArcFace frame if different from mid
                scored = [
                    (i, rec["face_id_cosine"])
                    for i, rec in enumerate(pf)
                    if rec.get("face_id_cosine") is not None
                ]
                if scored:
                    worst_i = min(scored, key=lambda item: item[1])[0]
                    pick_indices[1] = worst_i
                seen_pf: set[int] = set()
                for pi in pick_indices:
                    if pi in seen_pf:
                        continue
                    seen_pf.add(pi)
                    rec = pf[pi]
                    fidx = int(rec["frame"])
                    audit_tiles.append(
                        {
                            "label": f"{state}:f{fidx}",
                            "frame": decoded[fidx],
                            "bbox": rec.get("bbox"),
                            "face_id_cosine": rec.get("face_id_cosine"),
                            "face_lab_delta_l": rec.get("face_lab_delta_l"),
                            "face_highlight_delta_l": rec.get("face_highlight_delta_l"),
                            "face_lab_delta_e": rec.get("face_lab_delta_e"),
                            "face_aspect_diff_pct": rec.get("face_aspect_diff_pct"),
                            "bg_p95_delta_e": rec.get("bg_p95_delta_e"),
                            "ok": bool(rec.get("frame_ok")),
                        }
                    )
        passed = (
            all(codec.values())
            and seam_ok
            and bool(lip.get("lipsync_ready"))
            and bool(consistency.get("consistency_ok"))
        )
        if not passed:
            failed_states.append(state)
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
            "consistency": consistency,
            "lipsync": lip,
            "status": "PASS" if passed else "FAIL",
        }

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
        for i in range(len(sequence) - 1):
            a = read_frames(sequence[i])[-1]
            b = read_frames(sequence[i + 1])[0]
            cut_metrics.append(
                {
                    "from": SPLICE_SEQUENCE[i],
                    "to": SPLICE_SEQUENCE[i + 1],
                    "cut_ssim": round(ssim_rgb(a, b), 6),
                    "cut_mad": round(mad_rgb(a, b), 5),
                }
            )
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
            "lossless_concat_ok": (
                splice_info.nb_frames == len(SPLICE_SEQUENCE) * frames and boundary_keyframes_ok
            ),
            "cut_gate_ok": (
                all(c["cut_ssim"] >= SSIM_THRESHOLD for c in cut_metrics)
                and all(c["cut_mad"] <= MAD_THRESHOLD for c in cut_metrics)
            ),
        }
    except Exception as exc:
        splice_report = {"status": "FAIL", "error": str(exc)}

    items = [(state, read_frames(clips[state])[frames // 2]) for state in STATE_ORDER]
    sheet_path = contact_sheet(items, qa_dir / "seam_contact_sheet.png")
    face_audit_path = render_face_audit_sheet(
        anchor_ref,
        anchor_ref_bbox,
        audit_tiles,
        qa_dir / "face_audit_sheet.png",
    )

    all_ok = (
        not failed_states
        and bool(splice_report.get("lossless_concat_ok"))
        and bool(splice_report.get("cut_gate_ok"))
    )
    report: dict[str, Any] = {
        "schema_version": "1.1",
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
            "min_pre_overwrite_ssim": (
                None
                if skip_consistency
                else min(
                    min(
                        v["consistency"]["pre_overwrite_ssim_head"],
                        v["consistency"]["pre_overwrite_ssim_tail"],
                    )
                    for v in per_state.values()
                )
            ),
            "face_id_backend": (
                None
                if skip_consistency
                else next(
                    (
                        v["consistency"]["face"].get("backend")
                        for v in per_state.values()
                        if isinstance(v["consistency"].get("face"), dict)
                    ),
                    None,
                )
            ),
            "min_face_id_cosine": (
                None
                if skip_consistency
                else min(
                    (
                        v["consistency"]["face"]["face_id_cosine_min"]
                        for v in per_state.values()
                        if v["consistency"]["face"]["face_id_cosine_min"] is not None
                    ),
                    default=None,
                )
            ),
            "max_face_lab_delta_l": (
                None
                if skip_consistency
                else max(
                    v["consistency"]["face"]["face_lab_delta_l_max"]
                    for v in per_state.values()
                )
            ),
            "max_face_highlight_delta_l": (
                None
                if skip_consistency
                else max(
                    v["consistency"]["face"]["face_highlight_delta_l_max"]
                    for v in per_state.values()
                )
            ),
            "max_face_lab_delta_e": (
                None
                if skip_consistency
                else max(
                    v["consistency"]["face"]["face_lab_delta_e_max"]
                    for v in per_state.values()
                )
            ),
            "max_face_aspect_diff_pct": (
                None
                if skip_consistency
                else max(
                    v["consistency"]["face"]["face_aspect_diff_pct_max"]
                    for v in per_state.values()
                )
            ),
            "max_bg_lab_delta_e": (
                None
                if skip_consistency
                else max(v["consistency"]["bg_lab_delta_e_max"] for v in per_state.values())
            ),
            "max_bg_p95_delta_e": (
                None
                if skip_consistency
                else max(v["consistency"]["bg_p95_delta_e_max"] for v in per_state.values())
            ),
            "min_silhouette_iou": (
                None
                if skip_consistency
                else min(v["consistency"]["silhouette_iou_min"] for v in per_state.values())
            ),
            "consistency_ok": all(
                bool(v["consistency"].get("consistency_ok")) for v in per_state.values()
            ),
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
