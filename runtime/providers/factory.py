"""Memory-only API key store, provider instance builder, and composite knowledge retriever."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
from typing import Any

from runtime.config import TalkAliveConfig
from runtime.contracts import KnowledgeHit
from runtime.providers.base import (
    coerce_bool,
    coerce_float,
    coerce_int,
    parse_csv_or_list,
)
from runtime.providers.knowledge.base import BaseKnowledgeProvider
from runtime.registry import RuntimeRegistries

logger = logging.getLogger(__name__)

_ENV_VAR_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_ALLOWED_API_KEY_SUFFIX_RE = re.compile(r"^[A-Z][A-Z0-9_]*_API_KEY$")
_ALLOWED_API_KEY_PREFIXES = (
    "OPENAI_",
    "DEEPSEEK_",
    "DASHSCOPE_",
    "GEMINI_",
    "ANTHROPIC_",
    "GROQ_",
    "OPENROUTER_",
    "SILICONFLOW_",
    "VOLC_",
    "DOUBAO_",
    "ZHIPU_",
    "MINIMAX_",
    "MOONSHOT_",
    "XFYUN_",
    "TENCENT_",
    "BAIDU_",
    "COZE_",
    "DIFY_",
    "FASTGPT_",
    "FISHSPEECH_",
    "RAGFLOW_",
    "TALKALIVE_",
    "VLLM_",
    "OLLAMA_",
    "TTS_",
    "ASR_",
    "LLM_",
)
_DENIED_API_KEY_ENV_PREFIXES = (
    "AWS_",
    "GCP_",
    "AZURE_",
    "GITHUB_",
    "GITLAB_",
    "NPM_",
    "PYPI_",
    "STRIPE_",
    "SLACK_",
    "SSH_",
    "DOCKER_",
    "KUBE_",
)
_DENIED_API_KEY_ENV_NAMES = frozenset(
    {
        "HF_TOKEN",
        "HUGGINGFACE_TOKEN",
        "GITHUB_TOKEN",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "TALKALIVE_ADMIN_TOKEN",
    }
)


def is_allowed_api_key_env(env_name: str | None) -> bool:
    """Allow only model/provider API key env names and deny host cloud/auth secrets."""
    clean = str(env_name or "").strip()
    if not clean or not _ENV_VAR_NAME_RE.match(clean):
        return False
    if clean in _DENIED_API_KEY_ENV_NAMES:
        return False
    if any(clean.startswith(prefix) for prefix in _DENIED_API_KEY_ENV_PREFIXES):
        return False
    if _ALLOWED_API_KEY_SUFFIX_RE.match(clean):
        return True
    return any(clean.startswith(prefix) for prefix in _ALLOWED_API_KEY_PREFIXES)


def validate_api_key_env(env_name: str | None) -> str:
    """Validate optional api_key_env against the strict allowlist."""
    clean = str(env_name or "").strip()
    if not clean:
        return ""
    if not is_allowed_api_key_env(clean):
        raise ValueError(
            f"Disallowed api_key_env variable name: {clean!r}. "
            "Use *_API_KEY or an allowed provider prefix (e.g. OPENAI_API_KEY, DEEPSEEK_API_KEY, LLM_*)."
        )
    return clean


class InMemorySecretStore:
    """Process-local RAM store for API keys and multi-field secrets keyed by model_config id (never persisted to disk)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._secrets: dict[str, str] = {}

    def set(self, key_id: str, value: str) -> None:
        clean = (value or "").strip()
        with self._lock:
            if clean:
                self._secrets[key_id] = clean
            else:
                self._secrets.pop(key_id, None)

    def get(self, key_id: str) -> str:
        with self._lock:
            return self._secrets.get(key_id, "")

    def has(self, key_id: str) -> bool:
        with self._lock:
            return bool(self._secrets.get(key_id))

    def delete(self, key_id: str) -> None:
        with self._lock:
            self._secrets.pop(key_id, None)

    def set_field(self, config_id: str, field_key: str, value: str) -> None:
        if not config_id or not field_key:
            return
        self.set(f"{config_id}:{field_key}", value)

    def get_field(self, config_id: str, field_key: str) -> str:
        if not config_id or not field_key:
            return ""
        return self.get(f"{config_id}:{field_key}")

    def has_field(self, config_id: str, field_key: str) -> bool:
        return bool(self.get_field(config_id, field_key))

    def list_fields(self, config_id: str) -> dict[str, str]:
        prefix = f"{config_id}:"
        with self._lock:
            return {
                k[len(prefix) :]: v
                for k, v in self._secrets.items()
                if k.startswith(prefix) and v
            }

    def delete_config(self, config_id: str) -> None:
        prefix = f"{config_id}:"
        with self._lock:
            self._secrets.pop(config_id, None)
            for k in [k for k in self._secrets if k.startswith(prefix)]:
                self._secrets.pop(k, None)


def resolve_field_secret(
    model_cfg: dict[str, Any] | None,
    field_key: str,
    secret_store: InMemorySecretStore | None = None,
    *,
    env_hint: str = "",
    override: str | None = None,
) -> tuple[str, str]:
    """Resolve a field-level secret (memory field -> legacy memory key -> env_hint -> api_key_env)."""
    if override and override.strip():
        return override.strip(), "memory"
    if not model_cfg:
        if env_hint and is_allowed_api_key_env(env_hint):
            ev = os.environ.get(env_hint, "").strip()
            if ev:
                return ev, "env"
        return "", "none"
    cid = str(model_cfg.get("id") or "")
    if cid and secret_store is not None:
        val = secret_store.get_field(cid, field_key)
        if val:
            return val, "memory"
        if field_key in {"api_key", "access_token"}:
            legacy = secret_store.get(cid)
            if legacy:
                return legacy, "memory"
    for cand in (env_hint, str(model_cfg.get("api_key_env") or "").strip()):
        if cand and is_allowed_api_key_env(cand):
            ev = os.environ.get(cand, "").strip()
            if ev:
                return ev, "env"
    return "", "none"


def resolve_secret(
    model_cfg: dict[str, Any] | None,
    secret_store: InMemorySecretStore | None = None,
    *,
    override_api_key: str | None = None,
) -> tuple[str, str]:
    """Resolve an API key and return ``(value, source)`` where source is memory | env | none."""
    if override_api_key and override_api_key.strip():
        return override_api_key.strip(), "memory"
    if not model_cfg:
        return "", "none"
    cid = str(model_cfg.get("id") or "")
    if cid and secret_store is not None:
        mem_val = secret_store.get(cid)
        if mem_val:
            return mem_val, "memory"
    env_name = str(model_cfg.get("api_key_env") or "").strip()
    if env_name and is_allowed_api_key_env(env_name):
        env_val = os.environ.get(env_name, "").strip()
        if env_val:
            return env_val, "env"
    return "", "none"


_parse_csv_or_list = parse_csv_or_list
_to_int = coerce_int
_to_float = coerce_float
_to_bool = coerce_bool

_FALLBACK_REGISTRIES_CACHE: RuntimeRegistries | None = None
_FALLBACK_REGISTRIES_LOCK = threading.Lock()


def _get_fallback_registries() -> RuntimeRegistries:
    global _FALLBACK_REGISTRIES_CACHE
    if _FALLBACK_REGISTRIES_CACHE is None:
        with _FALLBACK_REGISTRIES_LOCK:
            if _FALLBACK_REGISTRIES_CACHE is None:
                from runtime.providers.bootstrap import build_registries

                _FALLBACK_REGISTRIES_CACHE = build_registries(TalkAliveConfig())
    return _FALLBACK_REGISTRIES_CACHE


def tts_supports_voice_clone(registries: Any, provider_id: str | None) -> bool:
    """Return True when the registered TTS provider class declares supports_voice_clone."""
    if registries is None or not provider_id:
        return False
    tts_reg = getattr(registries, "tts", None)
    if tts_reg is None:
        return False
    try:
        cls = tts_reg.get_provider_cls(str(provider_id))
    except ValueError:
        return False
    return bool(getattr(cls, "supports_voice_clone", False)) if cls is not None else False


def build_provider_instance(
    slot: str,
    provider_id: str,
    params: dict[str, Any] | None,
    *,
    api_key: str = "",
    api_key_env: str = "",
    config: TalkAliveConfig | None = None,
    registries: RuntimeRegistries | None = None,
) -> Any:
    """Instantiate a registered provider declaratively via ``cls.from_params(...)``."""
    p = dict(params or {})
    slot_key = slot.strip().lower()
    pid = provider_id.strip()

    target_regs = registries if registries is not None else _get_fallback_registries()
    reg = getattr(target_regs, slot_key, None)
    if reg is None or pid not in reg.names() or not reg.available(pid):
        raise ValueError(f"Unknown or unavailable {slot_key} provider: {pid}")

    provider_cls = reg.get_provider_cls(pid)
    if provider_cls is not None and hasattr(provider_cls, "from_params"):
        return provider_cls.from_params(
            p,
            api_key=api_key,
            api_key_env=api_key_env,
            config=config,
        )

    if provider_cls is not None:
        try:
            kwargs = dict(p)
            if api_key:
                kwargs["api_key"] = api_key
            return provider_cls(**kwargs)
        except TypeError:
            pass
    return reg.create(pid)


class CompositeKnowledgeProvider(BaseKnowledgeProvider):
    """Combines multiple same-source knowledge bases (e.g., multiple local BM25 KBs).

    Mixing local BM25 knowledge bases and RAGFlow datasets is strictly disallowed.
    """

    provider_id = "composite"
    display_name = "同源组合知识库"
    display_name_en = "Same-Source Knowledge"
    protocol = "composite"
    mode = "local"

    def __init__(self, sources: list[tuple[BaseKnowledgeProvider, int]]) -> None:
        source_kinds = {
            getattr(src, "provider_id", type(src).__name__)
            for src, _ in sources
        }
        if "local_docs" in source_kinds and "ragflow" in source_kinds:
            raise ValueError("不能同时开启本地知识库和 RAGFlow，请只选择其中一种来源。")
        self._sources = sources

    def retrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
        hits: list[KnowledgeHit] = []
        for src, src_top_k in self._sources:
            try:
                hits.extend(src.retrieve(query, top_k=src_top_k or top_k))
            except Exception as exc:
                logger.warning("Knowledge source failed: %s", exc)
        return self._merge_hits(hits, top_k)

    async def aretrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
        if not self._sources:
            return []
        tasks = [
            src.aretrieve(query, top_k=src_top_k or top_k)
            if hasattr(src, "aretrieve")
            else asyncio.to_thread(src.retrieve, query, src_top_k or top_k)
            for src, src_top_k in self._sources
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        merged: list[KnowledgeHit] = []
        for res in results:
            if isinstance(res, list):
                merged.extend(res)
            elif isinstance(res, BaseException):
                logger.warning("Knowledge source failed: %s", res)
        return self._merge_hits(merged, top_k)

    @staticmethod
    def _merge_hits(hits: list[KnowledgeHit], top_k: int) -> list[KnowledgeHit]:
        seen: set[tuple[str, str]] = set()
        unique: list[KnowledgeHit] = []
        for hit in sorted(hits, key=lambda h: float(h.score or 0.0), reverse=True):
            key = (hit.source, hit.content[:120])
            if key in seen:
                continue
            seen.add(key)
            unique.append(hit)
        return unique[: max(1, top_k)]
