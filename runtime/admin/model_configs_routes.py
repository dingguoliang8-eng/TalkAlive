"""Admin API routes for provider schemas, multi-instance model_configs, and migration status."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from runtime.admin.security import api_error
from runtime.db.store import ALLOWED_MODEL_SLOTS, ALLOWED_PROVIDER_MODES
from runtime.providers.base import (
    is_disallowed_ip,
    try_parse_ip_literal,
    validate_http_url,
    validate_ws_url,
)
from runtime.providers.factory import (
    build_provider_instance,
    resolve_secret,
    tts_supports_voice_clone,
    validate_api_key_env,
)
from runtime.providers.tools.info_tools import validate_qweather_host


class ModelConfigCreateRequest(BaseModel):
    slot: str = Field(min_length=1, max_length=24)
    provider_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    mode: str = "hybrid"
    params: dict[str, Any] = Field(default_factory=dict)
    api_key_env: str = ""
    api_key: str | None = None
    is_enabled: bool = True
    is_default: bool = False


class ModelConfigUpdateRequest(BaseModel):
    name: str | None = None
    mode: str | None = None
    params: dict[str, Any] | None = None
    api_key_env: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False
    is_enabled: bool | None = None


class ModelConfigDraftTestRequest(BaseModel):
    slot: str = Field(min_length=1, max_length=24)
    provider_id: str = Field(min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)
    api_key_env: str = ""
    api_key: str | None = None
    config_id: str | None = None


def _tts_supports_voice_clone(registries: Any, provider_id: str | None) -> bool:
    return tts_supports_voice_clone(registries, provider_id)


def _secret_field_keys(registries: Any, slot: str | None, provider_id: str | None) -> list[str]:
    if registries is None or not slot or not provider_id:
        return []
    reg = getattr(registries, str(slot).strip().lower(), None)
    if reg is None:
        return []
    try:
        cls = reg.get_provider_cls(str(provider_id).strip())
    except ValueError:
        return []
    if cls is None:
        return []
    return [f.key for f in getattr(cls, "config_schema", ()) if getattr(f, "secret", False)]


def _strip_secret_params(
    params: dict[str, Any] | None,
    registries: Any,
    slot: str,
    provider_id: str,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Separate schema-declared secret=True fields from params before SQLite persistence."""
    secret_keys = set(_secret_field_keys(registries, slot, provider_id))
    clean: dict[str, Any] = {}
    secrets_out: dict[str, str] = {}
    for k, v in (params or {}).items():
        if k in secret_keys:
            val_str = str(v or "").strip()
            if val_str:
                secrets_out[k] = val_str
            continue
        clean[k] = v
    return clean, secrets_out


def _merge_field_secrets_for_build(
    row: dict[str, Any] | None,
    params: dict[str, Any],
    secret_store: Any,
    registries: Any,
    slot: str,
    provider_id: str,
    *,
    overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    merged = dict(params or {})
    cid = str((row or {}).get("id") or "")
    for fk in _secret_field_keys(registries, slot, provider_id):
        if overrides and overrides.get(fk):
            merged[fk] = overrides[fk]
            continue
        if cid and secret_store is not None and hasattr(secret_store, "get_field"):
            val = secret_store.get_field(cid, fk)
            if val:
                merged[fk] = val
    return merged


def _sanitize_model_config(row: dict[str, Any], secret_store: Any, registries: Any = None) -> dict[str, Any]:
    secret_val, secret_source = resolve_secret(row, secret_store)
    cid = str(row.get("id") or "")
    field_keys = _secret_field_keys(registries, row.get("slot"), row.get("provider_id"))
    stored_fields: list[str] = []
    if cid and secret_store is not None and hasattr(secret_store, "list_fields"):
        stored_fields = sorted(secret_store.list_fields(cid).keys())
    has_secret = bool(secret_val or stored_fields)
    if not secret_val and stored_fields:
        secret_source = "memory"
    out = dict(row)
    out["has_secret"] = has_secret
    out["secret_source"] = secret_source  # "memory" | "env" | "none"
    if field_keys or stored_fields:
        out["secret_fields"] = sorted(set(field_keys) | set(stored_fields))
    if out.get("slot") == "tts":
        out["supports_voice_clone"] = _tts_supports_voice_clone(registries, out.get("provider_id"))
    return out


def _validate_url_params(params: dict[str, Any]) -> None:
    from urllib.parse import urlparse

    for key in ("base_url", "url", "api_url"):
        val = params.get(key)
        if val is not None and str(val).strip():
            validate_http_url(str(val).strip())
    for key in ("searxng_url", "news_rss_url"):
        val = params.get(key)
        if val is not None and str(val).strip():
            clean = validate_http_url(str(val).strip())
            host = (urlparse(clean).hostname or "").strip().lower().rstrip(".")
            if host == "localhost" or host.endswith(".localhost"):
                raise ValueError(f"{key} 不允许指向本地回环地址")
            lit = try_parse_ip_literal(host)
            if lit is not None and (is_disallowed_ip(lit) or lit.is_private or lit.is_loopback):
                raise ValueError(f"{key} 不允许指向内网或回环地址")
    qhost = params.get("weather_api_host")
    if qhost is not None and str(qhost).strip():
        validate_qweather_host(str(qhost).strip(), check_dns=False)
    ws_val = params.get("ws_url")
    if ws_val is not None and str(ws_val).strip():
        allow_priv = params.get("allow_private_hosts") is True or str(params.get("allow_private_hosts")).lower() in {"1", "true", "yes", "on"}
        validate_ws_url(str(ws_val).strip(), allow_private_hosts=allow_priv)


def _apply_quicktalk_gate(slot: str, provider_id: str, params: dict[str, Any]) -> Response | None:
    if (
        slot == "lipsync"
        and provider_id == "livetalking"
        and str(params.get("backend") or "").strip().lower() == "quicktalk"
        and os.environ.get("ENABLE_QUICKTALK", "").strip() != "1"
    ):
        return api_error(
            403,
            "FORBIDDEN",
            "quicktalk 已锁定（仅限非商用研究），请设置 ENABLE_QUICKTALK=1。",
        )
    return None


def _sync_default_to_runtime_config(state: Any, row: dict[str, Any]) -> None:
    """Keep legacy RuntimeState.config fields aligned when a slot default changes."""
    cfg = state.config
    slot = row["slot"]
    pid = row["provider_id"]
    p = row.get("params") or {}
    secret_val, _ = resolve_secret(row, state.secret_store)

    def _apply_fields(target: Any, mapping: dict[str, tuple[str, Any]]) -> None:
        for param_key, (attr, cast) in mapping.items():
            raw = p.get(param_key)
            if raw is None or (isinstance(raw, str) and not raw and cast is str):
                continue
            try:
                setattr(target, attr, cast(raw))
            except (TypeError, ValueError):
                continue

    def _csv(raw: Any) -> list[str]:
        if isinstance(raw, list):
            return [str(x).strip() for x in raw if str(x).strip()]
        return [x.strip() for x in str(raw).split(",") if x.strip()]

    if slot == "asr":
        cfg.asr.provider = pid
        cfg.asr.enabled = pid != "off"
        if pid == "sensevoice_local":
            _apply_fields(cfg.asr.sensevoice_local, {"url": ("url", lambda v: str(v).strip()), "lang": ("lang", lambda v: str(v).strip())})
        elif pid == "openai_whisper":
            _apply_fields(
                cfg.asr.openai_whisper,
                {"base_url": ("base_url", lambda v: str(v).strip()), "model": ("model", lambda v: str(v).strip()), "language": ("language", lambda v: str(v).strip())},
            )
            if secret_val:
                cfg.asr.openai_whisper.api_key = secret_val
    elif slot == "llm":
        cfg.llm.provider = pid
        if pid == "openai_compat":
            _apply_fields(
                cfg.llm.openai_compat,
                {
                    "max_tokens": ("max_tokens", lambda v: max(0, int(v))),
                    "thinking_mode": ("thinking_mode", lambda v: str(v).strip().lower()),
                    "thinking_dialect": ("thinking_dialect", lambda v: str(v).strip().lower()),
                    "thinking_effort": ("thinking_effort", lambda v: str(v).strip().lower()),
                },
            )
            state.llm.configure(
                base_url=str(p["base_url"]).strip() if p.get("base_url") else None,
                api_key=secret_val or None,
                model=str(p["model"]).strip() if p.get("model") else None,
                temperature=p.get("temperature"),
                timeout_s=p.get("timeout_s"),
                max_tokens=p.get("max_tokens"),
                thinking_mode=str(p["thinking_mode"]).strip() if p.get("thinking_mode") is not None else None,
                thinking_dialect=str(p["thinking_dialect"]).strip() if p.get("thinking_dialect") is not None else None,
                thinking_effort=str(p["thinking_effort"]).strip() if p.get("thinking_effort") is not None else None,
            )
    elif slot == "tts":
        cfg.tts.provider = pid
        cfg.tts.enabled = pid != "off"
        if pid == "edge_tts":
            _apply_fields(cfg.tts.edge_tts, {"voice": ("voice", lambda v: str(v).strip()), "rate": ("rate", lambda v: str(v).strip())})
        elif pid == "kokoro_local":
            _apply_fields(
                cfg.tts.kokoro_local,
                {
                    "model_dir": ("model_dir", lambda v: str(v).strip()),
                    "voice": ("voice", lambda v: str(v).strip()),
                    "speed": ("speed", lambda v: max(0.5, min(2.0, float(v)))),
                    "num_threads": ("num_threads", lambda v: max(1, min(16, int(v)))),
                },
            )
        elif pid == "openai_tts":
            _apply_fields(
                cfg.tts.openai_tts,
                {
                    "base_url": ("base_url", lambda v: str(v).strip()),
                    "model": ("model", lambda v: str(v).strip()),
                    "voice": ("voice", lambda v: str(v).strip()),
                    "input_sample_rate": ("input_sample_rate", int),
                },
            )
            if secret_val:
                cfg.tts.openai_tts.api_key = secret_val
    elif slot == "lipsync":
        if pid == "mock":
            cfg.lipsync.backend = "mock"
        elif pid == "livetalking":
            _apply_fields(cfg.lipsync.livetalking, {"base_url": ("base_url", lambda v: str(v).strip())})
            if p.get("backend"):
                cfg.lipsync.backend = str(p["backend"]).strip()
    elif slot == "knowledge":
        cfg.knowledge.provider = pid
        cfg.knowledge.enabled = pid != "off"
        if pid == "ragflow":
            _apply_fields(
                cfg.knowledge.ragflow,
                {
                    "base_url": ("base_url", lambda v: str(v).strip().rstrip("/")),
                    "dataset_ids": ("dataset_ids", _csv),
                    "similarity_threshold": ("similarity_threshold", lambda v: max(0.0, min(1.0, float(v)))),
                    "top_k": ("top_k", lambda v: max(1, min(20, int(v)))),
                },
            )
            if secret_val:
                cfg.knowledge.ragflow.api_key = secret_val
        state.registries.invalidate_knowledge(pid)
        state.knowledge = state.registries.get_knowledge(pid)
    elif slot == "tools":
        if pid == "off":
            cfg.tools.enabled = False
        else:
            cfg.tools.enabled = bool(row.get("is_enabled", True))
            b = cfg.tools.builtins
            _apply_fields(b.get_current_time, {"time_enabled": ("enabled", bool), "timezone": ("timezone", lambda v: str(v).strip())})
            _apply_fields(
                b.web_search,
                {
                    "web_search_enabled": ("enabled", bool),
                    "web_search_provider": ("provider", lambda v: str(v).strip().lower()),
                },
            )
            if "searxng_url" in p and p["searxng_url"] is not None:
                b.web_search.searxng_url = str(p["searxng_url"]).strip()
            _apply_fields(
                b.get_weather,
                {
                    "weather_enabled": ("enabled", bool),
                    "weather_provider": ("provider", lambda v: str(v).strip().lower()),
                },
            )
            if "weather_api_host" in p and p["weather_api_host"] is not None:
                b.get_weather.api_host = str(p["weather_api_host"]).strip()
            _apply_fields(b.get_news, {"news_enabled": ("enabled", bool)})
            if "news_rss_url" in p and p["news_rss_url"] is not None:
                b.get_news.rss_url = str(p["news_rss_url"]).strip()
            _apply_fields(b.http_webhook, {"webhook_enabled": ("enabled", bool)})
            if "allowed_hosts" in p and p["allowed_hosts"] is not None:
                b.http_webhook.allowed_hosts = _csv(p["allowed_hosts"])
        merged_tools_params = _merge_field_secrets_for_build(
            row, p, state.secret_store, state.registries, "tools", pid
        )
        state.registries.invalidate_tools()
        state.tools = build_provider_instance(
            "tools", pid, merged_tools_params, config=cfg, registries=state.registries
        )


def _provider_exclusive_group(registries: Any, slot: str, provider_id: str) -> str:
    reg = getattr(registries, slot, None) if registries is not None else None
    if reg is None:
        return ""
    try:
        cls = reg.get_provider_cls(provider_id)
    except ValueError:
        return ""
    return str(getattr(cls, "exclusive_group", "") or "").strip()


def _provider_display_label(registries: Any, slot: str, provider_id: str) -> str:
    reg = getattr(registries, slot, None) if registries is not None else None
    if reg is not None:
        try:
            cls = reg.get_provider_cls(provider_id)
            if cls is not None:
                return str(getattr(cls, "display_name", "") or provider_id)
        except ValueError:
            pass
    return provider_id


def _check_knowledge_mutex(
    state: Any,
    slot: str,
    provider_id: str,
    is_enabled: bool,
    *,
    exclude_id: str | None = None,
) -> Response | None:
    if slot != "knowledge" or not is_enabled:
        return None
    target_group = _provider_exclusive_group(state.registries, slot, provider_id)
    if not target_group:
        return None
    for row in state.store.list_model_configs(slot="knowledge"):
        if exclude_id and row["id"] == exclude_id:
            continue
        other_pid = str(row.get("provider_id") or "")
        if not row.get("is_enabled") or other_pid == provider_id:
            continue
        if _provider_exclusive_group(state.registries, slot, other_pid) == target_group:
            active_label = _provider_display_label(state.registries, slot, other_pid)
            target_label = _provider_display_label(state.registries, slot, provider_id)
            return api_error(
                409,
                "KNOWLEDGE_MUTEX",
                f"已开启{active_label}（{row['name']}），不允许同时开启{target_label}，请先关闭已开启的知识库配置。",
            )
    return None


def _any_env_set(*names: str) -> bool:
    return any(n in os.environ and os.environ[n].strip() != "" for n in names)


def build_effective_runtime_slots(state: Any) -> dict[str, dict[str, Any]]:
    """Build secret-free summary of the active runtime provider for each of the 6 core slots."""
    cfg = state.config
    slots: dict[str, dict[str, Any]] = {}

    def _explicit_env(slot: str) -> bool:
        fn = getattr(state, "_slot_has_explicit_env", None)
        return bool(fn(slot)) if callable(fn) else False

    def _from_db(mc: dict[str, Any]) -> dict[str, Any]:
        p = mc.get("params") or {}
        return {
            "provider": str(mc.get("provider_id") or ""),
            "model": str(p.get("model") or p.get("backend") or p.get("voice") or ""),
            "base_url": str(p.get("base_url") or p.get("url") or p.get("docs_dir") or ""),
            "enabled": bool(mc.get("is_enabled")),
            "source": "db",
        }

    # 1. ASR
    db_asr = state.store.get_default_model_config("asr")
    if db_asr is not None and not _explicit_env("asr"):
        slots["asr"] = _from_db(db_asr)
    else:
        asr_pid = cfg.active_asr_provider
        if asr_pid == "sensevoice_local":
            asr_url, asr_model = cfg.asr.sensevoice_local.url, ""
        elif asr_pid == "openai_whisper":
            asr_url, asr_model = cfg.asr.openai_whisper.base_url, cfg.asr.openai_whisper.model
        else:
            asr_url, asr_model = "", ""
        slots["asr"] = {
            "provider": asr_pid,
            "model": asr_model,
            "base_url": asr_url,
            "enabled": asr_pid != "off",
            "source": "env" if _any_env_set("ASR_PROVIDER", "ASR_ENABLED", "SENSEVOICE_URL") else "yaml",
        }

    # 2. LLM
    db_llm = state.store.get_default_model_config("llm")
    if db_llm is not None and not _explicit_env("llm"):
        slots["llm"] = _from_db(db_llm)
    else:
        slots["llm"] = {
            "provider": cfg.llm.provider,
            "model": str(state.llm.model or ""),
            "base_url": str(state.llm.base_url or ""),
            "enabled": bool(state.llm.is_configured),
            "source": "env" if _any_env_set("OPENAI_BASE_URL", "OPENAI_MODEL", "OPENAI_API_KEY") else "yaml",
        }

    # 3. TTS
    db_tts = state.store.get_default_model_config("tts")
    if db_tts is not None and not _explicit_env("tts"):
        slots["tts"] = _from_db(db_tts)
    else:
        tts_pid = cfg.active_tts_provider
        if tts_pid == "edge_tts":
            tts_url, tts_model = "", cfg.tts.edge_tts.voice
        elif tts_pid == "openai_tts":
            tts_url, tts_model = cfg.tts.openai_tts.base_url, cfg.tts.openai_tts.model
        elif tts_pid == "f5_tts":
            tts_url, tts_model = cfg.tts.f5_tts.base_url, cfg.tts.f5_tts.model
        elif tts_pid == "qwen3_tts":
            tts_url, tts_model = cfg.tts.qwen3_tts.base_url, cfg.tts.qwen3_tts.model
        else:
            tts_url, tts_model = "", ""
        slots["tts"] = {
            "provider": tts_pid,
            "model": tts_model,
            "base_url": tts_url,
            "enabled": tts_pid != "off",
            "source": (
                "env"
                if _any_env_set(
                    "TTS_PROVIDER",
                    "TTS_ENABLED",
                    "EDGE_TTS_VOICE",
                    "F5_TTS_BASE_URL",
                    "QWEN3_TTS_BASE_URL",
                )
                else "yaml"
            ),
        }

    # 4. LipSync
    db_ls = state.store.get_default_model_config("lipsync")
    if db_ls is not None and not _explicit_env("lipsync"):
        slots["lipsync"] = _from_db(db_ls)
    else:
        mode = state.runtime_mode.get("mode", "mock")
        eff_backend = str(state.runtime_mode.get("effective_backend") or cfg.lipsync.backend)
        ls_pid = "mock" if eff_backend == "mock" else "livetalking"
        slots["lipsync"] = {
            "provider": ls_pid,
            "model": eff_backend,
            "base_url": "" if ls_pid == "mock" else cfg.lipsync.livetalking.base_url,
            "enabled": (mode == "gpu" or eff_backend != "mock"),
            "source": "env" if _any_env_set("LIPSYNC_BACKEND", "LIVETALKING_URL") else "yaml",
        }

    # 5. Knowledge
    db_kb = state.store.get_default_model_config("knowledge")
    if db_kb is not None and not _explicit_env("knowledge"):
        slots["knowledge"] = _from_db(db_kb)
    else:
        kb_pid = cfg.active_knowledge_provider
        kb_url = (
            cfg.knowledge.ragflow.base_url
            if kb_pid == "ragflow"
            else (cfg.knowledge.local_docs.docs_dir if kb_pid == "local_docs" else "")
        )
        slots["knowledge"] = {
            "provider": kb_pid,
            "model": "",
            "base_url": kb_url,
            "enabled": kb_pid != "off",
            "source": "env" if _any_env_set("KNOWLEDGE_ENABLED") else "yaml",
        }

    # 6. Tools
    db_tools = state.store.get_default_model_config("tools")
    if db_tools is not None and not _explicit_env("tools"):
        slots["tools"] = _from_db(db_tools)
    else:
        tools_on = bool(cfg.tools.enabled)
        slots["tools"] = {
            "provider": "default" if tools_on else "off",
            "model": "",
            "base_url": "",
            "enabled": tools_on,
            "source": "env" if _any_env_set("TOOLS_ENABLED") else "yaml",
        }

    return slots


def register_model_config_routes(admin_router: APIRouter, state: Any, check_admin_access: Any) -> None:
    """Attach read-only provider schema, multi-instance model_configs CRUD, and migrations endpoints."""

    @admin_router.get("/providers/schema")
    def admin_providers_schema(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        return JSONResponse(
            {
                "slots": ["asr", "llm", "tts", "lipsync", "knowledge", "tools"],
                "schemas": state.registries.schemas(),
                "enable_quicktalk": os.environ.get("ENABLE_QUICKTALK", "").strip() == "1",
            }
        )

    @admin_router.get("/migrations")
    def admin_list_migrations(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        return JSONResponse(
            {
                "migrations": state.store.list_migrations(),
                "last_backup": str(state.store.last_migration_backup) if state.store.last_migration_backup else None,
            }
        )

    @admin_router.get("/model-configs")
    def admin_list_model_configs(
        request: Request,
        slot: str | None = None,
        mode: str | None = None,
    ) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        if slot and slot.strip().lower() not in ALLOWED_MODEL_SLOTS:
            return api_error(422, "VALIDATION_ERROR", f"Unsupported slot: {slot}")
        clean_mode = mode.strip().lower() if mode else None
        if clean_mode and clean_mode not in ALLOWED_PROVIDER_MODES:
            clean_mode = None
        rows = state.store.list_model_configs(slot=slot, mode=clean_mode)
        return JSONResponse(
            {
                "model_configs": [_sanitize_model_config(r, state.secret_store, state.registries) for r in rows],
                "effective_runtime_slots": build_effective_runtime_slots(state),
            }
        )

    @admin_router.post("/model-configs")
    def admin_create_model_config(request: Request, body: ModelConfigCreateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        slot_key = body.slot.strip().lower()
        pid = body.provider_id.strip()
        if slot_key not in ALLOWED_MODEL_SLOTS:
            return api_error(422, "VALIDATION_ERROR", f"Unsupported slot: {body.slot}")
        reg = getattr(state.registries, slot_key, None)
        if reg is None or pid not in reg.names() or not reg.available(pid):
            return api_error(422, "VALIDATION_ERROR", f"Unknown or unavailable {slot_key} provider: {pid}")
        gate_err = _apply_quicktalk_gate(slot_key, pid, body.params)
        if gate_err is not None:
            return gate_err
        mutex_err = _check_knowledge_mutex(state, slot_key, pid, bool(body.is_enabled or body.is_default))
        if mutex_err is not None:
            return mutex_err
        try:
            clean_params, extracted_secrets = _strip_secret_params(
                body.params, state.registries, slot_key, pid
            )
            _validate_url_params(clean_params)
            created = state.store.create_model_config(
                slot=slot_key,
                provider_id=pid,
                name=body.name,
                mode=body.mode,
                params=clean_params,
                api_key_env=body.api_key_env,
                is_enabled=body.is_enabled,
                is_default=body.is_default,
            )
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

        for fk, fv in extracted_secrets.items():
            state.secret_store.set_field(created["id"], fk, fv)
        if body.api_key and body.api_key.strip():
            state.secret_store.set(created["id"], body.api_key.strip())
        if created["is_default"]:
            _sync_default_to_runtime_config(state, created)
        return JSONResponse(
            status_code=201,
            content={"model_config": _sanitize_model_config(created, state.secret_store, state.registries)},
        )

    @admin_router.put("/model-configs/{config_id}")
    async def admin_update_model_config(
        request: Request,
        config_id: str,
        body: ModelConfigUpdateRequest,
    ) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        current = state.store.get_model_config(config_id)
        if current is None:
            return api_error(404, "NOT_FOUND", "模型配置不存在")
        extracted_secrets: dict[str, str] = {}
        clean_params: dict[str, Any] | None = None
        if body.params is not None:
            clean_params, extracted_secrets = _strip_secret_params(
                body.params, state.registries, current["slot"], current["provider_id"]
            )
            gate_err = _apply_quicktalk_gate(current["slot"], current["provider_id"], clean_params)
            if gate_err is not None:
                return gate_err
            try:
                _validate_url_params(clean_params)
            except ValueError as exc:
                return api_error(422, "VALIDATION_ERROR", str(exc))
        if body.is_enabled is True:
            mutex_err = _check_knowledge_mutex(
                state,
                current["slot"],
                current["provider_id"],
                True,
                exclude_id=config_id,
            )
            if mutex_err is not None:
                return mutex_err
        try:
            updated = state.store.update_model_config(
                config_id,
                name=body.name,
                mode=body.mode,
                params=clean_params,
                api_key_env=body.api_key_env,
                is_enabled=body.is_enabled,
            )
        except KeyError:
            return api_error(404, "NOT_FOUND", "模型配置不存在")
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

        if body.clear_api_key:
            state.secret_store.delete_config(config_id)
        else:
            for fk, fv in extracted_secrets.items():
                state.secret_store.set_field(config_id, fk, fv)
            if body.api_key and body.api_key.strip():
                state.secret_store.set(config_id, body.api_key.strip())

        await state.invalidate_model_instance(config_id)
        if updated["is_default"]:
            _sync_default_to_runtime_config(state, updated)
        elif current["is_default"] and not updated["is_enabled"] and current["slot"] == "knowledge":
            state.config.knowledge.enabled = False
            state.config.knowledge.provider = "off"
            state.registries.invalidate_knowledge("off")
            state.knowledge = state.registries.get_knowledge("off")
        elif current["is_default"] and not updated["is_enabled"] and current["slot"] == "tools":
            state.config.tools.enabled = False
            state.registries.invalidate_tools()
            state.tools = state.registries.get_tools("off")
        return JSONResponse({"model_config": _sanitize_model_config(updated, state.secret_store, state.registries)})

    @admin_router.post("/model-configs/{config_id}/duplicate")
    def admin_duplicate_model_config(request: Request, config_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            dup = state.store.duplicate_model_config(config_id)
        except KeyError:
            return api_error(404, "NOT_FOUND", "模型配置不存在")
        return JSONResponse(
            status_code=201,
            content={"model_config": _sanitize_model_config(dup, state.secret_store, state.registries)},
        )

    @admin_router.post("/model-configs/{config_id}/default")
    async def admin_set_default_model_config(request: Request, config_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        target = state.store.get_model_config(config_id)
        if target is None:
            return api_error(404, "NOT_FOUND", "模型配置不存在")
        gate_err = _apply_quicktalk_gate(target["slot"], target["provider_id"], target.get("params") or {})
        if gate_err is not None:
            return gate_err
        mutex_err = _check_knowledge_mutex(
            state,
            target["slot"],
            target["provider_id"],
            True,
            exclude_id=config_id,
        )
        if mutex_err is not None:
            return mutex_err
        updated = state.store.set_default_model_config(config_id)
        await state.invalidate_model_instance(config_id)
        _sync_default_to_runtime_config(state, updated)
        return JSONResponse({"model_config": _sanitize_model_config(updated, state.secret_store, state.registries)})

    @admin_router.post("/model-configs/{config_id}/toggle")
    async def admin_toggle_model_config(request: Request, config_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        current = state.store.get_model_config(config_id)
        if current is None:
            return api_error(404, "NOT_FOUND", "模型配置不存在")
        next_enabled = not current["is_enabled"]
        mutex_err = _check_knowledge_mutex(
            state,
            current["slot"],
            current["provider_id"],
            next_enabled,
            exclude_id=config_id,
        )
        if mutex_err is not None:
            return mutex_err
        try:
            updated = state.store.update_model_config(config_id, is_enabled=next_enabled)
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))
        await state.invalidate_model_instance(config_id)
        if current["is_default"] and not updated["is_enabled"] and current["slot"] == "knowledge":
            state.config.knowledge.enabled = False
            state.config.knowledge.provider = "off"
            state.registries.invalidate_knowledge("off")
            state.knowledge = state.registries.get_knowledge("off")
        elif current["is_default"] and not updated["is_enabled"] and current["slot"] == "tools":
            state.config.tools.enabled = False
            state.registries.invalidate_tools()
            state.tools = state.registries.get_tools("off")
        return JSONResponse({"model_config": _sanitize_model_config(updated, state.secret_store, state.registries)})

    @admin_router.delete("/model-configs/{config_id}")
    async def admin_delete_model_config(request: Request, config_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            state.store.delete_model_config(config_id)
        except KeyError:
            return api_error(404, "NOT_FOUND", "模型配置不存在")
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))
        state.secret_store.delete_config(config_id)
        await state.invalidate_model_instance(config_id)
        return JSONResponse({"ok": True})

    @admin_router.post("/model-configs/test-draft")
    async def admin_test_model_config_draft(request: Request, body: ModelConfigDraftTestRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        slot_key = body.slot.strip().lower()
        pid = body.provider_id.strip()
        try:
            clean_params, extracted_secrets = _strip_secret_params(
                body.params, state.registries, slot_key, pid
            )
            _validate_url_params(clean_params)
            clean_api_key_env = validate_api_key_env(body.api_key_env)
            existing = state.store.get_model_config(body.config_id) if body.config_id else None
            secret_source_row = {
                "id": body.config_id or "",
                "api_key_env": clean_api_key_env or (existing["api_key_env"] if existing else ""),
            }
            api_key, _ = resolve_secret(
                secret_source_row,
                state.secret_store,
                override_api_key=body.api_key,
            )
            merged_params = _merge_field_secrets_for_build(
                secret_source_row,
                clean_params,
                state.secret_store,
                state.registries,
                slot_key,
                pid,
                overrides=extracted_secrets,
            )
            instance = build_provider_instance(
                slot_key,
                pid,
                merged_params,
                api_key=api_key,
                api_key_env=secret_source_row["api_key_env"],
                config=state.config,
                registries=state.registries,
            )
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))
        try:
            res = await instance.probe()
            return JSONResponse(res.to_dict())
        finally:
            if hasattr(instance, "aclose"):
                await instance.aclose()

    @admin_router.post("/model-configs/{config_id}/test")
    async def admin_test_model_config(request: Request, config_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        row = state.store.get_model_config(config_id)
        if row is None:
            return api_error(404, "NOT_FOUND", "模型配置不存在")
        api_key, _ = resolve_secret(row, state.secret_store)
        merged_params = _merge_field_secrets_for_build(
            row,
            row.get("params") or {},
            state.secret_store,
            state.registries,
            row["slot"],
            row["provider_id"],
        )
        try:
            instance = build_provider_instance(
                row["slot"],
                row["provider_id"],
                merged_params,
                api_key=api_key,
                api_key_env=row.get("api_key_env") or "",
                config=state.config,
                registries=state.registries,
            )
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))
        try:
            res = await instance.probe()
            return JSONResponse(res.to_dict())
        finally:
            if hasattr(instance, "aclose"):
                await instance.aclose()

    @admin_router.get("/knowledge/ragflow/datasets")
    async def admin_list_ragflow_datasets(request: Request) -> Response:
        """Aggregate datasets from enabled RAGFlow model_configs (or legacy config) for role pickers."""
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        from runtime.providers.knowledge.ragflow import RAGFlowKnowledgeProvider

        sources: list[tuple[str, str, str, str]] = []
        for mc in state.store.list_model_configs(slot="knowledge", enabled_only=True):
            if mc["provider_id"] != "ragflow":
                continue
            p = mc.get("params") or {}
            base_url = str(p.get("base_url") or "").strip().rstrip("/")
            if not base_url:
                continue
            api_key, _ = resolve_secret(mc, state.secret_store)
            sources.append((mc["id"], mc["name"], base_url, api_key))

        if not sources and state.config.knowledge.ragflow.base_url:
            sources.append(
                (
                    "",
                    "RAGFlow (全局)",
                    state.config.knowledge.ragflow.base_url.strip().rstrip("/"),
                    state.config.knowledge.ragflow.api_key.strip(),
                )
            )

        datasets: list[dict[str, Any]] = []
        errors: list[str] = []
        for cfg_id, cfg_name, base_url, api_key in sources:
            try:
                probe = RAGFlowKnowledgeProvider(base_url=base_url, api_key=api_key, timeout_s=4.0)
                items = await probe.alist_datasets(page_size=50)
                for item in items:
                    datasets.append({**item, "config_id": cfg_id, "config_name": cfg_name})
            except Exception as exc:
                errors.append(f"{cfg_name}: {exc}")

        return JSONResponse({"ok": bool(datasets) or not errors, "datasets": datasets, "errors": errors})
