from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from .errors import InputError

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


class ProviderConfig(BaseModel):
    """Pluggable VideoGenProvider configuration (defaults to zero-cost local_import)."""

    kind: Literal["local_import", "http_template"] = "local_import"
    # local_import options
    import_dir: Path | None = None
    anchor_image: Path | None = None
    anchor_mode: Literal["auto", "canonical_ref", "median_composite", "explicit_anchor"] = "auto"
    anchor_ref_state: str | None = None
    video_map: dict[str, Path] = Field(default_factory=dict)
    image_map: dict[str, Path] = Field(default_factory=dict)
    use_imported_idle: bool = True
    # http_template options (community adapters for Kling / Veo / Wan / Runway / etc.)
    endpoint_url: str = ""
    api_key_env: str = "AVATAR_PACK_API_KEY"
    image_path: str = "/v1/images/generations"
    video_path: str = "/v1/videos/generations"
    image_model: str = "default-image"
    video_model: str = "default-video"
    aspect: Literal["9:16"] = "9:16"
    duration: int = 4
    headers: dict[str, str] = Field(default_factory=dict)
    extra_payload: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: int = 300


class BakeConfig(BaseModel):
    engine: Literal["musetalk", "quicktalk", "wav2lip"] = "musetalk"
    worker_root: Path = Path("backends/livetalking")
    python: str = "python3"
    host: str | None = None
    gpu: str = "0"
    install: bool = False


class ProjectSpec(BaseModel):
    schema_version: str = "1.0"
    character_id: str = "demo"
    source_photo: Path | None = None
    stage_background: Path | None = None
    output_root: Path = Path("./dist")
    frames: int = 96
    fps: int = 24
    states: list[str] = Field(default_factory=lambda: list(STATE_ORDER))
    max_attempts: int = 2
    framing: Literal["half_body", "full_body"] = "half_body"
    review: bool = False
    provider: ProviderConfig = Field(default_factory=ProviderConfig)
    bake: BakeConfig = Field(default_factory=BakeConfig)

    @field_validator("character_id")
    @classmethod
    def _valid_character_id(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,31}", value):
            raise ValueError("character_id must match ^[a-z][a-z0-9_]{1,31}$")
        return value

    @field_validator("frames")
    @classmethod
    def _valid_frames(cls, value: int) -> int:
        if value < 24 or value > 120:
            raise ValueError("frames must be between 24 and 120 at 24fps")
        return value

    @model_validator(mode="after")
    def _valid_states(self) -> "ProjectSpec":
        if self.states != STATE_ORDER:
            raise ValueError(f"states must be exactly {STATE_ORDER}")
        if self.fps != 24:
            raise ValueError("master fps must be 24")
        return self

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
    except Exception as exc:
        raise InputError(f"cannot parse spec {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise InputError("spec must be a JSON/YAML object")

    base = path.parent
    for key in ("source_photo", "stage_background", "output_root"):
        if data.get(key):
            data[key] = _resolve_relative(base, data[key])

    provider = data.get("provider")
    if isinstance(provider, dict):
        for key in ("import_dir", "anchor_image"):
            if provider.get(key):
                provider[key] = _resolve_relative(base, provider[key])
        for map_key in ("video_map", "image_map"):
            mapping = provider.get(map_key)
            if isinstance(mapping, dict):
                provider[map_key] = {
                    k: _resolve_relative(base, v) for k, v in mapping.items() if v
                }

    try:
        return ProjectSpec.model_validate(data)
    except Exception as exc:
        raise InputError(f"invalid spec: {exc}") from exc
