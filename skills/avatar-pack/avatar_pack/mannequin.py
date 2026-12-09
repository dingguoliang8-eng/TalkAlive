from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .anchor import normalize_anchor_image
from .errors import InputError
from .media import DEFAULT_CRF, read_frames, sha256_file, video_info, write_frames
from .seamlock import cosine_weights
from .spec import STATE_ORDER, is_vace_frame_count, validate_state_subset


DEFAULT_MANNEQUIN_FRAMES = 73
DEFAULT_MANNEQUIN_WIDTH = 720
DEFAULT_MANNEQUIN_HEIGHT = 1280
DEFAULT_MANNEQUIN_RAMP = 6


def _fit_frame(frame: np.ndarray, width: int, height: int) -> np.ndarray:
    if frame.shape[1] == width and frame.shape[0] == height:
        return frame
    ih, iw = frame.shape[:2]
    scale = max(width / iw, height / ih)
    resized = cv2.resize(
        frame,
        (max(width, int(round(iw * scale))), max(height, int(round(ih * scale)))),
        interpolation=cv2.INTER_LANCZOS4,
    )
    rh, rw = resized.shape[:2]
    x0 = (rw - width) // 2
    y0 = (rh - height) // 2
    return resized[y0 : y0 + height, x0 : x0 + width].copy()


def _resample_frames(frames: list[np.ndarray], count: int) -> list[np.ndarray]:
    if not frames:
        raise InputError("cannot lock mannequin clip with zero frames")
    if len(frames) == count:
        return [f.copy() for f in frames]
    indices = np.linspace(0, len(frames) - 1, count).round().astype(int)
    return [frames[int(i)].copy() for i in indices]


def lock_mannequin_frames(
    frames: list[np.ndarray],
    rest_frame: np.ndarray,
    *,
    target_frames: int = DEFAULT_MANNEQUIN_FRAMES,
    width: int | None = None,
    height: int | None = None,
    ramp_frames: int = DEFAULT_MANNEQUIN_RAMP,
) -> list[np.ndarray]:
    """Resample a white-model clip to target_frames and smoothly lock head & tail to rest_frame.

    Ensures frame[0] and frame[-1] are pixel-identical to `rest_frame`, with a cosine ramp
    over `ramp_frames` at both ends so Wan2.1-VACE DWPose skeletons start and finish cleanly
    at the exact shared zero-pose rest stance.
    """
    if not frames:
        raise InputError("cannot lock zero mannequin frames")
    if target_frames < 5:
        raise InputError(f"target_frames must be >= 5, got {target_frames}")

    out_h = height if height is not None else rest_frame.shape[0]
    out_w = width if width is not None else rest_frame.shape[1]
    rest = _fit_frame(rest_frame, out_w, out_h)
    rest_f = rest.astype(np.float32)

    fitted = [_fit_frame(f, out_w, out_h) for f in frames]
    seq = _resample_frames(fitted, target_frames)

    k = max(1, min(ramp_frames, target_frames // 2))
    weights = cosine_weights(k)
    for i, alpha in enumerate(weights):
        seq[i] = (
            (alpha * rest_f + (1.0 - alpha) * seq[i].astype(np.float32))
            .clip(0, 255)
            .astype(np.uint8)
        )
        j = target_frames - 1 - i
        seq[j] = (
            (alpha * rest_f + (1.0 - alpha) * seq[j].astype(np.float32))
            .clip(0, 255)
            .astype(np.uint8)
        )

    seq[0] = rest.copy()
    seq[-1] = rest.copy()
    return seq


def lock_mannequin_clip(
    src: str | Path,
    rest_frame_path: str | Path,
    out: str | Path,
    *,
    frames: int = DEFAULT_MANNEQUIN_FRAMES,
    fps: int = 24,
    width: int = DEFAULT_MANNEQUIN_WIDTH,
    height: int = DEFAULT_MANNEQUIN_HEIGHT,
    ramp_frames: int = DEFAULT_MANNEQUIN_RAMP,
    preset: str = "medium",
    crf: int = DEFAULT_CRF,
) -> dict[str, Any]:
    """Lock a single mannequin driving clip's first & last frames to a shared zero-pose image."""
    src_path = Path(src).expanduser().resolve()
    rest_path = Path(rest_frame_path).expanduser().resolve()
    out_path = Path(out).expanduser().resolve()
    if not src_path.is_file():
        raise InputError(f"mannequin video not found: {src_path}")
    rest_img = cv2.imread(str(rest_path), cv2.IMREAD_COLOR)
    if rest_img is None:
        raise InputError(f"cannot read mannequin rest frame: {rest_path}")

    raw_frames = read_frames(src_path)
    locked = lock_mannequin_frames(
        raw_frames,
        rest_img,
        target_frames=frames,
        width=width,
        height=height,
        ramp_frames=ramp_frames,
    )
    write_frames(locked, out_path, fps=fps, preset=preset, crf=crf)
    info = video_info(out_path)
    spec_ok = (
        (info.width, info.height, info.nb_frames) == (width, height, frames)
        and (info.fps_num, info.fps_den) == (fps, 1)
        and is_vace_frame_count(info.nb_frames)
    )
    return {
        "status": "PASS" if spec_ok else "FAIL",
        "source": str(src_path),
        "rest_frame": str(rest_path),
        "output": str(out_path),
        "width": info.width,
        "height": info.height,
        "fps": f"{info.fps_num}/{info.fps_den}",
        "frames": info.nb_frames,
        "vace_4n_plus_1": is_vace_frame_count(info.nb_frames),
        "ramp_frames": ramp_frames,
        "sha256": sha256_file(out_path),
    }


def _find_mannequin_clip(input_dir: Path, state: str, prefix: str | None) -> Path | None:
    candidates = []
    if prefix:
        candidates.append(input_dir / f"{prefix}_{state}.mp4")
    candidates.extend(
        [
            input_dir / f"mannequin_{state}.mp4",
            input_dir / f"{state}.mp4",
            input_dir / f"mannequin_{state}_3s_72f.mp4",
            input_dir / f"mannequin_{state}_73f.mp4",
        ]
    )
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def lock_mannequin_dir(
    input_dir: str | Path,
    output_dir: str | Path,
    *,
    rest_frame_path: str | Path | None = None,
    prefix: str | None = None,
    states: list[str] | None = None,
    frames: int = DEFAULT_MANNEQUIN_FRAMES,
    fps: int = 24,
    width: int = DEFAULT_MANNEQUIN_WIDTH,
    height: int = DEFAULT_MANNEQUIN_HEIGHT,
    ramp_frames: int = DEFAULT_MANNEQUIN_RAMP,
    preset: str = "medium",
    crf: int = DEFAULT_CRF,
) -> dict[str, Any]:
    """Batch-lock a directory of mannequin state clips to a single shared zero-pose rest frame."""
    in_dir = Path(input_dir).expanduser().resolve()
    out_dir = Path(output_dir).expanduser().resolve()
    if not in_dir.is_dir():
        raise InputError(f"mannequin input_dir not found: {in_dir}")
    target_states = list(STATE_ORDER) if states is None else states
    try:
        validate_state_subset(target_states)
    except ValueError as exc:
        raise InputError(str(exc)) from None
    if prefix is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", prefix):
        raise InputError("prefix must contain 1–64 ASCII letters, digits, underscores or hyphens")
    if not is_vace_frame_count(frames):
        raise InputError("mannequin clips require a 4n+1 frame count of at least 5")

    found: dict[str, Path] = {}
    for st in target_states:
        clip = _find_mannequin_clip(in_dir, st, prefix)
        if clip is not None:
            found[st] = clip
    missing = [state for state in target_states if state not in found]
    if missing:
        return {"status": "FAIL", "missing_states": missing, "locked_count": 0, "states": {}}

    out_dir.mkdir(parents=True, exist_ok=True)
    shared_rest = out_dir / "shared_mannequin_rest.png"
    if rest_frame_path is not None:
        normalize_anchor_image(rest_frame_path, shared_rest, width=width, height=height)
        rest_source = str(Path(rest_frame_path).expanduser().resolve())
    else:
        # Derive shared zero-pose frame from frame 0 of idle (or first available clip)
        ref_state = "idle" if "idle" in found else next(iter(found))
        ref_frames = read_frames(found[ref_state])
        fitted_rest = _fit_frame(ref_frames[0], width, height)
        cv2.imwrite(str(shared_rest), fitted_rest, [cv2.IMWRITE_PNG_COMPRESSION, 3])
        rest_source = f"{found[ref_state]}#frame0"

    results: dict[str, Any] = {}
    for state, src_clip in found.items():
        out_clip = out_dir / f"mannequin_{state}_locked_{frames}f.mp4"
        results[state] = lock_mannequin_clip(
            src_clip,
            shared_rest,
            out_clip,
            frames=frames,
            fps=fps,
            width=width,
            height=height,
            ramp_frames=ramp_frames,
            preset=preset,
            crf=crf,
        )

    failed = [state for state, report in results.items() if report["status"] != "PASS"]
    return {
        "status": "FAIL" if failed else "PASS",
        "failed_states": failed,
        "input_dir": str(in_dir),
        "output_dir": str(out_dir),
        "shared_rest_frame": str(shared_rest),
        "rest_source": rest_source,
        "frames": frames,
        "vace_4n_plus_1": is_vace_frame_count(frames),
        "width": width,
        "height": height,
        "locked_count": len(results),
        "states": results,
    }
