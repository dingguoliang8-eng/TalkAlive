"""Shared Pydantic request models, admin/device auth guards, and KB/voice helpers."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from runtime.admin.backgrounds import enrich_background_config_for_client
from runtime.admin.bake_scheduler import DEFAULT_BAKE_ENGINE
from runtime.admin.security import (
    ADMIN_TOKEN_COOKIE_NAME,
    api_error,
    constant_time_equals,
    extract_admin_token,
    is_same_origin,
    sha256_hex,
)
from runtime.providers.factory import tts_supports_voice_clone
from runtime.providers.knowledge.local_docs import LocalDocsKnowledge

MAX_KB_DOC_BYTES = 2 * 1024 * 1024  # 2 MiB
_MUTATION_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


# ── Pydantic Request Models ──────────────────────────────────────────

class RoleCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    avatar_id: str = Field(min_length=1)
    voice_id: str = Field(min_length=1)
    knowledge_base_id: str | None = None
    knowledge_bindings: list[dict[str, Any]] | None = None
    asr_config_id: str | None = None
    llm_config_id: str | None = None
    tts_config_id: str | None = None
    lipsync_config_id: str | None = None
    system_prompt: str = Field(min_length=1, max_length=8000)
    opening_line: str = ""
    emotion_profile: str = "demo_9state"
    is_enabled: bool = True


class RoleUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    avatar_id: str | None = None
    voice_id: str | None = None
    knowledge_base_id: str | None = None
    clear_knowledge_base: bool = False
    knowledge_bindings: list[dict[str, Any]] | None = None
    asr_config_id: str | None = None
    llm_config_id: str | None = None
    tts_config_id: str | None = None
    lipsync_config_id: str | None = None
    clear_asr_config: bool = False
    clear_llm_config: bool = False
    clear_tts_config: bool = False
    clear_lipsync_config: bool = False
    system_prompt: str | None = None
    opening_line: str | None = None
    emotion_profile: str | None = None
    is_enabled: bool | None = None


class AvatarPatchRequest(BaseModel):
    display_name: str | None = None
    is_enabled: bool | None = None


class AvatarBackgroundPresetRequest(BaseModel):
    background_preset: str = Field(min_length=1, max_length=32)


class VoiceCreateRequest(BaseModel):
    voice_key: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=120)
    provider: str = Field(min_length=1, max_length=32)
    provider_voice: str = Field(min_length=1, max_length=120)
    language: str = "zh"
    rate: str = "+0%"
    sample_text: str = ""
    is_enabled: bool = True


class VoiceUpdateRequest(BaseModel):
    display_name: str | None = None
    provider_voice: str | None = None
    language: str | None = None
    rate: str | None = None
    sample_text: str | None = None
    is_enabled: bool | None = None


class KBCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    top_k: int = Field(default=3, ge=1, le=20)
    is_enabled: bool = True


class KBUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    top_k: int | None = Field(default=None, ge=1, le=20)
    is_enabled: bool | None = None


class KBDocUpdateRequest(BaseModel):
    filename: str | None = None
    content: str = Field(max_length=MAX_KB_DOC_BYTES)


class KBSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    top_k: int | None = Field(default=None, ge=1, le=20)


class DeviceCreateRequest(BaseModel):
    device_name: str = Field(min_length=1, max_length=120)
    device_type: str = "web_kiosk"
    role_id: str | None = None
    notes: str = ""


class DevicePatchRequest(BaseModel):
    device_name: str | None = None
    device_type: str | None = None
    notes: str | None = None


class DeviceRoleAssignRequest(BaseModel):
    role_id: str = Field(min_length=1)


class DeviceHeartbeatRequest(BaseModel):
    client_version: str = ""
    role_id: str | None = None


class BakeStartRequest(BaseModel):
    engine: str = DEFAULT_BAKE_ENGINE
    states: list[str] | None = None


class BackgroundPatchRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)


# ── Helpers ──────────────────────────────────────────────────────────

def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _set_admin_token_cookie(response: Response, request: Request, token: str, *, cookie_secure: bool) -> None:
    is_https = cookie_secure or request.url.scheme == "https"
    response.set_cookie(
        key=ADMIN_TOKEN_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )


def check_admin_access(request: Request, state: Any) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """Enforce optional TALKALIVE_ADMIN_TOKEN and same-origin checks for admin routes."""
    if state.auth_mode == "token":
        supplied, from_query = extract_admin_token(request.headers, request.cookies, request.query_params)
        if not constant_time_equals(supplied, state.admin_token):
            return None, api_error(401, "ADMIN_TOKEN_REQUIRED", "请提供有效的 TALKALIVE_ADMIN_TOKEN")
        if from_query:
            request.state._set_admin_token_cookie = supplied

    if request.method.upper() in _MUTATION_METHODS and not is_same_origin(
        request.headers.get("origin"),
        request.headers.get("referer"),
        request.headers.get("host"),
    ):
        return None, api_error(403, "ORIGIN_INVALID", "跨源请求被拒绝")

    return {"auth_mode": state.auth_mode}, None


def authenticate_client_credentials(
    headers: Mapping[str, str],
    cookies: Mapping[str, str],
    query_params: Mapping[str, str] | None,
    state: Any,
    *,
    allow_query_device_token: bool = False,
) -> dict[str, Any] | None:
    """Resolve an admin token or active tad_* device token for public-mode endpoints & WS."""
    if state.auth_mode != "token":
        return {
            "kind": "anonymous",
            "auth_mode": state.auth_mode,
            "token_hash": None,
            "device": None,
            "device_id": None,
            "locked_role_id": None,
        }

    supplied_admin, _from_query = extract_admin_token(headers, cookies, query_params)
    if constant_time_equals(supplied_admin, state.admin_token):
        return {
            "kind": "admin",
            "auth_mode": "token",
            "token_hash": sha256_hex(state.admin_token),
            "device": None,
            "device_id": None,
            "locked_role_id": None,
        }

    candidates: list[str] = []
    auth_header = str(headers.get("authorization") or headers.get("Authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        tok = auth_header[7:].strip()
        if tok:
            candidates.append(tok)
    dev_header = str(headers.get("X-Device-Token") or headers.get("x-device-token") or "").strip()
    if dev_header:
        candidates.append(dev_header)
    if allow_query_device_token and query_params is not None:
        for key in ("device_token", "token"):
            qtok = str(query_params.get(key) or "").strip()
            if qtok:
                candidates.append(qtok)

    seen: set[str] = set()
    for cand in candidates:
        if cand in seen or not cand.startswith("tad_"):
            continue
        seen.add(cand)
        dev = state.store.get_device_by_token(
            cand, offline_after_seconds=state.config.admin.device_offline_seconds
        )
        if dev is not None:
            bound_role = str(dev.get("role_id") or "").strip() or None
            if bound_role is None:
                default_role = state.store.get_default_role()
                if default_role is not None:
                    bound_role = str(default_role.get("id") or "").strip() or None
            return {
                "kind": "device",
                "auth_mode": "token",
                "token_hash": sha256_hex(cand),
                "device": dev,
                "device_id": dev["id"],
                "locked_role_id": bound_role,
            }

    return None


def check_client_access(request: Request, state: Any) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """Fail-closed auth guard for public-mode runtime routes (Admin token OR active tad_* device token).

    In loopback zero-config mode (`auth_mode == "none"`), passes immediately with zero configuration.
    """
    principal = authenticate_client_credentials(
        request.headers,
        request.cookies,
        request.query_params,
        state,
        allow_query_device_token=False,
    )
    if principal is None:
        return None, api_error(
            401,
            "AUTH_REQUIRED",
            "公网模式需要有效的 TALKALIVE_ADMIN_TOKEN 或设备令牌 (tad_*)",
        )
    return principal, None


def _authenticate_device(request: Request, state: Any) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    auth_header = (request.headers.get("authorization") or "").strip()
    if not auth_header.lower().startswith("bearer "):
        return None, api_error(401, "DEVICE_AUTH_REQUIRED", "缺少有效的 Bearer 设备 Token")
    token = auth_header[7:].strip()
    if not token:
        return None, api_error(401, "DEVICE_AUTH_REQUIRED", "设备 Token 不能为空")
    dev = state.store.get_device_by_token(
        token, offline_after_seconds=state.config.admin.device_offline_seconds
    )
    if dev is None:
        return None, api_error(401, "DEVICE_TOKEN_INVALID", "设备 Token 无效或已吊销")
    return dev, None


def _sanitize_role_for_client(role: dict[str, Any] | None, *, store: Any = None) -> dict[str, Any] | None:
    if role is None:
        return None
    raw_bg_json = role.get("background_config_json")
    raw_bg = role.get("background_config")
    if raw_bg is None and isinstance(raw_bg_json, str) and raw_bg_json.strip():
        try:
            parsed = json.loads(raw_bg_json)
            raw_bg = parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            raw_bg = None
    raw_av_bg = role.get("avatar_default_background_config")
    if raw_av_bg is None and isinstance(role.get("avatar_default_background_config_json"), str):
        try:
            parsed_av = json.loads(role["avatar_default_background_config_json"])
            raw_av_bg = parsed_av if isinstance(parsed_av, dict) else None
        except json.JSONDecodeError:
            raw_av_bg = None
    avatar_bg_preset = str(role.get("avatar_background_preset") or "unknown")
    is_green_screen = avatar_bg_preset == "green_screen"
    bg_enriched = enrich_background_config_for_client(
        raw_bg,
        store=store,
        avatar_background_preset=avatar_bg_preset,
        avatar_default_config=raw_av_bg,
    )
    return {
        "id": role["id"],
        "name": role["name"],
        "description": role.get("description", ""),
        "avatar_id": role["avatar_id"],
        "avatar_key": role.get("avatar_key", ""),
        "avatar_name": role.get("avatar_name", ""),
        "avatar_style": role.get("avatar_style", "realistic"),
        "avatar_background_preset": avatar_bg_preset,
        "is_green_screen": is_green_screen,
        "lip_mode": role.get("lip_mode", "closed_lips"),
        "voice_id": role["voice_id"],
        "voice_key": role.get("voice_key", ""),
        "voice_name": role.get("voice_name", ""),
        "tts_provider": role.get("tts_provider", "edge_tts"),
        "provider_voice": role.get("provider_voice", "zh-CN-XiaoxiaoNeural"),
        "voice_language": role.get("voice_language", "zh"),
        "knowledge_base_id": role.get("knowledge_base_id"),
        "knowledge_base_name": role.get("knowledge_base_name"),
        "opening_line": role.get("opening_line", ""),
        "emotion_profile": role.get("emotion_profile", "demo_9state"),
        "emotion_override_enabled": bool(role.get("emotion_override")),
        "background_config_json": raw_bg_json if isinstance(raw_bg_json, str) else None,
        "background_config": bg_enriched,
        "is_default": bool(role.get("is_default")),
        "is_enabled": bool(role.get("is_enabled")),
    }


def _kb_abs_dir(state: Any, kb: dict[str, Any]) -> Path:
    data_root = state.data_root.resolve()
    target = (state.store.base_dir / kb["docs_dir"]).resolve()
    if data_root not in target.parents and target != data_root:
        # Fallback cleanly if docs_dir was relative to data_root
        target = (data_root / "knowledge" / kb["id"]).resolve()
    if data_root not in target.parents and target != data_root:
        raise ValueError("Knowledge base directory escaped data root")
    target.mkdir(parents=True, exist_ok=True)
    return target


def _reload_kb_index(state: Any, kb: dict[str, Any]) -> LocalDocsKnowledge:
    docs_dir = _kb_abs_dir(state, kb)
    retriever = LocalDocsKnowledge(docs_dir)
    state.kb_retrievers[kb["id"]] = retriever
    return retriever


def _tts_supports_voice_clone(state: Any, provider_id: str | None) -> bool:
    return tts_supports_voice_clone(getattr(state, "registries", None), provider_id)


def _ref_audio_dir(state: Any) -> Path:
    return (state.data_root / "ref_audio").resolve()


def _get_kb_retriever(state: Any, kb: dict[str, Any]) -> LocalDocsKnowledge:
    existing = state.kb_retrievers.get(kb["id"])
    if existing is not None:
        return existing
    return _reload_kb_index(state, kb)
