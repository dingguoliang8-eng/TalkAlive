"""Versioned EmotionProfile schema (5 core emotions + multi-variant rotation + optional thinking) and streaming [emo:*] parser."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from string import Template
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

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
        avatar_ids: set[str] = set()
        for name, action in self.emotions.items():
            for alias in [name, *action.aliases]:
                if alias in names:
                    raise ValueError(f"Duplicate emotion or alias: {alias}")
                names[alias] = name
            for variant in action.variants:
                if variant.avatar_id in avatar_ids:
                    raise ValueError(f"Duplicate avatar_id: {variant.avatar_id}")
                if variant.duration_ms <= self.policy.tail_lead_ms:
                    raise ValueError(f"Invalid tail_lead_ms window for {variant.avatar_id}")
                if variant.duration_ms * self.fps != variant.frame_count * 1000:
                    raise ValueError(f"Frame count, fps, and duration_ms disagree: {variant.avatar_id}")
                avatar_ids.add(variant.avatar_id)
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
        return [v.avatar_id for action in self.emotions.values() for v in action.variants]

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
    return Path(__file__).resolve().parent.parent / "config" / "emotions.default.json"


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
) -> str:
    tpl_path = Path(template_path) if template_path is not None else default_prompt_template_path()
    template = Template(tpl_path.read_text(encoding="utf-8"))
    return template.safe_substitute(
        emotion_guide=profile.emotion_guide,
        emotion_examples=profile.emotion_examples,
    ).strip()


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
