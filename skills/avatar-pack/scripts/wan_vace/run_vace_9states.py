#!/usr/bin/env python3
"""Local Wan2.1-VACE-14B + LightX2V 4-step distilled 9-state digital human generator.

Local GPU pipeline (previously measured at ~121s per clip and ~68 GB peak VRAM
on RTX PRO 6000):

  1. Auto-lock 9 white-model mannequin driving clips head/tail to a shared zero-pose rest frame
     at 720x1280, 24fps, 73 frames (Wan VACE 3D Causal VAE 4n+1 alignment).
  2. Extract DWPose skeleton control videos from each locked mannequin clip (cached on disk).
  3. Build VACE conditioning tensors:
       - src_video = [anchor, pose_1, ..., pose_{N-2}, anchor]
       - src_mask  = [0, 1, ..., 1, 0]   (hard-locks first & last frames to character anchor)
       - reference_images = [anchor]
  4. Run Wan2.1-VACE-14B with LightX2V 4-step step+CFG distillation LoRA (steps=4, cfg=1.0).
  5. Export 9 silent 720x1280 24fps 73f clips ready for `avatar-pack build --spec project.wan_vace.yaml`.

Download Wan and DWPose weights with the repository scripts/download_weights.py.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Callable

import cv2
import numpy as np
from PIL import Image

from avatar_pack.errors import InputError
from avatar_pack.mannequin import lock_mannequin_dir
from avatar_pack.media import read_frames, sha256_file, write_frames
from avatar_pack.prompts import load_prompts, state_video_prompt
from avatar_pack.spec import STATE_ORDER, is_vace_frame_count, validate_character_id, validate_state_subset


DEFAULT_PRESETS: dict[str, dict[str, Any]] = {
    "vace-14b-lightx2v": {
        "steps": 4,
        "guidance_scale": 1.0,
        "flow_shift": 5.0,
        "width": 720,
        "height": 1280,
        "frames": 73,
    },
}

VACE_CLOSED_MOUTH_SUFFIX = (
    "Keep lips gently closed throughout the entire clip with zero teeth showing and no speaking mouth movement. "
    "Maintain strict identity consistency, bare wrists without watches or jewelry, natural eye contact with the camera, "
    "and smooth return to the exact neutral starting pose on the final frame."
)

VACE_NEGATIVE_PROMPT = (
    "open mouth, teeth showing, talking, speaking, lip movement, wristwatch, smartwatch, bracelet, jewelry, "
    "extra fingers, deformed hands, blurry face, flickering, camera shake, background shift, low quality, artifacts"
)


def build_vace_conditioning_frames(
    anchor_rgb: np.ndarray,
    pose_frames_rgb: list[np.ndarray],
) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """Build VACE `src_video` and `src_mask` with hard first/last anchor lock.

    - Frame 0 and Frame N-1: `src_video` = character anchor image, `src_mask` = 0 (preserve exact anchor).
    - Intermediate frames 1..N-2: `src_video` = DWPose skeleton frame, `src_mask` = 255 (generate guided by pose).
    """
    n = len(pose_frames_rgb)
    if n < 5 or not is_vace_frame_count(n):
        raise ValueError(f"Wan VACE requires 4n+1 frames (e.g. 73), got {n}")
    h, w = anchor_rgb.shape[:2]
    black_mask = np.zeros((h, w), dtype=np.uint8)
    white_mask = np.full((h, w), 255, dtype=np.uint8)

    src_video: list[np.ndarray] = []
    src_mask: list[np.ndarray] = []
    for idx in range(n):
        if idx == 0 or idx == n - 1:
            src_video.append(anchor_rgb.copy())
            src_mask.append(black_mask.copy())
        else:
            frame = pose_frames_rgb[idx]
            if frame.shape[:2] != (h, w):
                frame = cv2.resize(frame, (w, h), interpolation=cv2.INTER_LANCZOS4)
            src_video.append(frame)
            src_mask.append(white_mask.copy())
    return src_video, src_mask


_LORA_FILE = "Wan21_T2V_14B_lightx2v_cfg_step_distill_lora_rank64.safetensors"
_DWPOSE_FILE = "dw-ll_ucoco_384.onnx"
_YOLOX_FILE = "yolox_l.onnx"


def _yolox_people(
    outputs: np.ndarray, ratio: float, input_size: tuple[int, int], score_threshold: float,
) -> list[list[float]]:
    """Decode the official DWPose release's raw YOLOX head for the person class."""
    predictions = outputs[0]
    scores = predictions[:, 4] * predictions[:, 5]
    keep = scores >= score_threshold
    if not keep.any():
        return []

    height, width = input_size
    cells = []
    strides = []
    for stride in (8, 16, 32):
        y, x = np.mgrid[: height // stride, : width // stride]
        cells.append(np.column_stack((x.ravel(), y.ravel())))
        strides.append(np.full((x.size, 1), stride))
    grid = np.concatenate(cells)[keep]
    step = np.concatenate(strides)[keep]
    centers = (predictions[keep, :2] + grid) * step
    sizes = np.exp(predictions[keep, 2:4]) * step
    top_left = centers - sizes / 2
    xywh = np.column_stack((top_left, sizes)) / ratio
    indices = cv2.dnn.NMSBoxes(xywh.tolist(), scores[keep].tolist(), score_threshold, 0.45)
    xyxy = np.column_stack((top_left, top_left + sizes)) / ratio
    return xyxy[np.asarray(indices, dtype=int).ravel()].tolist()


def create_dwpose_renderer(weights_dir: Path) -> Callable[[np.ndarray], np.ndarray]:
    try:
        from rtmlib import RTMPose, YOLOX, draw_skeleton
    except ImportError as exc:
        raise RuntimeError("Install the Wan requirements.txt to use rtmlib and ONNX Runtime.") from exc

    detector_size = (640, 640)
    detector = YOLOX(
        str(weights_dir / _YOLOX_FILE), model_input_size=detector_size, backend="onnxruntime", device="cpu",
    )
    pose = RTMPose(
        str(weights_dir / _DWPOSE_FILE),
        model_input_size=(288, 384),
        to_openpose=True,
        backend="onnxruntime",
        device="cpu",
    )

    def render(frame: np.ndarray) -> np.ndarray:
        padded, ratio = detector.preprocess(frame)
        boxes = _yolox_people(detector.inference(padded)[0], ratio, detector_size, score_threshold=0.3)
        keypoints, scores = pose(frame, bboxes=boxes)
        return draw_skeleton(
            np.zeros_like(frame), keypoints, scores, openpose_skeleton=True, kpt_thr=0.3,
        )

    return render


def generated_frame_to_bgr(frame: np.ndarray | Image.Image) -> np.ndarray:
    rgb = np.asarray(frame.convert("RGB") if isinstance(frame, Image.Image) else frame)
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("Wan output frames must have three RGB channels")
    if np.issubdtype(rgb.dtype, np.floating):
        if not np.isfinite(rgb).all():
            raise ValueError("Wan output frames contain non-finite pixels")
        rgb = (np.clip(rgb, 0.0, 1.0) * 255.0).round().astype(np.uint8)
    elif rgb.dtype != np.uint8:
        raise ValueError(f"unsupported Wan output frame dtype: {rgb.dtype}")
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def extract_dwpose_video(
    mannequin_video: Path,
    pose_video_out: Path,
    *,
    width: int,
    height: int,
    fps: int = 24,
    render_pose: Callable[[np.ndarray], np.ndarray] | None = None,
    force: bool = False,
) -> Path:
    """Render poses or normalize pre-rendered controls, reusing only a verified cache."""
    source_sha = sha256_file(mannequin_video)
    inputs = {
        "version": 1,
        "source_sha256": source_sha,
        "width": width,
        "height": height,
        "fps": fps,
        "backend": "dwpose" if render_pose is not None else "passthrough",
    }
    sidecar = pose_video_out.with_suffix(".meta.json")
    if not force and pose_video_out.is_file():
        try:
            cached = json.loads(sidecar.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict)
                and cached.get("inputs") == inputs
                and cached.get("video_sha256") == sha256_file(pose_video_out)
            ):
                return pose_video_out
        except (OSError, ValueError):
            # Older caches have no sidecar. An unreadable cache is rebuilt too.
            pass

    frames_bgr = read_frames(mannequin_video)
    if sha256_file(mannequin_video) != source_sha:
        raise RuntimeError("mannequin video changed during pose extraction, retry with a stable input")
    pose_frames = []
    for frame in frames_bgr:
        if frame.shape[:2] != (height, width):
            frame = cv2.resize(frame, (width, height), interpolation=cv2.INTER_LANCZOS4)
        pose_frames.append(render_pose(frame) if render_pose is not None else frame)

    pose_video_out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=pose_video_out.parent) as staging:
        temp_video = Path(staging) / pose_video_out.name
        temp_meta = Path(staging) / sidecar.name
        write_frames(pose_frames, temp_video, fps=fps, preset="veryfast", crf=12)
        temp_meta.write_text(
            json.dumps({"inputs": inputs, "video_sha256": sha256_file(temp_video)}) + "\n",
            encoding="utf-8",
        )
        temp_video.replace(pose_video_out)
        temp_meta.replace(sidecar)
    return pose_video_out


def build_execution_plan(args: argparse.Namespace) -> dict[str, Any]:
    preset = DEFAULT_PRESETS[args.preset]
    states = [s.strip() for s in args.states.split(",") if s.strip()] if args.states else list(STATE_ORDER)
    validate_state_subset(states)
    character_id = validate_character_id(args.character_id)
    weights_dir = Path(args.weights_dir).expanduser().resolve()
    frames = args.frames or preset["frames"]
    if not is_vace_frame_count(frames):
        raise ValueError(f"Wan VACE requires 4n+1 frames (e.g. 73, 81), got {frames}")
    width = args.width or preset["width"]
    height = args.height or preset["height"]
    prompts_cfg = load_prompts()
    state_prompts = {
        st: f"{state_video_prompt(prompts_cfg, st)} {VACE_CLOSED_MOUTH_SUFFIX}"
        for st in states
    }
    return {
        "preset": args.preset,
        "model_dir": str(weights_dir / "wan-vace-14b"),
        "lora_file": str(weights_dir / "lightx2v" / "loras" / _LORA_FILE),
        "dwpose_dir": str(weights_dir / "dwpose"),
        "steps": args.steps or preset["steps"],
        "guidance_scale": args.cfg if args.cfg is not None else preset["guidance_scale"],
        "flow_shift": args.shift if args.shift is not None else preset["flow_shift"],
        "width": width,
        "height": height,
        "frames": frames,
        "fps": 24,
        "character_id": character_id,
        "anchor_image": str(Path(args.anchor).expanduser().resolve()),
        "mannequin_dir": str(Path(args.mannequin_dir).expanduser().resolve()),
        "output_dir": str(Path(args.output_dir).expanduser().resolve()),
        "pose_backend": args.pose_backend,
        "force_pose": args.force_pose,
        "states": states,
        "prompts": state_prompts,
    }


def run_generation(args: argparse.Namespace) -> dict[str, Any]:
    plan = build_execution_plan(args)
    out_dir = Path(plan["output_dir"])
    if args.dry_run:
        return {"status": "DRY_RUN", "plan": plan}

    anchor_path = Path(plan["anchor_image"])
    if not anchor_path.is_file():
        raise FileNotFoundError(f"anchor image not found: {anchor_path}")

    # Preflight local weights before producing intermediate files.
    model_dir = Path(plan["model_dir"])
    lora_file = Path(plan["lora_file"])
    dwpose_dir = Path(plan["dwpose_dir"])
    weight_groups = {"wan-vace-14b": (model_dir / "model_index.json", lora_file)}
    if plan["pose_backend"] == "dwpose":
        weight_groups["dwpose"] = (dwpose_dir / _DWPOSE_FILE, dwpose_dir / _YOLOX_FILE)
    for engine, paths in weight_groups.items():
        if any(not p.is_file() or p.stat().st_size == 0 for p in paths):
            raise FileNotFoundError(
                f"missing {engine} weights; run python scripts/download_weights.py "
                f"--engine {engine} --target-dir {args.weights_dir}"
            )

    # Step 1: Ensure every requested driving clip is available.
    locked_dir = out_dir / "_locked_mannequins"
    if not args.skip_lock_mannequin:
        lock_report = lock_mannequin_dir(
            plan["mannequin_dir"],
            locked_dir,
            rest_frame_path=args.rest_frame,
            states=plan["states"],
            frames=plan["frames"],
            width=plan["width"],
            height=plan["height"],
            ramp_frames=args.ramp_frames,
        )
    else:
        locked_dir = Path(plan["mannequin_dir"])
        lock_report = {"status": "SKIPPED"}

    if lock_report["status"] == "FAIL":
        return {"status": "FAIL", "lock_report": lock_report}
    locked_inputs = {}
    for state in plan["states"]:
        clip = locked_dir / f"mannequin_{state}_locked_{plan['frames']}f.mp4"
        if not clip.is_file():
            clip = locked_dir / f"{state}.mp4"
        if not clip.is_file():
            raise FileNotFoundError(f"missing locked driving clip for {state}")
        locked_inputs[state] = clip

    # Step 2: Load anchor RGB at target resolution
    anchor_bgr = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor_bgr is None:
        raise RuntimeError(f"cannot read anchor image: {anchor_path}")
    anchor_bgr = cv2.resize(anchor_bgr, (plan["width"], plan["height"]), interpolation=cv2.INTER_LANCZOS4)
    anchor_rgb = cv2.cvtColor(anchor_bgr, cv2.COLOR_BGR2RGB)

    # Step 3: Load diffusers WanVACEPipeline + LightX2V 4-step distilled LoRA
    try:
        import torch
        from diffusers import AutoencoderKLWan, UniPCMultistepScheduler, WanVACEPipeline
    except ImportError as exc:
        raise RuntimeError(
            "Wan2.1-VACE inference requires `torch`, `diffusers`, `transformers`, `accelerate`, `peft`. "
            "Install requirements from skills/avatar-pack/scripts/wan_vace/requirements.txt."
        ) from exc

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA GPU is required for Wan2.1-VACE-14B inference (use --dry-run on CPU).")

    dtype = torch.bfloat16
    try:
        vae = AutoencoderKLWan.from_pretrained(
            model_dir, subfolder="vae", torch_dtype=torch.float32, local_files_only=True,
        )
        pipe = WanVACEPipeline.from_pretrained(model_dir, vae=vae, torch_dtype=dtype, local_files_only=True)
        pipe.load_lora_weights(lora_file.parent, weight_name=lora_file.name, local_files_only=True)
    except OSError as exc:
        raise RuntimeError(
            "Cannot load local Wan weights. Check the complete snapshot using "
            f"python scripts/download_weights.py --engine wan-vace-14b --target-dir {args.weights_dir} --check."
        ) from exc
    pipe.scheduler = UniPCMultistepScheduler.from_config(pipe.scheduler.config, flow_shift=plan["flow_shift"])
    pipe.fuse_lora(lora_scale=args.lora_scale)
    pipe.to("cuda")

    pose_dir = out_dir / "_dwpose"
    pose_dir.mkdir(parents=True, exist_ok=True)
    stats: dict[str, Any] = {}
    render_pose = create_dwpose_renderer(dwpose_dir) if plan["pose_backend"] == "dwpose" else None

    for idx, state in enumerate(plan["states"]):
        pose_clip = pose_dir / f"pose_{state}_{plan['frames']}f.mp4"
        pose_clip = extract_dwpose_video(
            locked_inputs[state],
            pose_clip,
            width=plan["width"],
            height=plan["height"],
            fps=plan["fps"],
            render_pose=render_pose,
            force=plan["force_pose"],
        )
        pose_rgb_frames = [cv2.cvtColor(f, cv2.COLOR_BGR2RGB) for f in read_frames(pose_clip)]
        src_video_rgb, src_mask_gray = build_vace_conditioning_frames(anchor_rgb, pose_rgb_frames)

        video_pil = [Image.fromarray(f) for f in src_video_rgb]
        mask_pil = [Image.fromarray(m, mode="L") for m in src_mask_gray]
        ref_pil = Image.fromarray(anchor_rgb)

        torch.cuda.reset_peak_memory_stats()
        t0 = time.perf_counter()
        generator = torch.Generator(device="cuda").manual_seed(args.seed + idx)
        result = pipe(
            video=video_pil,
            mask=mask_pil,
            reference_images=[ref_pil],
            prompt=plan["prompts"][state],
            negative_prompt=VACE_NEGATIVE_PROMPT,
            height=plan["height"],
            width=plan["width"],
            num_frames=plan["frames"],
            num_inference_steps=plan["steps"],
            guidance_scale=plan["guidance_scale"],
            generator=generator,
            output_type="np",
        ).frames[0]
        gen_sec = round(time.perf_counter() - t0, 2)
        peak_vram_gb = round(torch.cuda.max_memory_allocated() / (1024**3), 2)

        gen_bgr = [generated_frame_to_bgr(frame) for frame in result]
        clip_out = out_dir / f"{plan['character_id']}_{state}.mp4"
        write_frames(gen_bgr, clip_out, fps=plan["fps"], preset="medium", crf=8)

        mae_f0 = round(float(np.mean(np.abs(gen_bgr[0].astype(np.float32) - anchor_bgr.astype(np.float32)))), 2)
        mae_flast = round(float(np.mean(np.abs(gen_bgr[-1].astype(np.float32) - anchor_bgr.astype(np.float32)))), 2)
        mae_seam = round(float(np.mean(np.abs(gen_bgr[0].astype(np.float32) - gen_bgr[-1].astype(np.float32)))), 2)
        stats[state] = {
            "state": state,
            "output": str(clip_out),
            "steps": plan["steps"],
            "cfg": plan["guidance_scale"],
            "gen_sec": gen_sec,
            "peak_vram_gb": peak_vram_gb,
            "mae_f0_anchor": mae_f0,
            "mae_flast_anchor": mae_flast,
            "mae_f0_flast": mae_seam,
        }

    # Copy anchor into output_dir so `local_import` finds it automatically
    anchor_out = out_dir / "anchor.png"
    cv2.imwrite(str(anchor_out), anchor_bgr, [cv2.IMWRITE_PNG_COMPRESSION, 3])

    stats_path = out_dir / "vace_stats.json"
    stats_path.write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8")
    return {
        "status": "PASS",
        "lock_report": lock_report,
        "output_dir": str(out_dir),
        "anchor": str(anchor_out),
        "stats_path": str(stats_path),
        "states": stats,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Local Wan2.1-VACE-14B + LightX2V 4-step 9-state seamless avatar clip generator."
    )
    parser.add_argument("--character-id", default="demo", help="character prefix (default: demo)")
    parser.add_argument("--anchor", required=True, help="character portrait anchor image (PNG/JPG)")
    parser.add_argument("--mannequin-dir", required=True, help="directory of 9 white-model driving clips")
    parser.add_argument("--rest-frame", default=None, help="optional shared mannequin zero-pose rest image")
    parser.add_argument("--output-dir", required=True, help="output directory for 9 generated MP4 clips")
    parser.add_argument(
        "--preset",
        choices=sorted(DEFAULT_PRESETS.keys()),
        default="vace-14b-lightx2v",
        help="model + 4-step distillation preset (default: vace-14b-lightx2v)",
    )
    parser.add_argument("--weights-dir", default="weights", help="local downloader target (default: ./weights)")
    parser.add_argument("--lora-scale", type=float, default=1.0, help="LoRA fusion weight (default: 1.0)")
    parser.add_argument("--steps", type=int, default=None, help="denoising steps (default: 4)")
    parser.add_argument("--cfg", type=float, default=None, help="guidance scale (default: 1.0 for distilled LoRA)")
    parser.add_argument("--shift", type=float, default=None, help="UniPC flow_shift (default: 5.0)")
    parser.add_argument("--width", type=int, default=None, help="output width (default: 720)")
    parser.add_argument("--height", type=int, default=None, help="output height (default: 1280)")
    parser.add_argument("--frames", type=int, default=None, help="4n+1 frame count (default: 73)")
    parser.add_argument("--ramp-frames", type=int, default=6, help="mannequin head/tail lock ramp frames")
    parser.add_argument("--states", default=None, help="optional comma-separated subset of states")
    parser.add_argument(
        "--pose-backend",
        choices=("dwpose", "passthrough"),
        default="dwpose",
        help="DWPose extractor or passthrough pre-extracted pose videos",
    )
    parser.add_argument("--force-pose", action="store_true", help="re-render pose controls even on a cache hit")
    parser.add_argument("--skip-lock-mannequin", action="store_true", help="skip mannequin zero-pose locking")
    parser.add_argument("--seed", type=int, default=42, help="base random seed")
    parser.add_argument("--dry-run", action="store_true", help="validate config & emit execution plan without GPU")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        report = run_generation(args)
    except (InputError, OSError, ValueError, RuntimeError) as exc:
        report = {"status": "FAIL", "error": str(exc)}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 3 if report["status"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
