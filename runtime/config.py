"""Configuration loading with YAML defaults and environment variable overrides."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

_ENV_EXPR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-(.*?))?\}")


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV_EXPR.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), value)
    if isinstance(value, list):
        return [_expand_env(item) for item in value]
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    return value


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class ServerConfig(BaseModel):
    host: str = "0.0.0.0"
    port: int = 8000
    cors_origins: list[str] = Field(default_factory=lambda: ["*"])
    default_avatar: str = "female"


class EmotionsConfig(BaseModel):
    profile_path: str = "config/emotions.default.json"
    profile_name: str = "demo_9state"
    prompt_template: str = "runtime/prompts/emotion.tmpl"


class OpenAIWhisperConfig(BaseModel):
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = "whisper-1"
    language: str = "zh"


class SenseVoiceLocalConfig(BaseModel):
    url: str = "http://127.0.0.1:50000/api/v1/asr"
    lang: str = "auto"


class ASRConfig(BaseModel):
    enabled: bool = False
    provider: str = "off"
    openai_whisper: OpenAIWhisperConfig = Field(default_factory=OpenAIWhisperConfig)
    sensevoice_local: SenseVoiceLocalConfig = Field(default_factory=SenseVoiceLocalConfig)


class OpenAICompatLLMConfig(BaseModel):
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = "gpt-4o-mini"
    temperature: float = 0.7
    timeout_s: float = 30.0
    system_prompt: str = (
        "你是 TalkAlive 实时数字人助手，回答简洁自然、富有口语感。"
        "默认使用中文回复；当用户使用英文提问时，请自然地用英文回复。"
    )


class LLMConfig(BaseModel):
    provider: str = "openai_compat"
    openai_compat: OpenAICompatLLMConfig = Field(default_factory=OpenAICompatLLMConfig)


class EdgeTTSConfig(BaseModel):
    voice: str = "zh-CN-XiaoxiaoNeural"
    rate: str = "+0%"


class OpenAITTSConfig(BaseModel):
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = "tts-1"
    voice: str = "alloy"


class F5TTSConfig(BaseModel):
    base_url: str = ""
    api_key_env: str = ""
    model: str = "F5-TTS"
    ref_audio_path: str = ""
    ref_audio_root: str = ""
    ref_text: str = ""
    speaker: str = ""
    speed: float = 1.0
    timeout_s: float = 30.0
    allowed_hosts: list[str] = Field(default_factory=list)
    allow_private_hosts: bool = False
    max_ref_audio_bytes: int = 10 * 1024 * 1024
    endpoint_path: str = "/v1/tts"


class Qwen3TTSConfig(BaseModel):
    base_url: str = ""
    api_key_env: str = ""
    model: str = "qwen3-tts"
    ref_audio_path: str = ""
    ref_audio_root: str = ""
    ref_text: str = ""
    speaker: str = ""
    speed: float = 1.0
    language: str = "auto"
    instruct: str = ""
    timeout_s: float = 30.0
    allowed_hosts: list[str] = Field(default_factory=list)
    allow_private_hosts: bool = False
    max_ref_audio_bytes: int = 10 * 1024 * 1024
    endpoint_path: str = "/v1/audio/speech"


class TTSConfig(BaseModel):
    enabled: bool = True
    provider: str = "edge_tts"
    edge_tts: EdgeTTSConfig = Field(default_factory=EdgeTTSConfig)
    openai_tts: OpenAITTSConfig = Field(default_factory=OpenAITTSConfig)
    f5_tts: F5TTSConfig = Field(default_factory=F5TTSConfig)
    qwen3_tts: Qwen3TTSConfig = Field(default_factory=Qwen3TTSConfig)


class LiveTalkingClientConfig(BaseModel):
    base_url: str = "http://127.0.0.1:8010"
    pcm_v1_enabled: bool = True
    ice_servers: list[dict[str, Any]] = Field(
        default_factory=lambda: [{"urls": ["stun:stun.l.google.com:19302"]}]
    )


class LipSyncConfig(BaseModel):
    backend: str = "mock"
    livetalking: LiveTalkingClientConfig = Field(default_factory=LiveTalkingClientConfig)


class LocalDocsConfig(BaseModel):
    docs_dir: str = "examples/knowledge"
    top_k: int = 3


class KnowledgeConfig(BaseModel):
    enabled: bool = True
    provider: str = "local_docs"
    local_docs: LocalDocsConfig = Field(default_factory=LocalDocsConfig)


class TimeToolConfig(BaseModel):
    enabled: bool = True
    timezone: str = "Asia/Shanghai"


class WebhookToolConfig(BaseModel):
    enabled: bool = False
    allowed_hosts: list[str] = Field(default_factory=list)
    timeout_s: float = 8.0


class BuiltinToolsConfig(BaseModel):
    get_current_time: TimeToolConfig = Field(default_factory=TimeToolConfig)
    http_webhook: WebhookToolConfig = Field(default_factory=WebhookToolConfig)


class ToolsConfig(BaseModel):
    enabled: bool = True
    thinking_trigger_ms: int = 0
    builtins: BuiltinToolsConfig = Field(default_factory=BuiltinToolsConfig)


class AdminConfig(BaseModel):
    auth_mode: str = "on"
    db_path: str = "data/talkalive.db"
    session_ttl_days: int = 7
    device_offline_seconds: int = 90
    cookie_secure: bool = False


class TalkAliveConfig(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    admin: AdminConfig = Field(default_factory=AdminConfig)
    emotions: EmotionsConfig = Field(default_factory=EmotionsConfig)
    asr: ASRConfig = Field(default_factory=ASRConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    tts: TTSConfig = Field(default_factory=TTSConfig)
    lipsync: LipSyncConfig = Field(default_factory=LipSyncConfig)
    knowledge: KnowledgeConfig = Field(default_factory=KnowledgeConfig)
    tools: ToolsConfig = Field(default_factory=ToolsConfig)

    @property
    def active_asr_provider(self) -> str:
        return self.asr.provider if self.asr.enabled else "off"

    @property
    def active_tts_provider(self) -> str:
        return self.tts.provider if self.tts.enabled else "off"

    @property
    def active_knowledge_provider(self) -> str:
        return self.knowledge.provider if self.knowledge.enabled else "off"

    @property
    def active_lipsync_provider(self) -> str:
        return "mock" if self.lipsync.backend == "mock" else "livetalking"


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def resolve_repo_path(relative_or_abs: str | Path) -> Path:
    p = Path(relative_or_abs)
    return p if p.is_absolute() else (repo_root() / p)


def load_config(path: str | Path | None = None) -> TalkAliveConfig:
    env_path = os.environ.get("TALKALIVE_CONFIG")
    cfg_path = Path(path or env_path or (repo_root() / "config" / "talkalive.example.yaml"))
    raw: dict[str, Any] = {}
    if cfg_path.is_file():
        loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict):
            raw = _expand_env(loaded)

    cfg = TalkAliveConfig.model_validate(raw)

    # Explicit environment overrides for 60s quickstart and container profiles
    if "ASR_PROVIDER" in os.environ:
        cfg.asr.provider = os.environ["ASR_PROVIDER"].strip()
        cfg.asr.enabled = cfg.asr.provider != "off"
    if "ASR_ENABLED" in os.environ:
        cfg.asr.enabled = _env_bool("ASR_ENABLED", cfg.asr.enabled)
    if "SENSEVOICE_URL" in os.environ and os.environ["SENSEVOICE_URL"].strip():
        cfg.asr.sensevoice_local.url = os.environ["SENSEVOICE_URL"].strip()
    if "SENSEVOICE_LANG" in os.environ and os.environ["SENSEVOICE_LANG"].strip():
        cfg.asr.sensevoice_local.lang = os.environ["SENSEVOICE_LANG"].strip()

    if "TTS_PROVIDER" in os.environ:
        cfg.tts.provider = os.environ["TTS_PROVIDER"].strip()
        cfg.tts.enabled = cfg.tts.provider != "off"
    if "TTS_ENABLED" in os.environ:
        cfg.tts.enabled = _env_bool("TTS_ENABLED", cfg.tts.enabled)
    if "EDGE_TTS_VOICE" in os.environ and os.environ["EDGE_TTS_VOICE"].strip():
        cfg.tts.edge_tts.voice = os.environ["EDGE_TTS_VOICE"].strip()

    if "F5_TTS_BASE_URL" in os.environ:
        cfg.tts.f5_tts.base_url = os.environ["F5_TTS_BASE_URL"].strip()
    if "F5_TTS_API_KEY_ENV" in os.environ:
        cfg.tts.f5_tts.api_key_env = os.environ["F5_TTS_API_KEY_ENV"].strip()
    if "F5_TTS_MODEL" in os.environ and os.environ["F5_TTS_MODEL"].strip():
        cfg.tts.f5_tts.model = os.environ["F5_TTS_MODEL"].strip()
    if "F5_TTS_REF_AUDIO_PATH" in os.environ:
        cfg.tts.f5_tts.ref_audio_path = os.environ["F5_TTS_REF_AUDIO_PATH"].strip()
    if "F5_TTS_REF_AUDIO_ROOT" in os.environ:
        cfg.tts.f5_tts.ref_audio_root = os.environ["F5_TTS_REF_AUDIO_ROOT"].strip()
    if "F5_TTS_REF_TEXT" in os.environ:
        cfg.tts.f5_tts.ref_text = os.environ["F5_TTS_REF_TEXT"].strip()
    if "F5_TTS_SPEAKER" in os.environ:
        cfg.tts.f5_tts.speaker = os.environ["F5_TTS_SPEAKER"].strip()
    if "F5_TTS_ALLOW_PRIVATE_HOSTS" in os.environ:
        cfg.tts.f5_tts.allow_private_hosts = _env_bool(
            "F5_TTS_ALLOW_PRIVATE_HOSTS", cfg.tts.f5_tts.allow_private_hosts
        )

    if "QWEN3_TTS_BASE_URL" in os.environ:
        cfg.tts.qwen3_tts.base_url = os.environ["QWEN3_TTS_BASE_URL"].strip()
    if "QWEN3_TTS_API_KEY_ENV" in os.environ:
        cfg.tts.qwen3_tts.api_key_env = os.environ["QWEN3_TTS_API_KEY_ENV"].strip()
    if "QWEN3_TTS_MODEL" in os.environ and os.environ["QWEN3_TTS_MODEL"].strip():
        cfg.tts.qwen3_tts.model = os.environ["QWEN3_TTS_MODEL"].strip()
    if "QWEN3_TTS_REF_AUDIO_PATH" in os.environ:
        cfg.tts.qwen3_tts.ref_audio_path = os.environ["QWEN3_TTS_REF_AUDIO_PATH"].strip()
    if "QWEN3_TTS_REF_AUDIO_ROOT" in os.environ:
        cfg.tts.qwen3_tts.ref_audio_root = os.environ["QWEN3_TTS_REF_AUDIO_ROOT"].strip()
    if "QWEN3_TTS_REF_TEXT" in os.environ:
        cfg.tts.qwen3_tts.ref_text = os.environ["QWEN3_TTS_REF_TEXT"].strip()
    if "QWEN3_TTS_SPEAKER" in os.environ:
        cfg.tts.qwen3_tts.speaker = os.environ["QWEN3_TTS_SPEAKER"].strip()
    if "QWEN3_TTS_ALLOW_PRIVATE_HOSTS" in os.environ:
        cfg.tts.qwen3_tts.allow_private_hosts = _env_bool(
            "QWEN3_TTS_ALLOW_PRIVATE_HOSTS", cfg.tts.qwen3_tts.allow_private_hosts
        )

    if "LIPSYNC_BACKEND" in os.environ:
        cfg.lipsync.backend = os.environ["LIPSYNC_BACKEND"].strip()
    if "DEMO_AVATAR" in os.environ and os.environ["DEMO_AVATAR"].strip():
        cfg.server.default_avatar = os.environ["DEMO_AVATAR"].strip()
    if "LIVETALKING_URL" in os.environ:
        cfg.lipsync.livetalking.base_url = os.environ["LIVETALKING_URL"].strip()

    if "KNOWLEDGE_ENABLED" in os.environ:
        cfg.knowledge.enabled = _env_bool("KNOWLEDGE_ENABLED", cfg.knowledge.enabled)
    if "TOOLS_ENABLED" in os.environ:
        cfg.tools.enabled = _env_bool("TOOLS_ENABLED", cfg.tools.enabled)

    if "OPENAI_API_KEY" in os.environ:
        key = os.environ["OPENAI_API_KEY"].strip()
        cfg.llm.openai_compat.api_key = key
        cfg.asr.openai_whisper.api_key = key
        cfg.tts.openai_tts.api_key = key
    if "OPENAI_BASE_URL" in os.environ:
        url = os.environ["OPENAI_BASE_URL"].strip()
        cfg.llm.openai_compat.base_url = url
        cfg.asr.openai_whisper.base_url = url
        cfg.tts.openai_tts.base_url = url
    if "OPENAI_MODEL" in os.environ:
        cfg.llm.openai_compat.model = os.environ["OPENAI_MODEL"].strip()

    if "TALKALIVE_HOST" in os.environ and os.environ["TALKALIVE_HOST"].strip():
        cfg.server.host = os.environ["TALKALIVE_HOST"].strip()
    if "TALKALIVE_PORT" in os.environ and os.environ["TALKALIVE_PORT"].strip():
        try:
            cfg.server.port = int(os.environ["TALKALIVE_PORT"].strip())
        except ValueError:
            pass
    if "TALKALIVE_ADMIN_AUTH" in os.environ:
        raw_auth = os.environ["TALKALIVE_ADMIN_AUTH"].strip().lower()
        cfg.admin.auth_mode = "off" if raw_auth in {"off", "0", "false", "no", "disabled"} else "on"
    if "TALKALIVE_DB_PATH" in os.environ and os.environ["TALKALIVE_DB_PATH"].strip():
        cfg.admin.db_path = os.environ["TALKALIVE_DB_PATH"].strip()
    if "TALKALIVE_COOKIE_SECURE" in os.environ:
        cfg.admin.cookie_secure = _env_bool("TALKALIVE_COOKIE_SECURE", cfg.admin.cookie_secure)
    if "TALKALIVE_DEVICE_OFFLINE_S" in os.environ:
        try:
            cfg.admin.device_offline_seconds = max(15, int(os.environ["TALKALIVE_DEVICE_OFFLINE_S"].strip()))
        except ValueError:
            pass

    return cfg
