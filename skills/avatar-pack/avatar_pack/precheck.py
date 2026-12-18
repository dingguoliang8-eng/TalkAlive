from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .errors import InputError
from .vision import (
    FaceInfo,
    HandInfo,
    detect_faces,
    detect_hands,
    is_mediapipe_available,
    laplacian_variance,
    lighting_symmetry,
    mouth_occluded,
)

RECOMMENDED_FACE_WIDTH_PX = 384
MIN_PORTRAIT_WIDTH = 720
MIN_PORTRAIT_HEIGHT = 1280
MIN_SOURCE_SHORT_SIDE = 512
MIN_SOURCE_SHARPNESS = 15.0
TARGET_ASPECT_RATIO = 9 / 16  # 0.5625
ASPECT_RATIO_TOLERANCE = 0.08

SOURCE_VISUAL_REVIEW_NOTE = (
    "Mechanical source precheck is an objective quantitative aid only and NEVER replaces "
    "the Agent's mandatory visual inspection (Step 0.0 Hard Intake Gate: 6-point checklist + "
    "PASS_DIRECT / PASS_FOR_STEP0 / REJECT verdict)."
)

FRAMING_SELF_CHECK_REMINDER = (
    "Framing self-check: use a half-body / chest-up 9:16 vertical portrait "
    "(head + shoulders fill the frame, native face width >= 384px at 1080x1920, "
    "direct eye contact, gently closed lips, bare wrists). "
    "半身/胸像构图自检：请使用头肩胸占主画面的半身/胸像竖屏照，正面直视镜头、闭唇无露齿、裸手腕；"
    "切勿使用远景全身小脸照，否则后续 MuseTalk 实时口型推理会大幅上采样导致嘴部发糊与动作僵硬。"
)


def _check(name: str, status: str, value: Any, threshold: Any = None, message: str = "") -> dict:
    return {
        "name": name,
        "status": status,
        "value": value,
        "threshold": threshold,
        "message": message,
    }


def _status(checks: list[dict]) -> str:
    if any(c["status"] == "FAIL" for c in checks):
        return "FAIL"
    if any(c["status"] == "WARN" for c in checks):
        return "WARN"
    return "PASS"


def _eye_occluded(face: FaceInfo, hands: list[HandInfo]) -> bool:
    left = face.landmarks[[33, 133, 159, 145]]
    right = face.landmarks[[362, 263, 386, 374]]
    pts = np.concatenate([left, right], axis=0)
    x1, y1 = pts.min(axis=0)
    x2, y2 = pts.max(axis=0)
    fw, fh = face.width, face.height
    x1, x2 = x1 - fw * 0.06, x2 + fw * 0.06
    y1, y2 = y1 - fh * 0.06, y2 + fh * 0.08
    for hand in hands:
        inside = (
            (hand.landmarks[:, 0] >= x1)
            & (hand.landmarks[:, 0] <= x2)
            & (hand.landmarks[:, 1] >= y1)
            & (hand.landmarks[:, 1] <= y2)
        )
        if inside.any():
            return True
    return False


def _raised_hand_side(hands: list[HandInfo], width: int, height: int) -> str | None:
    if not hands:
        return None
    centers = [((h.bbox[0] + h.bbox[2]) / 2, (h.bbox[1] + h.bbox[3]) / 2) for h in hands]
    centers = [(x, y) for x, y in centers if y < height * 0.72]
    if not centers:
        return None
    x = min(centers, key=lambda p: p[1])[0]
    if x < width * 0.42:
        return "viewer_left"
    if x > width * 0.58:
        return "viewer_right"
    return "center"


def precheck_source_photo(
    path: str | Path,
    *,
    skip_cv: bool = False,
    avatar_style: str = "realistic",
) -> dict:
    """Mechanical Step 0.0 intake aid for raw source photos (non-9:16 allowed; rejects blur/low-res/bad exposure/multi-face)."""
    path = Path(path)
    image = cv2.imread(str(path))
    if image is None:
        raise InputError(f"cannot read source image: {path}")
    height, width = image.shape[:2]
    short_side = min(width, height)
    sharpness = round(laplacian_variance(image), 2)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    mean_luma = round(float(gray.mean()), 2)

    checks: list[dict] = []
    reasons: list[str] = []
    suggestions: list[str] = []
    metrics: dict[str, Any] = {
        "avatar_style": avatar_style,
        "width": width,
        "height": height,
        "short_side": short_side,
        "aspect_ratio": round(width / max(height, 1), 4),
        "sharpness": sharpness,
        "mean_luma": mean_luma,
        "path": str(path),
    }

    # 1. Minimum resolution (short side >= 512px)
    if short_side < MIN_SOURCE_SHORT_SIDE:
        res_status = "FAIL"
        res_msg = (
            f"Source resolution {width}x{height} is too low (short side {short_side}px < {MIN_SOURCE_SHORT_SIDE}px); "
            "facial details cannot be reliably preserved."
        )
        reasons.append(res_msg)
        suggestions.append(f"Provide a clearer photo with short side >= {MIN_SOURCE_SHORT_SIDE}px (recommended >= 720px).")
    elif short_side < MIN_PORTRAIT_WIDTH:
        res_status = "WARN"
        res_msg = f"Source resolution {width}x{height} meets minimum ({MIN_SOURCE_SHORT_SIDE}px); >= 720px is recommended."
    else:
        res_status = "PASS"
        res_msg = f"Source resolution {width}x{height} OK."
    checks.append(
        _check("min_resolution", res_status, [width, height], f"short_side>={MIN_SOURCE_SHORT_SIDE}px", res_msg)
    )

    # 2. Sharpness / blur gate
    if sharpness < MIN_SOURCE_SHARPNESS:
        sharp_status = "FAIL"
        sharp_msg = (
            f"Image appears severely blurry or flat (sharpness={sharpness} < {MIN_SOURCE_SHARPNESS}); "
            "cannot faithfully restore real facial features."
        )
        reasons.append(sharp_msg)
        suggestions.append("Provide an in-focus, sharp portrait photo without motion blur or heavy compression.")
    else:
        sharp_status = "PASS"
        sharp_msg = f"Image sharpness ({sharpness}) OK."
    checks.append(_check("sharpness", sharp_status, sharpness, f">={MIN_SOURCE_SHARPNESS}", sharp_msg))

    # 3. Extreme exposure (crushed black or blown-out white)
    if mean_luma < 25.0 or mean_luma > 240.0:
        exp_status = "FAIL"
        exp_msg = f"Extreme exposure detected (mean_luma={mean_luma}, expected 25..240); facial detail is lost."
        reasons.append(exp_msg)
        suggestions.append("Provide a photo with balanced lighting (avoid severe backlight, crushed shadows, or blown highlights).")
    else:
        exp_status = "PASS"
        exp_msg = f"Exposure level (mean_luma={mean_luma}) OK."
    checks.append(_check("exposure", exp_status, mean_luma, "25..240", exp_msg))

    # 4. Optional CV face detection & single-face verification
    if avatar_style == "stylized_3d":
        checks.append(
            _check(
                "cv_face_check",
                "PASS",
                "skipped_stylized_3d",
                "visual_agent_review",
                "stylized_3d mode: skipped human CV face detection to avoid rejecting non-human/cartoon IP; "
                "visual Agent must verify character clarity, framing, proportions, and consistency before Step 0.",
            )
        )
    elif skip_cv or not is_mediapipe_available():
        checks.append(
            _check(
                "cv_face_check",
                "WARN",
                "skipped",
                "mediapipe",
                "CV face check skipped; Agent must visually verify single clear frontal face before Step 0.",
            )
        )
    else:
        faces = detect_faces(image)
        metrics["face_count"] = len(faces)
        if len(faces) != 1:
            face_msg = (
                "No clear face detected in source photo."
                if len(faces) == 0
                else f"Multiple faces detected ({len(faces)}); specify or crop to a single clear subject."
            )
            checks.append(_check("single_face", "FAIL", len(faces), 1, face_msg))
            reasons.append(face_msg)
            suggestions.append("Provide a single-person photo with one clearly visible unobstructed face.")
        else:
            face = faces[0]
            metrics.update(
                {
                    "face_w": face.width,
                    "face_h": face.height,
                    "yaw": round(face.yaw, 2),
                    "pitch": round(face.pitch, 2),
                    "roll": round(face.roll, 2),
                }
            )
            checks.append(_check("single_face", "PASS", 1, 1, "Single face detected."))
            if abs(face.yaw) > 35.0 or abs(face.pitch) > 30.0:
                ang_msg = f"Extreme head pose (yaw={face.yaw:.1f}, pitch={face.pitch:.1f}); frontal or slight turn required."
                checks.append(_check("face_angle", "FAIL", {"yaw": round(face.yaw, 1), "pitch": round(face.pitch, 1)}, "|yaw|<=35, |pitch|<=30", ang_msg))
                reasons.append(ang_msg)
                suggestions.append("Provide a frontal or near-frontal portrait facing toward the camera.")
            else:
                checks.append(_check("face_angle", "PASS", {"yaw": round(face.yaw, 1), "pitch": round(face.pitch, 1)}, "|yaw|<=35, |pitch|<=30", "Head angle acceptable for Step 0."))

    status = _status(checks)
    verdict = "reject" if status == "FAIL" else "pass_for_step0"
    review_note = (
        "stylized_3d mode: human CV face rejection is disabled; the visual Agent must confirm "
        "3D cartoon/IP character clarity, unobstructed silhouette, and accessory consistency before Step 0."
        if avatar_style == "stylized_3d"
        else SOURCE_VISUAL_REVIEW_NOTE
    )
    return {
        "status": status,
        "mode": "source",
        "avatar_style": avatar_style,
        "verdict": verdict,
        "reasons": reasons,
        "checks": checks,
        "metrics": metrics,
        "suggestions": suggestions,
        "agent_visual_review_required": True,
        "agent_visual_review_note": review_note,
    }


def precheck_photo(
    path: str | Path,
    *,
    skip_cv: bool = False,
    avatar_style: str = "realistic",
) -> dict:
    path = Path(path)
    image = cv2.imread(str(path))
    if image is None:
        raise InputError(f"cannot read image: {path}")
    height, width = image.shape[:2]
    checks: list[dict] = []
    suggestions: list[str] = []
    aspect_ratio = round(width / max(height, 1), 4)
    is_portrait = height > width
    metrics: dict[str, Any] = {
        "avatar_style": avatar_style,
        "width": width,
        "height": height,
        "aspect_ratio": aspect_ratio,
        "is_portrait": is_portrait,
        "path": str(path),
        "sharpness": round(laplacian_variance(image), 2),
        "framing_reminder": FRAMING_SELF_CHECK_REMINDER,
    }

    if not is_portrait:
        aspect_status = "FAIL"
        aspect_msg = (
            f"Portrait orientation required (got {width}x{height}). "
            "输入源图必须为竖屏（推荐 9:16，如 1080x1920 或 720x1280），横屏/方图会导致裁剪或人脸过小。"
        )
        suggestions.append("Provide a vertical 9:16 portrait photo (e.g., 1080x1920 or 720x1280).")
    elif abs(aspect_ratio - TARGET_ASPECT_RATIO) > ASPECT_RATIO_TOLERANCE:
        aspect_status = "WARN"
        aspect_msg = (
            f"Aspect ratio {aspect_ratio:.4f} deviates from 9:16 ({TARGET_ASPECT_RATIO:.4f}); "
            "建议使用标准 9:16 竖屏构图，避免归一化裁切头肩比例。"
        )
        suggestions.append("Crop or re-frame closer to 9:16 vertical aspect ratio.")
    else:
        aspect_status = "PASS"
        aspect_msg = "Vertical 9:16 portrait orientation OK."
    checks.append(
        _check(
            "portrait_aspect",
            aspect_status,
            aspect_ratio,
            f"portrait ~9:16 ({TARGET_ASPECT_RATIO:.4f} +/- {ASPECT_RATIO_TOLERANCE})",
            aspect_msg,
        )
    )

    short_side, long_side = min(width, height), max(width, height)
    if short_side < MIN_PORTRAIT_WIDTH or long_side < MIN_PORTRAIT_HEIGHT:
        res_status = "FAIL"
        res_msg = (
            f"Resolution {width}x{height} is below minimum {MIN_PORTRAIT_WIDTH}x{MIN_PORTRAIT_HEIGHT}. "
            "分辨率过低会导致口型与五官发糊，请至少提供 720x1280（推荐 1080x1920）。"
        )
        suggestions.append(
            f"Use a higher-resolution vertical portrait (>= {MIN_PORTRAIT_WIDTH}x{MIN_PORTRAIT_HEIGHT}, recommended 1080x1920)."
        )
    elif short_side < 1080 or long_side < 1920:
        res_status = "WARN"
        res_msg = (
            f"Resolution {width}x{height} meets 720p minimum; 1080x1920 vertical 9:16 is recommended."
        )
    else:
        res_status = "PASS"
        res_msg = "Recommended resolution >= 1080x1920 vertical 9:16 OK."
    checks.append(
        _check(
            "resolution",
            res_status,
            [width, height],
            f"min>={MIN_PORTRAIT_WIDTH}x{MIN_PORTRAIT_HEIGHT}; recommended>=1080x1920",
            res_msg,
        )
    )

    checks.append(
        _check(
            "framing_guidance",
            "PASS",
            "half_body_or_chest_up_recommended",
            "half_body / chest_up (face width >= 384px at 1080x1920)",
            FRAMING_SELF_CHECK_REMINDER,
        )
    )
    suggestions.append(FRAMING_SELF_CHECK_REMINDER)

    if avatar_style == "stylized_3d":
        checks.append(
            _check(
                "cv_face_check",
                "PASS",
                "skipped_stylized_3d",
                "visual_agent_review",
                "stylized_3d mode: skipped human CV face/landmark check; visual Agent verifies character clarity and consistency.",
            )
        )
        return {"status": _status(checks), "avatar_style": avatar_style, "checks": checks, "metrics": metrics, "suggestions": suggestions}

    if skip_cv or not is_mediapipe_available():
        checks.append(
            _check(
                "cv_face_check",
                "WARN",
                "skipped",
                "mediapipe",
                "Face/landmark CV check skipped (install optional [cv] extra for automated face width/MAR checks; follow framing_guidance above).",
            )
        )
        return {"status": _status(checks), "checks": checks, "metrics": metrics, "suggestions": suggestions}

    faces = detect_faces(image)
    metrics["face_count"] = len(faces)
    checks.append(_check("single_face", "PASS" if len(faces) == 1 else "FAIL", len(faces), 1))
    if not faces:
        return {
            "status": "FAIL",
            "checks": checks,
            "metrics": metrics,
            "suggestions": ["Provide a clear frontal portrait with a single unobstructed face."],
        }

    face = faces[0]
    metrics.update(
        {
            "face_bbox": list(face.bbox),
            "face_w": face.width,
            "face_h": face.height,
            "face_width_ratio": round(face.width / max(width, 1), 4),
            "mar": round(face.mar, 4),
            "yaw": round(face.yaw, 2),
            "pitch": round(face.pitch, 2),
            "roll": round(face.roll, 2),
            "lighting_ratio": round(lighting_symmetry(image, face), 3),
        }
    )

    if face.width >= RECOMMENDED_FACE_WIDTH_PX:
        fw_status = "PASS"
    elif face.width >= 180:
        fw_status = "WARN"
    else:
        fw_status = "FAIL"
    checks.append(
        _check(
            "face_width",
            fw_status,
            face.width,
            f">={RECOMMENDED_FACE_WIDTH_PX}px recommended; >=180px minimum",
            "Native face width >= 384px avoids upsampling blur during lip-sync inference.",
        )
    )
    checks.append(
        _check(
            "closed_lips",
            "PASS" if face.mar <= 0.08 else "FAIL",
            round(face.mar, 4),
            "<=0.08",
            "Source photo lips should be gently closed.",
        )
    )
    status = _status(checks)
    if fw_status != "PASS":
        suggestions.append("Frame closer (chest/half-body shot) so native face width >= 384px.")
    return {"status": status, "checks": checks, "metrics": metrics, "suggestions": suggestions}


def precheck_anchor(
    path: str | Path,
    *,
    skip_cv: bool = False,
    expected_width: int = 1080,
    expected_height: int = 1920,
    avatar_style: str = "realistic",
) -> dict:
    path = Path(path)
    image = cv2.imread(str(path))
    if image is None:
        raise InputError(f"cannot read anchor image: {path}")
    height, width = image.shape[:2]
    checks = [
        _check(
            "canvas",
            "PASS" if (width, height) == (expected_width, expected_height) else "FAIL",
            [width, height],
            [expected_width, expected_height],
        )
    ]
    metrics: dict[str, Any] = {"width": width, "height": height, "path": str(path)}
    if avatar_style == "stylized_3d" or skip_cv or not is_mediapipe_available():
        return {"status": _status(checks), "avatar_style": avatar_style, "checks": checks, "metrics": metrics, "suggestions": []}

    faces = detect_faces(image)
    checks.append(_check("single_face", "PASS" if len(faces) == 1 else "FAIL", len(faces), 1))
    if not faces:
        return {"status": "FAIL", "checks": checks, "metrics": metrics, "suggestions": ["Re-capture anchor."]}
    face = faces[0]
    hands = detect_hands(image)
    metrics.update({"face_w": face.width, "face_h": face.height, "mar": round(face.mar, 4)})
    checks.append(_check("closed_lips", "PASS" if face.mar <= 0.08 else "FAIL", round(face.mar, 4), "<=0.08"))
    checks.append(_check("mouth_unoccluded", "FAIL" if mouth_occluded(face, hands) else "PASS", mouth_occluded(face, hands), False))
    return {"status": _status(checks), "checks": checks, "metrics": metrics, "suggestions": []}


def precheck_state_image(path: str | Path, state: str, *, skip_cv: bool = False) -> dict:
    path = Path(path)
    image = cv2.imread(str(path))
    if image is None:
        raise InputError(f"cannot read state image: {path}")
    height, width = image.shape[:2]
    checks = [
        _check("canvas", "PASS" if (width, height) == (1080, 1920) else "FAIL", [width, height], [1080, 1920])
    ]
    metrics: dict[str, Any] = {"width": width, "height": height, "state": state}
    if skip_cv or not is_mediapipe_available():
        return {"status": _status(checks), "checks": checks, "metrics": metrics, "suggestions": []}

    faces = detect_faces(image)
    checks.append(_check("single_face", "PASS" if len(faces) == 1 else "FAIL", len(faces), 1))
    if not faces:
        return {"status": "FAIL", "checks": checks, "metrics": metrics, "suggestions": ["Re-generate state image."]}
    face = faces[0]
    hands = detect_hands(image)
    checks.append(_check("closed_lips", "PASS" if face.mar <= 0.08 else "FAIL", round(face.mar, 4), "<=0.08"))
    checks.append(_check("mouth_unoccluded", "FAIL" if mouth_occluded(face, hands) else "PASS", mouth_occluded(face, hands), False))
    checks.append(_check("eyes_unoccluded", "FAIL" if _eye_occluded(face, hands) else "PASS", _eye_occluded(face, hands), False))
    side = _raised_hand_side(hands, width, height)
    metrics["raised_hand_side"] = side
    if state == "explain_left":
        checks.append(_check("viewer_left_gesture", "PASS" if side in {"viewer_left", "center"} else "FAIL", side, "viewer_left"))
    elif state == "explain_right":
        checks.append(_check("viewer_right_gesture", "PASS" if side in {"viewer_right", "center"} else "FAIL", side, "viewer_right"))
    return {"status": _status(checks), "checks": checks, "metrics": metrics, "suggestions": []}
