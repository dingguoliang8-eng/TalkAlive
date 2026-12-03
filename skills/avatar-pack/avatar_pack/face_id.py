from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .errors import InputError

DEFAULT_INSIGHTFACE_MODEL = "buffalo_l"
INSIGHTFACE_ROOT_ENV = "TALKALIVE_INSIGHTFACE_ROOT"
_ANALYZER_CACHE: dict[tuple[str, str], Any] = {}


@dataclass(frozen=True)
class FaceDetection:
    bbox: tuple[int, int, int, int]
    kps: np.ndarray | None
    det_score: float
    embedding: np.ndarray
    raw_face: Any = None

    @property
    def width(self) -> int:
        return max(1, self.bbox[2] - self.bbox[0])

    @property
    def height(self) -> int:
        return max(1, self.bbox[3] - self.bbox[1])

    @property
    def aspect_ratio(self) -> float:
        return float(self.width) / float(self.height)


def resolve_insightface_root(model_root: str | Path | None = None) -> Path:
    """Resolve local InsightFace cache directory without bundling weights in git."""
    if model_root is not None:
        return Path(model_root).expanduser().resolve()
    for env_name in (INSIGHTFACE_ROOT_ENV, "INSIGHTFACE_HOME"):
        val = os.environ.get(env_name, "").strip()
        if val:
            return Path(val).expanduser().resolve()
    return (Path.home() / ".insightface").resolve()


def check_face_id_models(
    model_root: str | Path | None = None,
    model_name: str = DEFAULT_INSIGHTFACE_MODEL,
) -> tuple[bool, Path, str]:
    """Verify local InsightFace detection + ArcFace recognition ONNX weights exist."""
    root = resolve_insightface_root(model_root)
    model_dir = root / "models" / model_name
    if not model_dir.is_dir():
        return (
            False,
            model_dir,
            (
                f"InsightFace model '{model_name}' not found at {model_dir}. "
                f"Download '{model_name}' into {root / 'models'} or set {INSIGHTFACE_ROOT_ENV}."
            ),
        )
    onnx_files = sorted(p.name for p in model_dir.glob("*.onnx"))
    has_det = any(name.startswith("det_") for name in onnx_files)
    has_rec = any(
        name.startswith(("w600k_", "glintr", "webface", "r100", "r50"))
        for name in onnx_files
    )
    if not (has_det and has_rec):
        return (
            False,
            model_dir,
            (
                f"InsightFace model '{model_name}' at {model_dir} is incomplete "
                f"(found: {onnx_files}; need detection det_*.onnx and ArcFace recognition *.onnx)."
            ),
        )
    return True, model_dir, "ok"


def get_face_analyzer(
    *,
    model_root: str | Path | None = None,
    model_name: str = DEFAULT_INSIGHTFACE_MODEL,
    det_size: tuple[int, int] = (640, 640),
) -> Any:
    """Load and cache InsightFace FaceAnalysis (CPUExecutionProvider, det+rec only).

    Never silently falls back to heuristic descriptors when weights or packages are missing.
    """
    ok, model_dir, reason = check_face_id_models(model_root=model_root, model_name=model_name)
    if not ok:
        raise InputError(
            f"{reason} (Pass --allow-heuristic-face only for offline synthetic tests.)",
            details={"model_name": model_name, "expected_dir": str(model_dir)},
        )

    root = resolve_insightface_root(model_root)
    cache_key = (str(root), model_name)
    if cache_key in _ANALYZER_CACHE:
        return _ANALYZER_CACHE[cache_key]

    try:
        from insightface.app import FaceAnalysis
    except Exception as exc:
        raise InputError(
            "insightface/onnxruntime is required for real Face-ID verification. "
            "Install `insightface` and `onnxruntime` (or pass --allow-heuristic-face only for offline synthetic tests).",
            details={"import_error": f"{type(exc).__name__}: {exc}"},
        ) from exc

    app = FaceAnalysis(
        name=model_name,
        root=str(root),
        allowed_modules=["detection", "recognition"],
        providers=["CPUExecutionProvider"],
    )
    app.prepare(ctx_id=-1, det_size=det_size)
    _ANALYZER_CACHE[cache_key] = app
    return app


def analyze_primary_face(
    bgr: np.ndarray,
    *,
    model_root: str | Path | None = None,
    model_name: str = DEFAULT_INSIGHTFACE_MODEL,
    analyzer: Any | None = None,
) -> FaceDetection | None:
    """Detect the primary portrait face and return its L2-normalized ArcFace embedding."""
    if bgr is None or bgr.size == 0:
        return None
    app = analyzer if analyzer is not None else get_face_analyzer(
        model_root=model_root, model_name=model_name
    )
    faces = app.get(bgr)
    if not faces:
        return None

    h, w = bgr.shape[:2]

    def _score(face: Any) -> float:
        x1, y1, x2, y2 = [float(v) for v in face.bbox]
        area = max(1.0, (x2 - x1) * (y2 - y1))
        cy = 0.5 * (y1 + y2)
        det = float(getattr(face, "det_score", 1.0))
        return area * det * (1.2 if cy < h * 0.65 else 0.7)

    best = max(faces, key=_score)
    x1, y1, x2, y2 = [int(round(float(v))) for v in best.bbox]
    bbox = (max(0, x1), max(0, y1), min(w, x2), min(h, y2))
    emb = getattr(best, "normed_embedding", None)
    if emb is None:
        raw_emb = getattr(best, "embedding", None)
        if raw_emb is None:
            return None
        emb = np.asarray(raw_emb, dtype=np.float32)
        norm = float(np.linalg.norm(emb))
        if norm > 1e-6:
            emb = emb / norm
    else:
        emb = np.asarray(emb, dtype=np.float32)
    kps = getattr(best, "kps", None)
    return FaceDetection(
        bbox=bbox,
        kps=np.asarray(kps, dtype=np.float32) if kps is not None else None,
        det_score=float(getattr(best, "det_score", 1.0)),
        embedding=emb,
        raw_face=best,
    )


def cosine_similarity(emb_a: np.ndarray, emb_b: np.ndarray) -> float:
    a = np.asarray(emb_a, dtype=np.float32).ravel()
    b = np.asarray(emb_b, dtype=np.float32).ravel()
    if a.size == 0 or a.shape != b.shape:
        return 0.0
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na <= 1e-6 or nb <= 1e-6:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def extract_face_square_crop(
    bgr: np.ndarray,
    bbox: tuple[int, int, int, int] | None,
    *,
    size: int = 256,
    pad_scale: float = 1.55,
) -> np.ndarray:
    """Extract a 1:1 square face close-up crop (with jawline/neck/background context)."""
    h, w = bgr.shape[:2]
    if bbox is None:
        side = min(h, w)
        x1 = (w - side) // 2
        y1 = max(0, int(h * 0.05))
        y2 = min(h, y1 + side)
        crop = bgr[y1:y2, x1 : x1 + side]
    else:
        bx1, by1, bx2, by2 = bbox
        cx = 0.5 * (bx1 + bx2)
        cy = 0.5 * (by1 + by2)
        side = max(32.0, max(bx2 - bx1, by2 - by1) * pad_scale)
        half = side * 0.5
        x1 = int(round(cx - half))
        y1 = int(round(cy - half))
        x2 = int(round(cx + half))
        y2 = int(round(cy + half))
        # Clamp while preserving square window where possible
        if x1 < 0:
            x2 = min(w, x2 - x1)
            x1 = 0
        if y1 < 0:
            y2 = min(h, y2 - y1)
            y1 = 0
        if x2 > w:
            x1 = max(0, x1 - (x2 - w))
            x2 = w
        if y2 > h:
            y1 = max(0, y1 - (y2 - h))
            y2 = h
        crop = bgr[y1:y2, x1:x2]
    if crop.size == 0:
        return np.zeros((size, size, 3), dtype=np.uint8)
    return cv2.resize(crop, (size, size), interpolation=cv2.INTER_AREA if crop.shape[0] > size else cv2.INTER_LANCZOS4)
