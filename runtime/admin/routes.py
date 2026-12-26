"""Thin router assembly entry point for TalkAlive Studio admin and device APIs."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from runtime.admin.bake_scheduler import fetch_worker_baked_avatar_ids, run_bake_job_monitor
from runtime.admin.model_configs_routes import register_model_config_routes
from runtime.admin.routers import (
    register_admin_static_routes,
    register_avatars_routes,
    register_backgrounds_routes,
    register_device_client_routes,
    register_devices_routes,
    register_knowledge_routes,
    register_roles_routes,
    register_system_routes,
    register_voices_routes,
)
from runtime.admin.routers.deps import (
    MAX_KB_DOC_BYTES,
    AvatarBackgroundPresetRequest,
    AvatarPatchRequest,
    BackgroundPatchRequest,
    BakeStartRequest,
    DeviceCreateRequest,
    DeviceHeartbeatRequest,
    DevicePatchRequest,
    DeviceRoleAssignRequest,
    KBCreateRequest,
    KBDocUpdateRequest,
    KBSearchRequest,
    KBUpdateRequest,
    RoleCreateRequest,
    RoleUpdateRequest,
    VoiceCreateRequest,
    VoiceUpdateRequest,
    _authenticate_device,
    _client_ip,
    _get_kb_retriever,
    _kb_abs_dir,
    _ref_audio_dir,
    _reload_kb_index,
    _sanitize_role_for_client,
    _set_admin_token_cookie,
    _tts_supports_voice_clone,
    check_admin_access,
)
from runtime.config import resolve_repo_path


def register_studio_routes(app: Any, state: Any) -> None:
    """Attach admin, device, session governance, safe media, and zero-build admin UI routes."""
    admin_web_dir = resolve_repo_path("web") / "admin"

    admin_router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
    device_router = APIRouter(prefix="/api/v1/device", tags=["device"])

    @app.middleware("http")
    async def _persist_query_admin_token_cookie(request: Request, call_next):
        response = await call_next(request)
        tok = getattr(request.state, "_set_admin_token_cookie", None)
        if tok:
            _set_admin_token_cookie(
                response,
                request,
                tok,
                cookie_secure=state.config.admin.cookie_secure,
            )
        return response

    register_system_routes(admin_router, state)
    register_roles_routes(admin_router, state)
    register_avatars_routes(admin_router, state)
    register_backgrounds_routes(admin_router, state)
    register_voices_routes(admin_router, state)
    register_knowledge_routes(admin_router, state)
    register_devices_routes(admin_router, state)
    register_model_config_routes(admin_router, state, check_admin_access)
    register_device_client_routes(device_router, state)

    app.include_router(admin_router)
    app.include_router(device_router)
    register_admin_static_routes(app, state, admin_web_dir)


__all__ = [
    "MAX_KB_DOC_BYTES",
    "AvatarBackgroundPresetRequest",
    "AvatarPatchRequest",
    "BackgroundPatchRequest",
    "BakeStartRequest",
    "DeviceCreateRequest",
    "DeviceHeartbeatRequest",
    "DevicePatchRequest",
    "DeviceRoleAssignRequest",
    "KBCreateRequest",
    "KBDocUpdateRequest",
    "KBSearchRequest",
    "KBUpdateRequest",
    "RoleCreateRequest",
    "RoleUpdateRequest",
    "VoiceCreateRequest",
    "VoiceUpdateRequest",
    "_authenticate_device",
    "_client_ip",
    "_get_kb_retriever",
    "_kb_abs_dir",
    "_ref_audio_dir",
    "_reload_kb_index",
    "_sanitize_role_for_client",
    "_set_admin_token_cookie",
    "_tts_supports_voice_clone",
    "check_admin_access",
    "fetch_worker_baked_avatar_ids",
    "register_studio_routes",
    "run_bake_job_monitor",
]
