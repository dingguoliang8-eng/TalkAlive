from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .errors import InputError
from .media import (
    concat_copy,
    fps_matches,
    keyframe_indices,
    normalize_fps_value,
    read_frames,
    sha256_file,
    video_info,
    write_frames,
)
from .seamlock import cosine_weights
from .spec import SPLICE_SEQUENCE, STATE_ORDER, SUPPORTED_ENGINES, compute_adapter_frames
from .verify import compute_splice_boundaries, splice_boundaries_are_keyframes
from .vision import mad_rgb, ssim_rgb

DEFAULT_ENDPOINT_BLEND = 3

EMOTION_MAP = {
    "neutral": ["idle"],
    "welcome": ["welcome"],
    "explain": ["explain_base", "explain_left", "explain_right", "explain"],
    "nod": ["nod"],
    "happy": ["happy"],
    "thinking": ["thinking"],
}

_EMOTION_META: dict[str, dict[str, Any]] = {
    "neutral": {
        "description": "自然呼吸待机或平稳回应",
        "repeat_mode": "loop_idle",
        "aliases": ["idle", "calm"],
    },
    "welcome": {
        "description": "热情欢迎、开场问候或道别",
        "repeat_mode": "once_then_explain",
        "aliases": ["greet", "greeting", "farewell"],
        "short_text_fallback": "welcome",
    },
    "explain": {
        "description": "日常讲解、介绍、引导与重点强调（自动轮换多变体）",
        "repeat_mode": "alternate_variants",
        "aliases": ["explain_base", "explain_left", "explain_right", "present", "guide", "serious"],
        "short_text_fallback": "nod",
        "rotation_emotions": ["nod"],
    },
    "nod": {
        "description": "点头认可、简短确认或专注倾听",
        "repeat_mode": "once_then_explain",
        "aliases": ["agree", "ack", "listening"],
    },
    "happy": {
        "description": "开心微笑、感谢、鼓励或分享好消息",
        "repeat_mode": "once_then_explain",
        "aliases": ["smile", "thanks", "encourage", "surprised"],
        "short_text_fallback": "happy",
    },
    "thinking": {
        "description": "思考分析、工具查询或致歉共情（可选扩展槽，默认仅显式语义或工具查询触发）",
        "repeat_mode": "once_then_explain",
        "aliases": ["ponder", "wait", "apologetic"],
        "short_text_fallback": "thinking",
    },
}

_VARIANT_TUNING: dict[str, dict[str, Any]] = {
    "idle": {"weight": 1, "min_text_chars": 0, "cooldown_ms": 0, "is_heavy": False},
    "welcome": {"weight": 1, "min_text_chars": 0, "cooldown_ms": 0, "is_heavy": True},
    "explain_base": {"weight": 6, "min_text_chars": 0, "cooldown_ms": 0, "is_heavy": False},
    "explain_left": {"weight": 3, "min_text_chars": 18, "cooldown_ms": 6000, "is_heavy": False},
    "explain_right": {"weight": 3, "min_text_chars": 18, "cooldown_ms": 6000, "is_heavy": False},
    "explain": {"weight": 1, "min_text_chars": 28, "cooldown_ms": 12000, "is_heavy": True},
    "nod": {"weight": 2, "min_text_chars": 0, "cooldown_ms": 0, "is_heavy": False},
    "happy": {"weight": 1, "min_text_chars": 0, "cooldown_ms": 0, "is_heavy": True},
    "thinking": {"weight": 1, "min_text_chars": 0, "cooldown_ms": 0, "is_heavy": False},
}

_DEFAULT_POLICY: dict[str, Any] = {
    "tail_lead_ms": 600,
    "tail_return_delay_ms": 350,
    "watchdog_buffer_ms": 300,
    "idle_retry_ms": [150, 300],
    "min_hold_ms": 1000,
    "min_switch_interval_ms": 1000,
    "same_emo_cooldown_ms": 8000,
    "thinking_trigger_ms": 0,
    "long_speech_beat_ms": 1400,
    "short_text_max_chars": 12,
    "short_text_emo": "nod",
    "forbid_consecutive_heavy": True,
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


def _anchor_endpoints(
    frames: list[np.ndarray],
    anchor: np.ndarray,
    blend: int = DEFAULT_ENDPOINT_BLEND,
) -> list[np.ndarray]:
    frames = [f.copy() for f in frames]
    k = min(blend, len(frames) // 2)
    weights = cosine_weights(k)
    anchor_f = anchor.astype(np.float32)
    for i, alpha in enumerate(weights):
        frames[i] = (
            (alpha * anchor_f + (1.0 - alpha) * frames[i].astype(np.float32))
            .clip(0, 255)
            .astype(np.uint8)
        )
        j = len(frames) - 1 - i
        frames[j] = (
            (alpha * anchor_f + (1.0 - alpha) * frames[j].astype(np.float32))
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
    frames_count: int | None = None,
    endpoint_blend: int = DEFAULT_ENDPOINT_BLEND,
    preset: str = "medium",
) -> dict[str, Any]:
    if worker_model not in SUPPORTED_ENGINES:
        raise InputError(f"unsupported worker_model: {worker_model!r} (choose from {SUPPORTED_ENGINES})")
    pack_dir, out_dir = Path(pack_dir).expanduser().resolve(), Path(out_dir).expanduser().resolve()
    anchor_path = Path(anchor_path) if anchor_path else pack_dir / "anchors" / "common_anchor.png"
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read anchor: {anchor_path}")

    if frames_count is not None and frames_count < 2:
        raise InputError(f"frames_count must be >= 2 (got {frames_count})")

    clips_dir = out_dir / "clips_25fps"
    clips_dir.mkdir(parents=True, exist_ok=True)
    states: dict[str, dict[str, Any]] = {}
    out_width, out_height = anchor.shape[1], anchor.shape[0]
    for state in STATE_ORDER:
        src = _find_clip(pack_dir, state, prefix)
        src_info = video_info(src)
        if frames_count is not None:
            state_target_frames = int(frames_count)
        else:
            src_master_fps = normalize_fps_value(src_info.fps_num, src_info.fps_den, default=24)
            state_target_frames = compute_adapter_frames(
                src_info.nb_frames, master_fps=src_master_fps, target_fps=25
            )
        frames = read_frames(src)
        resampled = _resample(frames, state_target_frames)
        clip_anchor = anchor
        if resampled and anchor.shape[:2] != resampled[0].shape[:2]:
            clip_anchor = cv2.resize(
                anchor,
                (resampled[0].shape[1], resampled[0].shape[0]),
                interpolation=cv2.INTER_LANCZOS4,
            )
        locked = _anchor_endpoints(resampled, clip_anchor, blend=endpoint_blend)
        out = clips_dir / f"{avatar_id}_{state}.mp4"
        write_frames(locked, out, fps=25, preset=preset)
        info = video_info(out)
        out_width, out_height = info.width, info.height
        states[state] = {
            "path": str(out),
            "avatar_id": f"{avatar_id}_{state}",
            "frame_count": info.nb_frames,
            "nb_frames": info.nb_frames,
            "fps": "25/1",
            "width": info.width,
            "height": info.height,
            "sha256": sha256_file(out),
        }

    emotions = {}
    for emotion, member_states in EMOTION_MAP.items():
        meta = _EMOTION_META[emotion]
        variants = []
        for state in member_states:
            tuning = _VARIANT_TUNING[state]
            st_frames = states[state]["frame_count"]
            variants.append(
                {
                    "avatar_id": f"{avatar_id}_{state}",
                    "state": state,
                    "duration_ms": st_frames * 1000 // 25,
                    "frame_count": st_frames,
                    "weight": tuning["weight"],
                    "loop_mode": "forward",
                    "min_text_chars": tuning["min_text_chars"],
                    "cooldown_ms": tuning["cooldown_ms"],
                    "is_heavy": tuning["is_heavy"],
                }
            )
        entry: dict[str, Any] = {
            "description": meta["description"],
            "repeat_mode": meta["repeat_mode"],
            "aliases": list(meta["aliases"]),
            "variants": variants,
        }
        if "short_text_fallback" in meta:
            entry["short_text_fallback"] = meta["short_text_fallback"]
        if "rotation_emotions" in meta:
            entry["rotation_emotions"] = list(meta["rotation_emotions"])
        emotions[emotion] = entry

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
                "trigger_mode": "speech_segment",
                "resting_poses": ["neutral", "nod", "thinking"],
                "policy": dict(_DEFAULT_POLICY),
                "fallback": {
                    "default_speaking_emo": "explain",
                    "default_idle_emo": "neutral",
                    "tool_only_emo": "thinking",
                    "keyword_rules": [
                        {
                            "pattern": "(你好|您好|欢迎|初次见面|再见|拜拜|hello|hi|welcome|bye)",
                            "emo": "welcome",
                        },
                        {
                            "pattern": "(开心|高兴|太好了|恭喜|谢谢|真棒|厉害|happy|thanks|great)",
                            "emo": "happy",
                        },
                        {
                            "pattern": "(想想|思考|查询|查一下|稍等|计算|抱歉|对不起|不确定|let me check|thinking|sorry)",
                            "emo": "thinking",
                        },
                        {
                            "pattern": "(好的|明白|收到|没错|对的|点头|ok|got it|sure)",
                            "emo": "nod",
                        },
                        {
                            "pattern": "(重点|核心|关键|介绍|讲解|说明|强调|important|key point|explain)",
                            "emo": "explain",
                        },
                    ],
                },
                "emotions": emotions,
            }
        },
    }
    fragment_path = out_dir / "avatar_emotions.fragment.json"
    fragment_path.write_text(json.dumps(fragment, indent=2, ensure_ascii=False), encoding="utf-8")

    state_frame_counts = {s: states[s]["frame_count"] for s in STATE_ORDER}
    unique_counts = set(state_frame_counts.values())
    manifest_frame_count: int | None = next(iter(unique_counts)) if len(unique_counts) == 1 else None
    manifest = {
        "schema_version": "1.0",
        "avatar_id": avatar_id,
        "worker_model": worker_model,
        "fps": 25,
        "frame_count": manifest_frame_count,
        "variable_length": len(unique_counts) > 1,
        "state_frame_counts": state_frame_counts,
        "width": out_width,
        "height": out_height,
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
    frames: int | None = None,
    width: int | None = None,
    height: int | None = None,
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

    adapter_manifest_path = adapter_dir / "adapter_manifest.json"
    adapter_manifest: dict[str, Any] = {}
    if adapter_manifest_path.is_file():
        try:
            adapter_manifest = json.loads(adapter_manifest_path.read_text(encoding="utf-8"))
        except Exception:
            adapter_manifest = {}
    if frames is not None and frames < 2:
        raise InputError(f"frames must be >= 2 (got {frames})")
    if width is None:
        width = int(adapter_manifest.get("width") or anchor.shape[1] or 1080)
    if height is None:
        height = int(adapter_manifest.get("height") or anchor.shape[0] or 1920)

    expected_per_state: dict[str, int] = {}
    if frames is not None:
        expected_per_state = {state: int(frames) for state in STATE_ORDER}
    else:
        manifest_states = adapter_manifest.get("states")
        if isinstance(manifest_states, dict):
            for state in STATE_ORDER:
                entry = manifest_states.get(state)
                if isinstance(entry, dict):
                    raw_cnt = entry.get("nb_frames")
                    if raw_cnt is None:
                        raw_cnt = entry.get("frame_count")
                    if isinstance(raw_cnt, int) and not isinstance(raw_cnt, bool) and raw_cnt >= 2:
                        expected_per_state[state] = raw_cnt
        if len(expected_per_state) != len(STATE_ORDER):
            mf = adapter_manifest.get("frame_count")
            if isinstance(mf, int) and not isinstance(mf, bool) and mf >= 2:
                expected_per_state = {state: mf for state in STATE_ORDER}
            else:
                expected_per_state = {}
                for state in STATE_ORDER:
                    clip = clips_dir / f"{avatar_id}_{state}.mp4"
                    if clip.is_file():
                        expected_per_state[state] = max(2, video_info(clip).nb_frames)
                    else:
                        expected_per_state[state] = 100

    unique_expected = set(expected_per_state.values())
    media_frame_count: int | None = next(iter(unique_expected)) if len(unique_expected) == 1 else None
    is_variable_length = len(unique_expected) > 1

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
        exp_n = expected_per_state[state]
        kf = keyframe_indices(clip)
        codec = {
            "resolution": [info.width, info.height] == [width, height],
            "fps": fps_matches(info.fps_num, info.fps_den, 25),
            "frame_count": info.nb_frames == exp_n and info.nb_frames >= 2,
            "audio_absent": info.audio_streams == 0,
            "codec_h264": info.codec == "h264",
            "pix_fmt_yuv420p": info.pix_fmt == "yuv420p",
            "no_b_frames": info.has_b_frames == 0,
            "first_and_last_keyframe": kf == [0, exp_n - 1],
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
            segment_frames = [expected_per_state[s] for s in SPLICE_SEQUENCE]
            expected_total = sum(segment_frames)
            expected_boundaries = compute_splice_boundaries(segment_frames)
            splice_keyframes = keyframe_indices(splice_path)
            boundary_keyframes_ok = splice_boundaries_are_keyframes(
                splice_keyframes, segment_frames=segment_frames
            )
            splice_report = {
                "path": str(splice_path),
                "frame_count": splice_info.nb_frames,
                "expected_frames": expected_total,
                "fps": f"{splice_info.fps_num}/{splice_info.fps_den}",
                "audio_streams": splice_info.audio_streams,
                "keyframe_indices": splice_keyframes,
                "expected_boundaries": expected_boundaries,
                "segment_frames": segment_frames,
                "boundary_keyframes_ok": boundary_keyframes_ok,
                "cuts": cuts,
                "min_cut_ssim": min(c["cut_ssim"] for c in cuts),
                "max_cut_mad": max(c["cut_mad"] for c in cuts),
                "lossless_concat_ok": splice_info.nb_frames == expected_total and boundary_keyframes_ok,
                "cut_gate_ok": all(
                    c["cut_ssim"] >= SSIM_THRESHOLD and c["cut_mad"] <= MAD_THRESHOLD
                    for c in cuts
                ),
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
            v.get("state") in expected_per_state
            and v["frame_count"] == expected_per_state[v["state"]]
            and v["duration_ms"] == expected_per_state[v["state"]] * 1000 // 25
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
            "frame_count": media_frame_count,
            "variable_length": is_variable_length,
            "state_frame_counts": dict(expected_per_state),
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
