#!/usr/bin/env python3
"""Local Wan2.1-VACE-14B + LightX2V 4-step distilled 9-state digital human generator.

End-to-end local GPU pipeline verified on RTX PRO 6000 (96 GB, ~121s/clip, ~68 GB peak VRAM)
and optional Wan2.1-VACE-1.3B + SelfForcing 4-step fallback (~68s/clip, ~37 GB VRAM):

  1. Auto-lock 9 white-model mannequin driving clips head/tail to a shared zero-pose rest frame
     at 720x1280, 24fps, 73 frames (Wan VACE 3D Causal VAE 4n+1 alignment).
  2. Extract DWPose skeleton control videos from each locked mannequin clip (cached on disk).
  3. Build VACE conditioning tensors:
       - src_video = [anchor, pose_1, ..., pose_{N-2}, anchor]
       - src_mask  = [0, 1, ..., 1, 0]   (hard-locks first & last frames to character anchor)
       - reference_images = [anchor]
  4. Run Wan2.1-VACE-14B with LightX2V 4-step step+CFG distillation LoRA (steps=4, cfg=1.0).
  5. Export 9 silent 720x1280 24fps 73f clips ready for `avatar-pack build --spec project.wan_vace.yaml`.

Zero model weights are bundled in TalkAlive; download weights separately from Hugging Face.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from avatar_pack.mannequin import lock_mannequin_dir
from avatar_pack.media import read_frames, write_frames
from avatar_pack.prompts import load_prompts, state_video_prompt
from avatar_pack.spec import STATE_ORDER, is_vace_frame_count


DEFAULT_PRESETS: dict[str, dict[str, Any]] = {
    "vace-14b-lightx2v": {
        "model_id": "Wan-AI/Wan2.1-VACE-14B-diffusers",
        "lora_repo": "lightx2v/Wan2.1-T2V-14B-StepDistill-CfgDistill-Lightx2v",
        "lora_weight_name": "loras/Wan21_T2V_14B_lightx2v_cfg_step_distill_lora_rank64.safetensors",
        "steps": 4,
        "guidance_scale": 1.0,
        "flow_shift": 5.0,
        "width": 720,
        "height": 1280,
        "frames": 73,
    },
    "vace-1.3b-selfforcing": {
        "model_id": "Wan-AI/Wan2.1-VACE-1.3B-diffusers",
        "lora_repo": "Kijai/WanVideo_comfy",
        "lora_weight_name": "Wan21_T2V_1_3B_SelfForcing_lora_rank64.safetensors",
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


def extract_dwpose_video(
    mannequin_video: Path,
    pose_video_out: Path,
    *,
    width: int,
    height: int,
    fps: int = 24,
    backend: str = "dwpose",
) -> Path:
    """Extract per-frame DWPose skeletons from a locked mannequin clip (or passthrough pre-extracted pose)."""
    if pose_video_out.is_file():
        return pose_video_out
    frames_bgr = read_frames(mannequin_video)
    if backend == "passthrough":
        write_frames(frames_bgr, pose_video_out, fps=fps, preset="veryfast", crf=12)
        return pose_video_out

    try:
        from PIL import Image
        from controlnet_aux import DWposeDetector
    except ImportError as exc:
        raise RuntimeError(
            "DWPose extraction requires `controlnet-aux` and `onnxruntime-gpu`. "
            "Install requirements from skills/avatar-pack/scripts/wan_vace/requirements.txt "
            "or pass --pose-backend passthrough with pre-rendered skeleton videos."
        ) from exc

    detector = DWposeDetector()
    pose_bgr_frames: list[np.ndarray] = []
    for bgr in frames_bgr:
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        pil_pose = detector(Image.fromarray(rgb), detect_resolution=min(width, height), image_resolution=min(width, height))
        pose_rgb = np.array(pil_pose.resize((width, height), Image.Resampling.LANCZOS))
        pose_bgr_frames.append(cv2.cvtColor(pose_rgb, cv2.COLOR_RGB2BGR))
    write_frames(pose_bgr_frames, pose_video_out, fps=fps, preset="veryfast", crf=12)
    return pose_video_out


def build_execution_plan(args: argparse.Namespace) -> dict[str, Any]:
    preset = DEFAULT_PRESETS[args.preset]
    states = [s.strip() for s in args.states.split(",") if s.strip()] if args.states else list(STATE_ORDER)
    unknown = [s for s in states if s not in STATE_ORDER]
    if unknown:
        raise ValueError(f"unknown states: {unknown}")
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
        "model_id": args.model_id or preset["model_id"],
        "lora_repo": args.lora_repo or preset["lora_repo"],
        "lora_weight_name": args.lora_weight_name or preset["lora_weight_name"],
        "steps": args.steps or preset["steps"],
        "guidance_scale": args.cfg if args.cfg is not None else preset["guidance_scale"],
        "flow_shift": args.shift if args.shift is not None else preset["flow_shift"],
        "width": width,
        "height": height,
        "frames": frames,
        "fps": 24,
        "character_id": args.character_id,
        "anchor_image": str(Path(args.anchor).expanduser().resolve()),
        "mannequin_dir": str(Path(args.mannequin_dir).expanduser().resolve()),
        "output_dir": str(Path(args.output_dir).expanduser().resolve()),
        "pose_backend": args.pose_backend,
        "states": states,
        "prompts": state_prompts,
    }


def run_generation(args: argparse.Namespace) -> dict[str, Any]:
    plan = build_execution_plan(args)
    out_dir = Path(plan["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.dry_run:
        return {"status": "DRY_RUN", "plan": plan}

    anchor_path = Path(plan["anchor_image"])
    if not anchor_path.is_file():
        raise FileNotFoundError(f"anchor image not found: {anchor_path}")

    # Step 1: Ensure white-model clips are head/tail zero-pose locked to 4n+1 frames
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

    # Step 2: Load anchor RGB at target resolution
    anchor_bgr = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor_bgr is None:
        raise RuntimeError(f"cannot read anchor image: {anchor_path}")
    anchor_bgr = cv2.resize(anchor_bgr, (plan["width"], plan["height"]), interpolation=cv2.INTER_LANCZOS4)
    anchor_rgb = cv2.cvtColor(anchor_bgr, cv2.COLOR_BGR2RGB)

    # Step 3: Load diffusers WanVACEPipeline + LightX2V 4-step distilled LoRA
    try:
        import torch
        from PIL import Image
        from diffusers import AutoencoderKLWan, UniPCMultistepScheduler, WanVACEPipeline
    except ImportError as exc:
        raise RuntimeError(
            "Wan2.1-VACE inference requires `torch`, `diffusers>=0.33`, `transformers`, `accelerate`, `peft`. "
            "Install requirements from skills/avatar-pack/scripts/wan_vace/requirements.txt."
        ) from exc

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA GPU is required for Wan2.1-VACE-14B inference (use --dry-run on CPU).")

    dtype = torch.bfloat16
    vae = AutoencoderKLWan.from_pretrained(plan["model_id"], subfolder="vae", torch_dtype=torch.float32)
    pipe = WanVACEPipeline.from_pretrained(plan["model_id"], vae=vae, torch_dtype=dtype)
    pipe.scheduler = UniPCMultistepScheduler.from_config(pipe.scheduler.config, flow_shift=plan["flow_shift"])
    if plan["lora_repo"]:
        pipe.load_lora_weights(plan["lora_repo"], weight_name=plan["lora_weight_name"])
        pipe.fuse_lora(lora_scale=args.lora_scale)
    pipe.to("cuda")

    pose_dir = out_dir / "_dwpose"
    pose_dir.mkdir(parents=True, exist_ok=True)
    stats: dict[str, Any] = {}

    for idx, state in enumerate(plan["states"]):
        locked_clip = locked_dir / f"mannequin_{state}_locked_{plan['frames']}f.mp4"
        if not locked_clip.is_file():
            locked_clip = locked_dir / f"{state}.mp4"
        pose_clip = pose_dir / f"pose_{state}_{plan['frames']}f.mp4"
        extract_dwpose_video(
            locked_clip,
            pose_clip,
            width=plan["width"],
            height=plan["height"],
            fps=plan["fps"],
            backend=plan["pose_backend"],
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
        ).frames[0]
        gen_sec = round(time.perf_counter() - t0, 2)
        peak_vram_gb = round(torch.cuda.max_memory_allocated() / (1024**3), 2)

        gen_bgr = [cv2.cvtColor(np.array(f, dtype=np.uint8), cv2.COLOR_RGB2BGR) for f in result]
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
    parser.add_argument("--model-id", default=None, help="override HuggingFace model ID or local path")
    parser.add_argument("--lora-repo", default=None, help="override 4-step distillation LoRA repo/path")
    parser.add_argument("--lora-weight-name", default=None, help="override LoRA safetensors filename")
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
    parser.add_argument("--skip-lock-mannequin", action="store_true", help="skip mannequin zero-pose locking")
    parser.add_argument("--seed", type=int, default=42, help="base random seed")
    parser.add_argument("--dry-run", action="store_true", help="validate config & emit execution plan without GPU")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = run_generation(args)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
