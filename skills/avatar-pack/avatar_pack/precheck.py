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


def precheck_photo(path: str | Path, *, skip_cv: bool = False) -> dict:
    path = Path(path)
    image = cv2.imread(str(path))
    if image is None:
        raise InputError(f"cannot read image: {path}")
    height, width = image.shape[:2]
    checks: list[dict] = []
    metrics: dict[str, Any] = {
        "width": width,
        "height": height,
        "path": str(path),
        "sharpness": round(laplacian_variance(image), 2),
    }

    checks.append(
        _check(
            "resolution",
            "PASS" if max(width, height) >= 1920 else "WARN",
            [width, height],
            "long_side>=1920",
            "Recommended long side >= 1920px (1080x1920 vertical 9:16)",
        )
    )

    if skip_cv or not is_mediapipe_available():
        checks.append(
            _check(
                "cv_face_check",
                "WARN",
                "skipped",
                "mediapipe",
                "Face/landmark CV check skipped (install optional [cv] extra for face width/MAR checks)",
            )
        )
        return {"status": _status(checks), "checks": checks, "metrics": metrics, "suggestions": []}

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
    suggestions = []
    if fw_status != "PASS":
        suggestions.append("Frame closer (chest/half-body shot) so native face width >= 384px.")
    return {"status": status, "checks": checks, "metrics": metrics, "suggestions": suggestions}


def precheck_anchor(path: str | Path, *, skip_cv: bool = False) -> dict:
    path = Path(path)
    image = cv2.imread(str(path))
    if image is None:
        raise InputError(f"cannot read anchor image: {path}")
    height, width = image.shape[:2]
    checks = [
        _check("canvas", "PASS" if (width, height) == (1080, 1920) else "FAIL", [width, height], [1080, 1920])
    ]
    metrics: dict[str, Any] = {"width": width, "height": height, "path": str(path)}
    if skip_cv or not is_mediapipe_available():
        return {"status": _status(checks), "checks": checks, "metrics": metrics, "suggestions": []}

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
