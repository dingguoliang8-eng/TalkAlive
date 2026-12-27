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
    DEVICE_TOKEN_COOKIE_NAME,
    SESSION_TOKEN_HEADER_NAME,
    SURFACE_HEADER_NAME,
    api_error,
    constant_time_equals,
    extract_admin_token,
    is_origin_allowed_for_embed,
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
    allowed_origins: list[str] | None = None
    quick_prompts: list[str] | None = None
    embed_config: dict[str, Any] | None = None
    preset_key: str = ""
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
    allowed_origins: list[str] | None = None
    quick_prompts: list[str] | None = None
    embed_config: dict[str, Any] | None = None
    clear_embed_config: bool = False
    preset_key: str | None = None
    is_enabled: bool | None = None


class RoleFromPresetRequest(BaseModel):
    preset_key: str = Field(min_length=1, max_length=64)
    lang: str = "zh"
    name: str | None = Field(default=None, max_length=120)
    avatar_id: str | None = None


class RoleCloneRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)


class DeviceAuthRequest(BaseModel):
    device_token: str | None = None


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


def _set_device_token_cookie(response: Response, request: Request, token: str, *, cookie_secure: bool) -> None:
    is_https = cookie_secure or request.url.scheme == "https"
    response.set_cookie(
        key=DEVICE_TOKEN_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="strict",
        secure=is_https,
        path="/",
        max_age=31536000,
    )


def _clear_device_token_cookie(response: Response) -> None:
    response.delete_cookie(key=DEVICE_TOKEN_COOKIE_NAME, path="/", samesite="strict")


def _extract_bearer_token(headers: Mapping[str, str]) -> str:
    auth_header = str(headers.get("authorization") or headers.get("Authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return ""


def _resolve_session_token_record(state: Any, raw_token: str) -> Any | None:
    import time

    tokens_map = getattr(state, "session_tokens", None)
    if not isinstance(tokens_map, dict) or not raw_token or not raw_token.startswith("tast_"):
        return None
    tok_hash = sha256_hex(raw_token)
    rec = tokens_map.get(tok_hash)
    if rec is None:
        return None
    if float(getattr(rec, "expires_ts", 0.0)) <= time.monotonic():
        tokens_map.pop(tok_hash, None)
        return None
    return rec


def authenticate_client_credentials(
    headers: Mapping[str, str],
    cookies: Mapping[str, str],
    query_params: Mapping[str, str] | None,
    state: Any,
    *,
    allow_query_device_token: bool = False,
    allow_query_session_token: bool = False,
    body_session_token: str | None = None,
    request_method: str = "",
    require_embed_referer: bool = True,
) -> dict[str, Any] | None:
    """Resolve admin token, active tast_* session token, or active tad_* device token (Header or HttpOnly Cookie).

    NOTE: `?device_token=` query parameter is intentionally disabled (security red line: never leak tad_* in URL query).
    Surface isolation: a lingering Kiosk HttpOnly Cookie (`talkalive_device_token`) is ignored when the caller
    explicitly declares a non-Kiosk surface (`X-TalkAlive-Surface: embed|obs|standard`), preventing cross-role hijack.
    """
    del allow_query_device_token  # Disabled by v1.1 security red line

    surface_hdr = str(
        headers.get(SURFACE_HEADER_NAME)
        or headers.get(SURFACE_HEADER_NAME.lower())
        or (query_params.get("surface") if query_params is not None else "")
        or ""
    ).strip().lower()
    is_non_kiosk_surface = surface_hdr in {"embed", "obs", "standard"}

    supplied_admin, _from_query = extract_admin_token(headers, cookies, query_params)
    if state.auth_mode == "token" and constant_time_equals(supplied_admin, state.admin_token):
        return {
            "kind": "admin",
            "auth_mode": "token",
            "token_hash": sha256_hex(state.admin_token),
            "device": None,
            "device_id": None,
            "locked_role_id": None,
            "allowed_origins": [],
            "allow_speak_inject": True,
            "channel": "stage",
        }

    # 1. Check short-lived tast_* session token (applies in BOTH token and none modes if presented)
    st_candidates: list[str] = []
    if body_session_token and str(body_session_token).strip():
        st_candidates.append(str(body_session_token).strip())
    bearer = _extract_bearer_token(headers)
    if bearer.startswith("tast_"):
        st_candidates.append(bearer)
    st_hdr = str(headers.get(SESSION_TOKEN_HEADER_NAME) or headers.get(SESSION_TOKEN_HEADER_NAME.lower()) or "").strip()
    if st_hdr:
        st_candidates.append(st_hdr)
    if allow_query_session_token and query_params is not None:
        for qk in ("session_token", "token"):
            qv = str(query_params.get(qk) or "").strip()
            if qv.startswith("tast_"):
                st_candidates.append(qv)

    seen_st: set[str] = set()
    explicit_st_presented = False
    for cand in st_candidates:
        if cand in seen_st or not cand.startswith("tast_"):
            continue
        seen_st.add(cand)
        explicit_st_presented = True
        st_rec = _resolve_session_token_record(state, cand)
        if st_rec is not None:
            role_row = state.store.get_role(st_rec.role_id) if st_rec.role_id else None
            role_allowed_origins = list(role_row.get("allowed_origins") or []) if role_row else []
            q_parent = str(query_params.get("parent_origin") or "").strip() if query_params is not None else ""
            origin_ok = is_origin_allowed_for_embed(
                headers,
                list(st_rec.allowed_origins or []),
                query_parent_origin=q_parent or None,
                allow_same_origin_get_without_origin=(request_method.upper() == "GET"),
                expected_role_id=st_rec.role_id,
                role_allowed_origins=role_allowed_origins,
                require_embed_referer=require_embed_referer,
            )
            return {
                "kind": "session_token",
                "auth_mode": state.auth_mode,
                "token_hash": st_rec.token_hash,
                "session_token_record": st_rec,
                "device": None,
                "device_id": None,
                "locked_role_id": st_rec.role_id,
                "allowed_origins": list(st_rec.allowed_origins or []),
                "role_allowed_origins": role_allowed_origins,
                "origin_allowed": origin_ok,
                "allow_speak_inject": bool(st_rec.allow_speak_inject),
                "max_duration_s": int(st_rec.max_duration_s),
                "channel": str(st_rec.channel or "embed"),
            }
    if explicit_st_presented:
        return None

    # 2. Check active tad_* device token (Header always honored; HttpOnly Cookie isolated from non-Kiosk surfaces)
    dev_candidates: list[str] = []
    if bearer.startswith("tad_"):
        dev_candidates.append(bearer)
    dev_header = str(headers.get("X-Device-Token") or headers.get("x-device-token") or "").strip()
    if dev_header:
        dev_candidates.append(dev_header)
    if not is_non_kiosk_surface:
        dev_cookie = str(cookies.get(DEVICE_TOKEN_COOKIE_NAME) or "").strip()
        if dev_cookie:
            dev_candidates.append(dev_cookie)

    seen_dev: set[str] = set()
    for cand in dev_candidates:
        if cand in seen_dev or not cand.startswith("tad_"):
            continue
        seen_dev.add(cand)
        dev = state.store.get_device_by_token(
            cand, offline_after_seconds=state.config.admin.device_offline_seconds
        )
        if dev is not None:
            bound_role = str(dev.get("role_id") or "").strip() or None
            return {
                "kind": "device",
                "auth_mode": state.auth_mode,
                "token_hash": sha256_hex(cand),
                "device": dev,
                "device_id": dev["id"],
                "locked_role_id": bound_role,
                "allowed_origins": [],
                "allow_speak_inject": True,
                "channel": "kiosk",
            }

    if state.auth_mode != "token":
        return {
            "kind": "anonymous",
            "auth_mode": state.auth_mode,
            "token_hash": None,
            "device": None,
            "device_id": None,
            "locked_role_id": None,
            "allowed_origins": [],
            "allow_speak_inject": True,
            "channel": "stage",
        }

    return None


def check_client_access(
    request: Request,
    state: Any,
    *,
    body_session_token: str | None = None,
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """Fail-closed auth guard for runtime routes (Admin token, active tast_* session token, or active tad_* device token/cookie)."""
    principal = authenticate_client_credentials(
        request.headers,
        request.cookies,
        request.query_params,
        state,
        allow_query_device_token=False,
        allow_query_session_token=False,
        body_session_token=body_session_token,
        request_method=request.method,
    )
    if principal is None:
        return None, api_error(
            401,
            "AUTH_REQUIRED",
            "公网模式需要有效的 TALKALIVE_ADMIN_TOKEN、短效会话令牌 (tast_*) 或设备令牌 (tad_*)",
        )
    if principal.get("kind") == "session_token" and not principal.get("origin_allowed", True):
        return None, api_error(
            403,
            "ORIGIN_NOT_ALLOWED",
            "请求来源 Origin 不在短效会话令牌白名单中（同源 iframe 协同须携带匹配的 embed=1&role= 同源 Referer 且角色已在 DB 配置 allowed_origins；缺失或 null Origin 同样被拒绝）",
        )
    return principal, None


def _authenticate_device(request: Request, state: Any) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    bearer = _extract_bearer_token(request.headers)
    cookie_tok = str(request.cookies.get(DEVICE_TOKEN_COOKIE_NAME) or "").strip()
    token = bearer or cookie_tok
    used_cookie = not bearer and bool(cookie_tok)
    if not token:
        return None, api_error(401, "DEVICE_AUTH_REQUIRED", "缺少有效的设备令牌 (Authorization Bearer 或设备 Cookie)")
    dev = state.store.get_device_by_token(
        token, offline_after_seconds=state.config.admin.device_offline_seconds
    )
    if dev is None:
        err = api_error(401, "DEVICE_TOKEN_INVALID", "设备 Token 无效或已吊销")
        if used_cookie:
            _clear_device_token_cookie(err)
        return None, err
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
        "quick_prompts": list(role.get("quick_prompts") or []),
        "embed_config": role.get("embed_config") if isinstance(role.get("embed_config"), dict) else None,
        "preset_key": str(role.get("preset_key") or ""),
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
