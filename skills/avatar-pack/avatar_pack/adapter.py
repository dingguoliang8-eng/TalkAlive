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
from .scenes import (
    DEFAULT_SCENE_PRESET,
    load_scene_preset,
    scene_emotion_routing,
    scene_splice_sequence,
    scene_state_order,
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


def _resolve_adapter_spec(
    pack_dir: Path,
    *,
    scene_preset: str | None = None,
    states_order: list[str] | None = None,
    emotion_routing: dict[str, list[str]] | None = None,
    splice_sequence: list[str] | None = None,
    manifest_data: dict[str, Any] | None = None,
) -> tuple[str | None, list[str], dict[str, list[str]], list[str], dict[str, Any], bool]:
    """Resolve scene preset, state order, emotion routing, and splice sequence for adapter export/verify."""
    pack_manifest: dict[str, Any] = {}
    if manifest_data is not None:
        pack_manifest = manifest_data
    else:
        mp = pack_dir / "manifest.json"
        if mp.is_file():
            try:
                parsed = json.loads(mp.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    pack_manifest = parsed
            except Exception:
                pack_manifest = {}

    raw_scene = scene_preset if scene_preset else pack_manifest.get("scene_preset")
    resolved_scene = str(raw_scene).strip() if isinstance(raw_scene, str) and raw_scene.strip() else None

    if states_order:
        resolved_states = list(states_order)
    elif scene_preset:
        try:
            resolved_states = scene_state_order(scene_preset)
        except InputError:
            resolved_states = list(STATE_ORDER)
    elif isinstance(pack_manifest.get("state_order"), list) and pack_manifest["state_order"]:
        resolved_states = [str(s) for s in pack_manifest["state_order"] if s]
    elif isinstance(pack_manifest.get("states"), list) and pack_manifest["states"]:
        ids = [
            str(item["state_id"])
            for item in pack_manifest["states"]
            if isinstance(item, dict) and item.get("state_id")
        ]
        resolved_states = ids if ids else list(STATE_ORDER)
    elif resolved_scene:
        try:
            resolved_states = scene_state_order(resolved_scene)
        except InputError:
            resolved_states = list(STATE_ORDER)
    else:
        resolved_states = list(STATE_ORDER)

    is_default_9state = (
        resolved_states == list(STATE_ORDER)
        and resolved_scene in (None, DEFAULT_SCENE_PRESET)
        and (emotion_routing is None or emotion_routing == EMOTION_MAP)
    )

    scene_data: dict[str, Any] = {}
    if resolved_scene:
        try:
            scene_data = load_scene_preset(resolved_scene)
        except InputError:
            scene_data = {}

    if is_default_9state:
        resolved_routing = {k: list(v) for k, v in EMOTION_MAP.items()}
    elif emotion_routing:
        resolved_routing = {str(k): [str(s) for s in v] for k, v in emotion_routing.items() if v}
    elif isinstance(pack_manifest.get("emotion_routing"), dict) and pack_manifest["emotion_routing"]:
        resolved_routing = {
            str(k): [str(s) for s in v if str(s) in resolved_states]
            for k, v in pack_manifest["emotion_routing"].items()
            if isinstance(v, list)
        }
        resolved_routing = {k: v for k, v in resolved_routing.items() if v}
    elif resolved_scene:
        try:
            raw_r = scene_emotion_routing(resolved_scene)
            resolved_routing = {
                k: [s for s in v if s in resolved_states] for k, v in raw_r.items()
            }
            resolved_routing = {k: v for k, v in resolved_routing.items() if v}
        except InputError:
            resolved_routing = {("neutral" if s == "idle" else s): [s] for s in resolved_states}
    else:
        resolved_routing = {("neutral" if s == "idle" else s): [s] for s in resolved_states}

    if splice_sequence:
        resolved_splice = list(splice_sequence)
    else:
        candidate: list[str] | None = None
        if resolved_scene and resolved_scene != DEFAULT_SCENE_PRESET:
            try:
                seq = scene_splice_sequence(resolved_scene)
                if seq and all(s in resolved_states for s in seq):
                    candidate = seq
            except InputError:
                candidate = None
        if candidate is not None:
            resolved_splice = candidate
        elif resolved_states == list(STATE_ORDER):
            resolved_splice = list(SPLICE_SEQUENCE)
        elif "idle" in resolved_states:
            resolved_splice = ["idle", *[s for s in resolved_states if s != "idle"], "idle"]
        else:
            resolved_splice = list(resolved_states)

    return resolved_scene, resolved_states, resolved_routing, resolved_splice, scene_data, is_default_9state


def _build_dynamic_profile_payload(
    *,
    avatar_id: str,
    worker_model: str,
    resolved_scene: str | None,
    resolved_routing: dict[str, list[str]],
    states: dict[str, dict[str, Any]],
    scene_data: dict[str, Any],
) -> dict[str, Any]:
    state_meta = {
        str(item["id"]): item
        for item in (scene_data.get("states") or [])
        if isinstance(item, dict) and item.get("id")
    }
    emotions: dict[str, dict[str, Any]] = {}
    used_names: set[str] = set(resolved_routing.keys())
    for emotion, member_states in resolved_routing.items():
        primary = state_meta.get(member_states[0], {})
        desc = str(
            primary.get("description_zh")
            or primary.get("label_zh")
            or primary.get("description_en")
            or emotion
        )
        repeat_mode = str(primary.get("repeat_mode") or "")
        if repeat_mode not in {"loop_idle", "once_then_explain", "alternate_variants"}:
            if emotion in {"neutral", "idle"}:
                repeat_mode = "loop_idle"
            elif len(member_states) > 1:
                repeat_mode = "alternate_variants"
            else:
                repeat_mode = "once_then_explain"
        aliases: list[str] = []
        for state in member_states:
            if state != emotion and state not in used_names:
                aliases.append(state)
                used_names.add(state)
            for alias in state_meta.get(state, {}).get("aliases") or []:
                a = str(alias).strip()
                if a and a != emotion and a not in used_names:
                    aliases.append(a)
                    used_names.add(a)
        variants = []
        for idx, state in enumerate(member_states):
            meta = state_meta.get(state, {})
            st_frames = states[state]["frame_count"]
            variants.append(
                {
                    "avatar_id": f"{avatar_id}_{state}",
                    "state": state,
                    "duration_ms": st_frames * 1000 // 25,
                    "frame_count": st_frames,
                    "weight": max(1, 6 - idx * 2) if len(member_states) > 1 else 1,
                    "loop_mode": "forward",
                    "min_text_chars": 0,
                    "cooldown_ms": 0,
                    "is_heavy": bool(meta.get("is_heavy", False)),
                }
            )
        emotions[emotion] = {
            "description": desc,
            "repeat_mode": repeat_mode,
            "aliases": aliases,
            "variants": variants,
        }

    default_idle = "neutral" if "neutral" in emotions else ("idle" if "idle" in emotions else next(iter(emotions)))
    speaking_candidates = [k for k in emotions if k != default_idle]
    default_speaking = (
        "pitch" if "pitch" in emotions else (
            "explain" if "explain" in emotions else (speaking_candidates[0] if speaking_candidates else default_idle)
        )
    )
    tool_only = "thinking" if "thinking" in emotions else default_idle
    short_text_emo = "nod" if "nod" in emotions else default_speaking
    resting_poses = [k for k in (default_idle, "nod", "thinking") if k in emotions]
    policy = dict(_DEFAULT_POLICY)
    policy["short_text_emo"] = short_text_emo

    keyword_rules = [
        {"pattern": str(r["pattern"]), "emo": str(r["emo"])}
        for r in (scene_data.get("keyword_rules") or [])
        if isinstance(r, dict) and r.get("pattern") and r.get("emo") in emotions
    ]
    return {
        "display_name": avatar_id,
        "scene": resolved_scene or "custom_scene",
        "worker_model": worker_model,
        "idle_avatar_id": emotions[default_idle]["variants"][0]["avatar_id"],
        "fps": 25,
        "auto_choreography": False,
        "trigger_mode": "speech_segment",
        "resting_poses": resting_poses,
        "policy": policy,
        "fallback": {
            "default_speaking_emo": default_speaking,
            "default_idle_emo": default_idle,
            "tool_only_emo": tool_only,
            "keyword_rules": keyword_rules,
        },
        "emotions": emotions,
    }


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
    scene_preset: str | None = None,
    states_order: list[str] | None = None,
    emotion_routing: dict[str, list[str]] | None = None,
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

    resolved_scene, resolved_states, resolved_routing, _resolved_splice, scene_data, is_default_9state = (
        _resolve_adapter_spec(
            pack_dir,
            scene_preset=scene_preset,
            states_order=states_order,
            emotion_routing=emotion_routing,
        )
    )

    clips_dir = out_dir / "clips_25fps"
    clips_dir.mkdir(parents=True, exist_ok=True)
    states: dict[str, dict[str, Any]] = {}
    out_width, out_height = anchor.shape[1], anchor.shape[0]
    for state in resolved_states:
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

    if is_default_9state:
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
        profile_payload = {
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
    else:
        profile_payload = _build_dynamic_profile_payload(
            avatar_id=avatar_id,
            worker_model=worker_model,
            resolved_scene=resolved_scene,
            resolved_routing=resolved_routing,
            states=states,
            scene_data=scene_data,
        )

    fragment = {
        "schema_version": "1.0",
        "default_profile": f"{avatar_id}_v1",
        "profiles": {
            f"{avatar_id}_v1": profile_payload,
        },
    }
    fragment_path = out_dir / "avatar_emotions.fragment.json"
    fragment_path.write_text(json.dumps(fragment, indent=2, ensure_ascii=False), encoding="utf-8")

    state_frame_counts = {s: states[s]["frame_count"] for s in resolved_states}
    unique_counts = set(state_frame_counts.values())
    manifest_frame_count: int | None = next(iter(unique_counts)) if len(unique_counts) == 1 else None
    manifest = {
        "schema_version": "1.0",
        "avatar_id": avatar_id,
        "worker_model": worker_model,
        **({
            "scene_preset": resolved_scene,
            "state_order": list(resolved_states),
            "emotion_routing": {k: list(v) for k, v in resolved_routing.items()},
        } if not is_default_9state else {}),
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
    scene_preset: str | None = None,
    states_order: list[str] | None = None,
    emotion_routing: dict[str, list[str]] | None = None,
    splice_sequence: list[str] | None = None,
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

    pack_manifest_fallback: dict[str, Any] = {}
    if not adapter_manifest.get("state_order") and not adapter_manifest.get("scene_preset"):
        pm_path = pack_dir / "manifest.json"
        if pm_path.is_file():
            try:
                parsed_pm = json.loads(pm_path.read_text(encoding="utf-8"))
                if isinstance(parsed_pm, dict):
                    pack_manifest_fallback = parsed_pm
            except Exception:
                pack_manifest_fallback = {}
    resolved_scene, resolved_states, resolved_routing, resolved_splice, _scene_data, is_default_9state = (
        _resolve_adapter_spec(
            pack_dir,
            scene_preset=scene_preset,
            states_order=states_order,
            emotion_routing=emotion_routing,
            splice_sequence=splice_sequence,
            manifest_data=(adapter_manifest if (adapter_manifest.get("state_order") or adapter_manifest.get("scene_preset")) else pack_manifest_fallback),
        )
    )

    expected_per_state: dict[str, int] = {}
    if frames is not None:
        expected_per_state = {state: int(frames) for state in resolved_states}
    else:
        manifest_states = adapter_manifest.get("states")
        if isinstance(manifest_states, dict):
            for state in resolved_states:
                entry = manifest_states.get(state)
                if isinstance(entry, dict):
                    raw_cnt = entry.get("nb_frames")
                    if raw_cnt is None:
                        raw_cnt = entry.get("frame_count")
                    if isinstance(raw_cnt, int) and not isinstance(raw_cnt, bool) and raw_cnt >= 2:
                        expected_per_state[state] = raw_cnt
        if len(expected_per_state) != len(resolved_states):
            mf = adapter_manifest.get("frame_count")
            if isinstance(mf, int) and not isinstance(mf, bool) and mf >= 2:
                expected_per_state = {state: mf for state in resolved_states}
            else:
                expected_per_state = {}
                for state in resolved_states:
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

    for state in resolved_states:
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
    if all(state in clips for state in resolved_splice):
        splice_path = qa_dir / "adapter_splice_verify.mp4"
        try:
            sequence = [clips[state] for state in resolved_splice]
            concat_copy(sequence, splice_path)
            splice_info = video_info(splice_path)
            cuts = []
            for i in range(len(sequence) - 1):
                a = read_frames(sequence[i])[-1]
                b = read_frames(sequence[i + 1])[0]
                cuts.append(
                    {
                        "from": resolved_splice[i],
                        "to": resolved_splice[i + 1],
                        "cut_ssim": round(ssim_rgb(a, b), 6),
                        "cut_mad": round(mad_rgb(a, b), 5),
                    }
                )
            segment_frames = [expected_per_state[s] for s in resolved_splice]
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
            set(emotions) == set(resolved_routing)
            and routed == set(resolved_states)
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
        **({
            "scene_preset": resolved_scene,
            "state_order": list(resolved_states),
        } if not is_default_9state else {}),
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
