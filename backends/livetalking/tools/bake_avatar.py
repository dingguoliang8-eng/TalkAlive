#!/usr/bin/env python3
###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Unified offline GPU avatar baking CLI for MuseTalk 1.5, Wav2Lip-256/384,
#      and experimental QuickTalk (gated by ENABLE_QUICKTALK=1)
#    - Parameterized --models-dir and --output-dir (zero hardcoded paths)
#    - MuseTalk loads only VAE + FaceParsing (no UNet) to prevent VRAM OOM
#    - Self-contained pure-PyTorch/OpenCV QuickTalk bundle baker (no kornia)
#    - Added --check-only CPU-friendly preflight and post-bake QC verification
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
###############################################################################
"""Unified offline avatar baking script for TalkAlive LiveTalking GPU worker."""

from __future__ import annotations

import argparse
import gc
import glob
import hashlib
import json
import os
import pickle
import secrets
import shutil
import signal
import sys
import time
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

SUPPORTED_BAKE_ENGINES = ("musetalk", "wav2lip", "wav2lip-256", "wav2lip-384", "quicktalk")

QUICKTALK_COMPLIANCE_NOTICE = (
    "[COMPLIANCE NOTICE] QuickTalk weights carry no explicit commercial license and "
    "offline baking depends on non-commercial InsightFace. For research and "
    "non-commercial evaluation only. Set ENABLE_QUICKTALK=1 to explicitly opt in."
)
WAV2LIP_COMPLIANCE_NOTICE = (
    "[COMPLIANCE NOTICE] Wav2Lip-256/384 weights are restricted by the LRS2 dataset "
    "license and are intended for non-commercial research only."
)
MUSETALK_COMPLIANCE_NOTICE = (
    "[COMPLIANCE NOTICE] MuseTalk 1.5 code is MIT-licensed; verify upstream HDTF and "
    "face-parsing (CelebAMask-HQ) training-data restrictions before commercial use."
)


def _env_flag(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def is_video_file(file_path: Path) -> bool:
    return file_path.suffix.lower() in {".mp4", ".mkv", ".flv", ".avi", ".mov"}


def extract_frames_to_dir(
    source_path: Path,
    save_full_path: Path,
    *,
    expected_frames: int | None = None,
    require_fps: float | None = None,
) -> tuple[int, float]:
    """Extract video or image directory into zero-padded PNG frames."""
    save_full_path.mkdir(parents=True, exist_ok=True)
    fps = 25.0
    count = 0

    if source_path.is_file():
        if is_video_file(source_path):
            cap = cv2.VideoCapture(str(source_path))
            if not cap.isOpened():
                raise RuntimeError(f"Failed to open video: {source_path}")
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                cv2.imwrite(str(save_full_path / f"{count:08d}.png"), frame)
                count += 1
            cap.release()
            if require_fps is not None and abs(fps - require_fps) > 0.15:
                raise RuntimeError(
                    f"Expected {require_fps:.1f}fps video for {source_path.name}, got {fps:.3f}fps"
                )
        else:
            img = cv2.imread(str(source_path))
            if img is None:
                raise RuntimeError(f"Failed to read source image: {source_path}")
            cv2.imwrite(str(save_full_path / "00000000.png"), img)
            count = 1
    elif source_path.is_dir():
        imgs = sorted(
            p
            for p in source_path.iterdir()
            if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg"}
        )
        if not imgs:
            raise RuntimeError(f"No PNG/JPG frames found in directory: {source_path}")
        for idx, img_path in enumerate(imgs):
            img = cv2.imread(str(img_path))
            if img is None:
                raise RuntimeError(f"Failed to read image: {img_path}")
            cv2.imwrite(str(save_full_path / f"{idx:08d}.png"), img)
            count += 1
    else:
        raise FileNotFoundError(f"Input source not found: {source_path}")

    if count == 0:
        raise RuntimeError(f"Zero frames extracted from {source_path}")
    if expected_frames is not None and count != expected_frames:
        raise RuntimeError(
            f"{source_path.name}: expected {expected_frames} frames, got {count}"
        )
    return count, fps


def get_smoothened_boxes(boxes: np.ndarray, window_size: int = 5) -> np.ndarray:
    boxes = boxes.astype(np.float64).copy()
    n = len(boxes)
    if n == 0:
        return boxes
    win_t = min(window_size, n)
    out = np.zeros_like(boxes)
    for i in range(n):
        if i + win_t > n:
            window = boxes[n - win_t :]
        else:
            window = boxes[i : i + win_t]
        out[i] = np.mean(window, axis=0)
    return out


def check_engine_preflight(
    engine: str,
    models_dir: Path,
    video_path: Path | None = None,
) -> dict[str, Any]:
    """CPU-friendly preflight check for engine gate, input source, and required model weights."""
    if engine not in SUPPORTED_BAKE_ENGINES:
        raise ValueError(f"Unsupported engine: {engine!r} (choose from {SUPPORTED_BAKE_ENGINES})")

    warnings: list[str] = []
    if engine == "quicktalk":
        warnings.append(QUICKTALK_COMPLIANCE_NOTICE)
        if not _env_flag("ENABLE_QUICKTALK", "0"):
            raise PermissionError(
                f"QuickTalk offline baking is disabled by default. {QUICKTALK_COMPLIANCE_NOTICE}"
            )
    elif engine.startswith("wav2lip"):
        warnings.append(WAV2LIP_COMPLIANCE_NOTICE)
    elif engine == "musetalk":
        warnings.append(MUSETALK_COMPLIANCE_NOTICE)

    required: list[tuple[str, str]] = []
    if engine == "musetalk":
        required = [
            ("sd-vae/config.json", "file"),
            ("face-parse-bisent/79999_iter.pth", "file"),
            ("face-parse-bisent/resnet18-5c106cde.pth", "file"),
            ("s3fd/s3fd.pth", "file"),
        ]
    elif engine in ("wav2lip", "wav2lip-256", "wav2lip-384"):
        required = [("s3fd/s3fd.pth", "file")]
    elif engine == "quicktalk":
        required = [
            ("quicktalk/checkpoints/quicktalk.pth", "file"),
            ("quicktalk/checkpoints/repair.npy", "file"),
            ("quicktalk/checkpoints/chinese-hubert-large", "dir"),
        ]

    missing: list[str] = []
    present: list[str] = []
    for rel, kind in required:
        p = models_dir / rel
        ok = p.is_dir() if kind == "dir" else p.is_file()
        if ok:
            present.append(str(p))
        else:
            missing.append(str(p))

    video_ok = True if video_path is None else video_path.exists()
    return {
        "engine": engine,
        "models_dir": str(models_dir),
        "video": str(video_path) if video_path is not None else None,
        "video_exists": video_ok,
        "present_weights": present,
        "missing_weights": missing,
        "warnings": warnings,
        "ok": video_ok and len(missing) == 0,
    }


def _resolve_device(device: str) -> str:
    if device == "auto":
        try:
            import torch

            if torch.cuda.is_available():
                return "cuda:0"
            if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
                return "mps"
            return "cpu"
        except ImportError:
            return "cpu"
    return device


def _empty_cuda_cache() -> None:
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        elif hasattr(torch, "mps") and hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except ImportError:
        pass


def cleanup_staging_dirs(output_dir: Path) -> int:
    """Remove leftover `.staging/` directories from interrupted/crashed bake runs."""
    staging_root = output_dir / ".staging"
    if not staging_root.is_dir():
        return 0
    removed = 0
    for child in list(staging_root.iterdir()):
        try:
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
            removed += 1
        except OSError:
            pass
    try:
        staging_root.rmdir()
    except OSError:
        pass
    return removed


def kill_process_group(proc, *, grace_s: float = 3.0) -> None:
    """Terminate an entire subprocess group cleanly (SIGTERM -> SIGKILL)."""
    if proc is None or proc.returncode is not None:
        return
    try:
        pgid = os.getpgid(proc.pid)
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, OSError):
        try:
            proc.terminate()
        except OSError:
            return
    deadline = time.monotonic() + max(0.2, grace_s)
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.05)
    try:
        pgid = os.getpgid(proc.pid)
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


class BakeError(RuntimeError):
    """Structured baking error carrying machine-readable error_code."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message


def precheck_face_frames(
    frames: list[np.ndarray],
    *,
    face_boxes_per_frame: list[list[tuple[int, int, int, int]]] | None = None,
    sample_count: int = 5,
    min_warn_face_width_1080p: int = 280,
) -> dict[str, Any]:
    """Validate sampled frames for missing faces, multiple ambiguous faces, and small face width (D3).

    - Zero faces in any sampled frame -> raises BakeError("FACE_NOT_DETECTED", ...)
    - Consecutive multi-face frames -> raises BakeError("MULTIPLE_FACES_DETECTED", ...)
    - Face width < 280px (scaled to 1080p frame width) -> non-blocking warning (D3)
    """
    if not frames:
        raise BakeError("FACE_NOT_DETECTED", "未检测到视频帧")
    total = len(frames)
    if face_boxes_per_frame is None:
        return {"ok": True, "warnings": [], "sampled_indices": []}

    count = max(1, min(sample_count, total))
    if count == 1:
        indices = [0]
    else:
        indices = sorted({int(round(i * (total - 1) / (count - 1))) for i in range(count)})

    warnings: list[str] = []
    consecutive_multi = 0
    min_norm_width: float | None = None
    for idx in indices:
        boxes = face_boxes_per_frame[idx] if idx < len(face_boxes_per_frame) else []
        valid_boxes = [b for b in boxes if b[2] > b[0] and b[3] > b[1]]
        if len(valid_boxes) == 0:
            raise BakeError("FACE_NOT_DETECTED", f"第 {idx} 帧未检测到清晰正面人脸，请重拍或调整光线")
        if len(valid_boxes) > 1:
            consecutive_multi += 1
            if consecutive_multi >= 2:
                raise BakeError("MULTIPLE_FACES_DETECTED", "连续帧检测到多人入画，请确保画面中仅有单人主讲")
        else:
            consecutive_multi = 0
        primary = max(valid_boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
        fw = primary[2] - primary[0]
        frame_w = max(1, frames[idx].shape[1])
        norm_fw = fw * (1080.0 / float(frame_w))
        if min_norm_width is None or norm_fw < min_norm_width:
            min_norm_width = norm_fw

    if min_norm_width is not None and min_norm_width < float(min_warn_face_width_1080p):
        warnings.append(
            f"脸部占比较小（等效 1080p 脸宽约 {int(round(min_norm_width))}px < {min_warn_face_width_1080p}px），嘴部细节可能偏软"
        )
    return {
        "ok": True,
        "sampled_indices": indices,
        "min_norm_face_width_1080p": round(min_norm_width, 1) if min_norm_width is not None else None,
        "warnings": warnings,
    }


def _atomic_replace_dir(staging_dir: Path, target_dir: Path) -> None:
    """Atomically promote a QC-passed staging directory into target_dir, preserving old on failure."""
    backup_dir: Path | None = None
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    if target_dir.exists():
        backup_dir = target_dir.parent / f".backup_{target_dir.name}_{secrets.token_hex(4)}"
        os.replace(target_dir, backup_dir)
    try:
        os.replace(staging_dir, target_dir)
    except Exception:
        if backup_dir is not None and backup_dir.exists() and not target_dir.exists():
            os.replace(backup_dir, target_dir)
        raise
    if backup_dir is not None and backup_dir.exists():
        shutil.rmtree(backup_dir, ignore_errors=True)


def bake_musetalk(
    video_path: Path,
    avatar_id: str,
    output_dir: Path,
    models_dir: Path,
    *,
    device: str = "auto",
    expected_frames: int | None = None,
    bbox_shift: int = 0,
    extra_margin: int = 10,
    parsing_mode: str = "jaw",
    version: str = "v15",
    left_cheek_width: int = 90,
    right_cheek_width: int = 90,
    vae_model=None,
    face_parser=None,
    landmark_fn: Callable | None = None,
    job_id: str | None = None,
    skip_dlib: bool = True,
    multi_face_boxes: list[list[tuple[int, int, int, int]]] | None = None,
) -> dict[str, Any]:
    """Bake a video/frame sequence into MuseTalk 1.5 assets atomically via `.staging/{job_id}/`."""
    import torch

    print(MUSETALK_COMPLIANCE_NOTICE, flush=True)
    t0 = time.perf_counter()
    resolved_device = _resolve_device(device)

    safe_job_id = (job_id or secrets.token_hex(6)).strip()
    staging_root = output_dir / ".staging"
    staging_dir = staging_root / safe_job_id / avatar_id
    if staging_dir.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)
    avatar_path = output_dir / avatar_id
    full_imgs_path = staging_dir / "full_imgs"
    mask_path = staging_dir / "mask"
    full_imgs_path.mkdir(parents=True, exist_ok=True)
    mask_path.mkdir(parents=True, exist_ok=True)

    vae = None
    fp = None
    try:
        n_frames, fps = extract_frames_to_dir(
            video_path,
            full_imgs_path,
            expected_frames=expected_frames,
        )
        img_paths = sorted(glob.glob(str(full_imgs_path / "*.png")))

        if landmark_fn is not None:
            coords, frames = landmark_fn(img_paths, bbox_shift)
        else:
            from avatars.musetalk.utils.preprocessing import get_landmark_and_bbox

            coords, frames = get_landmark_and_bbox(
                img_paths,
                upperbondrange=bbox_shift,
                models_dir=models_dir,
                device=resolved_device,
                skip_dlib=skip_dlib,
            )

        # Ensure S3FD memory is released before loading VAE + FaceParsing
        gc.collect()
        _empty_cuda_cache()

        if len(coords) != n_frames or len(frames) != n_frames:
            raise BakeError(
                "FACE_DET_MISMATCH",
                f"{avatar_id}: landmark count mismatch coords={len(coords)} frames={len(frames)}",
            )

        boxes_for_check = (
            multi_face_boxes
            if multi_face_boxes is not None
            else [([tuple(int(v) for v in c)] if (int(c[2]) > int(c[0]) and int(c[3]) > int(c[1])) else []) for c in coords]
        )
        precheck = precheck_face_frames(frames, face_boxes_per_frame=boxes_for_check)
        warnings: list[str] = list(precheck.get("warnings") or [])

        height, width = frames[0].shape[:2]
        fixed_coords: list[list[int]] = []
        missing: list[int] = []
        for idx, coord in enumerate(coords):
            x1, y1, x2, y2 = [int(v) for v in coord]
            if x2 <= x1 or y2 <= y1:
                missing.append(idx)
                continue
            if version == "v15":
                y2 = min(y2 + extra_margin, height)
            x1 = max(0, x1)
            y1 = max(0, y1)
            x2 = min(width, x2)
            y2 = min(height, y2)
            fixed_coords.append([x1, y1, x2, y2])
        if missing:
            raise BakeError(
                "FACE_NOT_DETECTED",
                f"{avatar_id}: face detection missed frames: {missing[:20]} (total {len(missing)})",
            )

        # Load only VAE + FaceParsing (never UNet) to keep VRAM footprint low.
        if vae_model is None:
            from avatars.musetalk.models.vae import VAE

            sd_vae_dir = models_dir / "sd-vae"
            if not sd_vae_dir.is_dir():
                raise BakeError(
                    "WEIGHTS_MISSING",
                    f"MuseTalk sd-vae weights directory not found: {sd_vae_dir}. "
                    "Download via: python scripts/download_weights.py --engine musetalk-1.5",
                )
            vae = VAE(model_path=str(sd_vae_dir))
            if resolved_device.startswith("cuda") or resolved_device.startswith("mps"):
                vae.vae = vae.vae.half().to(resolved_device)
            else:
                vae.vae = vae.vae.to(resolved_device)
        else:
            vae = vae_model

        if face_parser is None:
            from avatars.musetalk.utils.face_parsing import FaceParsing

            fp = FaceParsing(
                left_cheek_width=left_cheek_width if version == "v15" else 80,
                right_cheek_width=right_cheek_width if version == "v15" else 80,
                models_dir=models_dir,
                device=resolved_device,
            )
        else:
            fp = face_parser

        from avatars.musetalk.utils.blending import get_image_prepare_material

        latents: list[torch.Tensor] = []
        for idx, (bbox, frame) in enumerate(zip(fixed_coords, frames)):
            x1, y1, x2, y2 = bbox
            crop = frame[y1:y2, x1:x2]
            if crop.size == 0:
                raise BakeError("QC_FAILED", f"{avatar_id}: empty face crop at frame {idx}")
            resized = cv2.resize(crop, (256, 256), interpolation=cv2.INTER_LANCZOS4)
            latent = vae.get_latents_for_unet(resized)
            latents.append(latent.detach().to("cpu", dtype=torch.float16))
        torch.save(latents, staging_dir / "latents.pt")

        mask_coords: list[list[int]] = []
        mask_coverages: list[float] = []
        mode = parsing_mode if version == "v15" else "raw"
        for idx, (bbox, frame) in enumerate(zip(fixed_coords, frames)):
            mask, crop_box = get_image_prepare_material(frame, bbox, fp=fp, mode=mode)
            cv2.imwrite(str(mask_path / f"{idx:08d}.png"), mask)
            mask_coords.append([int(v) for v in crop_box])
            mask_coverages.append(float((mask > 127).mean()))
            full_img_file = full_imgs_path / f"{idx:08d}.png"
            if not full_img_file.is_file():
                cv2.imwrite(str(full_img_file), frame)

        with open(staging_dir / "coords.pkl", "wb") as fh:
            pickle.dump(fixed_coords, fh)
        with open(staging_dir / "mask_coords.pkl", "wb") as fh:
            pickle.dump(mask_coords, fh)

        source_sha = sha256_file(video_path) if video_path.is_file() else ""
        info = {
            "avatar_id": avatar_id,
            "model": "musetalk",
            "model_variant": f"musetalk_{version}",
            "video_path": str(video_path.resolve()),
            "source_sha256": source_sha,
            "frame_count": len(frames),
            "resolution": [int(width), int(height)],
            "fps": round(fps, 3),
            "bbox_shift": bbox_shift,
            "extra_margin": extra_margin,
            "parsing_mode": mode,
            "version": version,
            "latent_shape": list(latents[0].shape),
            "latent_dtype": "float16",
            "coords_format": "x1_y1_x2_y2",
            "warnings": warnings,
        }
        (staging_dir / "avator_info.json").write_text(
            json.dumps(info, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        loaded_latents = torch.load(staging_dir / "latents.pt", map_location="cpu", weights_only=True)
        full_cnt = len(glob.glob(str(full_imgs_path / "*.png")))
        mask_cnt = len(glob.glob(str(mask_path / "*.png")))
        latent_ok = all(list(t.shape) == [1, 8, 32, 32] for t in loaded_latents)
        crop_in_bounds = all(
            c[0] >= 0 and c[1] >= 0 and c[2] <= width and c[3] <= height
            for c in mask_coords
        )
        passed = (
            full_cnt == n_frames
            and mask_cnt == n_frames
            and len(fixed_coords) == n_frames
            and len(mask_coords) == n_frames
            and len(loaded_latents) == n_frames
            and latent_ok
            and crop_in_bounds
        )
        if not passed:
            raise BakeError("QC_FAILED", f"{avatar_id}: MuseTalk post-bake QC failed")

        # Promote staging dir atomically ONLY after QC PASS
        _atomic_replace_dir(staging_dir, avatar_path)
        qc = {
            "status": "PASS",
            "avatar_id": avatar_id,
            "engine": "musetalk",
            "output_dir": str(avatar_path),
            "full_imgs": full_cnt,
            "mask": mask_cnt,
            "coords": len(fixed_coords),
            "mask_coords": len(mask_coords),
            "latents": len(loaded_latents),
            "latent_shapes_ok": latent_ok,
            "crop_in_bounds": crop_in_bounds,
            "mask_coverage_median": round(float(np.median(mask_coverages)), 5),
            "source_sha256": source_sha,
            "warnings": warnings,
            "seconds": round(time.perf_counter() - t0, 2),
        }
        return qc
    finally:
        if vae_model is None and vae is not None:
            del vae
        if face_parser is None and fp is not None:
            del fp
        gc.collect()
        _empty_cuda_cache()
        job_staging_parent = staging_root / safe_job_id
        if job_staging_parent.is_dir():
            shutil.rmtree(job_staging_parent, ignore_errors=True)
        try:
            staging_root.rmdir()
        except OSError:
            pass


def bake_wav2lip(
    video_path: Path,
    avatar_id: str,
    output_dir: Path,
    models_dir: Path,
    *,
    img_size: int = 384,
    pads: tuple[int, int, int, int] | None = None,
    nosmooth: bool = False,
    face_det_batch_size: int = 4,
    device: str = "auto",
    expected_frames: int | None = None,
    detector=None,
) -> dict[str, Any]:
    """Bake a video/frame sequence into Wav2Lip-256 or Wav2Lip-384 assets."""
    print(WAV2LIP_COMPLIANCE_NOTICE, flush=True)
    t0 = time.perf_counter()
    resolved_device = _resolve_device(device)
    resolved_pads = pads if pads is not None else ((0, 16, 8, 8) if img_size == 384 else (0, 10, 0, 0))

    avatar_path = output_dir / avatar_id
    if avatar_path.is_dir():
        shutil.rmtree(avatar_path)
    full_imgs_path = avatar_path / "full_imgs"
    face_imgs_path = avatar_path / "face_imgs"
    coords_path = avatar_path / "coords.pkl"
    full_imgs_path.mkdir(parents=True, exist_ok=True)
    face_imgs_path.mkdir(parents=True, exist_ok=True)

    n_frames, fps = extract_frames_to_dir(
        video_path,
        full_imgs_path,
        expected_frames=expected_frames,
    )
    img_paths = sorted(glob.glob(str(full_imgs_path / "*.png")))
    frames = [cv2.imread(p) for p in img_paths]

    if detector is None:
        from avatars.wav2lip.face_detection import FaceAlignment, LandmarksType

        s3fd_path = models_dir / "s3fd" / "s3fd.pth"
        det = FaceAlignment(
            LandmarksType._2D,
            flip_input=False,
            device=resolved_device,
            path_to_detector=str(s3fd_path) if s3fd_path.is_file() else None,
        )
    else:
        det = detector

    bs = max(1, face_det_batch_size)
    predictions: list[tuple[int, int, int, int] | None] = []
    while True:
        predictions = []
        try:
            for i in range(0, len(frames), bs):
                predictions.extend(det.get_detections_for_batch(np.array(frames[i : i + bs])))
            break
        except RuntimeError:
            if bs == 1:
                raise RuntimeError(f"{avatar_id}: OOM during S3FD face detection at batch_size=1")
            bs //= 2
            print(f"[Wav2Lip] OOM during face detection; retrying with batch_size={bs}", flush=True)

    missing = [i for i, r in enumerate(predictions) if r is None]
    if missing:
        raise RuntimeError(
            f"{avatar_id}: face detection missed frames: {missing[:20]} (total {len(missing)})"
        )

    pady1, pady2, padx1, padx2 = resolved_pads
    results = []
    for rect, image in zip(predictions, frames):
        assert rect is not None
        y1 = max(0, int(rect[1]) - pady1)
        y2 = min(image.shape[0], int(rect[3]) + pady2)
        x1 = max(0, int(rect[0]) - padx1)
        x2 = min(image.shape[1], int(rect[2]) + padx2)
        results.append([x1, y1, x2, y2])

    boxes = np.array(results, dtype=np.float64)
    if not nosmooth:
        boxes = get_smoothened_boxes(boxes, window_size=5)

    coord_list: list[tuple[int, int, int, int]] = []
    for idx, (rect, frame) in enumerate(zip(boxes, frames)):
        h, w = frame.shape[:2]
        x1 = max(0, int(round(rect[0])))
        y1 = max(0, int(round(rect[1])))
        x2 = min(w, int(round(rect[2])))
        y2 = min(h, int(round(rect[3])))
        face_frame = frame[y1:y2, x1:x2]
        if face_frame.size == 0:
            raise RuntimeError(f"{avatar_id}: empty face crop at frame {idx}")
        resized_face = cv2.resize(
            face_frame,
            (img_size, img_size),
            interpolation=cv2.INTER_LANCZOS4,
        )
        cv2.imwrite(str(face_imgs_path / f"{idx:08d}.png"), resized_face)
        coord_list.append((y1, y2, x1, x2))

    with open(coords_path, "wb") as fh:
        pickle.dump(coord_list, fh)

    source_sha = sha256_file(video_path) if video_path.is_file() else ""
    info = {
        "avatar_id": avatar_id,
        "model": "wav2lip",
        "model_variant": "wav2lip_384" if img_size == 384 else f"wav2lip_{img_size}",
        "video_path": str(video_path.resolve()),
        "source_sha256": source_sha,
        "frame_count": len(frames),
        "resolution": [int(frames[0].shape[1]), int(frames[0].shape[0])],
        "fps": round(fps, 3),
        "img_size": img_size,
        "pads": list(resolved_pads),
        "nosmooth": bool(nosmooth),
        "coords_format": "y1_y2_x1_x2",
    }
    (avatar_path / "avator_info.json").write_text(
        json.dumps(info, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    full_cnt = len(glob.glob(str(full_imgs_path / "*.png")))
    face_files = sorted(glob.glob(str(face_imgs_path / "*.png")))
    face_cnt = len(face_files)
    sample_shape = list(cv2.imread(face_files[0]).shape) if face_files else []
    with open(coords_path, "rb") as fh:
        loaded_coords = pickle.load(fh)

    if detector is None:
        del det
    gc.collect()
    _empty_cuda_cache()

    passed = (
        full_cnt == n_frames
        and face_cnt == n_frames
        and len(loaded_coords) == n_frames
        and sample_shape == [img_size, img_size, 3]
    )
    qc = {
        "status": "PASS" if passed else "FAIL",
        "avatar_id": avatar_id,
        "engine": "wav2lip",
        "img_size": img_size,
        "output_dir": str(avatar_path),
        "full_imgs": full_cnt,
        "face_imgs": face_cnt,
        "coords": len(loaded_coords),
        "face_shape": sample_shape,
        "source_sha256": source_sha,
        "seconds": round(time.perf_counter() - t0, 2),
    }
    if not passed:
        raise RuntimeError(f"{avatar_id}: Wav2Lip post-bake QC failed: {qc}")
    return qc


# ---------------------------------------------------------------------------
# Pure-PyTorch + OpenCV QuickTalk Offline Baker (zero kornia/external repo deps)
# ---------------------------------------------------------------------------

def _invert_affine_2x3(affine: np.ndarray) -> np.ndarray:
    """Analytically invert a 2x3 affine matrix."""
    m33 = np.eye(3, dtype=np.float64)
    m33[:2, :] = affine.astype(np.float64)
    inv = np.linalg.inv(m33)
    return inv[:2, :].astype(np.float32)


class _PureAlignRestore:
    """Self-contained 3-point similarity alignment matching QuickTalkEngine warp_affine."""

    _BASE_TEMPLATE_256 = np.array(
        [
            [86.0, 96.0],
            [170.0, 96.0],
            [128.0, 146.0],
        ],
        dtype=np.float32,
    )

    def __init__(self, resolution: int = 256, upscale_factor: float = 1.0) -> None:
        self.resolution = int(resolution)
        self.upscale_factor = float(upscale_factor)
        scale = self.resolution / 256.0
        self.template = self._BASE_TEMPLATE_256 * scale
        self.p_bias: np.ndarray | None = None

    def align_warp_face(
        self,
        rgb: np.ndarray,
        landmarks3: np.ndarray,
        *,
        smooth: bool = True,
    ) -> tuple[np.ndarray, np.ndarray]:
        pts = np.asarray(landmarks3, dtype=np.float32).reshape(3, 2)
        if smooth:
            if self.p_bias is None:
                self.p_bias = pts.copy()
            else:
                self.p_bias = 0.85 * pts + 0.15 * self.p_bias
            pts = self.p_bias

        affine, _ = cv2.estimateAffinePartial2D(
            pts,
            self.template,
            method=cv2.LMEDS,
        )
        if affine is None:
            affine = cv2.getAffineTransform(pts, self.template)
        affine = affine.astype(np.float32)
        warped = cv2.warpAffine(
            rgb,
            affine,
            (self.resolution, self.resolution),
            flags=cv2.INTER_LANCZOS4,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(135, 133, 132),
        )
        return warped, affine


class _PureAlignRestore5Pt:
    """5-point similarity alignment using exact QuickTalk 256x256 crop template and tight EMA."""

    _BASE_TEMPLATE_256 = np.array(
        [
            [70.0, 72.0],
            [182.0, 72.0],
            [126.0, 125.0],
            [76.0, 172.0],
            [176.0, 172.0],
        ],
        dtype=np.float32,
    )

    def __init__(
        self,
        resolution: int = 256,
        upscale_factor: float = 1.0,
        smooth_alpha: float = 0.90,
    ) -> None:
        self.resolution = int(resolution)
        self.upscale_factor = float(upscale_factor)
        self.smooth_alpha = float(min(max(smooth_alpha, 0.05), 1.0))
        scale = self.resolution / 256.0
        self.template = self._BASE_TEMPLATE_256 * scale
        self.p_bias: np.ndarray | None = None

    def align_warp_face(
        self,
        rgb: np.ndarray,
        landmarks5: np.ndarray,
        *,
        smooth: bool = True,
    ) -> tuple[np.ndarray, np.ndarray]:
        pts = np.asarray(landmarks5, dtype=np.float32).reshape(5, 2)
        if smooth:
            if self.p_bias is None:
                self.p_bias = pts.copy()
            else:
                a = self.smooth_alpha
                self.p_bias = a * pts + (1.0 - a) * self.p_bias
            pts = self.p_bias

        affine, _ = cv2.estimateAffinePartial2D(
            pts,
            self.template,
            method=cv2.LMEDS,
        )
        if affine is None:
            affine, _ = cv2.estimateAffinePartial2D(pts, self.template)
        if affine is None:
            affine = cv2.getAffineTransform(pts[:3], self.template[:3])
        affine = affine.astype(np.float32)
        warped = cv2.warpAffine(
            rgb,
            affine,
            (self.resolution, self.resolution),
            flags=cv2.INTER_LANCZOS4,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(0, 0, 0),
        )
        return warped, affine


def _default_insightface_landmarks5(models_dir: Path, device: str) -> Callable[[np.ndarray], np.ndarray | None]:
    """Create a 5-point SCRFD (det_10g kps) landmark extractor backed by InsightFace."""
    try:
        from insightface.app import FaceAnalysis  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "QuickTalk offline baking requires the non-commercial 'insightface' package "
            "(pip install insightface onnxruntime-gpu). "
            + QUICKTALK_COMPLIANCE_NOTICE
        ) from exc

    providers = (
        ["CUDAExecutionProvider", "CPUExecutionProvider"]
        if device.startswith("cuda")
        else ["CPUExecutionProvider"]
    )
    aux_root = models_dir / "quicktalk" / "checkpoints" / "auxiliary"
    kwargs: dict[str, Any] = {"name": "buffalo_l", "providers": providers}
    if aux_root.is_dir():
        kwargs["root"] = str(aux_root)
    app = FaceAnalysis(**kwargs)
    ctx_id = 0 if device.startswith("cuda") else -1
    app.prepare(ctx_id=ctx_id, det_size=(640, 640))

    def _detect(rgb: np.ndarray) -> np.ndarray | None:
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        faces = app.get(bgr)
        if not faces:
            return None
        face = max(faces, key=lambda f: float((f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1])))
        kps = getattr(face, "kps", None)
        if kps is not None and len(kps) >= 5:
            return np.asarray(kps[:5], dtype=np.float32)
        lm106 = getattr(face, "landmark_2d_106", None)
        if lm106 is not None and len(lm106) >= 106:
            pt_left_eye = np.mean(lm106[[43, 48, 49, 51, 50]], axis=0)
            pt_right_eye = np.mean(lm106[101:106], axis=0)
            pt_nose = np.mean(lm106[[74, 77, 83, 86]], axis=0)
            pt_mouth_l = lm106[52]
            pt_mouth_r = lm106[61]
            return np.asarray([pt_left_eye, pt_right_eye, pt_nose, pt_mouth_l, pt_mouth_r], dtype=np.float32)
        return None

    return _detect


def _default_insightface_landmarks3(models_dir: Path, device: str) -> Callable[[np.ndarray], np.ndarray | None]:
    """Create a 3-point (left_eye, right_eye, nose) landmark extractor backed by InsightFace."""
    try:
        from insightface.app import FaceAnalysis  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "QuickTalk offline baking requires the non-commercial 'insightface' package "
            "(pip install insightface onnxruntime-gpu). "
            + QUICKTALK_COMPLIANCE_NOTICE
        ) from exc

    providers = (
        ["CUDAExecutionProvider", "CPUExecutionProvider"]
        if device.startswith("cuda")
        else ["CPUExecutionProvider"]
    )
    aux_root = models_dir / "quicktalk" / "checkpoints" / "auxiliary"
    kwargs: dict[str, Any] = {"name": "buffalo_l", "providers": providers}
    if aux_root.is_dir():
        kwargs["root"] = str(aux_root)
    app = FaceAnalysis(**kwargs)
    ctx_id = 0 if device.startswith("cuda") else -1
    app.prepare(ctx_id=ctx_id, det_size=(640, 640))

    def _detect(rgb: np.ndarray) -> np.ndarray | None:
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        faces = app.get(bgr)
        if not faces:
            return None
        face = max(faces, key=lambda f: float((f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1])))
        lm106 = getattr(face, "landmark_2d_106", None)
        if lm106 is not None and len(lm106) >= 106:
            pt_left_eye = np.mean(lm106[[43, 48, 49, 51, 50]], axis=0)
            pt_right_eye = np.mean(lm106[101:106], axis=0)
            pt_nose = np.mean(lm106[[74, 77, 83, 86]], axis=0)
            return np.round([pt_left_eye, pt_right_eye, pt_nose]).astype(np.float32)
        kps = getattr(face, "kps", None)
        if kps is not None and len(kps) >= 3:
            return np.round(kps[:3]).astype(np.float32)
        return None

    return _detect


def bake_quicktalk(
    video_path: Path,
    avatar_id: str,
    output_dir: Path,
    models_dir: Path,
    *,
    device: str = "auto",
    expected_frames: int | None = None,
    resolution: int = 256,
    scale_h: float = 1.6,
    scale_w: float = 3.6,
    neck_fade_start: float | None = None,
    neck_fade_end: float | None = None,
    smooth_alpha: float = 0.90,
    landmark5_fn: Callable[[np.ndarray], np.ndarray | None] | None = None,
    landmark3_fn: Callable[[np.ndarray], np.ndarray | None] | None = None,
) -> dict[str, Any]:
    """Bake a 25fps video into QuickTalk assets loadable by quicktalk_avatar.py.

    Strictly gated behind ENABLE_QUICKTALK=1 (non-commercial research only).
    """
    import torch
    from avatars.quicktalk.warp import pure_torch_warp_affine

    print(QUICKTALK_COMPLIANCE_NOTICE, flush=True)
    if not _env_flag("ENABLE_QUICKTALK", "0"):
        raise PermissionError(
            f"QuickTalk offline baking is disabled by default. {QUICKTALK_COMPLIANCE_NOTICE}"
        )

    t0 = time.perf_counter()
    resolved_device = _resolve_device(device)
    torch_device = torch.device(resolved_device)

    avatar_path = output_dir / avatar_id
    if avatar_path.is_dir():
        shutil.rmtree(avatar_path)
    full_imgs_path = avatar_path / "full_imgs"
    full_imgs_path.mkdir(parents=True, exist_ok=True)

    require_fps = 25.0 if (video_path.is_file() and is_video_file(video_path)) else None
    n_frames, fps = extract_frames_to_dir(
        video_path,
        full_imgs_path,
        expected_frames=expected_frames,
        require_fps=require_fps,
    )
    img_paths = sorted(glob.glob(str(full_imgs_path / "*.png")))
    frames = [cv2.imread(p) for p in img_paths]
    h, w = frames[0].shape[:2]

    use_3pt_legacy = landmark3_fn is not None and landmark5_fn is None
    if use_3pt_legacy:
        detect_lm = landmark3_fn
        restorer: _PureAlignRestore | _PureAlignRestore5Pt = _PureAlignRestore(resolution=resolution)
        alignment_mode = "3pt_legacy"
        effective_alpha = 0.85
    else:
        detect_lm = landmark5_fn or _default_insightface_landmarks5(models_dir, resolved_device)
        restorer = _PureAlignRestore5Pt(resolution=resolution, smooth_alpha=smooth_alpha)
        alignment_mode = "5pt_scrfd"
        effective_alpha = restorer.smooth_alpha
    unit_mask = torch.ones((1, 1, resolution, resolution), device=torch_device, dtype=torch.float32)
    zero_fill = torch.zeros((1,), device=torch_device, dtype=torch.float32)

    faces_rgb_list: list[np.ndarray] = []
    coords_list: list[list[int]] = []
    rois_list: list[list[int]] = []
    inv_affines_list: list[torch.Tensor] = []
    hard_masks_list: list[torch.Tensor] = []
    soft_masks_list: list[torch.Tensor] = []

    for idx, frame_bgr in enumerate(frames):
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        landmarks = detect_lm(rgb)
        if landmarks is None:
            raise RuntimeError(f"{avatar_id}: face landmarks not detected at frame {idx}")

        if isinstance(restorer, _PureAlignRestore5Pt):
            face_rgb_crop, affine = restorer.align_warp_face(rgb, landmarks5=landmarks, smooth=True)
        else:
            face_rgb_crop, affine = restorer.align_warp_face(rgb, landmarks3=landmarks, smooth=True)
        coords = [0, 0, int(face_rgb_crop.shape[1]), int(face_rgb_crop.shape[0])]
        face_rgb_256 = (
            face_rgb_crop
            if face_rgb_crop.shape[:2] == (resolution, resolution)
            else cv2.resize(face_rgb_crop, (resolution, resolution), interpolation=cv2.INTER_LANCZOS4)
        )

        inv_affine_np = _invert_affine_2x3(affine)
        inv_affine_t = torch.from_numpy(inv_affine_np).to(device=torch_device, dtype=torch.float32).unsqueeze(0)

        inv_mask = pure_torch_warp_affine(unit_mask, inv_affine_t, (h, w), zero_fill)
        inv_mask_np = inv_mask.squeeze().detach().cpu().numpy().astype(np.float32)

        erode_k = max(2, int(2 * restorer.upscale_factor))
        hard_mask_np = cv2.erode(inv_mask_np, np.ones((erode_k, erode_k), np.uint8))

        ys, xs = np.where(hard_mask_np > 0.001)
        if len(xs) == 0 or len(ys) == 0:
            x0, y0, x1, y1 = 0, 0, w, h
        else:
            pad = 16
            x0 = max(int(xs.min()) - pad, 0)
            x1 = min(int(xs.max()) + pad + 1, w)
            y0 = max(int(ys.min()) - pad, 0)
            y1 = min(int(ys.max()) + pad + 1, h)

        total_face_area = int(np.sum(hard_mask_np))
        w_edge = max(int(np.sqrt(max(total_face_area, 1))) // 20, 1)
        erosion_radius = max(w_edge * 2, 1)
        kh = max(1, int(erosion_radius * scale_h))
        kw = max(1, int(erosion_radius * scale_w))
        inv_mask_center = cv2.erode(hard_mask_np, np.ones((kh, kw), np.uint8))

        blur_size = max(w_edge * 2 + 1, 3)
        if blur_size % 2 == 0:
            blur_size += 1
        sigma = 0.3 * ((blur_size - 1) * 0.5 - 1) + 0.8
        soft_mask_full = cv2.GaussianBlur(inv_mask_center, (blur_size, blur_size), sigmaX=sigma, sigmaY=sigma)

        hard_mask_roi = torch.from_numpy(np.ascontiguousarray(hard_mask_np[y0:y1, x0:x1])).to(torch.float16)
        soft_mask_roi = torch.from_numpy(np.ascontiguousarray(soft_mask_full[y0:y1, x0:x1])).to(torch.float16)

        if neck_fade_start is not None and neck_fade_end is not None:
            roi_h = soft_mask_roi.shape[0]
            fs = min(max(int(roi_h * neck_fade_start), 0), max(roi_h - 1, 0))
            fe = min(max(int(roi_h * neck_fade_end), fs + 1), roi_h)
            weights = torch.ones((roi_h,), dtype=torch.float32)
            weights[fs:fe] = torch.linspace(1.0, 0.0, fe - fs, dtype=torch.float32)
            weights[fe:] = 0.0
            soft_mask_roi = (soft_mask_roi.float() * weights[:, None]).to(torch.float16)

        inv_affine_roi = inv_affine_np.copy()
        inv_affine_roi[0, 2] -= x0
        inv_affine_roi[1, 2] -= y0

        faces_rgb_list.append(face_rgb_256.astype(np.uint8, copy=False))
        coords_list.append(coords)
        rois_list.append([x0, y0, x1, y1])
        inv_affines_list.append(torch.from_numpy(inv_affine_roi).to(torch.float32))
        hard_masks_list.append(hard_mask_roi)
        soft_masks_list.append(soft_mask_roi)

    bundle = {
        "version": 1,
        "resolution": resolution,
        "scale_h": scale_h,
        "scale_w": scale_w,
        "faces_rgb": torch.from_numpy(np.stack(faces_rgb_list, axis=0)),
        "coords": torch.tensor(coords_list, dtype=torch.int32),
        "rois": torch.tensor(rois_list, dtype=torch.int32),
        "inv_affine_rois": torch.stack(inv_affines_list, dim=0),
        "hard_masks_roi": hard_masks_list,
        "soft_masks_roi": soft_masks_list,
    }
    bundle_path = avatar_path / "quicktalk_bundle.pt"
    torch.save(bundle, bundle_path)

    # Verify bundle loads cleanly with weights_only=True (same contract as quicktalk_avatar.load_avatar)
    reloaded = torch.load(bundle_path, map_location="cpu", weights_only=True)
    full_cnt = len(glob.glob(str(full_imgs_path / "*.png")))
    bundle_frames = int(reloaded["faces_rgb"].shape[0])

    source_sha = sha256_file(video_path) if video_path.is_file() else ""
    info = {
        "avatar_id": avatar_id,
        "model": "quicktalk",
        "version": "v1",
        "video_path": str(video_path.resolve()),
        "source_sha256": source_sha,
        "frame_count": len(frames),
        "resolution": [int(w), int(h)],
        "fps": round(fps, 3),
        "scale_h": scale_h,
        "scale_w": scale_w,
        "patch_resolution": resolution,
        "alignment_mode": alignment_mode,
        "smooth_alpha": round(effective_alpha, 4),
    }
    (avatar_path / "avator_info.json").write_text(
        json.dumps(info, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    passed = (
        full_cnt == n_frames
        and bundle_frames == n_frames
        and tuple(reloaded["faces_rgb"].shape) == (n_frames, resolution, resolution, 3)
        and tuple(reloaded["coords"].shape) == (n_frames, 4)
        and tuple(reloaded["rois"].shape) == (n_frames, 4)
        and tuple(reloaded["inv_affine_rois"].shape) == (n_frames, 2, 3)
        and len(reloaded["hard_masks_roi"]) == n_frames
        and len(reloaded["soft_masks_roi"]) == n_frames
    )
    qc = {
        "status": "PASS" if passed else "FAIL",
        "avatar_id": avatar_id,
        "engine": "quicktalk",
        "output_dir": str(avatar_path),
        "full_imgs": full_cnt,
        "bundle_frames": bundle_frames,
        "bundle_path": str(bundle_path),
        "source_sha256": source_sha,
        "alignment_mode": alignment_mode,
        "smooth_alpha": round(effective_alpha, 4),
        "seconds": round(time.perf_counter() - t0, 2),
    }
    if not passed:
        raise RuntimeError(f"{avatar_id}: QuickTalk post-bake QC failed: {qc}")
    return qc


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="TalkAlive LiveTalking offline avatar baker (musetalk / wav2lip / quicktalk)."
    )
    parser.add_argument(
        "--engine",
        required=True,
        choices=list(SUPPORTED_BAKE_ENGINES),
        help="Target lip-sync engine.",
    )
    parser.add_argument("--video", required=True, help="Input 25fps video file or frames directory.")
    parser.add_argument("--avatar-id", required=True, help="Output avatar ID directory name.")
    parser.add_argument(
        "--output-dir",
        default="./data/avatars",
        help="Root output directory for baked avatars (default: ./data/avatars).",
    )
    parser.add_argument(
        "--models-dir",
        default="./models",
        help="Root directory containing downloaded model weights (default: ./models).",
    )
    parser.add_argument("--device", default="auto", help="PyTorch device (auto, cuda:0, cpu).")
    parser.add_argument("--gpu", default=None, help="Optional CUDA_VISIBLE_DEVICES override.")
    parser.add_argument("--expected-frames", type=int, default=None, help="Enforce exact frame count.")
    parser.add_argument("--qc-out", default=None, help="Optional JSON path to write QC report.")
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="CPU-friendly preflight check (gates, input source, weights) without running GPU baking.",
    )

    # MuseTalk options
    parser.add_argument("--bbox-shift", type=int, default=0, help="[musetalk] Bounding box shift.")
    parser.add_argument("--extra-margin", type=int, default=10, help="[musetalk] Extra jaw margin (v15).")
    parser.add_argument("--parsing-mode", default="jaw", help="[musetalk] Face parsing mode (jaw/raw/neck).")
    parser.add_argument("--version", default="v15", choices=["v1", "v15"], help="[musetalk] Version.")
    parser.add_argument("--left-cheek-width", type=int, default=90, help="[musetalk] Left cheek width.")
    parser.add_argument("--right-cheek-width", type=int, default=90, help="[musetalk] Right cheek width.")
    parser.add_argument("--job-id", default=None, help="Optional staging job ID for atomic replace.")
    parser.add_argument("--use-dlib", action="store_true", help="Enable slow dlib 68-pt landmark path.")

    # Wav2Lip options
    parser.add_argument(
        "--img-size",
        type=int,
        default=None,
        help="[wav2lip] Face crop size (256 for wav2lip-256, 384 for wav2lip-384).",
    )
    parser.add_argument(
        "--pads",
        nargs=4,
        type=int,
        default=None,
        metavar=("TOP", "BOTTOM", "LEFT", "RIGHT"),
        help="[wav2lip] Face crop padding.",
    )
    parser.add_argument("--nosmooth", action="store_true", help="[wav2lip] Disable temporal box smoothing.")
    parser.add_argument("--face-det-batch-size", type=int, default=4, help="[wav2lip] S3FD batch size.")

    # QuickTalk options
    parser.add_argument("--resolution", type=int, default=256, help="[quicktalk] Face patch resolution.")
    parser.add_argument("--scale-h", type=float, default=1.6, help="[quicktalk] Soft-mask vertical erosion scale.")
    parser.add_argument("--scale-w", type=float, default=3.6, help="[quicktalk] Soft-mask horizontal erosion scale.")
    parser.add_argument("--neck-fade-start", type=float, default=None, help="[quicktalk] Optional neck fade start ratio.")
    parser.add_argument("--neck-fade-end", type=float, default=None, help="[quicktalk] Optional neck fade end ratio.")
    parser.add_argument("--smooth-alpha", type=float, default=0.90, help="[quicktalk] 5-point SCRFD EMA smoothing weight (default: 0.90).")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.gpu is not None:
        os.environ["CUDA_VISIBLE_DEVICES"] = str(args.gpu)

    video_path = Path(args.video).expanduser()
    output_dir = Path(args.output_dir).expanduser()
    models_dir = Path(args.models_dir).expanduser()

    try:
        preflight = check_engine_preflight(args.engine, models_dir, video_path=video_path)
    except PermissionError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if args.check_only:
        print(json.dumps(preflight, indent=2, ensure_ascii=False))
        return 0 if preflight["ok"] else 1

    if not video_path.exists():
        print(f"Input source not found: {video_path}", file=sys.stderr)
        return 2

    if args.engine == "musetalk":
        try:
            qc = bake_musetalk(
                video_path=video_path,
                avatar_id=args.avatar_id,
                output_dir=output_dir,
                models_dir=models_dir,
                device=args.device,
                expected_frames=args.expected_frames,
                bbox_shift=args.bbox_shift,
                extra_margin=args.extra_margin,
                parsing_mode=args.parsing_mode,
                version=args.version,
                left_cheek_width=args.left_cheek_width,
                right_cheek_width=args.right_cheek_width,
                job_id=args.job_id,
                skip_dlib=not args.use_dlib,
            )
        except BakeError as exc:
            print(json.dumps({"status": "FAIL", "error_code": exc.error_code, "error_message": exc.message}, ensure_ascii=False), file=sys.stderr)
            return 3
    elif args.engine in ("wav2lip", "wav2lip-256", "wav2lip-384"):
        if args.img_size is not None:
            img_size = args.img_size
        elif args.engine == "wav2lip-256":
            img_size = 256
        elif args.engine == "wav2lip-384":
            img_size = 384
        else:
            img_size = 384 if (models_dir / "wav2lip384.pth").is_file() else 256
        qc = bake_wav2lip(
            video_path=video_path,
            avatar_id=args.avatar_id,
            output_dir=output_dir,
            models_dir=models_dir,
            img_size=img_size,
            pads=tuple(args.pads) if args.pads is not None else None,
            nosmooth=args.nosmooth,
            face_det_batch_size=args.face_det_batch_size,
            device=args.device,
            expected_frames=args.expected_frames,
        )
    elif args.engine == "quicktalk":
        qc = bake_quicktalk(
            video_path=video_path,
            avatar_id=args.avatar_id,
            output_dir=output_dir,
            models_dir=models_dir,
            device=args.device,
            expected_frames=args.expected_frames,
            resolution=args.resolution,
            scale_h=args.scale_h,
            scale_w=args.scale_w,
            neck_fade_start=args.neck_fade_start,
            neck_fade_end=args.neck_fade_end,
            smooth_alpha=args.smooth_alpha,
        )
    else:
        print(f"Unsupported engine: {args.engine}", file=sys.stderr)
        return 2

    if args.qc_out:
        qc_path = Path(args.qc_out).expanduser()
        qc_path.parent.mkdir(parents=True, exist_ok=True)
        qc_path.write_text(json.dumps(qc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps(qc, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
