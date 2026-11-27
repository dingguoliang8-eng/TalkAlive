from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .errors import InputError
from .media import (
    concat_copy,
    keyframe_indices,
    read_frames,
    sha256_file,
    video_info,
    write_frames,
)
from .seamlock import cosine_weights
from .spec import SPLICE_SEQUENCE, STATE_ORDER, SUPPORTED_ENGINES
from .vision import mad_rgb, ssim_rgb

EMOTION_MAP = {
    "neutral": ["idle"],
    "welcome": ["welcome"],
    "thinking": ["thinking"],
    "happy": ["happy"],
    "nod": ["nod"],
    "explain": ["explain_base", "explain_left", "explain_right", "explain"],
}
SSIM_THRESHOLD = 0.993
MAD_THRESHOLD = 0.45


def _find_clip(pack_dir: Path, state: str, prefix: str | None) -> Path:
    for name in ([f"{prefix}_{state}.mp4"] if prefix else []) + [f"{state}.mp4"]:
        candidate = pack_dir / "clips" / name
        if candidate.is_file():
            return candidate
    raise InputError(f"missing clip for {state}")


def _resample(frames: list[np.ndarray], count: int) -> list[np.ndarray]:
    if len(frames) == count:
        return frames
    indices = np.linspace(0, len(frames) - 1, count).round().astype(int)
    return [frames[i] for i in indices]


def _anchor_endpoints(frames: list[np.ndarray], anchor: np.ndarray, blend: int = 4) -> list[np.ndarray]:
    frames = [f.copy() for f in frames]
    k = min(blend, len(frames) // 2)
    weights = cosine_weights(k)
    for i, alpha in enumerate(weights):
        frames[i] = (
            (alpha * anchor.astype(np.float32) + (1.0 - alpha) * frames[i].astype(np.float32))
            .clip(0, 255)
            .astype(np.uint8)
        )
        j = len(frames) - 1 - i
        frames[j] = (
            (alpha * anchor.astype(np.float32) + (1.0 - alpha) * frames[j].astype(np.float32))
            .clip(0, 255)
            .astype(np.uint8)
        )
    frames[0] = anchor.copy()
    frames[-1] = anchor.copy()
    return frames


def export_adapter(
    pack_dir: str | Path,
    out_dir: str | Path,
    *,
    avatar_id: str,
    worker_model: str = "musetalk",
    anchor_path: str | Path | None = None,
    prefix: str | None = None,
    frames_count: int = 100,
    preset: str = "medium",
) -> dict[str, Any]:
    if worker_model not in SUPPORTED_ENGINES:
        raise InputError(f"unsupported worker_model: {worker_model!r} (choose from {SUPPORTED_ENGINES})")
    pack_dir, out_dir = Path(pack_dir).expanduser().resolve(), Path(out_dir).expanduser().resolve()
    anchor_path = Path(anchor_path) if anchor_path else pack_dir / "anchors" / "common_anchor.png"
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read anchor: {anchor_path}")

    clips_dir = out_dir / "clips_25fps"
    clips_dir.mkdir(parents=True, exist_ok=True)
    states: dict[str, dict[str, Any]] = {}
    for state in STATE_ORDER:
        src = _find_clip(pack_dir, state, prefix)
        frames = read_frames(src)
        resampled = _resample(frames, frames_count)
        locked = _anchor_endpoints(resampled, anchor, blend=4)
        out = clips_dir / f"{avatar_id}_{state}.mp4"
        write_frames(locked, out, fps=25, preset=preset)
        info = video_info(out)
        states[state] = {
            "path": str(out),
            "avatar_id": f"{avatar_id}_{state}",
            "frame_count": info.nb_frames,
            "fps": "25/1",
            "width": info.width,
            "height": info.height,
            "sha256": sha256_file(out),
        }

    emotions = {}
    duration_ms = frames_count * 1000 // 25
    for emotion, member_states in EMOTION_MAP.items():
        variants = [
            {
                "avatar_id": f"{avatar_id}_{state}",
                "state": state,
                "duration_ms": duration_ms,
                "frame_count": frames_count,
                "weight": 1,
            }
            for state in member_states
        ]
        repeat_mode = (
            "loop_idle"
            if emotion == "neutral"
            else ("alternate_variants" if len(variants) > 1 else "once_then_explain")
        )
        emotions[emotion] = {
            "description": emotion,
            "repeat_mode": repeat_mode,
            "aliases": member_states,
            "emojis": [],
            "variants": variants,
        }

    fragment = {
        "schema_version": "1.0",
        "default_profile": f"{avatar_id}_v1",
        "profiles": {
            f"{avatar_id}_v1": {
                "display_name": avatar_id,
                "scene": "general_assistant",
                "worker_model": worker_model,
                "idle_avatar_id": f"{avatar_id}_idle",
                "fps": 25,
                "auto_choreography": False,
                "trigger_mode": "turn_first",
                "emotions": emotions,
            }
        },
    }
    fragment_path = out_dir / "avatar_emotions.fragment.json"
    fragment_path.write_text(json.dumps(fragment, indent=2, ensure_ascii=False), encoding="utf-8")

    manifest = {
        "schema_version": "1.0",
        "avatar_id": avatar_id,
        "worker_model": worker_model,
        "fps": 25,
        "frame_count": frames_count,
        "states": states,
        "fragment_path": str(fragment_path),
        "fragment_sha256": sha256_file(fragment_path),
    }
    manifest_path = out_dir / "adapter_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


def _codec_ref_25fps(anchor: np.ndarray, qa_dir: Path, *, preset: str = "medium") -> np.ndarray:
    tmp_video = qa_dir / "anchor_25fps_ref.mp4"
    try:
        write_frames([anchor, anchor], tmp_video, fps=25, preset=preset)
        ref = read_frames(tmp_video)[0]
    finally:
        if tmp_video.is_file():
            tmp_video.unlink()
    cv2.imwrite(str(qa_dir / "anchor_25fps_ref.png"), ref)
    return ref


def verify_adapter(
    pack_dir: str | Path,
    *,
    avatar_id: str,
    engine: str | None = None,
    anchor_path: str | Path | None = None,
    frames: int = 100,
    width: int = 1080,
    height: int = 1920,
    preset: str = "medium",
) -> dict[str, Any]:
    if engine is not None and engine not in SUPPORTED_ENGINES:
        raise InputError(f"unsupported engine: {engine!r}")
    pack_dir = Path(pack_dir).expanduser().resolve()
    adapter_dir = pack_dir / "adapters" / "livetalking"
    clips_dir = adapter_dir / "clips_25fps"
    qa_dir = pack_dir / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)
    anchor_path = Path(anchor_path) if anchor_path else pack_dir / "anchors" / "common_anchor.png"
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read anchor: {anchor_path}")
    anchor_ref = _codec_ref_25fps(anchor, qa_dir, preset=preset)

    clips: dict[str, Path] = {}
    per_state: dict[str, dict[str, Any]] = {}
    failed_states: list[str] = []

    for state in STATE_ORDER:
        clip = clips_dir / f"{avatar_id}_{state}.mp4"
        if not clip.is_file():
            failed_states.append(state)
            per_state[state] = {"status": "FAIL", "error": f"missing clip: {clip}"}
            continue
        clips[state] = clip
        info = video_info(clip)
        kf = keyframe_indices(clip)
        codec = {
            "resolution": [info.width, info.height] == [width, height],
            "fps": (info.fps_num, info.fps_den) == (25, 1),
            "frame_count": info.nb_frames == frames,
            "audio_absent": info.audio_streams == 0,
            "codec_h264": info.codec == "h264",
            "pix_fmt_yuv420p": info.pix_fmt == "yuv420p",
            "no_b_frames": info.has_b_frames == 0,
            "first_and_last_keyframe": kf == [0, frames - 1],
        }
        decoded = read_frames(clip)
        ssim_first = round(ssim_rgb(decoded[0], anchor_ref), 6)
        ssim_last = round(ssim_rgb(decoded[-1], anchor_ref), 6)
        mad_first = round(mad_rgb(decoded[0], anchor_ref), 5)
        mad_last = round(mad_rgb(decoded[-1], anchor_ref), 5)
        seam_ok = (
            ssim_first >= SSIM_THRESHOLD
            and ssim_last >= SSIM_THRESHOLD
            and mad_first <= MAD_THRESHOLD
            and mad_last <= MAD_THRESHOLD
        )
        passed = all(codec.values()) and seam_ok
        if not passed:
            failed_states.append(state)
        per_state[state] = {
            "path": str(clip),
            "sha256": sha256_file(clip),
            "frame_count": info.nb_frames,
            "keyframes": kf,
            "codec": codec,
            "anchor_ssim_first": ssim_first,
            "anchor_ssim_last": ssim_last,
            "anchor_mad_first": mad_first,
            "anchor_mad_last": mad_last,
            "seam_ok": seam_ok,
            "status": "PASS" if passed else "FAIL",
        }

    splice_report: dict[str, Any] = {}
    if all(state in clips for state in SPLICE_SEQUENCE):
        splice_path = qa_dir / "adapter_splice_verify.mp4"
        try:
            sequence = [clips[state] for state in SPLICE_SEQUENCE]
            concat_copy(sequence, splice_path)
            splice_info = video_info(splice_path)
            cuts = []
            for i in range(len(sequence) - 1):
                a = read_frames(sequence[i])[-1]
                b = read_frames(sequence[i + 1])[0]
                cuts.append(
                    {
                        "from": SPLICE_SEQUENCE[i],
                        "to": SPLICE_SEQUENCE[i + 1],
                        "cut_ssim": round(ssim_rgb(a, b), 6),
                        "cut_mad": round(mad_rgb(a, b), 5),
                    }
                )
            splice_report = {
                "path": str(splice_path),
                "frame_count": splice_info.nb_frames,
                "expected_frames": len(SPLICE_SEQUENCE) * frames,
                "fps": f"{splice_info.fps_num}/{splice_info.fps_den}",
                "audio_streams": splice_info.audio_streams,
                "cuts": cuts,
                "min_cut_ssim": min(c["cut_ssim"] for c in cuts),
                "max_cut_mad": max(c["cut_mad"] for c in cuts),
                "lossless_concat_ok": splice_info.nb_frames == len(SPLICE_SEQUENCE) * frames,
                "cut_gate_ok": all(c["cut_ssim"] >= SSIM_THRESHOLD for c in cuts),
            }
        except Exception as exc:
            splice_report = {"status": "FAIL", "error": str(exc)}

    fragment_path = adapter_dir / "avatar_emotions.fragment.json"
    fragment_ok = False
    fragment_detail: dict[str, Any] = {}
    resolved_engine = engine
    try:
        fragment = json.loads(fragment_path.read_text(encoding="utf-8"))
        profile = fragment["profiles"][f"{avatar_id}_v1"]
        emotions = profile["emotions"]
        routed = {v["state"] for e in emotions.values() for v in e["variants"]}
        clip_lengths_ok = all(
            v["frame_count"] == frames and v["duration_ms"] == frames * 1000 // 25
            for e in emotions.values()
            for v in e["variants"]
        )
        worker_model = profile.get("worker_model")
        if resolved_engine is None:
            resolved_engine = worker_model
        fragment_ok = (
            set(emotions) == set(EMOTION_MAP)
            and routed == set(STATE_ORDER)
            and profile.get("fps") == 25
            and profile.get("idle_avatar_id") == f"{avatar_id}_idle"
            and clip_lengths_ok
            and worker_model in SUPPORTED_ENGINES
            and (engine is None or worker_model == engine)
        )
        fragment_detail = {
            "profile": f"{avatar_id}_v1",
            "fps": profile.get("fps"),
            "worker_model": worker_model,
            "expected_worker_model": engine,
            "emotions": sorted(emotions),
            "routed_states": sorted(routed),
            "clip_lengths_ok": clip_lengths_ok,
            "path": str(fragment_path),
            "sha256": sha256_file(fragment_path),
        }
    except Exception as exc:
        fragment_detail = {"error": str(exc)}

    status = (
        "PASS"
        if not failed_states
        and splice_report.get("lossless_concat_ok")
        and splice_report.get("cut_gate_ok")
        and fragment_ok
        else "FAIL"
    )
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "status": status,
        "pack_dir": str(pack_dir),
        "avatar_id": avatar_id,
        "engine": resolved_engine,
        "media_spec": {
            "width": width,
            "height": height,
            "fps": "25/1",
            "frame_count": frames,
            "codec": "h264",
            "pix_fmt": "yuv420p",
            "has_audio": False,
        },
        "anchor": {"path": str(anchor_path), "sha256": sha256_file(anchor_path)},
        "anchor_codec_ref": str(qa_dir / "anchor_25fps_ref.png"),
        "states": per_state,
        "failed_states": sorted(set(failed_states)),
        "splice": splice_report,
        "fragment": fragment_detail,
        "fragment_ok": fragment_ok,
    }
    (qa_dir / "adapter_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return report
