"""Versioned EmotionProfile schema (5 core emotions + multi-variant rotation + optional thinking) and streaming [emo:*] parser."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from string import Template
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError, model_validator

from runtime.contracts import AgentEvent

EmotionId = Annotated[str, Field(pattern=r"^[a-z_]{2,24}$")]
AvatarId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")]
Millis = Annotated[int, Field(ge=0, le=120000)]
MinTextChars = Annotated[int, Field(ge=0, le=10000)]

MAX_PENDING_TAG_CHARS = 128

_TAG_PATTERN = r"[\[(]emo:([^\[()\]\r\n]*)(?:[\])]|(?=[\[(\r\n]))"
_PENDING_TAG = re.compile(r"[\[(](?:e(?:m(?:o(?::[^\[()\]\r\n]*)?)?)?)?\Z", re.IGNORECASE)

# Supplementary emoji planes, BMP symbols/pictographs, variation selectors, ZWJ, keycap enclosing mark, tag chars.
_EMOJI_CHARS = (
    r"\U0001f000-\U0001faff"
    r"©®‼⁉™ℹ↔-↙↩-↪"
    r"⌚-⌛⌨⏏⏩-⏳⏸-⏺Ⓜ"
    r"▪-▫▶◀◻-◾"
    r"☀-➿⤴-⤵⬅-⬇⬛-⬜⭐⭕"
    r"〰〽㊗㊙"
    r"‍︎️⃣\U000e0020-\U000e007f"
)
_CONTROLS_RE = re.compile(
    _TAG_PATTERN + rf"|[0-9#*]️?⃣|[{_EMOJI_CHARS}]",
    re.IGNORECASE,
)
_KEYCAP_TAIL_RE = re.compile(r"[0-9#*]️?\Z")

_BUILTIN_EXAMPLES: dict[str, list[tuple[str, str]]] = {
    "neutral": [("保持平静待机。", "好的，我现在保持自然平静。")],
    "welcome": [("你好，打个招呼吧。", "你好！欢迎体验 TalkAlive。")],
    "explain": [
        ("简单介绍一下架构。", "这套架构把六个核心模块做成了可插拔插槽，并支持帧锚点无缝切态。"),
    ],
    "nod": [("明白了吗？", "明白了，我这就照办。")],
    "happy": [("做个开心的表情！", "好呀，很高兴见到你！")],
    "thinking": [("帮我仔细想想这个问题。", "好的，让我仔细想一想。")],
}


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Variant(_StrictModel):
    avatar_id: AvatarId
    state: EmotionId | None = None
    duration_ms: Annotated[int, Field(gt=0, le=120000)]
    frame_count: Annotated[int, Field(gt=0)]
    weight: Annotated[int, Field(gt=0, le=100)] = 1
    loop_mode: Literal["forward", "mirror"] = "forward"
    min_text_chars: MinTextChars = 0
    cooldown_ms: Millis = 0
    is_heavy: bool = False


class Action(_StrictModel):
    description: str
    repeat_mode: Literal["loop_idle", "once_then_explain", "alternate_variants"]
    aliases: list[EmotionId] = Field(default_factory=list)
    emojis: list[str] = Field(default_factory=list)
    variants: Annotated[list[Variant], Field(min_length=1)]
    min_text_chars: MinTextChars = 0
    short_text_fallback: EmotionId | None = None
    cooldown_ms: Millis = 0
    rotation_emotions: list[EmotionId] = Field(default_factory=list)
    examples: list[tuple[str, str]] = Field(default_factory=list)


class MotionPolicy(_StrictModel):
    tail_lead_ms: Annotated[int, Field(gt=0, le=120000)]
    tail_return_delay_ms: Millis
    watchdog_buffer_ms: Annotated[int, Field(gt=0, le=10000)]
    idle_retry_ms: Annotated[list[Annotated[int, Field(gt=0, le=2000)]], Field(max_length=2)]
    min_hold_ms: Millis
    min_switch_interval_ms: Millis
    same_emo_cooldown_ms: Millis
    thinking_trigger_ms: Millis = 0
    long_speech_beat_ms: Annotated[int, Field(gt=0, le=120000)]
    short_text_max_chars: Annotated[int, Field(ge=0, le=500)] = 12
    short_text_emo: EmotionId | None = None
    forbid_consecutive_heavy: bool = True


class KeywordRule(_StrictModel):
    pattern: str
    emo: EmotionId


class Fallback(_StrictModel):
    default_speaking_emo: EmotionId
    default_idle_emo: EmotionId
    tool_only_emo: EmotionId
    keyword_rules: list[KeywordRule] = Field(default_factory=list)


class EmotionProfile(_StrictModel):
    display_name: str
    scene: str
    worker_model: AvatarId
    idle_avatar_id: AvatarId
    fps: Annotated[int, Field(gt=0, le=120)]
    auto_choreography: Literal[False]
    trigger_mode: Literal["turn_first", "speech_segment"]
    resting_poses: list[EmotionId] = Field(default_factory=lambda: ["neutral", "nod", "thinking"])
    policy: MotionPolicy
    fallback: Fallback
    emotions: dict[EmotionId, Action]

    _names: dict[str, str] = PrivateAttr(default_factory=dict)
    _rules: list[tuple[re.Pattern[str], str]] = PrivateAttr(default_factory=list)

    @model_validator(mode="after")
    def validate_references(self) -> EmotionProfile:
        names: dict[str, str] = {}
        for name, action in self.emotions.items():
            for alias in [name, *action.aliases]:
                if alias in names:
                    raise ValueError(f"Duplicate emotion or alias: {alias}")
                names[alias] = name
            token_avatar_ids: set[str] = set()
            for variant in action.variants:
                # Allow different tokens to share the same avatar_id (e.g. livestream packs
                # reusing idle for thinking); only forbid duplicates inside one token.
                if variant.avatar_id in token_avatar_ids:
                    raise ValueError(f"Duplicate avatar_id in emotion '{name}': {variant.avatar_id}")
                if variant.duration_ms <= self.policy.tail_lead_ms:
                    raise ValueError(f"Invalid tail_lead_ms window for {variant.avatar_id}")
                if variant.duration_ms * self.fps != variant.frame_count * 1000:
                    raise ValueError(f"Frame count, fps, and duration_ms disagree: {variant.avatar_id}")
                token_avatar_ids.add(variant.avatar_id)
            if name in action.rotation_emotions or len(set(action.rotation_emotions)) != len(action.rotation_emotions):
                raise ValueError(f"Invalid rotation_emotions in {name}")
            for ref in [action.short_text_fallback, *action.rotation_emotions]:
                if ref is not None and ref not in self.emotions:
                    raise ValueError(f"Unknown scheduling emotion in {name}: {ref}")

        for pose in self.resting_poses:
            if pose not in self.emotions:
                raise ValueError(f"Unknown resting pose: {pose}")

        fb = self.fallback
        check_refs = [
            fb.default_idle_emo,
            fb.default_speaking_emo,
            fb.tool_only_emo,
            self.policy.short_text_emo,
            *(rule.emo for rule in fb.keyword_rules),
        ]
        for ref in check_refs:
            if ref is not None and ref not in self.emotions:
                raise ValueError(f"Unknown fallback emotion: {ref}")

        if self.idle_avatar_id != self.emotions[fb.default_idle_emo].variants[0].avatar_id:
            raise ValueError("default_idle_emo first variant must match idle_avatar_id")

        self._names = names
        try:
            self._rules = [(re.compile(rule.pattern, re.IGNORECASE), rule.emo) for rule in fb.keyword_rules]
        except re.error as exc:
            raise ValueError(f"Invalid fallback keyword regex: {exc}") from exc
        return self

    def normalize_emotion(self, value: str) -> str | None:
        return self._names.get(value)

    def avatar_id_for(self, emo: str) -> str | None:
        canonical = self.normalize_emotion(emo)
        if canonical is None:
            return None
        return self.emotions[canonical].variants[0].avatar_id

    @property
    def avatar_ids(self) -> list[str]:
        seen: list[str] = []
        for action in self.emotions.values():
            for v in action.variants:
                if v.avatar_id not in seen:
                    seen.append(v.avatar_id)
        return seen

    @property
    def emotion_guide(self) -> str:
        return "\n".join(f"- [emo:{name}]: {action.description}" for name, action in self.emotions.items())

    @property
    def emotion_examples(self) -> str:
        lines: list[str] = []
        for name, action in self.emotions.items():
            pairs = action.examples or _BUILTIN_EXAMPLES.get(name, [])
            for req, resp in pairs:
                lines.append(f'用户：“{req}” -> [emo:{name}] {resp}')
        return "\n".join(lines)

    def keyword_emotion(self, text: str) -> str | None:
        return next((emo for pattern, emo in self._rules if pattern.search(text)), None)

    def to_client_payload(self) -> dict:
        return self.model_dump(
            include={
                "display_name": True,
                "scene": True,
                "fps": True,
                "idle_avatar_id": True,
                "resting_poses": True,
                "emotions": {
                    "__all__": {
                        "description": True,
                        "variants": True,
                        "repeat_mode": True,
                        "min_text_chars": True,
                        "short_text_fallback": True,
                        "cooldown_ms": True,
                        "rotation_emotions": True,
                    }
                },
                "policy": True,
                "fallback": {"default_speaking_emo", "default_idle_emo", "tool_only_emo"},
            }
        )


class ProfileConfig(_StrictModel):
    schema_version: Literal["1.0"]
    default_profile: AvatarId
    profiles: dict[AvatarId, EmotionProfile]

    @model_validator(mode="after")
    def check_default(self) -> ProfileConfig:
        if self.default_profile not in self.profiles:
            raise ValueError(f"Unknown default_profile: {self.default_profile}")
        return self


def default_profile_path() -> Path:
    from runtime.config import repo_root

    return repo_root() / "config" / "emotions.default.json"


def default_prompt_template_path() -> Path:
    return Path(__file__).resolve().parent / "prompts" / "emotion.tmpl"


def load_emotion_profile(
    path: Path | str | None = None,
    profile_name: str | None = None,
) -> EmotionProfile:
    target = Path(path) if path is not None else default_profile_path()
    config = ProfileConfig.model_validate_json(target.read_bytes())
    name = profile_name or config.default_profile
    if name not in config.profiles:
        raise ValueError(f"Unknown emotion profile: {name}")
    return config.profiles[name]


def _load_json_mapping(source: Path | str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(source, dict):
        return dict(source)
    data = json.loads(Path(source).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {source}")
    return data


def _parse_fps_int(raw_fps: Any, fallback: int = 25) -> int:
    if isinstance(raw_fps, int) and raw_fps > 0:
        return raw_fps
    if isinstance(raw_fps, float) and raw_fps > 0:
        return max(1, int(round(raw_fps)))
    if isinstance(raw_fps, str) and raw_fps.strip():
        text = raw_fps.strip()
        if "/" in text:
            num_s, den_s = text.split("/", 1)
            num, den = float(num_s), float(den_s)
            if num > 0 and den > 0:
                return max(1, int(round(num / den)))
        else:
            val = float(text)
            if val > 0:
                return max(1, int(round(val)))
    return fallback


def _default_policy_dict(*, short_text_emo: str | None) -> dict[str, Any]:
    return {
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
        "short_text_emo": short_text_emo,
        "forbid_consecutive_heavy": True,
    }


def load_emotion_profile_from_scene(
    scene_or_path: Path | str | dict[str, Any],
    *,
    character_id: str = "demo",
    worker_model: str = "mock",
    fps: int = 25,
    duration_ms: int = 4000,
) -> EmotionProfile:
    """Dynamically build a validated EmotionProfile from a scene preset (`scene.json` or dict)."""
    scene_data = _load_json_mapping(scene_or_path)
    scene_id = str(scene_data.get("id") or "custom_scene")
    display_name = str(scene_data.get("name_zh") or scene_data.get("name_en") or scene_id)
    raw_states = scene_data.get("states")
    if not isinstance(raw_states, list) or not raw_states:
        return load_emotion_profile()

    state_meta: dict[str, dict[str, Any]] = {}
    for item in raw_states:
        if isinstance(item, dict) and item.get("id"):
            state_meta[str(item["id"])] = item

    raw_routing = scene_data.get("emotion_routing")
    if isinstance(raw_routing, dict) and raw_routing:
        routing: dict[str, list[str]] = {
            str(emo): [str(s) for s in sids]
            for emo, sids in raw_routing.items()
            if isinstance(sids, list) and sids
        }
    else:
        routing = {
            ("neutral" if sid == "idle" else sid): [sid]
            for sid in state_meta
        }

    frame_count = max(1, (duration_ms * fps) // 1000)
    aligned_duration_ms = (frame_count * 1000) // fps
    if aligned_duration_ms * fps != frame_count * 1000:
        fps = 25
        frame_count = max(1, (duration_ms * fps) // 1000)
        aligned_duration_ms = (frame_count * 1000) // fps

    emotions: dict[str, dict[str, Any]] = {}
    used_names: set[str] = set(routing.keys())
    for emo, sids in routing.items():
        primary = state_meta.get(sids[0], {})
        desc = str(
            primary.get("description_zh")
            or primary.get("label_zh")
            or primary.get("description_en")
            or emo
        )
        repeat_mode = str(primary.get("repeat_mode") or "")
        if repeat_mode not in {"loop_idle", "once_then_explain", "alternate_variants"}:
            if emo in {"neutral", "idle"}:
                repeat_mode = "loop_idle"
            elif len(sids) > 1:
                repeat_mode = "alternate_variants"
            else:
                repeat_mode = "once_then_explain"

        aliases: list[str] = []
        for sid in sids:
            if sid != emo and sid not in used_names:
                aliases.append(sid)
                used_names.add(sid)
            for alias in state_meta.get(sid, {}).get("aliases") or []:
                a = str(alias).strip()
                if a and a != emo and a not in used_names:
                    aliases.append(a)
                    used_names.add(a)

        variants = []
        for idx, sid in enumerate(sids):
            meta = state_meta.get(sid, {})
            variants.append(
                {
                    "avatar_id": f"{character_id}_{sid}",
                    "duration_ms": aligned_duration_ms,
                    "frame_count": frame_count,
                    "weight": max(1, 6 - idx * 2) if len(sids) > 1 else 1,
                    "loop_mode": "forward",
                    "min_text_chars": 0,
                    "cooldown_ms": 0,
                    "is_heavy": bool(meta.get("is_heavy", False)),
                }
            )
        emotions[emo] = {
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

    raw_kw = scene_data.get("keyword_rules") or []
    keyword_rules = [
        {"pattern": str(r["pattern"]), "emo": str(r["emo"])}
        for r in raw_kw
        if isinstance(r, dict) and r.get("pattern") and r.get("emo") in emotions
    ]

    payload = {
        "display_name": display_name,
        "scene": scene_id,
        "worker_model": worker_model,
        "idle_avatar_id": emotions[default_idle]["variants"][0]["avatar_id"],
        "fps": fps,
        "auto_choreography": False,
        "trigger_mode": "speech_segment",
        "resting_poses": resting_poses,
        "policy": _default_policy_dict(short_text_emo=short_text_emo),
        "fallback": {
            "default_speaking_emo": default_speaking,
            "default_idle_emo": default_idle,
            "tool_only_emo": tool_only,
            "keyword_rules": keyword_rules,
        },
        "emotions": emotions,
    }
    return EmotionProfile.model_validate(payload)


def load_emotion_profile_from_manifest(
    manifest_or_path: Path | str | dict[str, Any],
    *,
    scene_or_path: Path | str | dict[str, Any] | None = None,
    worker_model: str = "mock",
    default_fps: int = 25,
    default_duration_ms: int = 4000,
) -> EmotionProfile:
    """Dynamically build a validated EmotionProfile from an avatar-pack `manifest.json`."""
    manifest = _load_json_mapping(manifest_or_path)
    character_id = str(manifest.get("character_id") or "demo")
    scene_id = str(manifest.get("scene_preset") or "custom_pack")

    scene_meta: dict[str, Any] = _load_json_mapping(scene_or_path) if scene_or_path is not None else {}
    scene_state_map = {
        str(item["id"]): item
        for item in (scene_meta.get("states") or [])
        if isinstance(item, dict) and item.get("id")
    }

    raw_states = manifest.get("states") or []
    manifest_states: dict[str, dict[str, Any]] = {}
    fps = default_fps
    for item in raw_states:
        if isinstance(item, dict) and item.get("state_id"):
            sid = str(item["state_id"])
            manifest_states[sid] = item
            if "fps" in item:
                fps = _parse_fps_int(item["fps"], fallback=fps)

    if not manifest_states:
        if scene_meta:
            return load_emotion_profile_from_scene(
                scene_meta,
                character_id=character_id,
                worker_model=worker_model,
                fps=default_fps,
                duration_ms=default_duration_ms,
            )
        return load_emotion_profile()

    raw_routing = manifest.get("emotion_routing") or scene_meta.get("emotion_routing")
    if isinstance(raw_routing, dict) and raw_routing:
        routing = {
            str(emo): [str(s) for s in sids if str(s) in manifest_states]
            for emo, sids in raw_routing.items()
            if isinstance(sids, list)
        }
        routing = {k: v for k, v in routing.items() if v}
    else:
        routing = {("neutral" if sid == "idle" else sid): [sid] for sid in manifest_states}

    # Use scene-derived states list enriched with manifest frame_count/duration.
    synthesized_states: list[dict[str, Any]] = []
    for sid, mstate in manifest_states.items():
        merged = dict(scene_state_map.get(sid, {}))
        merged["id"] = sid
        synthesized_states.append(merged)

    # Align duration_ms from the first state's frame_count when cleanly divisible.
    first_state = next(iter(manifest_states.values()))
    raw_fc = int(first_state.get("frame_count") or first_state.get("nb_frames") or 0)
    duration_ms = default_duration_ms
    if raw_fc > 0 and (raw_fc * 1000) % fps == 0:
        candidate_ms = (raw_fc * 1000) // fps
        if candidate_ms > 600:
            duration_ms = candidate_ms

    scene_payload = {
        "id": scene_id,
        "name_zh": scene_meta.get("name_zh") or f"{character_id} ({scene_id})",
        "states": synthesized_states,
        "emotion_routing": routing,
        "keyword_rules": scene_meta.get("keyword_rules") or [],
    }
    return load_emotion_profile_from_scene(
        scene_payload,
        character_id=character_id,
        worker_model=worker_model,
        fps=fps,
        duration_ms=duration_ms,
    )


def render_emotion_prompt(
    profile: EmotionProfile,
    template_path: Path | str | None = None,
    *,
    lang: str | None = None,
) -> str:
    tpl_path = Path(template_path) if template_path is not None else default_prompt_template_path()
    template = Template(tpl_path.read_text(encoding="utf-8"))
    default_speaking = profile.fallback.default_speaking_emo
    short_emo = profile.policy.short_text_emo or default_speaking
    tool_emo = profile.fallback.tool_only_emo
    if tool_emo and tool_emo in profile.emotions and tool_emo != profile.fallback.default_idle_emo:
        tool_emo_rule = (
            f"[emo:{tool_emo}] 为可选扩展槽，仅在明确需要思考、核查或致歉共情时显式使用，不要在普通问答开头随意输出。"
        )
    else:
        tool_emo_rule = "当前场景未配置独立思考扩展槽，等待工具或核查时保持默认自然状态。"
    default_lang_label = "英文" if (lang and str(lang).lower().startswith("en")) else "中文"
    return template.safe_substitute(
        emotion_guide=profile.emotion_guide,
        emotion_examples=profile.emotion_examples,
        default_speaking_emo=default_speaking,
        short_text_emo=short_emo,
        tool_emo_rule=tool_emo_rule,
        default_lang_label=default_lang_label,
    ).strip()


# ── Emotion Mapping Editor DTO, Compiler & Manifest Auto-Derivation ─────────

_EMOTION_TOKEN_RE = re.compile(r"^[a-z_]{2,24}$")


def _sanitize_emotion_token(raw: str, fallback: str = "state") -> str:
    cleaned = re.sub(r"[^a-z_]+", "_", (raw or "").strip().lower()).strip("_")
    if len(cleaned) < 2:
        cleaned = re.sub(r"[^a-z_]+", "_", fallback.lower()).strip("_") or "emo"
        if len(cleaned) < 2:
            cleaned = f"{cleaned}_a"
    return cleaned[:24]


def _manifest_states_index(avatar_manifest: dict[str, Any] | None) -> tuple[dict[str, dict[str, Any]], dict[str, str], int, int, int]:
    """Return (states_by_id, avatar_id_to_state_id, fps, frame_count, duration_ms)."""
    manifest = avatar_manifest if isinstance(avatar_manifest, dict) else {}
    raw_fps = manifest.get("fps")
    if raw_fps is None and isinstance(manifest.get("media_spec"), dict):
        raw_fps = manifest["media_spec"].get("fps")
    fps = _parse_fps_int(raw_fps, fallback=25)
    char_id = str(manifest.get("avatar_key") or manifest.get("character_id") or "demo").strip() or "demo"

    states_by_id: dict[str, dict[str, Any]] = {}
    av_to_state: dict[str, str] = {}
    raw_states = manifest.get("states")
    items: list[tuple[str, dict[str, Any]]] = []
    if isinstance(raw_states, dict):
        for sid, val in raw_states.items():
            if isinstance(val, dict):
                items.append((str(sid), val))
    elif isinstance(raw_states, list):
        for val in raw_states:
            if isinstance(val, dict):
                sid = str(val.get("state_id") or val.get("state") or "").strip()
                if sid:
                    items.append((sid, val))

    for sid, meta in items:
        av_id = str(meta.get("avatar_id") or f"{char_id}_{sid}").strip()
        if "fps" in meta and raw_fps is None:
            fps = _parse_fps_int(meta["fps"], fallback=fps)
        states_by_id[sid] = {**meta, "state_id": sid, "avatar_id": av_id}
        av_to_state[av_id] = sid

    raw_fc = int(manifest.get("frame_count") or 0)
    raw_dur = int(manifest.get("duration_ms") or 0)
    if raw_fc <= 0 and states_by_id:
        first_meta = next(iter(states_by_id.values()))
        raw_fc = int(first_meta.get("frame_count") or first_meta.get("nb_frames") or 0)
    if raw_fc > 0:
        frame_count = raw_fc
        duration_ms = (frame_count * 1000) // fps
        if duration_ms * fps != frame_count * 1000 or duration_ms <= 600:
            fps = 25
            frame_count = max(25, frame_count)
            duration_ms = (frame_count * 1000) // fps
    elif raw_dur > 600:
        frame_count = max(1, (raw_dur * fps) // 1000)
        duration_ms = (frame_count * 1000) // fps
        if duration_ms * fps != frame_count * 1000:
            fps = 25
            frame_count = max(25, (raw_dur * fps) // 1000)
            duration_ms = (frame_count * 1000) // fps
    else:
        fps = 25
        frame_count = 100
        duration_ms = 4000

    return states_by_id, av_to_state, fps, frame_count, duration_ms


def _manifest_state_options(avatar_manifest: dict[str, Any] | None) -> list[dict[str, Any]]:
    states_by_id, _av_map, fps, default_fc, default_dur = _manifest_states_index(avatar_manifest)
    manifest = avatar_manifest if isinstance(avatar_manifest, dict) else {}
    base_url = str(manifest.get("asset_base_url") or "").rstrip("/")
    out: list[dict[str, Any]] = []
    for sid, meta in states_by_id.items():
        video = str(meta.get("video") or meta.get("path") or "").strip()
        fc = int(meta.get("frame_count") or meta.get("nb_frames") or default_fc)
        dur = (fc * 1000) // fps if fc > 0 and (fc * 1000) % fps == 0 else default_dur
        out.append(
            {
                "state_id": sid,
                "avatar_id": meta["avatar_id"],
                "label_zh": str(meta.get("label_zh") or meta.get("label") or sid),
                "label_en": str(meta.get("label_en") or sid),
                "video": video,
                "video_url": f"{base_url}/{video}" if (base_url and video) else "",
                "frame_count": fc,
                "duration_ms": dur,
            }
        )
    return out


class EditorVariantDTO(BaseModel):
    model_config = ConfigDict(extra="allow")

    state_id: str | None = None
    avatar_id: str | None = None
    weight: int = 1
    loop_mode: Literal["forward", "mirror"] = "forward"
    min_text_chars: int = 0
    cooldown_ms: int = 0
    is_heavy: bool = False
    duration_ms: int | None = None
    frame_count: int | None = None


class EditorEmotionRowDTO(BaseModel):
    model_config = ConfigDict(extra="allow")

    token: str
    description: str
    repeat_mode: Literal["loop_idle", "once_then_explain", "alternate_variants"] = "once_then_explain"
    aliases: list[str] = Field(default_factory=list)
    emojis: list[str] = Field(default_factory=list)
    variants: list[EditorVariantDTO] = Field(default_factory=list)
    min_text_chars: int = 0
    short_text_fallback: str | None = None
    cooldown_ms: int = 0
    rotation_emotions: list[str] = Field(default_factory=list)
    examples: list[tuple[str, str]] = Field(default_factory=list)
    enabled: bool = True
    is_idle: bool = False
    is_default_speaking: bool = False
    is_short_text: bool = False
    is_tool_only: bool = False


class EmotionEditorPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    display_name: str = ""
    scene: str = ""
    worker_model: str = "mock"
    fps: int | None = None
    trigger_mode: Literal["turn_first", "speech_segment"] = "speech_segment"
    resting_poses: list[str] | None = None
    policy: dict[str, Any] = Field(default_factory=dict)
    fallback: dict[str, Any] = Field(default_factory=dict)
    rows: list[EditorEmotionRowDTO] | None = None
    emotions: dict[str, Any] | None = None


def compile_emotion_profile(
    editor_dict: dict[str, Any],
    avatar_manifest: dict[str, Any] | None = None,
    *,
    worker_model: str = "mock",
) -> tuple[EmotionProfile | None, list[dict[str, str]]]:
    """Validate and compile editor draft JSON or EmotionProfile dict against avatar_manifest.

    Returns ``(profile, [])`` when valid, or ``(None, errors)`` with field-level messages.
    """
    errors: list[dict[str, str]] = []
    if not isinstance(editor_dict, dict):
        return None, [{"field": "profile", "message": "映射配置必须是 JSON 对象"}]

    states_by_id, av_to_state, m_fps, m_fc, m_dur = _manifest_states_index(avatar_manifest)
    manifest = avatar_manifest if isinstance(avatar_manifest, dict) else {}
    has_manifest_states = len(states_by_id) > 0

    fps = _parse_fps_int(editor_dict.get("fps"), fallback=m_fps)
    default_fc = m_fc if fps == m_fps else max(1, (m_dur * fps) // 1000)
    default_dur = (default_fc * 1000) // fps if fps > 0 else 4000

    # Normalize input into a list of row dicts supporting both `rows` list and `emotions` map.
    fb_in = editor_dict.get("fallback") if isinstance(editor_dict.get("fallback"), dict) else {}
    pol_in = editor_dict.get("policy") if isinstance(editor_dict.get("policy"), dict) else {}

    idle_tok_hint = str(fb_in.get("default_idle_emo") or "").strip()
    speaking_tok_hint = str(fb_in.get("default_speaking_emo") or "").strip()
    tool_tok_hint = str(fb_in.get("tool_only_emo") or "").strip()
    short_tok_hint = str(pol_in.get("short_text_emo") or "").strip()

    raw_rows: list[dict[str, Any]] = []
    if isinstance(editor_dict.get("rows"), list):
        raw_rows = [r for r in editor_dict["rows"] if isinstance(r, dict)]
    elif isinstance(editor_dict.get("emotions"), dict):
        for tok, action in editor_dict["emotions"].items():
            if not isinstance(action, dict):
                errors.append({"field": f"emotions.{tok}", "message": "动作定义必须是对象"})
                continue
            row = dict(action)
            row["token"] = str(tok)
            row.setdefault("enabled", True)
            raw_rows.append(row)
    else:
        return None, [{"field": "emotions", "message": "缺少 emotions 或 rows 映射表"}]

    enabled_rows: list[dict[str, Any]] = []
    seen_tokens: set[str] = set()
    seen_aliases: dict[str, str] = {}
    idle_marked: list[str] = []
    speaking_marked: list[str] = []
    tool_marked: list[str] = []
    short_marked: list[str] = []

    compiled_emotions: dict[str, dict[str, Any]] = {}
    for idx, row in enumerate(raw_rows):
        token = str(row.get("token") or "").strip()
        field_prefix = f"rows[{idx}]" if isinstance(editor_dict.get("rows"), list) else f"emotions.{token}"
        enabled = bool(row.get("enabled", True))
        if not token or not _EMOTION_TOKEN_RE.match(token):
            errors.append(
                {
                    "field": f"{field_prefix}.token",
                    "message": f"情绪 token '{token}' 非法：仅允许小写字母和下划线，长度 2–24 位（不支持数字）",
                }
            )
            continue
        if token in seen_tokens:
            errors.append({"field": f"{field_prefix}.token", "message": f"情绪 token '{token}' 重复"})
            continue
        seen_tokens.add(token)
        if not enabled:
            continue
        if token in seen_aliases:
            errors.append(
                {
                    "field": f"{field_prefix}.token",
                    "message": f"情绪 token '{token}' 与 '{seen_aliases[token]}' 的别名冲突",
                }
            )
            continue
        seen_aliases[token] = token

        desc = str(row.get("description") or "").strip()
        if not desc:
            errors.append({"field": f"{field_prefix}.description", "message": f"[{token}] 触发语义描述不能为空"})
            continue
        if len(desc) > 120:
            errors.append({"field": f"{field_prefix}.description", "message": f"[{token}] 触发语义描述不能超过 120 字"})
            continue

        raw_aliases = row.get("aliases") or []
        aliases: list[str] = []
        if isinstance(raw_aliases, list):
            for a_raw in raw_aliases:
                alias = str(a_raw or "").strip()
                if not alias or alias == token:
                    continue
                if not _EMOTION_TOKEN_RE.match(alias):
                    errors.append(
                        {"field": f"{field_prefix}.aliases", "message": f"[{token}] 别名 '{alias}' 须匹配 ^[a-z_]{{2,24}}$"}
                    )
                    continue
                if alias in seen_aliases:
                    errors.append(
                        {"field": f"{field_prefix}.aliases", "message": f"[{token}] 别名 '{alias}' 与 '{seen_aliases[alias]}' 冲突"}
                    )
                    continue
                seen_aliases[alias] = token
                aliases.append(alias)

        raw_vars = row.get("variants") or []
        if not isinstance(raw_vars, list) or not raw_vars:
            errors.append({"field": f"{field_prefix}.variants", "message": f"[{token}] 至少需要绑定 1 条底片视频"})
            continue

        compiled_variants: list[dict[str, Any]] = []
        token_seen_avs: set[str] = set()
        for v_idx, v in enumerate(raw_vars):
            if isinstance(v, str):
                ref_id = v.strip()
                v_dict: dict[str, Any] = {"state_id": ref_id, "avatar_id": ref_id}
            elif isinstance(v, dict):
                v_dict = v
            else:
                errors.append({"field": f"{field_prefix}.variants[{v_idx}]", "message": "变体必须是对象或视频 ID"})
                continue

            req_state = str(v_dict.get("state_id") or v_dict.get("state") or "").strip()
            req_av = str(v_dict.get("avatar_id") or "").strip()
            resolved_av = ""
            resolved_state = ""

            if req_state and req_state in states_by_id:
                resolved_state = req_state
                resolved_av = states_by_id[req_state]["avatar_id"]
            elif req_av and req_av in av_to_state:
                resolved_av = req_av
                resolved_state = av_to_state[req_av]
            elif req_av and req_av in states_by_id:
                resolved_state = req_av
                resolved_av = states_by_id[req_av]["avatar_id"]
            elif has_manifest_states:
                bad_ref = req_state or req_av or "(empty)"
                errors.append(
                    {
                        "field": f"{field_prefix}.variants[{v_idx}]",
                        "message": f"[{token}] 引用的底片 '{bad_ref}' 不存在于当前形象可用 states 中",
                    }
                )
                continue
            else:
                resolved_av = req_av or req_state
                resolved_state = req_state

            if not resolved_av or not re.match(r"^[A-Za-z0-9_-]{1,100}$", resolved_av):
                errors.append(
                    {
                        "field": f"{field_prefix}.variants[{v_idx}]",
                        "message": f"[{token}] 无效的 avatar_id: '{resolved_av}'",
                    }
                )
                continue
            if resolved_av in token_seen_avs:
                errors.append(
                    {
                        "field": f"{field_prefix}.variants[{v_idx}]",
                        "message": f"[{token}] 内存在重复视频变体 '{resolved_av}'",
                    }
                )
                continue
            token_seen_avs.add(resolved_av)

            v_fc = v_dict.get("frame_count")
            v_dur = v_dict.get("duration_ms")
            if isinstance(v_fc, int) and not isinstance(v_fc, bool) and isinstance(v_dur, int) and not isinstance(v_dur, bool):
                fc_val, dur_val = v_fc, v_dur
            else:
                sm = states_by_id.get(resolved_state, {})
                cand_fc = int(sm.get("frame_count") or sm.get("nb_frames") or 0)
                if cand_fc > 0 and (cand_fc * 1000) % fps == 0 and (cand_fc * 1000) // fps > 600:
                    fc_val = cand_fc
                    dur_val = (cand_fc * 1000) // fps
                else:
                    fc_val = default_fc
                    dur_val = default_dur

            weight = v_dict.get("weight", 1)
            weight_int = int(weight) if isinstance(weight, (int, float)) and not isinstance(weight, bool) else 1
            weight_int = max(1, min(100, weight_int))
            loop_mode = str(v_dict.get("loop_mode") or "forward")
            if loop_mode not in {"forward", "mirror"}:
                loop_mode = "forward"

            var_payload: dict[str, Any] = {
                "avatar_id": resolved_av,
                "duration_ms": int(dur_val),
                "frame_count": int(fc_val),
                "weight": weight_int,
                "loop_mode": loop_mode,
                "min_text_chars": max(0, min(10000, int(v_dict.get("min_text_chars") or 0))),
                "cooldown_ms": max(0, min(120000, int(v_dict.get("cooldown_ms") or 0))),
                "is_heavy": bool(v_dict.get("is_heavy", False)),
            }
            if resolved_state and _EMOTION_TOKEN_RE.match(resolved_state):
                var_payload["state"] = resolved_state
            compiled_variants.append(var_payload)

        if not compiled_variants:
            continue

        repeat_mode = str(row.get("repeat_mode") or "")
        if repeat_mode not in {"loop_idle", "once_then_explain", "alternate_variants"}:
            if row.get("is_idle") or token == idle_tok_hint:
                repeat_mode = "loop_idle"
            elif len(compiled_variants) > 1:
                repeat_mode = "alternate_variants"
            else:
                repeat_mode = "once_then_explain"

        examples_clean: list[tuple[str, str]] = []
        raw_ex = row.get("examples") or []
        if isinstance(raw_ex, list):
            for ex in raw_ex:
                if isinstance(ex, (list, tuple)) and len(ex) == 2:
                    examples_clean.append((str(ex[0]), str(ex[1])))

        role_flags = row.get("role_flags") if isinstance(row.get("role_flags"), dict) else {}
        if row.get("is_idle") or role_flags.get("is_idle") or row.get("special_role") == "idle":
            idle_marked.append(token)
        if row.get("is_default_speaking") or role_flags.get("is_default_speaking") or row.get("special_role") == "default_speaking":
            speaking_marked.append(token)
        if row.get("is_tool_only") or role_flags.get("is_tool_only") or row.get("special_role") == "tool_only":
            tool_marked.append(token)
        if row.get("is_short_text") or role_flags.get("is_short_text") or row.get("special_role") == "short_text":
            short_marked.append(token)

        st_fb = row.get("short_text_fallback")
        compiled_emotions[token] = {
            "description": desc,
            "repeat_mode": repeat_mode,
            "aliases": aliases,
            "emojis": [str(e) for e in (row.get("emojis") or []) if isinstance(e, str)],
            "variants": compiled_variants,
            "min_text_chars": max(0, min(10000, int(row.get("min_text_chars") or 0))),
            "short_text_fallback": str(st_fb).strip() if isinstance(st_fb, str) and st_fb.strip() else None,
            "cooldown_ms": max(0, min(120000, int(row.get("cooldown_ms") or 0))),
            "rotation_emotions": [
                str(r).strip() for r in (row.get("rotation_emotions") or []) if isinstance(r, str) and str(r).strip()
            ],
            "examples": examples_clean,
        }
        enabled_rows.append({"token": token, **compiled_emotions[token]})

    # Determine special role bindings
    if len(idle_marked) > 1:
        errors.append({"field": "fallback.default_idle_emo", "message": f"只能有 1 个启用中的「待机」情绪，当前有：{', '.join(idle_marked)}"})
    if len(speaking_marked) > 1:
        errors.append({"field": "fallback.default_speaking_emo", "message": f"只能有 1 个启用中的「默认讲解」情绪，当前有：{', '.join(speaking_marked)}"})

    explicit_mode = isinstance(editor_dict.get("rows"), list)
    default_idle = idle_marked[0] if len(idle_marked) == 1 else (idle_tok_hint if idle_tok_hint in compiled_emotions else "")
    default_speaking = (
        speaking_marked[0]
        if len(speaking_marked) == 1
        else (speaking_tok_hint if speaking_tok_hint in compiled_emotions else "")
    )
    if not default_idle:
        if explicit_mode or idle_tok_hint:
            errors.append({"field": "fallback.default_idle_emo", "message": "必须恰好指定 1 个启用中的「待机」情绪"})
        elif "neutral" in compiled_emotions:
            default_idle = "neutral"
        elif compiled_emotions:
            default_idle = next(iter(compiled_emotions))
    if not default_speaking:
        if explicit_mode or speaking_tok_hint:
            errors.append({"field": "fallback.default_speaking_emo", "message": "必须恰好指定 1 个启用中的「默认讲解」情绪"})
        elif "explain" in compiled_emotions:
            default_speaking = "explain"
        elif compiled_emotions:
            default_speaking = next((k for k in compiled_emotions if k != default_idle), default_idle)

    tool_only = (
        tool_marked[0]
        if len(tool_marked) == 1
        else (tool_tok_hint if tool_tok_hint in compiled_emotions else default_idle)
    )
    short_emo: str | None = (
        short_marked[0]
        if len(short_marked) == 1
        else (short_tok_hint if short_tok_hint in compiled_emotions else None)
    )

    if errors:
        return None, errors

    # Build strict MotionPolicy
    base_policy = _default_policy_dict(short_text_emo=short_emo)
    for k in (
        "tail_lead_ms",
        "tail_return_delay_ms",
        "watchdog_buffer_ms",
        "min_hold_ms",
        "min_switch_interval_ms",
        "same_emo_cooldown_ms",
        "thinking_trigger_ms",
        "long_speech_beat_ms",
        "short_text_max_chars",
    ):
        if k in pol_in and isinstance(pol_in[k], (int, float)) and not isinstance(pol_in[k], bool):
            base_policy[k] = int(pol_in[k])
    if "forbid_consecutive_heavy" in pol_in and isinstance(pol_in["forbid_consecutive_heavy"], bool):
        base_policy["forbid_consecutive_heavy"] = pol_in["forbid_consecutive_heavy"]
    if isinstance(pol_in.get("idle_retry_ms"), list):
        base_policy["idle_retry_ms"] = [
            int(x) for x in pol_in["idle_retry_ms"][:2] if isinstance(x, (int, float)) and not isinstance(x, bool) and int(x) > 0
        ]
    base_policy["short_text_emo"] = short_emo

    # Validate keyword rules
    kw_rules: list[dict[str, str]] = []
    raw_kw = fb_in.get("keyword_rules")
    if isinstance(raw_kw, list):
        for k_idx, rule in enumerate(raw_kw):
            if not isinstance(rule, dict):
                continue
            pat = str(rule.get("pattern") or "").strip()
            emo_ref = str(rule.get("emo") or "").strip()
            if not pat:
                continue
            try:
                re.compile(pat, re.IGNORECASE)
            except re.error as exc:
                errors.append({"field": f"fallback.keyword_rules[{k_idx}].pattern", "message": f"正则表达式非法：{exc}"})
                continue
            if emo_ref not in compiled_emotions:
                errors.append(
                    {"field": f"fallback.keyword_rules[{k_idx}].emo", "message": f"关键词兜底引用了未启用的情绪 '{emo_ref}'"}
                )
                continue
            kw_rules.append({"pattern": pat, "emo": emo_ref})

    if errors:
        return None, errors

    # Clean rotation / short_text_fallback refs that may point to disabled rows
    for tok, action in compiled_emotions.items():
        if action["short_text_fallback"] and action["short_text_fallback"] not in compiled_emotions:
            errors.append(
                {
                    "field": f"emotions.{tok}.short_text_fallback",
                    "message": f"[{tok}] 的短句回退引用了未启用的情绪 '{action['short_text_fallback']}'",
                }
            )
        bad_rot = [r for r in action["rotation_emotions"] if r not in compiled_emotions or r == tok]
        if bad_rot:
            errors.append(
                {
                    "field": f"emotions.{tok}.rotation_emotions",
                    "message": f"[{tok}] 的轮播情绪引用无效：{', '.join(bad_rot)}",
                }
            )
    if errors:
        return None, errors

    raw_resting = editor_dict.get("resting_poses")
    if isinstance(raw_resting, list):
        resting = [str(p) for p in raw_resting if str(p) in compiled_emotions]
    else:
        resting = [p for p in (default_idle, "nod", tool_only) if p in compiled_emotions]
        # dedupe preserving order
        resting = list(dict.fromkeys(resting))

    idle_avatar_id = compiled_emotions[default_idle]["variants"][0]["avatar_id"]
    payload = {
        "display_name": str(
            editor_dict.get("display_name")
            or manifest.get("display_name")
            or manifest.get("avatar_pack")
            or manifest.get("avatar_key")
            or "Custom Emotion Profile"
        ).strip()[:120],
        "scene": str(editor_dict.get("scene") or manifest.get("scene_preset") or manifest.get("scene") or "custom").strip()[:64],
        "worker_model": str(editor_dict.get("worker_model") or worker_model or "mock").strip()[:64],
        "idle_avatar_id": idle_avatar_id,
        "fps": fps,
        "auto_choreography": False,
        "trigger_mode": str(editor_dict.get("trigger_mode") or "speech_segment"),
        "resting_poses": resting or [default_idle],
        "policy": base_policy,
        "fallback": {
            "default_speaking_emo": default_speaking,
            "default_idle_emo": default_idle,
            "tool_only_emo": tool_only,
            "keyword_rules": kw_rules,
        },
        "emotions": compiled_emotions,
    }
    try:
        profile = EmotionProfile.model_validate(payload)
    except ValidationError as exc:
        out_errs: list[dict[str, str]] = []
        for err in exc.errors():
            loc = ".".join(str(p) for p in err.get("loc", ())) or "profile"
            out_errs.append({"field": loc, "message": str(err.get("msg", "校验失败"))})
        return None, out_errs
    return profile, []


def derive_emotion_profile_from_manifest(
    avatar_manifest: dict[str, Any] | None,
    *,
    default_profile: EmotionProfile | None = None,
    worker_model: str = "mock",
) -> tuple[EmotionProfile, str]:
    """Derive an EmotionProfile from manifest.emotion_slots, emotion_routing, or raw states.

    Returns ``(profile, source)`` where source is ``"manifest_auto"`` or ``"builtin_default"``.
    """
    manifest = avatar_manifest if isinstance(avatar_manifest, dict) else {}
    states_by_id, av_to_state, fps, fc, dur = _manifest_states_index(manifest)
    if not states_by_id:
        fallback = default_profile or load_emotion_profile()
        return fallback, "builtin_default"

    raw_slots = manifest.get("emotion_slots")
    if isinstance(raw_slots, dict) and raw_slots:
        rows: list[dict[str, Any]] = []
        fb_meta = manifest.get("default_profile") if isinstance(manifest.get("default_profile"), dict) else {}
        def_idle_hint = str(fb_meta.get("default_idle_emo") or "neutral")
        def_speak_hint = str(fb_meta.get("default_speaking_emo") or "explain")
        def_tool_hint = str(fb_meta.get("tool_only_emo") or "thinking")

        used_names: set[str] = set()
        for raw_tok, slot in raw_slots.items():
            if not isinstance(slot, dict):
                continue
            token = _sanitize_emotion_token(str(raw_tok))
            if token in used_names:
                continue
            enabled = bool(slot.get("enabled", True))
            if not enabled:
                continue
            used_names.add(token)

            raw_vars = slot.get("variants")
            var_ids: list[str] = []
            if isinstance(raw_vars, list) and raw_vars:
                for item in raw_vars:
                    vid = str(item).strip()
                    if vid and vid not in var_ids and (vid in av_to_state or vid in states_by_id):
                        var_ids.append(vid)
            primary = str(slot.get("primary") or "").strip()
            if not var_ids and primary and (primary in av_to_state or primary in states_by_id):
                var_ids = [primary]
            if not var_ids:
                continue

            variants = []
            for idx, vid in enumerate(var_ids):
                sid = av_to_state.get(vid, vid if vid in states_by_id else "")
                av_id = states_by_id[sid]["avatar_id"] if sid in states_by_id else vid
                variants.append(
                    {
                        "state_id": sid,
                        "avatar_id": av_id,
                        "weight": max(1, 6 - idx * 2) if len(var_ids) > 1 else 1,
                        "min_text_chars": 0,
                        "cooldown_ms": 0,
                        "is_heavy": token in {"welcome", "happy", "point_cart", "heart"},
                    }
                )

            aliases = [
                str(a).strip()
                for a in (slot.get("aliases") or [])
                if isinstance(a, str) and _EMOTION_TOKEN_RE.match(str(a).strip())
            ]
            # Deduplicate aliases against token keys/earlier aliases
            clean_aliases: list[str] = []
            for a in aliases:
                if a != token and a not in used_names and a not in clean_aliases:
                    clean_aliases.append(a)
                    used_names.add(a)

            rows.append(
                {
                    "token": token,
                    "description": str(slot.get("description") or token)[:120],
                    "repeat_mode": slot.get("repeat_mode") or ("loop_idle" if token == def_idle_hint else ("alternate_variants" if len(variants) > 1 else "once_then_explain")),
                    "aliases": clean_aliases,
                    "variants": variants,
                    "short_text_fallback": slot.get("short_text_fallback"),
                    "rotation_emotions": list(slot.get("rotation_emotions") or []),
                    "enabled": True,
                    "is_idle": token == def_idle_hint,
                    "is_default_speaking": token == def_speak_hint,
                    "is_tool_only": token == def_tool_hint,
                }
            )
        # Filter rotation_emotions & aliases to valid enabled tokens
        enabled_tokens = {r["token"] for r in rows}
        all_aliases: set[str] = set(enabled_tokens)
        for r in rows:
            dedup_a: list[str] = []
            for a in r["aliases"]:
                if a not in all_aliases:
                    dedup_a.append(a)
                    all_aliases.add(a)
            r["aliases"] = dedup_a
            r["rotation_emotions"] = [x for x in r["rotation_emotions"] if x in enabled_tokens and x != r["token"]]
            if r.get("short_text_fallback") not in enabled_tokens:
                r["short_text_fallback"] = None

        if rows:
            if not any(r["is_idle"] for r in rows):
                rows[0]["is_idle"] = True
            if not any(r["is_default_speaking"] for r in rows):
                cand = next((r for r in rows if not r["is_idle"]), rows[0])
                cand["is_default_speaking"] = True
            prof, errs = compile_emotion_profile(
                {
                    "display_name": str(manifest.get("display_name") or manifest.get("avatar_pack") or manifest.get("avatar_key") or "Avatar"),
                    "scene": str(manifest.get("scene_preset") or manifest.get("scene") or "custom"),
                    "fps": fps,
                    "rows": rows,
                    "policy": {"thinking_trigger_ms": 0},
                },
                manifest,
                worker_model=worker_model,
            )
            if prof is not None and not errs:
                return prof, "manifest_auto"

    # Try emotion_routing or auto 1:1 from states
    raw_routing = manifest.get("emotion_routing")
    if isinstance(raw_routing, dict) and raw_routing:
        routing = {
            _sanitize_emotion_token(str(k)): [str(s) for s in v if str(s) in states_by_id]
            for k, v in raw_routing.items()
            if isinstance(v, list)
        }
        routing = {k: v for k, v in routing.items() if v}
    else:
        routing = {}
        seen_tok: set[str] = set()
        for sid in states_by_id:
            tok = "neutral" if sid == "idle" else _sanitize_emotion_token(sid)
            if tok in seen_tok:
                suffix = 0
                base = tok[:21]
                while tok in seen_tok:
                    tok = f"{base}_{chr(97 + (suffix % 26))}"
                    suffix += 1
            seen_tok.add(tok)
            routing[tok] = [sid]

    rows = []
    for tok, sids in routing.items():
        primary_meta = states_by_id.get(sids[0], {})
        desc = str(
            primary_meta.get("description_zh")
            or primary_meta.get("label_zh")
            or primary_meta.get("label")
            or sids[0]
        )[:120]
        rows.append(
            {
                "token": tok,
                "description": desc,
                "repeat_mode": "loop_idle" if tok == "neutral" else ("alternate_variants" if len(sids) > 1 else "once_then_explain"),
                "variants": [
                    {
                        "state_id": sid,
                        "avatar_id": states_by_id[sid]["avatar_id"],
                        "weight": max(1, 6 - idx * 2) if len(sids) > 1 else 1,
                    }
                    for idx, sid in enumerate(sids)
                ],
                "enabled": True,
                "is_idle": tok == "neutral",
                "is_default_speaking": False,
                "is_tool_only": tok == "thinking",
            }
        )
    if not any(r["is_idle"] for r in rows):
        rows[0]["is_idle"] = True
    def_speak = next(
        (r for r in rows if r["token"] in {"explain", "pitch"}),
        next((r for r in rows if not r["is_idle"]), rows[0]),
    )
    def_speak["is_default_speaking"] = True
    prof, errs = compile_emotion_profile(
        {
            "display_name": str(manifest.get("display_name") or manifest.get("avatar_pack") or manifest.get("avatar_key") or "Avatar"),
            "scene": str(manifest.get("scene_preset") or manifest.get("scene") or "custom"),
            "fps": fps,
            "rows": rows,
        },
        manifest,
        worker_model=worker_model,
    )
    if prof is not None and not errs:
        return prof, "manifest_auto"

    fallback = default_profile or load_emotion_profile()
    return fallback, "builtin_default"


def profile_to_editor_payload(profile: EmotionProfile, avatar_manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    """Serialize an EmotionProfile into the full JSON editable structure plus state options."""
    _states_by_id, av_to_state, _fps, _fc, _dur = _manifest_states_index(avatar_manifest)
    data = profile.model_dump()
    rows: list[dict[str, Any]] = []
    for tok, action in data["emotions"].items():
        variants = []
        for v in action["variants"]:
            variants.append(
                {
                    **v,
                    "state_id": v.get("state") or av_to_state.get(v["avatar_id"], ""),
                }
            )
        rows.append(
            {
                "token": tok,
                "description": action["description"],
                "repeat_mode": action["repeat_mode"],
                "aliases": action["aliases"],
                "emojis": action["emojis"],
                "variants": variants,
                "min_text_chars": action["min_text_chars"],
                "short_text_fallback": action["short_text_fallback"],
                "cooldown_ms": action["cooldown_ms"],
                "rotation_emotions": action["rotation_emotions"],
                "examples": action["examples"],
                "enabled": True,
                "is_idle": tok == profile.fallback.default_idle_emo,
                "is_default_speaking": tok == profile.fallback.default_speaking_emo,
                "is_short_text": tok == profile.policy.short_text_emo,
                "is_tool_only": tok == profile.fallback.tool_only_emo,
            }
        )
    return {
        **data,
        "rows": rows,
        "states": _manifest_state_options(avatar_manifest),
    }


def resolve_emotion_profile_3level(
    *,
    role_override: dict[str, Any] | None,
    avatar_default: dict[str, Any] | None,
    avatar_manifest: dict[str, Any] | None,
    default_profile: EmotionProfile,
) -> tuple[EmotionProfile, str]:
    """Resolve effective EmotionProfile via: role_override -> avatar_default -> manifest_auto -> builtin_default."""
    if isinstance(role_override, dict) and role_override:
        prof, errs = compile_emotion_profile(role_override, avatar_manifest)
        if prof is not None and not errs:
            return prof, "role_override"
    if isinstance(avatar_default, dict) and avatar_default:
        prof, errs = compile_emotion_profile(avatar_default, avatar_manifest)
        if prof is not None and not errs:
            return prof, "avatar_default"
    if isinstance(avatar_manifest, dict) and avatar_manifest:
        prof, src = derive_emotion_profile_from_manifest(avatar_manifest, default_profile=default_profile)
        return prof, src
    return default_profile, "builtin_default"


class EmotionTextFilter:
    """Streaming sanitizer that strips [emo:*]/(emo:*) control tags and Unicode Emoji.

    Retains only an incomplete trailing tag candidate across chunks, capped at
    MAX_PENDING_TAG_CHARS (128) to bound memory on malformed LLM outputs.
    """

    def __init__(self, profile: EmotionProfile | None = None) -> None:
        self.profile = profile
        self.pending: str = ""
        self.dropping: str | None = None
        self.leading: bool = True

    def scan(self, chunk: str, *, final: bool = False) -> Iterator[tuple[str, tuple[str, str] | None]]:
        text = self.pending + chunk
        self.pending = ""

        if self.dropping:
            end = re.search(rf"[{re.escape(self.dropping)}\r\n]", text)
            if not end:
                return
            self.dropping = None
            text = text[end.end() :] if end[0] not in "\r\n" else text[end.start() :]

        suffix = _PENDING_TAG.search(text) or _KEYCAP_TAIL_RE.search(text)
        if suffix:
            if not final:
                candidate = suffix[0]
                if len(candidate) > MAX_PENDING_TAG_CHARS:
                    self.dropping = "]" if candidate.startswith("[") else ")"
                    self.pending = ""
                else:
                    self.pending = candidate
                text = text[: suffix.start()]
            elif suffix[0][1:].lower().startswith("emo"):
                text = text[: suffix.start()]

        pos = 0
        for match in _CONTROLS_RE.finditer(text):
            plain = self._clean_plain(text[pos : match.start()])
            if plain:
                yield plain, None
            marker = match[1]
            token = match[0]
            if (
                self.profile is not None
                and marker is not None
                and token[0] + token[-1] in ("[]", "()")
            ):
                normalized = self.profile.normalize_emotion(marker.strip().lower())
                if normalized is not None:
                    yield "", (normalized, "llm")
            pos = match.end()

        tail = self._clean_plain(text[pos:])
        if tail:
            yield tail, None

    def _clean_plain(self, text: str) -> str:
        if self.leading:
            text = text.lstrip() if self.profile is not None else text
            self.leading = not text
        return text

    def feed(self, chunk: str) -> str:
        return "".join(text for text, _ in self.scan(chunk, final=False))

    def finish(self) -> str:
        return "".join(text for text, _ in self.scan("", final=True))


class EmotionPrefixParser(EmotionTextFilter):
    """Streaming parser emitting AgentEvent('avatar.emotion') and AgentEvent('delta') in order."""

    def observe(self, chunk: str, *, final: bool = False) -> Iterator[AgentEvent]:
        for text, cue in self.scan(chunk, final=final):
            if cue is not None:
                emo, source = cue
                yield AgentEvent(kind="avatar.emotion", metadata={"emo": emo, "source": source})
            elif text:
                yield AgentEvent(kind="delta", text=text)
