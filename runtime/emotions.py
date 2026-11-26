"""Versioned 9-state EmotionProfile schema and streaming [emo:*] tag parser/filter."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from string import Template
from typing import Annotated, Literal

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
    "idle": [("保持平静待机。", "好的，我现在保持自然平静。")],
    "welcome": [("你好，打个招呼吧。", "你好！欢迎体验 TalkAlive。")],
    "thinking": [("帮我仔细想想这个问题。", "好的，让我想一想。")],
    "explain_base": [("简单介绍一下架构。", "这套架构把六个核心模块做成了可插拔插槽。")],
    "explain_left": [("左边这部分有什么用？", "左侧展示的是实时数字人渲染和情绪状态。")],
    "explain_right": [("右边又包含哪些内容？", "右侧提供实时字幕、工具调用记录和对话交互。")],
    "explain": [("核心亮点是什么？", "最核心的亮点是流式情绪编排与帧锚点无缝切态。")],
    "happy": [("做个开心的表情！", "好呀，很高兴见到你！")],
    "nod": [("明白了吗？", "明白了，我这就照办。")],
}


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Variant(_StrictModel):
    avatar_id: AvatarId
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
    variants: Annotated[list[Variant], Field(min_length=1)]
    min_text_chars: MinTextChars = 0
    short_text_fallback: EmotionId | None = None
    cooldown_ms: Millis = 0
    rotation_emotions: list[EmotionId] = Field(default_factory=list)


class MotionPolicy(_StrictModel):
    tail_lead_ms: Annotated[int, Field(gt=0, le=120000)]
    tail_return_delay_ms: Millis
    watchdog_buffer_ms: Annotated[int, Field(gt=0, le=10000)]
    idle_retry_ms: Annotated[list[Annotated[int, Field(gt=0, le=2000)]], Field(max_length=2)]
    min_hold_ms: Millis
    min_switch_interval_ms: Millis
    same_emo_cooldown_ms: Millis
    thinking_trigger_ms: Millis = 450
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
    resting_poses: list[EmotionId] = Field(default_factory=lambda: ["idle", "nod", "thinking", "explain_base"])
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
        for name in self.emotions:
            for req, resp in _BUILTIN_EXAMPLES.get(name, []):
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
