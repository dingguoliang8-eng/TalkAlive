from __future__ import annotations

import json
import math
from pathlib import Path

import cv2
import numpy as np

from .errors import InputError, RuntimeFailure
from .media import read_first_frame, read_frames, sha256_file, write_frames
from .spec import ACTION_STATES
from .vision import detect_faces, is_mediapipe_available


def normalize_anchor_image(src: str | Path, out: str | Path, *, width: int = 1080, height: int = 1920) -> Path:
    src, out = Path(src), Path(out)
    image = cv2.imread(str(src), cv2.IMREAD_COLOR)
    if image is None:
        raise InputError(f"cannot read anchor image: {src}")
    ih, iw = image.shape[:2]
    scale = max(width / iw, height / ih)
    resized = cv2.resize(
        image,
        (max(width, int(round(iw * scale))), max(height, int(round(ih * scale)))),
        interpolation=cv2.INTER_LANCZOS4,
    )
    rh, rw = resized.shape[:2]
    x0 = (rw - width) // 2
    y0 = (rh - height) // 2
    canvas = resized[y0 : y0 + height, x0 : x0 + width]
    out.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(out), canvas, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
        raise RuntimeFailure(f"cannot write anchor image: {out}")
    return out


def normalize_fullbody_framing(
    src: str | Path,
    out: str | Path,
    *,
    width: int = 1080,
    height: int = 1920,
    headroom_ratio: float = 0.04,
    target_fill_ratio: float = 0.92,
    footroom_ratio: float = 0.04,
    crown_offset_ratio: float = 0.45,
) -> dict:
    """Deterministically align any full-body anchor (any background) to exact headroom/fill/footroom.

    Defaults to the TalkAlive 4% / 92% / 4% full-body standard. Estimates crown from the
    detected face box and shoe bottom from the lower-center foreground edge (dark shoes or
    strong gradient contrast vs. floor margin). Uses aspect-preserving crop with edge-replicate
    padding when source margins are tighter than requested, so proportions never stretch.
    Falls back cleanly to ``normalize_anchor_image`` when no usable face/subject is detected.
    """
    src, out = Path(src), Path(out)
    if target_fill_ratio <= 0.1 or abs((headroom_ratio + target_fill_ratio + footroom_ratio) - 1.0) > 0.02:
        raise InputError("headroom_ratio + target_fill_ratio + footroom_ratio must sum to 1.0")
    image = cv2.imread(str(src), cv2.IMREAD_COLOR)
    if image is None:
        raise InputError(f"cannot read anchor image: {src}")
    ih, iw = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

    faces = detect_faces(image) if is_mediapipe_available() else []
    if not faces:
        fc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        raw_faces = fc.detectMultiScale(gray, 1.1, 5, minSize=(max(48, iw // 18), max(48, iw // 18)))
        faces = [(int(x), int(y), int(fw), int(fh)) for (x, y, fw, fh) in raw_faces]
    if not faces:
        normalize_anchor_image(src, out, width=width, height=height)
        return {"aligned": False, "reason": "no_face_detected", "out": str(out)}

    fx, fy, fw, fh = max(faces, key=lambda r: r[2] * r[3])
    face_cx = fx + fw / 2.0
    crown_y = max(0.0, fy - crown_offset_ratio * fh)

    # Detect bottom-most shoe edge inside central 50% horizontal strip, bottom 25% of frame.
    y_start = int(ih * 0.75)
    x_l, x_r = int(iw * 0.25), int(iw * 0.75)
    strip = gray[y_start:int(ih * 0.995), x_l:x_r]
    # Compare against bottom-most 12 px median floor brightness to support both dark shoes on bright
    # showrooms and bright shoes on dark studios.
    floor_med = float(np.median(gray[int(ih * 0.97):ih, x_l:x_r]))
    diff_rows = np.max(np.abs(strip.astype(np.float32) - floor_med), axis=1)
    edge_rows = np.where(diff_rows > 55.0)[0]
    if len(edge_rows) == 0:
        normalize_anchor_image(src, out, width=width, height=height)
        return {"aligned": False, "reason": "no_foot_edge_detected", "out": str(out)}
    foot_y = float(y_start + int(edge_rows[-1]))
    subj_h = foot_y - crown_y
    if subj_h < ih * 0.45 or subj_h > ih * 1.02:
        normalize_anchor_image(src, out, width=width, height=height)
        return {"aligned": False, "reason": "implausible_subject_height", "subj_h_ratio": round(subj_h / ih, 3), "out": str(out)}

    # Compute exact aspect-preserving scale so subject height = height * target_fill_ratio.
    scale = (height * target_fill_ratio) / subj_h
    target_w_in_src = width / scale
    target_h_in_src = height / scale
    crop_y0 = crown_y - (height * headroom_ratio) / scale
    crop_x0 = face_cx - target_w_in_src / 2.0

    # Affine transform maps source (crop_x0, crop_y0) -> destination (0, 0) with edge replication.
    mat = np.array([[scale, 0.0, -crop_x0 * scale], [0.0, scale, -crop_y0 * scale]], dtype=np.float32)
    canvas = cv2.warpAffine(
        image,
        mat,
        (width, height),
        flags=cv2.INTER_LANCZOS4,
        borderMode=cv2.BORDER_REPLICATE,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(out), canvas, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
        raise RuntimeFailure(f"cannot write aligned anchor image: {out}")
    return {
        "aligned": True,
        "out": str(out),
        "source_size": [iw, ih],
        "output_size": [width, height],
        "source_headroom_pct": round(crown_y / ih * 100.0, 2),
        "source_fill_pct": round(subj_h / ih * 100.0, 2),
        "source_footroom_pct": round((ih - foot_y) / ih * 100.0, 2),
        "target_pct": [
            round(headroom_ratio * 100.0, 1),
            round(target_fill_ratio * 100.0, 1),
            round(footroom_ratio * 100.0, 1),
        ],
        "scale": round(scale, 4),
    }


def postprocess_hologram_anchor(
    src: str | Path,
    out: str | Path,
    *,
    framing: str = "full_body",
    background_preset: str = "hologram_pure_black",
    width: int = 1080,
    height: int = 1920,
    target_fullbody_height_ratio: float = 0.92,
    avatar_style: str = "realistic",
) -> dict:
    """Deterministically frame hologram or studio_white full-body anchors without destructive foreground cutout.

    Leaves the source 2K master untouched and writes the framed working copy to `out`.
    Uses spatial background fitting strictly for subject bounding-box estimation (never erasing
    interior dark clothing or hair). For `hologram_pure_black`, cleans near-black and subtle
    dark-studio gray haze (corner_p99 <= 42) down to true `#000000` while protecting the subject
    interior (dark hair/trousers) via a feathered foreground connected-component protection mask.
    For `studio_white` + `full_body`, deterministically centers the subject at 4%/92%/4% with
    clean white border padding so shoes never break the bottom 96% line.
    Falls back cleanly to `normalize_anchor_image` if the input does not have a separable
    studio foreground (e.g. non-matching scenes or synthetic fixtures).
    """
    src, out = Path(src), Path(out)
    is_hologram = background_preset in {"hologram_pure_black", "hologram_dark"}
    is_studio_white_full = background_preset == "studio_white" and framing == "full_body"
    if not (is_hologram or is_studio_white_full):
        normalize_anchor_image(src, out, width=width, height=height)
        return {"applied": False, "reason": "non_hologram_background", "avatar_style": avatar_style}

    img = cv2.imread(str(src), cv2.IMREAD_COLOR)
    if img is None:
        raise InputError(f"cannot read anchor image: {src}")
    h, w = img.shape[:2]
    ch = max(8, h // 60)
    cw = max(8, w // 40)
    corners = np.concatenate(
        [
            img[:ch, :cw].reshape(-1, 3),
            img[:ch, -cw:].reshape(-1, 3),
            img[-ch:, :cw].reshape(-1, 3),
            img[-ch:, -cw:].reshape(-1, 3),
        ],
        axis=0,
    )
    corner_luma = float(corners.mean())
    corner_p99 = float(np.percentile(corners, 99))
    if is_hologram and corner_luma > 55.0:
        normalize_anchor_image(src, out, width=width, height=height)
        return {"applied": False, "reason": "non_dark_corners", "corner_luma": round(corner_luma, 2), "avatar_style": avatar_style}
    if is_studio_white_full and corner_luma < 200.0:
        normalize_anchor_image(src, out, width=width, height=height)
        return {"applied": False, "reason": "non_white_corners", "corner_luma": round(corner_luma, 2), "avatar_style": avatar_style}

    # Step 1: Subject bounding-box estimation only (non-destructive).
    proxy_h = min(640, h)
    proxy_w = max(64, int(round(w * proxy_h / h)))
    small = cv2.resize(img, (proxy_w, proxy_h), interpolation=cv2.INTER_AREA)
    small_f = small.astype(np.float32)

    yy, xx = np.mgrid[0:proxy_h, 0:proxy_w].astype(np.float32)
    nx = (xx / max(1, proxy_w - 1)) * 2.0 - 1.0
    ny = (yy / max(1, proxy_h - 1)) * 2.0 - 1.0
    bmask = np.zeros((proxy_h, proxy_w), dtype=bool)
    bmask[:, : max(4, int(proxy_w * 0.08))] = True
    bmask[:, -max(4, int(proxy_w * 0.08)) :] = True
    bmask[: max(4, int(proxy_h * 0.04)), :] = True

    A_full = np.stack([np.ones_like(nx), nx, ny, nx * nx, nx * ny, ny * ny], axis=-1).reshape(-1, 6)
    A_b = np.stack(
        [
            np.ones_like(nx[bmask]),
            nx[bmask],
            ny[bmask],
            nx[bmask] ** 2,
            nx[bmask] * ny[bmask],
            ny[bmask] ** 2,
        ],
        axis=-1,
    )
    bg_fit = np.zeros_like(small_f)
    for c in range(3):
        yb = small_f[:, :, c][bmask]
        coef, *_ = np.linalg.lstsq(A_b, yb, rcond=None)
        bg_fit[:, :, c] = (A_full @ coef).reshape(proxy_h, proxy_w)

    diff = np.linalg.norm(small_f - bg_fit, axis=2)
    thresh = max(14.0, float(np.percentile(diff[bmask], 99)) + 6.0)
    fg = (diff > thresh).astype(np.uint8) * 255
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(fg, connectivity=8)
    if num_labels <= 1:
        normalize_anchor_image(src, out, width=width, height=height)
        return {"applied": False, "reason": "empty_foreground"}
    areas = stats[1:, cv2.CC_STAT_AREA]
    max_area = int(areas.max())
    fg_ratio = max_area / float(proxy_h * proxy_w)
    if fg_ratio < 0.03 or fg_ratio > 0.92:
        normalize_anchor_image(src, out, width=width, height=height)
        return {"applied": False, "reason": "invalid_foreground_area", "fg_ratio": round(fg_ratio, 4)}

    keep = np.zeros_like(fg)
    for lbl in range(1, num_labels):
        if stats[lbl, cv2.CC_STAT_AREA] >= max(40, int(max_area * 0.015)):
            keep[labels == lbl] = 255
    ys, xs = np.where(keep > 0)
    if len(ys) == 0:
        normalize_anchor_image(src, out, width=width, height=height)
        return {"applied": False, "reason": "empty_full_mask"}

    scale_x, scale_y = w / float(proxy_w), h / float(proxy_h)
    x0 = max(0, int(round(int(xs.min()) * scale_x)))
    x1 = min(w - 1, int(round(int(xs.max()) * scale_x)))
    y0 = max(0, int(round(int(ys.min()) * scale_y)))
    y1 = min(h - 1, int(round(int(ys.max()) * scale_y)))
    subj_h = y1 - y0 + 1
    subj_w = x1 - x0 + 1
    if subj_h < int(h * 0.20):
        normalize_anchor_image(src, out, width=width, height=height)
        return {"applied": False, "reason": "subject_too_small"}

    # Step 2: Safe non-destructive pure-black convergence for hologram_pure_black.
    # Protects subject interior (dark hair/trousers) using a closed & feathered foreground mask
    # while converging dark-studio gray haze / subtle floor reflections (corner_p99 <= 42) to #000000.
    work = img.copy()
    cleaned_black = False
    if background_preset == "hologram_pure_black" and corner_p99 <= 42.0:
        wf = work.astype(np.float32)
        max_c = wf.max(axis=2, keepdims=True)
        if corner_p99 <= 10.0:
            floor = min(10.0, corner_p99 + 1.5)
            knee = floor + 8.0
            gain = np.clip((max_c - floor) / max(1.0, knee - floor), 0.0, 1.0)
            gain = gain * gain * (3.0 - 2.0 * gain)
            if framing == "full_body":
                # Suppress faint dark-studio floor haze lingering just below shoe soles (bottom 3.5%).
                bot_y = int(h * 0.965)
                bot_gain = np.clip((max_c[bot_y:] - 22.0) / 12.0, 0.0, 1.0)
                bot_gain = bot_gain * bot_gain * (3.0 - 2.0 * bot_gain)
                gain[bot_y:] = np.minimum(gain[bot_y:], bot_gain)
            work = (wf * gain).clip(0, 255).astype(np.uint8)
        else:
            # Close interior dark holes (hair/trousers) and dilate slightly to protect edges.
            close_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
            dilate_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
            protect_small = cv2.morphologyEx(keep, cv2.MORPH_CLOSE, close_k)
            protect_small = cv2.dilate(protect_small, dilate_k, iterations=1)
            protect = cv2.resize(
                protect_small.astype(np.float32) / 255.0,
                (w, h),
                interpolation=cv2.INTER_LINEAR,
            )
            sigma = max(4.0, w * 0.006)
            protect = cv2.GaussianBlur(protect, (0, 0), sigmaX=sigma)
            protect = np.clip(protect, 0.0, 1.0)[:, :, None]

            floor = min(46.0, max(corner_p99 + 4.0, corner_luma + 10.0))
            knee = floor + 14.0
            bg_gain = np.clip((max_c - floor) / max(1.0, knee - floor), 0.0, 1.0)
            bg_gain = bg_gain * bg_gain * (3.0 - 2.0 * bg_gain)
            effective_gain = protect + (1.0 - protect) * bg_gain
            work = (wf * effective_gain).clip(0, 255).astype(np.uint8)
        cleaned_black = True

    # Step 3: Non-destructive LANCZOS4 framing.
    is_stylized = avatar_style == "stylized_3d"
    if is_studio_white_full:
        med_bgr = np.median(corners, axis=0)
        if float(med_bgr.min()) >= 245.0:
            border_val = (255, 255, 255)
        else:
            border_val = (int(round(med_bgr[0])), int(round(med_bgr[1])), int(round(med_bgr[2])))
        border_mode = cv2.BORDER_CONSTANT
    elif cleaned_black:
        border_mode = cv2.BORDER_CONSTANT
        border_val = (0, 0, 0)
    else:
        border_mode = cv2.BORDER_REPLICATE
        border_val = (0, 0, 0)

    if framing == "full_body":
        if is_stylized:
            # Tier A dual-axis safe box: H <= 76%, W <= 68%, bottom margin = 8%,
            # horizontally centered (side margins >= 16%, top margin >= 16%).
            max_height_pct = 0.76
            max_width_pct = 0.68
            bottom_margin_pct = 0.08
            scale = min((height * max_height_pct) / subj_h, (width * max_width_pct) / subj_w)
        else:
            target_h_px = height * float(target_fullbody_height_ratio)
            scale = min(target_h_px / subj_h, (width * 0.90) / subj_w, 1.05)
        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(h * scale)))
        resized = cv2.resize(work, (new_w, new_h), interpolation=cv2.INTER_LANCZOS4)
        sy0 = int(round(y0 * scale))
        sy1 = int(round(y1 * scale))
        sx_mid = int(round(((x0 + x1) / 2.0) * scale))
        scaled_subj_h = sy1 - sy0 + 1
        scaled_subj_w = max(1, int(round(subj_w * scale)))
        if is_stylized:
            bottom_margin_px = int(round(height * bottom_margin_pct))
            dst_y0 = height - bottom_margin_px - scaled_subj_h
        else:
            dst_y0 = int(round((height - scaled_subj_h) / 2.0))
        ox = (width // 2) - sx_mid
        oy = dst_y0 - sy0
        M = np.array([[1.0, 0.0, float(ox)], [0.0, 1.0, float(oy)]], dtype=np.float32)
        canvas = cv2.warpAffine(
            resized,
            M,
            (width, height),
            flags=cv2.INTER_LANCZOS4,
            borderMode=border_mode,
            borderValue=border_val,
        )
        out_top = round(dst_y0 / height * 100.0, 2)
        out_bot = round((height - (dst_y0 + scaled_subj_h)) / height * 100.0, 2)
        out_h = round(scaled_subj_h / height * 100.0, 2)
        out_w = round(scaled_subj_w / width * 100.0, 2)
        out_side = round(max(0.0, (width - scaled_subj_w) / (2.0 * width) * 100.0), 2)
    elif is_stylized:
        # Half-body safe margins for stylized_3d: W <= 72%, top margin >= 12%, bottom-flush.
        max_width_pct = 0.72
        min_top_margin_pct = 0.12
        scale = min(
            (width * max_width_pct) / subj_w,
            (height * (1.0 - min_top_margin_pct)) / max(1, h - y0),
        )
        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(h * scale)))
        resized = cv2.resize(work, (new_w, new_h), interpolation=cv2.INTER_LANCZOS4)
        sy0 = int(round(y0 * scale))
        sx_mid = int(round(((x0 + x1) / 2.0) * scale))
        scaled_subj_w = max(1, int(round(subj_w * scale)))
        ox = (width // 2) - sx_mid
        oy = height - new_h
        M = np.array([[1.0, 0.0, float(ox)], [0.0, 1.0, float(oy)]], dtype=np.float32)
        canvas = cv2.warpAffine(
            resized,
            M,
            (width, height),
            flags=cv2.INTER_LANCZOS4,
            borderMode=border_mode,
            borderValue=border_val,
        )
        out_top = round(max(0.0, (sy0 + oy) / height * 100.0), 2)
        out_bot = 0.0
        out_h = round(min(100.0, 100.0 - out_top), 2)
        out_w = round(scaled_subj_w / width * 100.0, 2)
        out_side = round(max(0.0, (width - scaled_subj_w) / (2.0 * width) * 100.0), 2)
    else:
        scale = max(width / w, height / h)
        resized = cv2.resize(
            work,
            (max(width, int(round(w * scale))), max(height, int(round(h * scale)))),
            interpolation=cv2.INTER_LANCZOS4,
        )
        rh, rw = resized.shape[:2]
        sx_mid = int(round(((x0 + x1) / 2.0) * scale))
        rx0 = max(0, min(rw - width, sx_mid - width // 2))
        ry0 = max(0, rh - height)
        canvas = resized[ry0 : ry0 + height, rx0 : rx0 + width]
        scaled_subj_w = max(1, min(width, int(round(subj_w * scale))))
        out_top = round(max(0.0, (y0 * scale - ry0) / height * 100.0), 2)
        out_bot = 0.0
        out_h = round(min(100.0, 100.0 - out_top), 2)
        out_w = round(scaled_subj_w / width * 100.0, 2)
        out_side = round(max(0.0, (width - scaled_subj_w) / (2.0 * width) * 100.0), 2)

    out.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(out), canvas, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
        raise RuntimeFailure(f"cannot write anchor image: {out}")

    out_corners = np.concatenate(
        [
            canvas[:20, :20].reshape(-1, 3),
            canvas[:20, -20:].reshape(-1, 3),
            canvas[-20:, :20].reshape(-1, 3),
            canvas[-20:, -20:].reshape(-1, 3),
        ],
        axis=0,
    )
    return {
        "applied": True,
        "cleaned_black": cleaned_black,
        "avatar_style": avatar_style,
        "framing": framing,
        "background_preset": background_preset,
        "raw_bbox": [x0, y0, x1, y1],
        "final_top_margin_pct": out_top,
        "final_bottom_margin_pct": out_bot,
        "final_subject_height_pct": out_h,
        "final_subject_width_pct": out_w,
        "final_side_margin_pct": out_side,
        "corner_max_rgb": out_corners[:, ::-1].max(axis=0).tolist(),
    }


def _find_clip(input_dir: Path, state: str, prefix: str | None) -> Path | None:
    candidates = []
    if prefix:
        candidates.append(input_dir / f"{prefix}_{state}.mp4")
    candidates.extend([input_dir / f"{state}.mp4", input_dir / f"{state}.MP4"])
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def extract_common_anchor(
    input_dir: str | Path,
    out: str | Path,
    *,
    prefix: str | None = None,
    states: list[str] | None = None,
    report_out: str | Path | None = None,
    max_face_drift_px: float = 15.0,
    skip_face_check: bool = False,
) -> dict:
    input_dir, out = Path(input_dir), Path(out)
    states = states or ACTION_STATES
    boundary_frames: list[np.ndarray] = []
    per_state: dict[str, dict] = {}
    failures: list[str] = []
    use_face_cv = (not skip_face_check) and is_mediapipe_available()

    for state in states:
        clip = _find_clip(input_dir, state, prefix)
        if not clip:
            failures.append(f"missing clip for {state}")
            continue
        frames = read_frames(clip)
        if len(frames) < 2:
            failures.append(f"clip {state} has <2 frames")
            continue
        first, last = frames[0], frames[-1]
        if use_face_cv:
            face_a = detect_faces(first)
            face_b = detect_faces(last)
            if not face_a or not face_b:
                failures.append(f"face not detected at boundary for {state}")
                continue
            ca = np.array(
                [
                    (face_a[0].bbox[0] + face_a[0].bbox[2]) / 2,
                    (face_a[0].bbox[1] + face_a[0].bbox[3]) / 2,
                ]
            )
            cb = np.array(
                [
                    (face_b[0].bbox[0] + face_b[0].bbox[2]) / 2,
                    (face_b[0].bbox[1] + face_b[0].bbox[3]) / 2,
                ]
            )
            drift = float(np.linalg.norm(ca - cb))
            per_state[state] = {
                "clip": str(clip),
                "frames": len(frames),
                "first_center": ca.round(2).tolist(),
                "last_center": cb.round(2).tolist(),
                "face_center_drift_px": round(drift, 2),
                "face_w_first": face_a[0].width,
                "face_h_first": face_a[0].height,
            }
            if drift > max_face_drift_px:
                failures.append(f"{state} boundary face drift {drift:.1f}px > {max_face_drift_px}px")
                continue
        else:
            per_state[state] = {"clip": str(clip), "frames": len(frames), "face_cv": "skipped"}
        boundary_frames.extend([first, last])

    if failures:
        raise RuntimeFailure(
            "common anchor extraction failed: " + "; ".join(failures),
            details={"states": per_state},
        )
    if not boundary_frames:
        raise InputError("no boundary frames available for common anchor")
    shapes = {frame.shape for frame in boundary_frames}
    if len(shapes) != 1:
        raise RuntimeFailure(f"boundary frames have mixed shapes: {shapes}")

    stack = np.stack(boundary_frames, axis=0).astype(np.float32)
    median = np.median(stack, axis=0).clip(0, 255).astype(np.uint8)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(out), median, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
        raise RuntimeFailure(f"cannot write common anchor: {out}")

    report = {
        "status": "PASS",
        "method": "median_composite",
        "source_count": len(boundary_frames),
        "states": per_state,
        "anchor": str(out),
        "anchor_sha256": sha256_file(out),
        "max_face_drift_px": max_face_drift_px,
    }
    if report_out:
        report_out = Path(report_out)
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def align_anchor_to_video_domain(
    anchor_path: str | Path,
    video_paths: list[str | Path],
    *,
    max_shift: float = 8.0,
    min_trigger: float = 0.8,
) -> dict:
    """Align common_anchor foreground exposure/white-balance to the video codec domain.

    Some I2V engines (e.g. wan3.0-video-prime) systematically output video frames ~2.5-5.5
    luma darker on foreground skin/clothing than the input PNG anchor. Locking endpoints to
    the brighter raw PNG causes rhythmic brightness breathing at clip seams. This function
    measures the foreground BGR delta between `anchor_path` and the median of `frame[0]`
    across normalized clips, and smoothly shifts only foreground pixels while keeping
    pure-black (`#000000`) backdrop pixels strictly untouched.
    """
    anchor_path = Path(anchor_path)
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read anchor: {anchor_path}")
    h, w = anchor.shape[:2]

    first_frames: list[np.ndarray] = []
    for vp in video_paths:
        frame = read_first_frame(vp)
        if frame is not None and frame.shape[:2] == (h, w):
            first_frames.append(frame)

    if not first_frames:
        return {"applied": False, "reason": "no_matching_video_frames"}

    max_c = anchor.max(axis=2)
    has_black_bg = float((max_c <= 10).mean()) > 0.05
    fg_mask = (max_c > 15) if has_black_bg else None
    if fg_mask is not None and float(fg_mask.mean()) < 0.01:
        fg_mask = None
        has_black_bg = False

    if fg_mask is not None:
        anc_mean = anchor[fg_mask].astype(np.float32).mean(axis=0)
        vid_means = [f[fg_mask].astype(np.float32).mean(axis=0) for f in first_frames]
    else:
        anc_mean = anchor.astype(np.float32).mean(axis=(0, 1))
        vid_means = [f.astype(np.float32).mean(axis=(0, 1)) for f in first_frames]

    med_vid_mean = np.median(np.stack(vid_means, axis=0), axis=0).astype(np.float32)
    raw_delta = med_vid_mean - anc_mean
    max_abs = float(np.max(np.abs(raw_delta)))
    if max_abs < min_trigger:
        return {
            "applied": False,
            "reason": "already_aligned",
            "raw_delta_bgr": [round(float(x), 2) for x in raw_delta],
            "has_black_bg": has_black_bg,
            "video_count": len(first_frames),
        }

    # Skip alignment if first frames are spatially unrelated (e.g. different composition)
    if max_abs > 35.0:
        return {
            "applied": False,
            "reason": "delta_too_large",
            "raw_delta_bgr": [round(float(x), 2) for x in raw_delta],
            "has_black_bg": has_black_bg,
            "video_count": len(first_frames),
        }

    clipped_delta = np.clip(raw_delta, -max_shift, max_shift).astype(np.float32)
    if has_black_bg:
        t = np.clip((max_c.astype(np.float32) - 8.0) / 16.0, 0.0, 1.0)
        protect = (t * t * (3.0 - 2.0 * t))[:, :, None]
        aligned = np.clip(anchor.astype(np.float32) + protect * clipped_delta, 0, 255).astype(np.uint8)
    else:
        aligned = np.clip(anchor.astype(np.float32) + clipped_delta, 0, 255).astype(np.uint8)

    if not cv2.imwrite(str(anchor_path), aligned, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
        raise RuntimeFailure(f"cannot write aligned common anchor: {anchor_path}")

    return {
        "applied": True,
        "raw_delta_bgr": [round(float(x), 2) for x in raw_delta],
        "applied_delta_bgr": [round(float(x), 2) for x in clipped_delta],
        "has_black_bg": has_black_bg,
        "video_count": len(first_frames),
    }


def _torso_mask(height: int, width: int, face_bbox: tuple[int, int, int, int] | None) -> np.ndarray:
    if face_bbox is not None:
        chin = face_bbox[3]
        face_h = max(1, face_bbox[3] - face_bbox[1])
        start = chin + int(face_h * 0.02)
        end = min(height - 1, chin + int(face_h * 0.55))
    else:
        start = int(height * 0.35)
        end = int(height * 0.50)
    mask = np.zeros((height, width), dtype=np.float32)
    if end <= start:
        return mask
    ramp = np.linspace(0.0, 1.0, end - start, dtype=np.float32)[:, None]
    mask[start:end, :] = ramp
    mask[end:, :] = 1.0
    xs = np.linspace(-1.0, 1.0, width, dtype=np.float32)[None, :]
    mask *= np.clip(1.0 - 0.25 * np.abs(xs), 0.0, 1.0)
    mask = cv2.GaussianBlur(mask, (0, 0), sigmaX=max(2.0, width * 0.004))
    return mask


def check_green_screen_corners(
    image_or_path: str | Path | np.ndarray,
    *,
    patch_size: int = 40,
    min_green_excess: float = 80.0,
    max_spread: float = 25.0,
) -> dict:
    """Non-blocking corner uniformity QC for `green_screen` anchors.

    Samples 4 corner patches in RGB and checks:
    - ``G - max(R, B) >= 80`` at every corner
    - Corner spread (max - min of green channel and green excess) ``<= 25``

    Always returns a QA dict (never raises for quality failure); emits a warning when unmet.
    """
    if isinstance(image_or_path, (str, Path)):
        img = cv2.imread(str(image_or_path), cv2.IMREAD_COLOR)
        if img is None:
            return {"status": "SKIPPED", "ok": False, "warning": f"无法读取绿幕锚点图：{image_or_path}"}
    else:
        img = image_or_path
    if img is None or img.size == 0 or img.ndim != 3:
        return {"status": "SKIPPED", "ok": False, "warning": "绿幕质检输入图像无效"}

    h, w = img.shape[:2]
    ph = min(patch_size, max(1, h // 4))
    pw = min(patch_size, max(1, w // 4))
    patches = {
        "top_left": img[:ph, :pw],
        "top_right": img[:ph, -pw:],
        "bottom_left": img[-ph:, :pw],
        "bottom_right": img[-ph:, -pw:],
    }
    corner_stats: dict[str, dict] = {}
    excess_vals: list[float] = []
    green_vals: list[float] = []
    for name, bgr_patch in patches.items():
        rgb_mean = bgr_patch[:, :, ::-1].astype(np.float32).mean(axis=(0, 1))
        r, g, b = float(rgb_mean[0]), float(rgb_mean[1]), float(rgb_mean[2])
        excess = g - max(r, b)
        excess_vals.append(excess)
        green_vals.append(g)
        corner_stats[name] = {
            "mean_rgb": [round(r, 2), round(g, 2), round(b, 2)],
            "green_excess": round(excess, 2),
        }

    min_excess = min(excess_vals)
    excess_spread = max(excess_vals) - min_excess
    green_spread = max(green_vals) - min(green_vals)
    spread = max(excess_spread, green_spread)
    ok = (min_excess >= min_green_excess) and (spread <= max_spread)
    result = {
        "status": "PASS" if ok else "WARN",
        "ok": ok,
        "min_green_excess": round(min_excess, 2),
        "excess_spread": round(excess_spread, 2),
        "green_spread": round(green_spread, 2),
        "spread": round(spread, 2),
        "thresholds": {"min_green_excess": min_green_excess, "max_spread": max_spread},
        "corners": corner_stats,
        "warnings": [],
    }
    if not ok:
        result["warnings"].append("绿幕均匀度不足，建议重出")
    return result


def synth_idle(
    anchor_path: str | Path,
    out: str | Path,
    *,
    frames: int = 96,
    fps: int | float = 24,
    breath_px: float = 2.5,
    preset: str = "medium",
    skip_face_check: bool = False,
) -> Path:
    """Synthesize a deterministic subtle-breathing idle loop anchored to common_anchor.png."""
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read common anchor: {anchor_path}")
    height, width = anchor.shape[:2]
    face_bbox = None
    if (not skip_face_check) and is_mediapipe_available():
        faces = detect_faces(anchor)
        if not faces:
            raise RuntimeFailure("synth-idle requires a detectable face in common anchor")
        face_bbox = faces[0].bbox
    mask = _torso_mask(height, width, face_bbox)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    output: list[np.ndarray] = []
    for i in range(frames):
        t = i / max(1, frames - 1)
        s = math.sin(math.pi * t) ** 2
        dy = breath_px * s * mask
        frame = cv2.remap(
            anchor,
            xx,
            yy + dy,
            interpolation=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REFLECT,
        )
        output.append(frame)
    output[0] = anchor.copy()
    output[-1] = anchor.copy()
    return write_frames(output, out, fps=fps, preset=preset)
