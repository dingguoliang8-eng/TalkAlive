"""Configuration loading with YAML defaults and environment variable overrides."""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import yaml
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

DEFAULT_STUN_URLS: tuple[str, ...] = (
    "stun:stun.miwifi.com:3478",
    "stun:stun.qq.com:3478",
    "stun:stun.l.google.com:19302",
)

_ENV_EXPR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-(.*?))?\}")
_ICE_URL_SPLIT_RE = re.compile(r"[\s,;]+")


def split_ice_urls(raw: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """Split comma/semicolon/whitespace-separated ICE URLs into a deduplicated list."""
    if raw is None:
        return []
    tokens: list[str] = []
    if isinstance(raw, str):
        tokens = _ICE_URL_SPLIT_RE.split(raw.strip())
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, str):
                tokens.extend(_ICE_URL_SPLIT_RE.split(item.strip()))
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        clean = tok.strip()
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def normalize_ice_server_entry(entry: Any) -> dict[str, Any] | None:
    """Validate and normalize a single WebRTC ICE server dict."""
    if not isinstance(entry, dict):
        return None
    urls = split_ice_urls(entry.get("urls"))
    if not urls:
        return None
    out: dict[str, Any] = {"urls": urls}
    username = entry.get("username")
    if isinstance(username, str) and username.strip():
        out["username"] = username.strip()
    credential = entry.get("credential")
    if isinstance(credential, str) and credential.strip():
        out["credential"] = credential.strip()
    cred_type = entry.get("credentialType")
    if isinstance(cred_type, str) and cred_type.strip():
        out["credentialType"] = cred_type.strip()
    return out


def parse_ice_servers_json(
    raw: str,
    *,
    env_name: str = "TALKALIVE_ICE_SERVERS_JSON",
) -> list[dict[str, Any]] | None:
    """Parse a JSON array of ICE server dicts without ever logging raw credential material."""
    text = (raw or "").strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("Ignoring invalid %s (malformed JSON)", env_name)
        return None
    if not isinstance(parsed, list):
        logger.warning("Ignoring invalid %s (expected JSON array of ICE server objects)", env_name)
        return None
    normalized = [item for item in (normalize_ice_server_entry(x) for x in parsed) if item is not None]
    if not normalized:
        logger.warning("Ignoring %s (no valid ICE server entries with 'urls')", env_name)
        return None
    return normalized


def merge_turn_ice_server(
    ice_servers: list[dict[str, Any]],
    *,
    turn_urls: list[str],
    username: str = "",
    credential: str = "",
) -> list[dict[str, Any]]:
    """Return a copy of ice_servers with an explicit TURN entry merged if not already present."""
    result: list[dict[str, Any]] = []
    for item in ice_servers:
        norm = normalize_ice_server_entry(item)
        if norm is not None:
            result.append(norm)
    clean_urls = split_ice_urls(turn_urls)
    if not clean_urls:
        return result
    turn_entry: dict[str, Any] = {"urls": clean_urls}
    if username.strip():
        turn_entry["username"] = username.strip()
    if credential.strip():
        turn_entry["credential"] = credential.strip()
    for existing in result:
        if existing.get("urls") == turn_entry["urls"] and existing.get("username") == turn_entry.get("username"):
            return result
    result.append(turn_entry)
    return result


def has_turn_server(ice_servers: list[dict[str, Any]] | None) -> bool:
    """Return True when at least one turn: or turns: relay URL is configured."""
    if not ice_servers:
        return False
    for entry in ice_servers:
        if not isinstance(entry, dict):
            continue
        for url in split_ice_urls(entry.get("urls")):
            low = url.lower()
            if low.startswith("turn:") or low.startswith("turns:"):
                return True
    return False


def public_ice_servers(ice_servers: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """STUN-only view of an ICE server list that is safe for unauthenticated callers.

    Drops every ``turn:``/``turns:`` URL and any ``username``/``credential`` material; entries with
    no remaining STUN URL are omitted entirely.
    """
    safe: list[dict[str, Any]] = []
    for entry in ice_servers or []:
        if not isinstance(entry, dict):
            continue
        stun_urls = [
            url
            for url in split_ice_urls(entry.get("urls"))
            if url.lower().startswith(("stun:", "stuns:"))
        ]
        if stun_urls:
            safe.append({"urls": stun_urls})
    return safe


def _redact_ice_url(url: str) -> str:
    parsed = urlsplit(url)
    if "@" not in parsed.netloc:
        return url
    userinfo, hostport = parsed.netloc.rsplit("@", 1)
    if ":" in userinfo:
        user, _pw = userinfo.split(":", 1)
        safe_netloc = f"{user}:***@{hostport}"
    else:
        safe_netloc = f"***@{hostport}"
    return urlunsplit((parsed.scheme, safe_netloc, parsed.path, parsed.query, parsed.fragment))


def redact_ice_servers(ice_servers: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Return a deep-copied ICE server list safe for logs, CLI reports, and diagnostics."""
    if not ice_servers:
        return []
    safe: list[dict[str, Any]] = []
    for entry in ice_servers:
        if not isinstance(entry, dict):
            continue
        item: dict[str, Any] = {}
        raw_urls = entry.get("urls")
        if isinstance(raw_urls, str):
            item["urls"] = _redact_ice_url(raw_urls)
        elif isinstance(raw_urls, list):
            item["urls"] = [_redact_ice_url(str(u)) for u in raw_urls]
        for key, value in entry.items():
            if key == "urls":
                continue
            if key.lower() in {"credential", "password", "secret", "token"}:
                item[key] = "***" if value else ""
            else:
                item[key] = value
        safe.append(item)
    return safe


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        def _replace(m: re.Match[str]) -> str:
            raw = os.environ.get(m.group(1))
            if raw is None or not raw.strip():
                return m.group(2) or ""
            return raw

        return _ENV_EXPR.sub(_replace, value)
    if isinstance(value, list):
        return [_expand_env(item) for item in value]
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    return value


def _env_str(name: str) -> str:
    return os.environ.get(name, "").strip()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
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
    max_tokens: int = 1024
    thinking_mode: str = "off"
    thinking_dialect: str = "auto"
    thinking_effort: str = ""
    system_prompt: str = (
        "你是 TalkAlive 实时数字人助手，回答简洁自然、富有口语感。"
        "默认使用中文回复；当用户使用英文提问时，请自然地用英文回复。"
        "遇到时间或日期查询时，必须先调用 get_current_time 工具，禁止凭空猜测日期。"
    )


class LLMConfig(BaseModel):
    provider: str = "openai_compat"
    openai_compat: OpenAICompatLLMConfig = Field(default_factory=OpenAICompatLLMConfig)


class EdgeTTSConfig(BaseModel):
    voice: str = "zh-CN-XiaoxiaoNeural"
    rate: str = "+0%"


class KokoroLocalTTSConfig(BaseModel):
    model_dir: str = "weights/kokoro-onnx/kokoro-int8-multi-lang-v1_1"
    voice: str = "zf_001"
    speed: float = 1.0
    num_threads: int = 4


class OpenAITTSConfig(BaseModel):
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = "tts-1"
    voice: str = "alloy"
    input_sample_rate: int = 16000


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
    pcm_sample_rate: int = 24000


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
    pcm_sample_rate: int = 24000


class TTSConfig(BaseModel):
    enabled: bool = True
    provider: str = "edge_tts"
    edge_tts: EdgeTTSConfig = Field(default_factory=EdgeTTSConfig)
    kokoro_local: KokoroLocalTTSConfig = Field(default_factory=KokoroLocalTTSConfig)
    openai_tts: OpenAITTSConfig = Field(default_factory=OpenAITTSConfig)
    f5_tts: F5TTSConfig = Field(default_factory=F5TTSConfig)
    qwen3_tts: Qwen3TTSConfig = Field(default_factory=Qwen3TTSConfig)


class LiveTalkingClientConfig(BaseModel):
    base_url: str = "http://127.0.0.1:8010"
    pcm_v1_enabled: bool = True
    ice_servers: list[dict[str, Any]] = Field(
        default_factory=lambda: [{"urls": list(DEFAULT_STUN_URLS)}]
    )
    turn_urls: list[str] = Field(default_factory=list)
    turn_username: str = ""
    turn_credential: str = ""


class LipSyncConfig(BaseModel):
    backend: str = "mock"
    livetalking: LiveTalkingClientConfig = Field(default_factory=LiveTalkingClientConfig)


class LocalDocsConfig(BaseModel):
    docs_dir: str = "examples/knowledge"
    top_k: int = 3


class RAGFlowConfig(BaseModel):
    base_url: str = "http://127.0.0.1:9380"
    api_key: str = ""
    dataset_ids: list[str] = Field(default_factory=list)
    similarity_threshold: float = 0.2
    top_k: int = 3
    timeout_s: float = 10.0


class KnowledgeConfig(BaseModel):
    enabled: bool = True
    provider: str = "local_docs"
    timeout_s: float = Field(default=2.0, gt=0.0)
    local_docs: LocalDocsConfig = Field(default_factory=LocalDocsConfig)
    ragflow: RAGFlowConfig = Field(default_factory=RAGFlowConfig)


class TimeToolConfig(BaseModel):
    enabled: bool = True
    timezone: str = "Asia/Shanghai"


class WebhookToolConfig(BaseModel):
    enabled: bool = False
    allowed_hosts: list[str] = Field(default_factory=list)
    timeout_s: float = 8.0


class WebSearchToolConfig(BaseModel):
    enabled: bool = True
    provider: str = "auto"
    searxng_url: str = ""
    timeout_s: float = 10.0


class WeatherToolConfig(BaseModel):
    enabled: bool = True
    provider: str = "open_meteo"
    api_host: str = ""
    timeout_s: float = 8.0


class NewsToolConfig(BaseModel):
    enabled: bool = True
    rss_url: str = ""
    timeout_s: float = 8.0


class BuiltinToolsConfig(BaseModel):
    get_current_time: TimeToolConfig = Field(default_factory=TimeToolConfig)
    web_search: WebSearchToolConfig = Field(default_factory=WebSearchToolConfig)
    get_weather: WeatherToolConfig = Field(default_factory=WeatherToolConfig)
    get_news: NewsToolConfig = Field(default_factory=NewsToolConfig)
    http_webhook: WebhookToolConfig = Field(default_factory=WebhookToolConfig)


class ToolsConfig(BaseModel):
    enabled: bool = True
    thinking_trigger_ms: int = 0
    builtins: BuiltinToolsConfig = Field(default_factory=BuiltinToolsConfig)


class AdminConfig(BaseModel):
    admin_token: str = ""
    allow_unauthenticated_public: bool = False
    db_path: str = "data/talkalive.db"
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


_DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent


def repo_root() -> Path:
    if (_DEFAULT_REPO_ROOT / "config" / "emotions.default.json").is_file():
        return _DEFAULT_REPO_ROOT
    cwd = Path.cwd().resolve()
    if (cwd / "config" / "emotions.default.json").is_file():
        return cwd
    return _DEFAULT_REPO_ROOT


def resolve_repo_path(relative_or_abs: str | Path) -> Path:
    p = Path(relative_or_abs)
    return p if p.is_absolute() else (repo_root() / p)


def load_config(path: str | Path | None = None) -> TalkAliveConfig:
    env_path = _env_str("TALKALIVE_CONFIG")
    start_mode = _env_str("TALKALIVE_START_MODE").lower()
    if path:
        cfg_path = Path(path)
    elif env_path:
        cfg_path = Path(env_path)
    else:
        root = repo_root()
        local_cfg = root / "config" / "talkalive.local.yaml"
        skip_repo_local_in_pytest = (
            bool(os.environ.get("PYTEST_CURRENT_TEST"))
            and root.resolve() == _DEFAULT_REPO_ROOT.resolve()
        )
        if not start_mode and local_cfg.is_file() and not skip_repo_local_in_pytest:
            cfg_path = local_cfg
        else:
            default_cfg_name = "talkalive.gpu.yaml" if start_mode == "gpu" else "talkalive.example.yaml"
            cfg_path = root / "config" / default_cfg_name
    raw: dict[str, Any] = {}
    if cfg_path.is_file():
        loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict):
            raw = _expand_env(loaded)

    cfg = TalkAliveConfig.model_validate(raw)

    # Explicit environment overrides for 60s quickstart and container profiles
    if asr_provider := _env_str("ASR_PROVIDER"):
        cfg.asr.provider = asr_provider
        cfg.asr.enabled = cfg.asr.provider != "off"
    if "ASR_ENABLED" in os.environ:
        cfg.asr.enabled = _env_bool("ASR_ENABLED", cfg.asr.enabled)
    if sensevoice_url := _env_str("SENSEVOICE_URL"):
        cfg.asr.sensevoice_local.url = sensevoice_url
    if sensevoice_lang := _env_str("SENSEVOICE_LANG"):
        cfg.asr.sensevoice_local.lang = sensevoice_lang

    if tts_provider := _env_str("TTS_PROVIDER"):
        cfg.tts.provider = tts_provider
        cfg.tts.enabled = cfg.tts.provider != "off"
    if "TTS_ENABLED" in os.environ:
        cfg.tts.enabled = _env_bool("TTS_ENABLED", cfg.tts.enabled)
    if edge_voice := _env_str("EDGE_TTS_VOICE"):
        cfg.tts.edge_tts.voice = edge_voice
    if kokoro_dir := _env_str("KOKORO_MODEL_DIR"):
        cfg.tts.kokoro_local.model_dir = kokoro_dir
    if kokoro_voice := _env_str("KOKORO_VOICE"):
        cfg.tts.kokoro_local.voice = kokoro_voice

    if f5_base_url := _env_str("F5_TTS_BASE_URL"):
        cfg.tts.f5_tts.base_url = f5_base_url
    if f5_key_env := _env_str("F5_TTS_API_KEY_ENV"):
        cfg.tts.f5_tts.api_key_env = f5_key_env
    if f5_model := _env_str("F5_TTS_MODEL"):
        cfg.tts.f5_tts.model = f5_model
    if f5_ref_path := _env_str("F5_TTS_REF_AUDIO_PATH"):
        cfg.tts.f5_tts.ref_audio_path = f5_ref_path
    if f5_ref_root := _env_str("F5_TTS_REF_AUDIO_ROOT"):
        cfg.tts.f5_tts.ref_audio_root = f5_ref_root
    if f5_ref_text := _env_str("F5_TTS_REF_TEXT"):
        cfg.tts.f5_tts.ref_text = f5_ref_text
    if f5_speaker := _env_str("F5_TTS_SPEAKER"):
        cfg.tts.f5_tts.speaker = f5_speaker
    if "F5_TTS_ALLOW_PRIVATE_HOSTS" in os.environ:
        cfg.tts.f5_tts.allow_private_hosts = _env_bool(
            "F5_TTS_ALLOW_PRIVATE_HOSTS", cfg.tts.f5_tts.allow_private_hosts
        )

    if qwen_base_url := _env_str("QWEN3_TTS_BASE_URL"):
        cfg.tts.qwen3_tts.base_url = qwen_base_url
    if qwen_key_env := _env_str("QWEN3_TTS_API_KEY_ENV"):
        cfg.tts.qwen3_tts.api_key_env = qwen_key_env
    if qwen_model := _env_str("QWEN3_TTS_MODEL"):
        cfg.tts.qwen3_tts.model = qwen_model
    if qwen_ref_path := _env_str("QWEN3_TTS_REF_AUDIO_PATH"):
        cfg.tts.qwen3_tts.ref_audio_path = qwen_ref_path
    if qwen_ref_root := _env_str("QWEN3_TTS_REF_AUDIO_ROOT"):
        cfg.tts.qwen3_tts.ref_audio_root = qwen_ref_root
    if qwen_ref_text := _env_str("QWEN3_TTS_REF_TEXT"):
        cfg.tts.qwen3_tts.ref_text = qwen_ref_text
    if qwen_speaker := _env_str("QWEN3_TTS_SPEAKER"):
        cfg.tts.qwen3_tts.speaker = qwen_speaker
    if "QWEN3_TTS_ALLOW_PRIVATE_HOSTS" in os.environ:
        cfg.tts.qwen3_tts.allow_private_hosts = _env_bool(
            "QWEN3_TTS_ALLOW_PRIVATE_HOSTS", cfg.tts.qwen3_tts.allow_private_hosts
        )
    if qwen_rate := _env_str("QWEN3_TTS_PCM_SAMPLE_RATE"):
        try:
            rate = int(qwen_rate)
            if 8000 <= rate <= 192000:
                cfg.tts.qwen3_tts.pcm_sample_rate = rate
        except ValueError:
            pass

    if lipsync_backend := _env_str("LIPSYNC_BACKEND"):
        cfg.lipsync.backend = lipsync_backend
    if demo_avatar := _env_str("DEMO_AVATAR"):
        cfg.server.default_avatar = demo_avatar
    if livetalking_url := _env_str("LIVETALKING_URL"):
        cfg.lipsync.livetalking.base_url = livetalking_url

    if ice_json := _env_str("TALKALIVE_ICE_SERVERS_JSON"):
        parsed_ice = parse_ice_servers_json(ice_json, env_name="TALKALIVE_ICE_SERVERS_JSON")
        if parsed_ice is not None:
            cfg.lipsync.livetalking.ice_servers = parsed_ice
    if turn_urls_env := _env_str("TALKALIVE_TURN_URLS"):
        cfg.lipsync.livetalking.turn_urls = split_ice_urls(turn_urls_env)
    if turn_user_env := _env_str("TALKALIVE_TURN_USERNAME"):
        cfg.lipsync.livetalking.turn_username = turn_user_env
    if turn_cred_env := _env_str("TALKALIVE_TURN_CREDENTIAL"):
        cfg.lipsync.livetalking.turn_credential = turn_cred_env
    if cfg.lipsync.livetalking.turn_urls:
        cfg.lipsync.livetalking.ice_servers = merge_turn_ice_server(
            cfg.lipsync.livetalking.ice_servers,
            turn_urls=cfg.lipsync.livetalking.turn_urls,
            username=cfg.lipsync.livetalking.turn_username,
            credential=cfg.lipsync.livetalking.turn_credential,
        )

    if "KNOWLEDGE_ENABLED" in os.environ:
        cfg.knowledge.enabled = _env_bool("KNOWLEDGE_ENABLED", cfg.knowledge.enabled)
    if knowledge_timeout := _env_str("KNOWLEDGE_TIMEOUT_S"):
        try:
            cfg.knowledge.timeout_s = max(0.1, float(knowledge_timeout))
        except ValueError:
            pass
    if "TOOLS_ENABLED" in os.environ:
        cfg.tools.enabled = _env_bool("TOOLS_ENABLED", cfg.tools.enabled)

    if key := _env_str("OPENAI_API_KEY"):
        cfg.llm.openai_compat.api_key = key
        cfg.asr.openai_whisper.api_key = key
        cfg.tts.openai_tts.api_key = key
    if url := _env_str("OPENAI_BASE_URL"):
        cfg.llm.openai_compat.base_url = url
        cfg.asr.openai_whisper.base_url = url
        cfg.tts.openai_tts.base_url = url
    if model := _env_str("OPENAI_MODEL"):
        cfg.llm.openai_compat.model = model

    if host := _env_str("TALKALIVE_HOST"):
        cfg.server.host = host
    if port := _env_str("TALKALIVE_PORT"):
        try:
            cfg.server.port = int(port)
        except ValueError:
            pass
    if admin_token := _env_str("TALKALIVE_ADMIN_TOKEN"):
        cfg.admin.admin_token = admin_token
    if "TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC" in os.environ:
        cfg.admin.allow_unauthenticated_public = _env_bool(
            "TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC",
            cfg.admin.allow_unauthenticated_public,
        )
    if "TALKALIVE_DB_PATH" in os.environ and os.environ["TALKALIVE_DB_PATH"].strip():
        cfg.admin.db_path = os.environ["TALKALIVE_DB_PATH"].strip()
    if "DATABASE_URL" in os.environ and os.environ["DATABASE_URL"].strip():
        db_url = os.environ["DATABASE_URL"].strip()
        if db_url.startswith("sqlite:///"):
            cfg.admin.db_path = db_url[len("sqlite:///") :]
        elif db_url == "sqlite:///:memory:":
            cfg.admin.db_path = ":memory:"
        elif "://" in db_url:
            raise NotImplementedError(
                f"DATABASE_URL scheme '{db_url.split('://', 1)[0]}' is reserved for enterprise "
                "MySQL/PostgreSQL deployments (Alembic adapter seam). Default OSS mode supports sqlite:/// only."
            )
    if "TALKALIVE_COOKIE_SECURE" in os.environ:
        cfg.admin.cookie_secure = _env_bool("TALKALIVE_COOKIE_SECURE", cfg.admin.cookie_secure)
    if "TALKALIVE_DEVICE_OFFLINE_S" in os.environ:
        try:
            cfg.admin.device_offline_seconds = max(15, int(os.environ["TALKALIVE_DEVICE_OFFLINE_S"].strip()))
        except ValueError:
            pass

    return cfg
