from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .align import detect_face_bbox
from .errors import InputError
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
FACE_ID_COSINE_THRESHOLD = 0.72
BOUNDARY_FACE_SCALE_DIFF_PCT_LIMIT = 4.0
BOUNDARY_FACE_CENTER_SHIFT_PCT_LIMIT = 2.5
BG_LAB_DELTA_E_LIMIT = 6.0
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


def consistency_metrics(
    frames: list[np.ndarray],
    anchor_ref: np.ndarray,
    *,
    pre_overwrite_ssim_threshold: float = PRE_OVERWRITE_SSIM_THRESHOLD,
    face_id_cosine_threshold: float = FACE_ID_COSINE_THRESHOLD,
    boundary_scale_diff_pct_limit: float = BOUNDARY_FACE_SCALE_DIFF_PCT_LIMIT,
    boundary_center_shift_pct_limit: float = BOUNDARY_FACE_CENTER_SHIFT_PCT_LIMIT,
    bg_delta_e_limit: float = BG_LAB_DELTA_E_LIMIT,
    torso_delta_e_limit: float = TORSO_LAB_DELTA_E_LIMIT,
    silhouette_iou_boundary_threshold: float = SILHOUETTE_IOU_BOUNDARY_THRESHOLD,
    silhouette_iou_min_threshold: float = SILHOUETTE_IOU_MIN_THRESHOLD,
) -> dict[str, Any]:
    """Anti-cheat character consistency gate across boundary and interior frames.

    Checks:
    1. Pre-overwrite boundary frames (f[1], f[-2]) vs anchor SSIM (blocks f[0]/f[-1] hard-overwrite cheating).
    2. Full-clip face identity cosine similarity + boundary scale/center alignment.
    3. Full-clip background & garment/torso CIELAB Delta-E drift.
    4. Foreground silhouette IoU at boundaries and interior frames.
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

    h, w = anchor_ref.shape[:2]
    pre_ssim_head = round(ssim_rgb(frames[1], anchor_ref), 6)
    pre_ssim_tail = round(ssim_rgb(frames[-2], anchor_ref), 6)
    pre_overwrite_ok = (
        pre_ssim_head >= pre_overwrite_ssim_threshold
        and pre_ssim_tail >= pre_overwrite_ssim_threshold
    )

    sample_indices = sorted({1, n // 4, n // 2, (3 * n) // 4, n - 2})
    ref_lab = _bgr_to_cie_lab(anchor_ref)
    ref_bg_lab = _bg_region_mean_lab(ref_lab)
    ref_torso_lab = _torso_region_mean_lab(ref_lab)
    ref_mask = _foreground_mask(anchor_ref, ref_bg_lab)
    ref_has_foreground = bool(ref_mask.any())

    bg_deltas: list[float] = []
    torso_deltas: list[float] = []
    ious: dict[int, float] = {}
    for idx in sample_indices:
        frame = frames[idx]
        f_lab = _bgr_to_cie_lab(frame)
        bg_deltas.append(float(np.linalg.norm(_bg_region_mean_lab(f_lab) - ref_bg_lab)))
        torso_deltas.append(float(np.linalg.norm(_torso_region_mean_lab(f_lab) - ref_torso_lab)))
        if ref_has_foreground:
            ious[idx] = _mask_iou(_foreground_mask(frame, ref_bg_lab), ref_mask)
        else:
            ious[idx] = 1.0

    bg_delta_e_max = round(max(bg_deltas, default=0.0), 3)
    torso_delta_e_max = round(max(torso_deltas, default=0.0), 3)
    color_ok = bg_delta_e_max <= bg_delta_e_limit and torso_delta_e_max <= torso_delta_e_limit

    silhouette_iou_boundary = round(min(ious[1], ious[n - 2]), 4)
    silhouette_iou_min = round(min(ious.values()), 4)
    silhouette_ok = (
        silhouette_iou_boundary >= silhouette_iou_boundary_threshold
        and silhouette_iou_min >= silhouette_iou_min_threshold
    )

    ref_face = detect_face_bbox(anchor_ref)
    if ref_face is not None:
        ref_emb = _face_identity_embedding(anchor_ref, ref_face)
        rcx = (ref_face[0] + ref_face[2]) / 2.0
        rcy = (ref_face[1] + ref_face[3]) / 2.0
        rw = max(1.0, float(ref_face[2] - ref_face[0]))
        rh = max(1.0, float(ref_face[3] - ref_face[1]))

        cosines: list[float] = []
        boundary_scale_diffs: list[float] = []
        boundary_center_shifts: list[float] = []
        all_scale_diffs: list[float] = []
        all_center_shifts: list[float] = []
        face_miss = 0

        for idx in sample_indices:
            fbox = detect_face_bbox(frames[idx])
            if fbox is None:
                face_miss += 1
                continue
            emb = _face_identity_embedding(frames[idx], fbox)
            cosines.append(float(np.dot(ref_emb, emb)))
            fcx = (fbox[0] + fbox[2]) / 2.0
            fcy = (fbox[1] + fbox[3]) / 2.0
            fw = float(fbox[2] - fbox[0])
            fh = float(fbox[3] - fbox[1])
            scale_diff = abs(0.5 * (fw / rw + fh / rh) - 1.0) * 100.0
            center_shift = float(np.hypot(fcx - rcx, fcy - rcy)) / max(1.0, float(min(w, h))) * 100.0
            all_scale_diffs.append(scale_diff)
            all_center_shifts.append(center_shift)
            if idx in (1, n - 2):
                boundary_scale_diffs.append(scale_diff)
                boundary_center_shifts.append(center_shift)

        face_id_min = round(min(cosines), 4) if cosines else 0.0
        face_id_mean = round(float(np.mean(cosines)), 4) if cosines else 0.0
        max_b_scale = round(max(boundary_scale_diffs, default=0.0), 3)
        max_b_shift = round(max(boundary_center_shifts, default=0.0), 3)
        max_all_scale = round(max(all_scale_diffs, default=0.0), 3)
        max_all_shift = round(max(all_center_shifts, default=0.0), 3)
        face_ok = (
            len(cosines) > 0
            and face_miss <= 1
            and face_id_min >= face_id_cosine_threshold
            and max_b_scale <= boundary_scale_diff_pct_limit
            and max_b_shift <= boundary_center_shift_pct_limit
        )
        face_report: dict[str, Any] = {
            "face_detected": True,
            "sampled_frames": sample_indices,
            "face_miss": face_miss,
            "face_id_cosine_min": face_id_min,
            "face_id_cosine_mean": face_id_mean,
            "boundary_face_scale_diff_pct": max_b_scale,
            "boundary_face_center_shift_pct": max_b_shift,
            "max_face_scale_diff_pct": max_all_scale,
            "max_face_center_shift_pct": max_all_shift,
            "face_ok": face_ok,
        }
    else:
        face_report = {
            "face_detected": False,
            "sampled_frames": sample_indices,
            "face_miss": 0,
            "face_id_cosine_min": None,
            "face_id_cosine_mean": None,
            "boundary_face_scale_diff_pct": 0.0,
            "boundary_face_center_shift_pct": 0.0,
            "max_face_scale_diff_pct": 0.0,
            "max_face_center_shift_pct": 0.0,
            "face_ok": True,
        }

    consistency_ok = pre_overwrite_ok and color_ok and silhouette_ok and bool(face_report["face_ok"])
    return {
        "pre_overwrite_ssim_head": pre_ssim_head,
        "pre_overwrite_ssim_tail": pre_ssim_tail,
        "pre_overwrite_ok": pre_overwrite_ok,
        "bg_lab_delta_e_max": bg_delta_e_max,
        "torso_lab_delta_e_max": torso_delta_e_max,
        "color_ok": color_ok,
        "silhouette_iou_boundary": silhouette_iou_boundary,
        "silhouette_iou_min": silhouette_iou_min,
        "silhouette_ok": silhouette_ok,
        "face": face_report,
        "consistency_ok": consistency_ok,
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

    clips: dict[str, Path] = {}
    per_state: dict[str, dict[str, Any]] = {}
    failed_states: list[str] = []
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
        else:
            consistency = consistency_metrics(decoded, anchor_ref)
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

    all_ok = (
        not failed_states
        and bool(splice_report.get("lossless_concat_ok"))
        and bool(splice_report.get("cut_gate_ok"))
    )
    report: dict[str, Any] = {
        "schema_version": "1.0",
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
            "max_bg_lab_delta_e": (
                None
                if skip_consistency
                else max(v["consistency"]["bg_lab_delta_e_max"] for v in per_state.values())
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
