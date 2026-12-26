from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .dashscope_anchor import GUIDED_MODELS as DASHSCOPE_ANCHOR_MODELS, MODEL as DASHSCOPE_ANCHOR_MODEL
from .errors import InputError
from .scenes import (
    DEFAULT_ANCHOR_POSE,
    DEFAULT_SCENE_PRESET,
    SUPPORTED_ANCHOR_POSES,
    resolve_scene_ref,
    scene_state_order,
)

COMMON_SPEC_FIELD_TYPOS: dict[str, str] = {
    "output_dir": "output_root",
    "avatar_id": "character_id",
    "profile": "gflow_profile",
}


STATE_ORDER = [
    "idle",
    "welcome",
    "thinking",
    "explain_base",
    "explain_left",
    "explain_right",
    "explain",
    "happy",
    "nod",
]

ACTION_STATES = [s for s in STATE_ORDER if s != "idle"]

AVATAR_STYLES = ("realistic", "stylized_3d")
LIP_MODES = ("auto", "closed_lips", "animated_talk")
SILENT_STATES = frozenset({"idle", "thinking"})
SPEAKING_STATES = frozenset(s for s in STATE_ORDER if s not in SILENT_STATES)

SPLICE_SEQUENCE = [
    "idle",
    "welcome",
    "idle",
    "thinking",
    "idle",
    "explain_base",
    "explain_left",
    "explain_right",
    "explain",
    "happy",
    "nod",
    "idle",
]

SUPPORTED_ENGINES = ("musetalk", "quicktalk", "wav2lip")

BACKGROUND_PRESETS = ("hologram_pure_black", "hologram_dark", "studio_light", "studio_white", "green_screen")
DEFAULT_BACKGROUND_PRESET = "hologram_pure_black"

SUPPORTED_MINIMAX_MODELS = (
    "MiniMax-H3",
    "MiniMax-H3-Highspeed",
    "MiniMax-H3-Lite",
)

SUPPORTED_DASHSCOPE_IMAGE_MODELS = (
    "wan2.7-image-pro",
    "qwen-image-3.0-pro",
    "qwen-image-2.0-pro",
    "wan2.6-image",
)

REMOVED_DASHSCOPE_IMAGE_MODELS = ("qwen-image-edit-plus",)

SUPPORTED_DASHSCOPE_VIDEO_MODELS = (
    "wan2.7-i2v",
    "wan3.0-video-prime",
    "wan3.0-video",
    "wan2.2-kf2v-flash",
)

DASHSCOPE_FIXED_5S_MODELS = ("wan2.2-kf2v-flash",)

SUPPORTED_GEMINI_IMAGE_MODELS = (
    "gemini-nano-banana-3",
    "gemini-3-pro-image",
    "gemini-3.1-flash-image",
)

CLOUD_REVIEW_DEFAULT_KINDS = frozenset(
    {"aliyun_dashscope", "google_gemini", "google_gflow", "minimax_h3", "muse2api"}
)

SYNTH_IDLE_FALLBACK_WARNING = (
    "Using synth_idle_fallback (2D static zoom/breathing). "
    "2D 静态缩放待机易显僵硬，生产/展示强烈建议用视频模型生成真实自然眨眼呼吸 idle 片"
    "（如 raw/<character_id>_idle.mp4 或 raw/idle.mp4）。"
)


def validate_character_id(value: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,31}", value):
        raise ValueError("character_id must match ^[a-z][a-z0-9_]{1,31}$")
    return value


def validate_state_subset(states: list[str], *, allowed_states: list[str] | None = None) -> None:
    allowed = allowed_states if allowed_states is not None else STATE_ORDER
    if not states or any(state not in allowed for state in states) or len(set(states)) != len(states):
        raise ValueError(f"states must be a non-empty list of distinct states from {allowed}")


def compute_adapter_frames(
    master_frames: int,
    *,
    master_fps: int | float = 24,
    target_fps: int | float = 25,
) -> int:
    """Compute integer target-fps adapter frame count matching master clip duration.

    Examples at 24fps -> 25fps:
      - 96 frames (4.00s) -> 100 frames (4.00s)
      - 73 frames (3.04s, Wan VACE 4n+1) -> 76 frames (3.04s)
      - 24 frames (1.00s) -> 25 frames (1.00s)
    """
    if master_frames < 2 or master_fps <= 0 or target_fps <= 0:
        raise ValueError(
            f"invalid frame/fps conversion: master_frames={master_frames}, "
            f"master_fps={master_fps}, target_fps={target_fps}"
        )
    return max(2, int(round(master_frames * target_fps / master_fps)))


def is_vace_frame_count(frames: int) -> bool:
    """Return True if frame count satisfies Wan VACE 3D Causal VAE 4n+1 alignment."""
    return frames >= 5 and (frames - 1) % 4 == 0


class ProviderConfig(BaseModel):
    """Pluggable VideoGenProvider configuration (defaults to zero-cost local_import)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[
        "local_import",
        "http_template",
        "minimax_h3",
        "aliyun_dashscope",
        "google_gemini",
        "google_gflow",
        "muse2api",
    ] = "local_import"
    # local_import options
    import_dir: Path | None = None
    anchor_image: Path | None = None
    video_map: dict[str, Path] = Field(default_factory=dict)
    image_map: dict[str, Path] = Field(default_factory=dict)
    use_imported_idle: bool = True
    # http_template / cloud shared options
    endpoint_url: str = ""
    base_url: str | None = None
    workspace_id: str | None = None
    api_key_env: str | None = None
    image_path: str = "/v1/images/generations"
    video_path: str = "/v1/videos/generations"
    image_model: str = "default-image"
    video_model: str | None = None
    aspect: Literal["9:16"] = "9:16"
    duration: int = 4
    headers: dict[str, str] = Field(default_factory=dict)
    extra_payload: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: int = 300
    # minimax_h3 / dashscope / gemini shared options
    region: Literal["intl", "cn"] = "intl"
    resolution: str = "768P"
    poll_interval_seconds: float = 5.0
    reference_mode: Literal["first_last_frame", "reference_image"] = "first_last_frame"
    reference_images: list[str] = Field(default_factory=list)
    reference_video: str | None = None
    reference_audio: str | None = None
    prompt_optimizer: bool | None = None
    prompt_extend: bool = False
    generate_audio: bool = False
    negative_prompt: str | None = None
    # google_gemini specific options
    backend: Literal["ai_studio", "vertex_adc", "vertex_express"] | None = None
    vertex_project: str | None = None
    vertex_location: str = "global"
    image_size: str = "2K"
    # google_gflow specific options (all injected via YAML or env; zero hardcoded secrets)
    gflow_bin: str = "gflow"
    gflow_profile: str | None = None
    gflow_project: str | None = None
    max_credits: int | None = None
    # optional cost overrides for --max-cost-usd budget gate
    estimated_cost_usd_per_image: float | None = None
    estimated_cost_usd_per_video: float | None = None
    # muse2api: explicit opt-in for http / loopback / private gateways (env MUSE2API_ALLOW_LOCAL=1 also works)
    allow_local: bool = False

    @model_validator(mode="after")
    def _apply_provider_defaults(self) -> "ProviderConfig":
        fields = self.model_fields_set
        if self.kind == "minimax_h3":
            if not self.api_key_env:
                self.api_key_env = "MINIMAX_API_KEY"
            if not self.video_model:
                self.video_model = "MiniMax-H3"
            if self.video_model not in SUPPORTED_MINIMAX_MODELS:
                raise ValueError(
                    f"unsupported minimax_h3 video_model, choose from {SUPPORTED_MINIMAX_MODELS}"
                )
        elif self.kind == "aliyun_dashscope":
            if "region" not in fields:
                self.region = "cn"
            if not self.api_key_env:
                self.api_key_env = "DASHSCOPE_API_KEY"
            if "image_model" not in fields or not self.image_model or self.image_model == "default-image":
                self.image_model = "wan2.7-image-pro"
            if self.image_model in REMOVED_DASHSCOPE_IMAGE_MODELS:
                raise ValueError(
                    f"aliyun_dashscope image_model {self.image_model!r} is deprecated/removed; "
                    f"choose from {SUPPORTED_DASHSCOPE_IMAGE_MODELS}"
                )
            if self.image_model not in SUPPORTED_DASHSCOPE_IMAGE_MODELS:
                raise ValueError(
                    f"unsupported aliyun_dashscope image_model, choose from {SUPPORTED_DASHSCOPE_IMAGE_MODELS}"
                )
            if not self.video_model:
                self.video_model = "wan2.7-i2v"
            if self.video_model not in SUPPORTED_DASHSCOPE_VIDEO_MODELS:
                raise ValueError(
                    f"unsupported aliyun_dashscope video_model, choose from {SUPPORTED_DASHSCOPE_VIDEO_MODELS}"
                )
            if "resolution" not in fields:
                # Default to 720p native ceiling for google_gflow (1080p upscaling frequently times out).
                self.resolution = "720p"
            if self.video_model in DASHSCOPE_FIXED_5S_MODELS:
                self.duration = 5
            elif "duration" not in fields:
                self.duration = 4
        elif self.kind == "google_gemini":
            if not self.api_key_env:
                self.api_key_env = "GEMINI_API_KEY"
            if "image_model" not in fields or not self.image_model or self.image_model == "default-image":
                self.image_model = "gemini-nano-banana-3"
            if self.image_model not in SUPPORTED_GEMINI_IMAGE_MODELS:
                raise ValueError(
                    f"unsupported google_gemini image_model, choose from {SUPPORTED_GEMINI_IMAGE_MODELS}"
                )
            if not self.video_model:
                self.video_model = "gemini-omni-1.2-flash"
            if "resolution" not in fields:
                # Default to 720p native ceiling for google_gflow (1080p upscaling frequently times out).
                self.resolution = "720p"
            if "duration" not in fields:
                self.duration = 4
        elif self.kind == "google_gflow":
            if "image_model" not in fields or not self.image_model or self.image_model == "default-image":
                self.image_model = "nano2"
            if not self.video_model:
                self.video_model = "omni-1.2-flash"
            if "resolution" not in fields:
                # Default to 720p native ceiling for google_gflow (1080p upscaling frequently times out).
                self.resolution = "720p"
            if "duration" not in fields:
                self.duration = 4
        elif self.kind == "muse2api":
            if not self.api_key_env:
                self.api_key_env = "MUSE2API_API_KEY"
            if "image_model" not in fields or not self.image_model or self.image_model == "default-image":
                self.image_model = "muse-image"
        else:
            if not self.api_key_env:
                self.api_key_env = "AVATAR_PACK_API_KEY"
            if not self.video_model:
                self.video_model = "default-video"
        return self


class BakeConfig(BaseModel):
    engine: Literal["musetalk", "quicktalk", "wav2lip"] = "musetalk"
    worker_root: Path = Path("backends/livetalking")
    python: str = "python3"
    host: str | None = None
    gpu: str = "0"
    install: bool = False


class ProjectSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    character_id: str = "demo"
    display_name: str | None = None
    preset: Literal[
        "aliyun_dashscope",
        "google_gemini",
        "google_gflow",
        "minimax_h3",
        "muse2api",
        "local_import",
    ] | None = None
    agent_goal: Literal["anchor", "sample", "pack"] | None = None
    anchor_mode: Literal["auto", "upload", "generate", "cast"] = "auto"
    casting_archetype: Literal["showroom_female", "showroom_male", "livestream_female", "stylized_3d_adult"] | None = None
    casting_pose: str | None = None
    casting_pose_description: str | None = None
    casting_subject: str | None = None
    casting_background: str | None = None
    casting_framing_ratios: tuple[float, float, float] | None = None
    seam_lock_frames: int = Field(default=3, ge=0, le=30)
    scene_preset: str = DEFAULT_SCENE_PRESET
    anchor_pose: Literal["natural_hands", "folded_hands"] = DEFAULT_ANCHOR_POSE
    use_standard_template: bool = True
    use_relight_backdrop: bool | None = None
    portrait_finish: Literal["natural", "showroom"] = "natural"
    source_photo: Path | None = None
    background_image: Path | None = None
    stage_background: Path | None = None
    output_root: Path = Path("./dist")
    width: int = 1080
    height: int = 1920
    frames: int | None = 96
    fps: int | float | None = 24
    adapter_frames: int | None = None
    states: list[str] = Field(default_factory=lambda: list(STATE_ORDER))
    max_attempts: int = 2
    avatar_style: Literal["realistic", "stylized_3d"] = "realistic"
    lip_mode: Literal["auto", "closed_lips", "animated_talk"] = "auto"
    framing: Literal["half_body", "three_quarter", "full_body"] = "half_body"
    background_preset: Literal[
        "hologram_pure_black",
        "hologram_dark",
        "studio_light",
        "studio_white",
        "custom_background",
        "green_screen",
    ] = "hologram_pure_black"
    review: bool = False
    max_cost_usd: float | None = None
    provider: ProviderConfig = Field(default_factory=ProviderConfig)
    image_provider: ProviderConfig | None = None
    video_provider: ProviderConfig | None = None
    bake: BakeConfig = Field(default_factory=BakeConfig)

    @model_validator(mode="before")
    @classmethod
    def _apply_preset_before(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out = dict(data)
        preset = out.get("preset")
        if preset:
            provider = out.get("provider")
            if provider is None:
                out["provider"] = {"kind": preset}
            elif isinstance(provider, dict) and not provider.get("kind"):
                out["provider"] = {"kind": preset, **provider}
            if "review" not in out and preset in CLOUD_REVIEW_DEFAULT_KINDS:
                out["review"] = True
        return out

    @field_validator("character_id")
    @classmethod
    def _valid_character_id(cls, value: str) -> str:
        return validate_character_id(value)

    @field_validator("scene_preset")
    @classmethod
    def _valid_scene_preset(cls, value: str) -> str:
        cleaned = str(value or "").strip()
        if not cleaned:
            raise ValueError("scene_preset must be a scene id or a scene-pack directory")
        # Built-in / user-dir id, or a scene-pack directory path (validated and bound to its id).
        return resolve_scene_ref(cleaned, must_exist=False)

    @field_validator("width", "height")
    @classmethod
    def _valid_dimension(cls, value: int) -> int:
        if value < 128 or value > 4320 or value % 2 != 0:
            raise ValueError("width and height must be even integers between 128 and 4320")
        return value

    @field_validator("frames", "fps", "adapter_frames", mode="before")
    @classmethod
    def _reject_bool_timing_fields(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("boolean values are not allowed; expected a numeric value")
        return value

    @field_validator("frames")
    @classmethod
    def _valid_frames(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or value < 2:
            raise ValueError("frames must be an integer >= 2 (or null for native/variable length)")
        return value

    @field_validator("fps")
    @classmethod
    def _valid_fps(cls, value: int | float | None) -> int | float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not math.isfinite(float(value)) or float(value) <= 0:
            raise ValueError("fps must be a positive number (or null for native fps)")
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value

    @field_validator("adapter_frames")
    @classmethod
    def _valid_adapter_frames(cls, value: int | None) -> int | None:
        if value is not None and (isinstance(value, bool) or value < 2):
            raise ValueError("adapter_frames must be an integer >= 2")
        return value

    @model_validator(mode="after")
    def _agent_brief(self) -> "ProjectSpec":
        if self.agent_goal is None:
            return self
        if not self.review or self.anchor_mode == "auto" or "framing" not in self.model_fields_set:
            raise ValueError("agent_goal requires review=true, explicit anchor_mode (upload/generate) and framing")
        if self.uses_dashscope_anchor and self.resolved_anchor_mode == "generate":
            if self.avatar_style != "stylized_3d" and "portrait_finish" not in self.model_fields_set:
                raise ValueError("Choose portrait_finish=natural or showroom for the DashScope brief")
            if self.width * 16 != self.height * 9 or self.width > 1530:
                raise ValueError("DashScope working size must be 9:16 and no larger than 1530x2720")
        has_preset = "background_preset" in self.model_fields_set
        has_image = self.resolved_background_image is not None
        anchor = self.effective_image_provider_config.anchor_image or self.provider.anchor_image
        if self.anchor_mode == "upload":
            if not (anchor or self.source_photo):
                raise ValueError("upload requires an anchor image")
            if has_preset or has_image or self.portrait_finish != "natural":
                raise ValueError("upload keeps the original background and finish. Use generate to change them")
        elif self.anchor_mode == "cast":
            if anchor:
                raise ValueError("cast creates a new character from prompt and cannot be combined with provider.anchor_image")
            if has_image:
                raise ValueError("cast uses background_preset/casting_background rather than a custom background_image")
            if not has_preset and not self.casting_background:
                raise ValueError("choose background_preset or casting_background for cast mode")
        else:
            if not self.source_photo or anchor:
                raise ValueError("generate requires source_photo and no existing provider.anchor_image")
            if has_preset == has_image:
                raise ValueError("choose one background_preset or background_image for generation")
        return self

    @model_validator(mode="after")
    def _valid_states(self) -> "ProjectSpec":
        try:
            expected_states = scene_state_order(self.scene_preset)
        except InputError:
            expected_states = list(STATE_ORDER)
        if "states" not in self.model_fields_set:
            self.states = list(expected_states)
        elif self.states != expected_states:
            raise ValueError(f"states must be exactly {expected_states}")
        eff_video = self.video_provider or self.provider
        if self.avatar_style == "stylized_3d":
            if "fps" not in self.model_fields_set:
                self.fps = 30
            if "frames" not in self.model_fields_set:
                if self.fps is None:
                    self.frames = None
                else:
                    dur = max(1, int(eff_video.duration or 4))
                    self.frames = max(2, int(round(dur * float(self.fps))))
        else:
            if "frames" not in self.model_fields_set:
                if self.fps is None:
                    self.frames = None
                elif (
                    eff_video.kind == "aliyun_dashscope"
                    and eff_video.video_model in DASHSCOPE_FIXED_5S_MODELS
                ):
                    # Auto-link fixed 5s models (e.g. wan2.2-kf2v-flash) so normalization
                    # does not truncate the return-to-anchor tail.
                    self.frames = max(2, int(round(5 * float(self.fps))))
                elif "fps" in self.model_fields_set and float(self.fps) != 24.0:
                    dur = max(1, int(eff_video.duration or 4))
                    self.frames = max(2, int(round(dur * float(self.fps))))
        return self

    @property
    def effective_lip_mode(self) -> Literal["closed_lips", "animated_talk"]:
        if self.lip_mode == "auto":
            return "animated_talk" if self.avatar_style == "stylized_3d" else "closed_lips"
        return self.lip_mode

    @property
    def lip_sync_required(self) -> bool:
        return self.avatar_style == "realistic" or self.effective_lip_mode == "closed_lips"

    @property
    def uses_dashscope_anchor(self) -> bool:
        cfg = self.effective_image_provider_config
        return bool(self.agent_goal and self.resolved_anchor_mode == "generate"
                    and cfg.kind == "aliyun_dashscope" and cfg.image_model in DASHSCOPE_ANCHOR_MODELS)

    @property
    def uses_standard_template_anchor(self) -> bool:
        return bool(
            self.resolved_anchor_mode == "generate"
            and self.avatar_style != "stylized_3d"
            and self.framing in {"full_body", "three_quarter", "half_body"}
            and self.use_standard_template
        )

    @property
    def effective_image_provider_config(self) -> ProviderConfig:
        return self.image_provider if self.image_provider is not None else self.provider

    @property
    def effective_video_provider_config(self) -> ProviderConfig:
        return self.video_provider if self.video_provider is not None else self.provider

    @property
    def resolved_background_image(self) -> Path | None:
        return self.background_image if self.background_image is not None else self.stage_background

    @property
    def effective_background_preset(self) -> str:
        return "custom_background" if self.resolved_background_image is not None else self.background_preset

    @field_validator("casting_framing_ratios")
    @classmethod
    def _valid_casting_ratios(cls, value: tuple[float, float, float] | None) -> tuple[float, float, float] | None:
        if value is None:
            return None
        if len(value) != 3 or any(r < 0 for r in value) or value[1] <= 0.1 or abs(sum(value) - 1.0) > 0.02:
            raise ValueError("casting_framing_ratios must be (headroom, fill, footroom) non-negative values summing to 1.0")
        return value

    @property
    def resolved_anchor_mode(self) -> Literal["upload", "generate", "cast"]:
        if self.anchor_mode == "upload":
            return "upload"
        if self.anchor_mode == "generate":
            return "generate"
        if self.anchor_mode == "cast":
            return "cast"
        return "upload" if self.provider.anchor_image is not None else "generate"

    @property
    def resolved_adapter_frames(self) -> int | None:
        if self.adapter_frames is not None:
            return self.adapter_frames
        if self.frames is None or self.fps is None:
            return None
        return compute_adapter_frames(self.frames, master_fps=self.fps, target_fps=25)

    @property
    def pack_dir(self) -> Path:
        return self.output_root / f"{self.character_id}_v1"


def _resolve_relative(base: Path, raw_value: Any) -> Any:
    if not raw_value:
        return raw_value
    p = Path(str(raw_value)).expanduser()
    if p.is_absolute():
        return str(p)
    return str((base / p).resolve())


def _resolve_relative_or_url(base: Path, raw_value: Any) -> Any:
    if not raw_value:
        return raw_value
    s = str(raw_value).strip()
    if s.startswith(("http://", "https://", "data:", "mm_file://")):
        return s
    return _resolve_relative(base, s)


def load_spec(path: str | Path) -> ProjectSpec:
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise InputError(f"spec not found: {path}")
    raw = path.read_text(encoding="utf-8")
    try:
        if path.suffix.lower() in {".yaml", ".yml"}:
            data = yaml.safe_load(raw)
        else:
            data = json.loads(raw)
    except (yaml.YAMLError, json.JSONDecodeError):
        raise InputError(f"cannot parse spec {path} as JSON/YAML") from None
    if not isinstance(data, dict):
        raise InputError("spec must be a JSON/YAML object")

    base = path.parent
    for key in ("source_photo", "background_image", "stage_background", "output_root"):
        if data.get(key):
            data[key] = _resolve_relative(base, data[key])
    scene_ref = data.get("scene_preset")
    if isinstance(scene_ref, str) and scene_ref.strip() and ("/" in scene_ref or scene_ref.startswith(("~", "."))):
        data["scene_preset"] = _resolve_relative(base, scene_ref.strip())

    for provider_key in ("provider", "image_provider", "video_provider"):
        provider = data.get(provider_key)
        if isinstance(provider, dict):
            for key in ("import_dir", "anchor_image"):
                if provider.get(key):
                    provider[key] = _resolve_relative(base, provider[key])
            for key in ("reference_video", "reference_audio"):
                if provider.get(key):
                    provider[key] = _resolve_relative_or_url(base, provider[key])
            ref_imgs = provider.get("reference_images")
            if isinstance(ref_imgs, list):
                provider["reference_images"] = [
                    _resolve_relative_or_url(base, item) for item in ref_imgs if item
                ]
            for map_key in ("video_map", "image_map"):
                mapping = provider.get(map_key)
                if isinstance(mapping, dict):
                    provider[map_key] = {
                        k: _resolve_relative(base, v) for k, v in mapping.items() if v
                    }

    try:
        return ProjectSpec.model_validate(data)
    except ValidationError as exc:
        messages: list[str] = []
        for error in exc.errors(include_input=False, include_context=False, include_url=False):
            loc = error["loc"]
            loc_str = ".".join(map(str, loc)) or "spec"
            msg = error["msg"]
            if error.get("type") == "extra_forbidden" and loc:
                bad_key = str(loc[-1])
                suggestion = COMMON_SPEC_FIELD_TYPOS.get(bad_key)
                if suggestion:
                    msg = f"{msg} (did you mean '{suggestion}'?)"
            messages.append(f"{loc_str}: {msg}")
        raise InputError("invalid spec: " + " | ".join(messages)) from None
