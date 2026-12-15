from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .errors import RuntimeFailure

try:
    import mediapipe as mp
except Exception as _mediapipe_error:  # pragma: no cover - optional CV dependency
    mp = None
    _MEDIAPIPE_IMPORT_ERROR = _mediapipe_error
else:
    _MEDIAPIPE_IMPORT_ERROR = None


FACE_OVAL = [
    10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379,
    378, 400, 377, 152, 148, 176, 149, 150, 136, 172, 58, 132, 93, 234, 127,
    162, 21, 54, 103, 67, 109,
]
LEFT_EYE = [33, 133, 157, 158, 159, 160, 161, 173]
RIGHT_EYE = [362, 263, 387, 386, 385, 384, 398, 466]
MOUTH_LEFT = 61
MOUTH_RIGHT = 291
MOUTH_TOP_INNER = 13
MOUTH_BOTTOM_INNER = 14
CHIN = 152
NOSE_TIP = 1

MODEL_POINTS = np.array(
    [
        (0.0, 0.0, 0.0),
        (0.0, -330.0, -65.0),
        (-225.0, 170.0, -135.0),
        (225.0, 170.0, -135.0),
        (-150.0, -150.0, -125.0),
        (150.0, -150.0, -125.0),
    ],
    dtype=np.float64,
)
MODEL_IDS = [NOSE_TIP, CHIN, 33, 263, MOUTH_LEFT, MOUTH_RIGHT]


@dataclass
class FaceInfo:
    bbox: tuple[int, int, int, int]
    landmarks: np.ndarray
    mar: float
    mouth_width: float
    eye_line_y: float
    yaw: float
    pitch: float
    roll: float

    @property
    def width(self) -> int:
        return self.bbox[2] - self.bbox[0]

    @property
    def height(self) -> int:
        return self.bbox[3] - self.bbox[1]


@dataclass
class HandInfo:
    bbox: tuple[int, int, int, int]
    landmarks: np.ndarray
    handedness: str


def is_mediapipe_available() -> bool:
    if mp is None:
        return False
    solutions = getattr(mp, "solutions", None)
    return (
        solutions is not None
        and hasattr(solutions, "face_mesh")
        and hasattr(solutions, "hands")
    )


def _require_mediapipe() -> None:
    if not is_mediapipe_available():
        detail = _MEDIAPIPE_IMPORT_ERROR or "installed mediapipe package lacks mp.solutions.face_mesh/hands"
        raise RuntimeFailure(
            "mediapipe (legacy solutions.face_mesh/hands API) is required for face/hand CV checks "
            f"(install compatible mediapipe or pass --skip-cv): {detail}"
        )


_face_mesh = None
_hands = None


def _face_mesh_instance():
    global _face_mesh
    _require_mediapipe()
    if _face_mesh is None:
        _face_mesh = mp.solutions.face_mesh.FaceMesh(
            static_image_mode=True,
            max_num_faces=3,
            refine_landmarks=True,
            min_detection_confidence=0.5,
        )
    return _face_mesh


def _hands_instance():
    global _hands
    _require_mediapipe()
    if _hands is None:
        _hands = mp.solutions.hands.Hands(
            static_image_mode=True,
            max_num_hands=2,
            min_detection_confidence=0.5,
        )
    return _hands


def _estimate_pose(pts: np.ndarray, width: int, height: int) -> tuple[float, float, float]:
    image_points = np.array([pts[i] for i in MODEL_IDS], dtype=np.float64)
    focal = float(width)
    center = (width / 2.0, height / 2.0)
    cam = np.array([[focal, 0, center[0]], [0, focal, center[1]], [0, 0, 1]], dtype=np.float64)
    dist = np.zeros((4, 1), dtype=np.float64)
    ok, rvec, _tvec = cv2.solvePnP(MODEL_POINTS, image_points, cam, dist, flags=cv2.SOLVEPNP_ITERATIVE)
    if not ok:
        return 0.0, 0.0, 0.0
    rmat, _ = cv2.Rodrigues(rvec)
    sy = math.sqrt(rmat[0, 0] ** 2 + rmat[1, 0] ** 2)
    if sy > 1e-6:
        pitch = math.degrees(math.atan2(rmat[2, 1], rmat[2, 2]))
        yaw = math.degrees(math.atan2(-rmat[2, 0], sy))
        roll = math.degrees(math.atan2(rmat[1, 0], rmat[0, 0]))
    else:
        pitch = math.degrees(math.atan2(-rmat[1, 2], rmat[1, 1]))
        yaw = math.degrees(math.atan2(-rmat[2, 0], sy))
        roll = 0.0
    return float(yaw), float(pitch), float(roll)


def detect_faces(bgr: np.ndarray) -> list[FaceInfo]:
    height, width = bgr.shape[:2]
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    res = _face_mesh_instance().process(rgb)
    if not res.multi_face_landmarks:
        return []
    faces: list[FaceInfo] = []
    for lm_set in res.multi_face_landmarks:
        pts = np.array([(lm.x * width, lm.y * height) for lm in lm_set.landmark], dtype=np.float64)
        oval = pts[FACE_OVAL]
        x1, y1 = np.floor(oval.min(axis=0)).astype(int)
        x2, y2 = np.ceil(oval.max(axis=0)).astype(int)
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(width - 1, x2), min(height - 1, y2)
        if x2 - x1 < 30 or y2 - y1 < 30:
            continue
        mouth_w = float(np.linalg.norm(pts[MOUTH_LEFT] - pts[MOUTH_RIGHT]))
        mouth_h = float(np.linalg.norm(pts[MOUTH_TOP_INNER] - pts[MOUTH_BOTTOM_INNER]))
        mar = mouth_h / mouth_w if mouth_w > 1e-6 else 0.0
        eye_y = float((pts[LEFT_EYE].mean(axis=0)[1] + pts[RIGHT_EYE].mean(axis=0)[1]) / 2.0)
        yaw, pitch, roll = _estimate_pose(pts, width, height)
        faces.append(
            FaceInfo(
                bbox=(int(x1), int(y1), int(x2), int(y2)),
                landmarks=pts,
                mar=mar,
                mouth_width=mouth_w,
                eye_line_y=eye_y,
                yaw=yaw,
                pitch=pitch,
                roll=roll,
            )
        )
    return faces


def detect_hands(bgr: np.ndarray) -> list[HandInfo]:
    height, width = bgr.shape[:2]
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    res = _hands_instance().process(rgb)
    if not res.multi_hand_landmarks:
        return []
    out: list[HandInfo] = []
    for idx, lm_set in enumerate(res.multi_hand_landmarks):
        pts = np.array([(lm.x * width, lm.y * height) for lm in lm_set.landmark], dtype=np.float64)
        x1, y1 = np.floor(pts.min(axis=0)).astype(int)
        x2, y2 = np.ceil(pts.max(axis=0)).astype(int)
        label = "unknown"
        if res.multi_handedness and idx < len(res.multi_handedness):
            label = res.multi_handedness[idx].classification[0].label
        out.append(HandInfo(bbox=(int(x1), int(y1), int(x2), int(y2)), landmarks=pts, handedness=label))
    return out


def mouth_occluded(face: FaceInfo, hands: list[HandInfo]) -> bool:
    if not hands:
        return False
    pts = face.landmarks[[MOUTH_LEFT, MOUTH_RIGHT, MOUTH_TOP_INNER, MOUTH_BOTTOM_INNER, CHIN]]
    x1, y1 = pts.min(axis=0)
    x2, y2 = pts.max(axis=0)
    pad_x = face.width * 0.12
    pad_y = face.height * 0.08
    x1, x2 = x1 - pad_x, x2 + pad_x
    y1, y2 = y1 - pad_y, y2 + pad_y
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


def ssim_rgb(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        raise ValueError(f"SSIM shape mismatch: {a.shape} vs {b.shape}")
    a = a.astype(np.float64)
    b = b.astype(np.float64)
    c1 = 2.55**2
    c2 = 7.65**2
    values = []
    for channel in range(a.shape[2]):
        x, y = a[:, :, channel], b[:, :, channel]
        mu_x = cv2.blur(x, (11, 11))
        mu_y = cv2.blur(y, (11, 11))
        sigma_x = np.maximum(cv2.blur(x * x, (11, 11)) - mu_x * mu_x, 0.0)
        sigma_y = np.maximum(cv2.blur(y * y, (11, 11)) - mu_y * mu_y, 0.0)
        sigma_xy = cv2.blur(x * y, (11, 11)) - mu_x * mu_y
        num = (2 * mu_x * mu_y + c1) * (2 * sigma_xy + c2)
        den = (mu_x * mu_x + mu_y * mu_y + c1) * (sigma_x + sigma_y + c2)
        values.append(float(np.mean(num / den)))
    return float(np.mean(values))


def mad_rgb(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        raise ValueError(f"MAD shape mismatch: {a.shape} vs {b.shape}")
    return float(np.mean(np.abs(a.astype(np.float64) - b.astype(np.float64))))


def laplacian_variance(bgr: np.ndarray) -> float:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def lighting_symmetry(bgr: np.ndarray, face: FaceInfo) -> float:
    x1, y1, x2, y2 = face.bbox
    crop = cv2.cvtColor(bgr[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY).astype(np.float64)
    if crop.size == 0:
        return 1.0
    mid = crop.shape[1] // 2
    left = float(np.mean(crop[:, :mid])) + 1e-6
    right = float(np.mean(crop[:, mid:])) + 1e-6
    return max(left, right) / min(left, right)


def contact_sheet(
    items: list[tuple[str, np.ndarray]],
    out: str | Path,
    *,
    cols: int = 3,
    thumb_size: tuple[int, int] = (360, 640),
) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = math.ceil(len(items) / cols)
    tw, th = thumb_size
    label_h = 44
    canvas = np.zeros((rows * (th + label_h), cols * tw, 3), dtype=np.uint8)
    for idx, (label, image) in enumerate(items):
        r, c = divmod(idx, cols)
        thumb = cv2.resize(image, (tw, th), interpolation=cv2.INTER_AREA)
        y0 = r * (th + label_h)
        canvas[y0 : y0 + th, c * tw : (c + 1) * tw] = thumb
        cv2.putText(
            canvas,
            label,
            (c * tw + 12, y0 + th + 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )
    if not cv2.imwrite(str(out), canvas):
        raise RuntimeFailure(f"cannot write contact sheet: {out}")
    return out
