from __future__ import annotations

import json
import math
from pathlib import Path

import cv2
import numpy as np

from .align import detect_face_bbox
from .errors import InputError, RuntimeFailure
from .media import read_frames, sha256_file, write_frames
from .spec import ACTION_STATES
from .vision import detect_faces, is_mediapipe_available


def extract_canonical_anchor(
    reference_clip: str | Path,
    out: str | Path,
    *,
    frame_index: int = 0,
    report_out: str | Path | None = None,
    skip_face_check: bool = False,
) -> dict:
    """Extract an in-domain canonical anchor frame from a reference video (e.g. idle or first V2V clip).

    Keeping the anchor in the same visual domain (color temperature, lighting, contour,
    and framing) as the generated V2V clips prevents head/garment breathing and ghosting
    at seam-locked clip boundaries.
    """
    reference_clip, out = Path(reference_clip), Path(out)
    frames = read_frames(reference_clip)
    if not frames:
        raise InputError(f"reference clip decoded zero frames: {reference_clip}")
    idx = frame_index if frame_index >= 0 else len(frames) + frame_index
    if idx < 0 or idx >= len(frames):
        raise InputError(
            f"frame_index {frame_index} out of range for {reference_clip} ({len(frames)} frames)"
        )
    canonical = frames[idx]
    face_bbox = None if skip_face_check else detect_face_bbox(canonical)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(out), canonical, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
        raise RuntimeFailure(f"cannot write canonical anchor: {out}")

    h, w = canonical.shape[:2]
    report = {
        "status": "PASS",
        "method": "canonical_ref",
        "reference_clip": str(reference_clip),
        "frame_index": idx,
        "resolution": [w, h],
        "face_bbox": list(face_bbox) if face_bbox else None,
        "anchor": str(out),
        "anchor_sha256": sha256_file(out),
    }
    if report_out:
        report_out = Path(report_out)
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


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


def synth_idle(
    anchor_path: str | Path,
    out: str | Path,
    *,
    frames: int = 96,
    fps: int = 24,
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
