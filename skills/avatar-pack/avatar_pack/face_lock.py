from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .errors import InputError
from .face_id import (
    DEFAULT_INSIGHTFACE_MODEL,
    analyze_primary_face,
    get_face_analyzer,
    resolve_insightface_root,
)
from .media import DEFAULT_CRF, read_frames, write_frames

INSWAPPER_MODEL_ENV = "TALKALIVE_INSWAPPER_MODEL"
_SWAPPER_CACHE: dict[str, Any] = {}


def resolve_swapper_model_path(
    swapper_model: str | Path | None = None,
    *,
    model_root: str | Path | None = None,
) -> Path:
    """Resolve local inswapper_128.onnx path (never committed to git)."""
    if swapper_model is not None:
        return Path(swapper_model).expanduser().resolve()
    env_val = os.environ.get(INSWAPPER_MODEL_ENV, "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()
    root = resolve_insightface_root(model_root)
    candidates = [
        root / "models" / "inswapper_128.onnx",
        Path.home() / ".cache" / "talkalive" / "models" / "inswapper_128.onnx",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return candidates[0].resolve()


def get_face_swapper(
    *,
    swapper_model: str | Path | None = None,
    model_root: str | Path | None = None,
) -> Any:
    """Load and cache InsightFace inswapper_128.onnx on CPUExecutionProvider."""
    model_path = resolve_swapper_model_path(swapper_model, model_root=model_root)
    if not model_path.is_file():
        raise InputError(
            f"Face-ID lock model not found at {model_path}. "
            f"Place inswapper_128.onnx at {model_path} or set {INSWAPPER_MODEL_ENV}. "
            "See skills/avatar-pack/README.md for model acquisition and license notes.",
            details={"expected_path": str(model_path)},
        )
    key = str(model_path)
    if key in _SWAPPER_CACHE:
        return _SWAPPER_CACHE[key]

    try:
        import insightface
    except Exception as exc:
        raise InputError(
            "insightface/onnxruntime is required for Face-ID lock.",
            details={"import_error": f"{type(exc).__name__}: {exc}"},
        ) from exc

    swapper = insightface.model_zoo.get_model(
        key,
        download=False,
        download_zip=False,
        providers=["CPUExecutionProvider"],
    )
    _SWAPPER_CACHE[key] = swapper
    return swapper


def _face_laplacian_var(img: np.ndarray, bbox: tuple[int, int, int, int]) -> float:
    """Measure grayscale Laplacian variance inside the face bbox."""
    h, w = img.shape[:2]
    x1, y1, x2, y2 = bbox
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    if x2 <= x1 + 4 or y2 <= y1 + 4:
        return 0.0
    gray = cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _restore_face_sharpness(
    img: np.ndarray,
    bbox: tuple[int, int, int, int],
    *,
    target_lap_var: float | None = None,
    sigma: float = 0.95,
    base_amount: float = 0.35,
    max_amount: float = 1.45,
    max_l_delta: float = 18.0,
) -> np.ndarray:
    """Adaptive Lab L-channel unsharp masking inside a feathered inner-face ellipse.

    Compensates for 128x128 swapper softness on mid-clip frames without adding color
    grit, rectangular seams, or clipped white halos.
    """
    if base_amount <= 0.0 and not target_lap_var:
        return img
    h, w = img.shape[:2]
    x1, y1, x2, y2 = bbox
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    bw, bh = x2 - x1, y2 - y1
    if bw <= 8 or bh <= 8:
        return img

    amount = float(base_amount)
    if target_lap_var is not None and target_lap_var > 10.0:
        cur_lap = _face_laplacian_var(img, (x1, y1, x2, y2))
        if cur_lap > 1.0 and cur_lap < target_lap_var * 0.92:
            # Laplacian variance scales roughly quadratically with high-freq gain (1 + amount)
            ratio = float(np.sqrt(target_lap_var / cur_lap))
            adaptive = (ratio - 1.0) * 1.15
            amount = float(np.clip(max(base_amount, adaptive), base_amount, max_amount))

    if amount <= 0.0:
        return img

    out = img.copy()
    roi_bgr = out[y1:y2, x1:x2]
    lab = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    l_ch = lab[..., 0]
    blurred = cv2.GaussianBlur(l_ch, (0, 0), sigmaX=sigma, sigmaY=sigma)
    detail = np.clip(amount * (l_ch - blurred), -max_l_delta, max_l_delta)

    # Feathered inner-face ellipse keeps jaw/hair boundaries completely free of halos
    mask = np.zeros((bh, bw), dtype=np.float32)
    cv2.ellipse(
        mask,
        (bw // 2, bh // 2),
        (max(4, int(bw * 0.46)), max(4, int(bh * 0.48))),
        0.0,
        0.0,
        360.0,
        1.0,
        -1,
    )
    k = max(5, (min(bw, bh) // 7) | 1)
    mask = cv2.GaussianBlur(mask, (k, k), 0)

    lab[..., 0] = np.clip(l_ch + detail * mask, 0.0, 255.0)
    out[y1:y2, x1:x2] = cv2.cvtColor(lab.astype(np.uint8), cv2.COLOR_LAB2BGR)
    return out


def _match_face_skin_lab(
    swapped: np.ndarray,
    anchor: np.ndarray,
    target_bbox: tuple[int, int, int, int],
    anchor_bbox: tuple[int, int, int, int],
    *,
    strength: float = 0.65,
    max_l_shift: float = 18.0,
    max_ab_shift: float = 10.0,
) -> np.ndarray:
    """Gently match swapped inner-face skin Lab toward canonical anchor with feathered mask."""
    if strength <= 0.0:
        return swapped
    h, w = swapped.shape[:2]

    def _inner(img: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
        x1, y1, x2, y2 = box
        bw, bh = max(4, x2 - x1), max(4, y2 - y1)
        ix1 = max(0, int(x1 + bw * 0.22))
        ix2 = min(img.shape[1], int(x2 - bw * 0.22))
        iy1 = max(0, int(y1 + bh * 0.22))
        iy2 = min(img.shape[0], int(y2 - bh * 0.18))
        return img[iy1:iy2, ix1:ix2]

    ref_crop = _inner(anchor, anchor_bbox)
    cur_crop = _inner(swapped, target_bbox)
    if ref_crop.size == 0 or cur_crop.size == 0:
        return swapped

    ref_lab = cv2.cvtColor(ref_crop, cv2.COLOR_BGR2LAB).astype(np.float32)
    cur_lab = cv2.cvtColor(cur_crop, cv2.COLOR_BGR2LAB).astype(np.float32)
    delta = ref_lab.mean(axis=(0, 1)) - cur_lab.mean(axis=(0, 1))
    delta[0] = float(np.clip(delta[0] * strength, -max_l_shift, max_l_shift))
    delta[1] = float(np.clip(delta[1] * strength, -max_ab_shift, max_ab_shift))
    delta[2] = float(np.clip(delta[2] * strength, -max_ab_shift, max_ab_shift))
    if float(np.max(np.abs(delta))) < 0.2:
        return swapped

    tx1, ty1, tx2, ty2 = target_bbox
    cx = int(round(0.5 * (tx1 + tx2)))
    cy = int(round(0.5 * (ty1 + ty2)))
    rx = max(8, int(round((tx2 - tx1) * 0.56)))
    ry = max(8, int(round((ty2 - ty1) * 0.60)))
    mask = np.zeros((h, w), dtype=np.float32)
    cv2.ellipse(mask, (cx, cy), (rx, ry), 0.0, 0.0, 360.0, 1.0, -1)
    k = max(9, (min(rx, ry) // 3) | 1)
    mask = cv2.GaussianBlur(mask, (k, k), 0)

    lab = cv2.cvtColor(swapped, cv2.COLOR_BGR2LAB).astype(np.float32)
    lab[..., 0] = np.clip(lab[..., 0] + mask * delta[0], 0.0, 255.0)
    lab[..., 1] = np.clip(lab[..., 1] + mask * delta[1], 0.0, 255.0)
    lab[..., 2] = np.clip(lab[..., 2] + mask * delta[2], 0.0, 255.0)
    return cv2.cvtColor(lab.astype(np.uint8), cv2.COLOR_LAB2BGR)


def lock_face_identity_frames(
    frames: list[np.ndarray],
    anchor: np.ndarray,
    *,
    model_root: str | Path | None = None,
    model_name: str = DEFAULT_INSIGHTFACE_MODEL,
    swapper_model: str | Path | None = None,
    blend_ratio: float = 1.0,
    sharpen_amount: float = 0.30,
    color_match_strength: float = 0.65,
    analyzer: Any | None = None,
    swapper: Any | None = None,
) -> tuple[list[np.ndarray], dict[str, Any]]:
    """Lock per-frame facial identity to canonical_anchor using InsightFace + inswapper_128."""
    if not frames:
        raise InputError("cannot run face-id lock on zero frames")
    if anchor.shape[:2] != frames[0].shape[:2]:
        anchor = cv2.resize(
            anchor,
            (frames[0].shape[1], frames[0].shape[0]),
            interpolation=cv2.INTER_LANCZOS4,
        )

    app = analyzer if analyzer is not None else get_face_analyzer(
        model_root=model_root, model_name=model_name
    )
    swap = swapper if swapper is not None else get_face_swapper(
        swapper_model=swapper_model, model_root=model_root
    )

    anchor_det = analyze_primary_face(anchor, analyzer=app)
    if anchor_det is None or anchor_det.raw_face is None:
        raise InputError("canonical anchor has no detectable face for Face-ID lock")
    anchor_lap_var = _face_laplacian_var(anchor, anchor_det.bbox)

    blend = float(np.clip(blend_ratio, 0.0, 1.0))
    out: list[np.ndarray] = []
    swapped_count = 0
    missed_count = 0

    for frame in frames:
        det = analyze_primary_face(frame, analyzer=app)
        if det is None or det.raw_face is None:
            missed_count += 1
            out.append(frame.copy())
            continue

        res = swap.get(frame.copy(), det.raw_face, anchor_det.raw_face, paste_back=True)
        if color_match_strength > 0.0:
            res = _match_face_skin_lab(
                res,
                anchor,
                det.bbox,
                anchor_det.bbox,
                strength=color_match_strength,
            )
        if sharpen_amount > 0.0:
            res = _restore_face_sharpness(
                res,
                det.bbox,
                target_lap_var=anchor_lap_var,
                base_amount=sharpen_amount,
            )
        if blend < 0.999:
            res = np.clip(
                blend * res.astype(np.float32) + (1.0 - blend) * frame.astype(np.float32),
                0.0,
                255.0,
            ).astype(np.uint8)
        out.append(res)
        swapped_count += 1

    return out, {
        "applied": swapped_count > 0,
        "frames_total": len(frames),
        "frames_swapped": swapped_count,
        "frames_missed": missed_count,
        "blend_ratio": round(blend, 3),
        "sharpen_amount": round(float(sharpen_amount), 3),
        "color_match_strength": round(float(color_match_strength), 3),
    }


def lock_face_identity_clip(
    src: str | Path,
    anchor_path: str | Path,
    out: str | Path,
    *,
    model_root: str | Path | None = None,
    swapper_model: str | Path | None = None,
    blend_ratio: float = 1.0,
    sharpen_amount: float = 0.30,
    color_match_strength: float = 0.65,
    preset: str = "medium",
    fps: int = 24,
    crf: int = DEFAULT_CRF,
) -> dict[str, Any]:
    """Run per-frame Face-ID lock on a single clip and encode to out."""
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read anchor: {anchor_path}")
    frames = read_frames(src)
    locked, metrics = lock_face_identity_frames(
        frames,
        anchor,
        model_root=model_root,
        swapper_model=swapper_model,
        blend_ratio=blend_ratio,
        sharpen_amount=sharpen_amount,
        color_match_strength=color_match_strength,
    )
    path = write_frames(locked, out, fps=fps, preset=preset, crf=crf)
    return {
        "path": str(path),
        "frames": len(locked),
        "metrics": metrics,
    }
