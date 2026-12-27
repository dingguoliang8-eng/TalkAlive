"""Admin routes for roles CRUD and default role switching."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import (
    APIRouter,
    Request,
    Response,
)
from fastapi.responses import JSONResponse

from runtime.admin.bake_scheduler import (
    classify_avatar_worker_bake,
    fetch_worker_baked_avatar_ids,
)
from runtime.admin.routers.deps import (
    RoleCloneRequest,
    RoleCreateRequest,
    RoleFromPresetRequest,
    RoleUpdateRequest,
    check_admin_access,
)
from runtime.admin.security import api_error
from runtime.db.store import AssetDisabledError
from runtime.role_presets import create_role_from_preset, list_role_presets

logger = logging.getLogger(__name__)


def register_roles_routes(admin_router: APIRouter, state: Any) -> None:
    @admin_router.get("/role-presets")
    def admin_list_role_presets(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        return JSONResponse({"presets": list_role_presets()})

    @admin_router.post("/roles/from-preset")
    def admin_create_role_from_preset(request: Request, body: RoleFromPresetRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            role = create_role_from_preset(
                state.store,
                preset_key=body.preset_key,
                lang=body.lang,
                name=body.name,
                avatar_id=body.avatar_id,
            )
            return JSONResponse(status_code=201, content={"role": role, "preset_key": body.preset_key, "lang": body.lang})
        except KeyError:
            return api_error(404, "PRESET_NOT_FOUND", f"未知场景预设：{body.preset_key}")
        except AssetDisabledError as exc:
            return api_error(422, exc.code, str(exc))
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.post("/roles/{role_id}/clone")
    def admin_clone_role(request: Request, role_id: str, body: RoleCloneRequest | None = None) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            cloned = state.store.clone_role(role_id, name=body.name if body else None)
            return JSONResponse(status_code=201, content={"role": cloned})
        except KeyError:
            return api_error(404, "NOT_FOUND", "角色不存在")
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.get("/roles")
    def admin_list_roles(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        return JSONResponse({"roles": state.store.list_roles()})

    @admin_router.get("/roles/{role_id}")
    def admin_get_role(request: Request, role_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        role = state.store.get_role(role_id)
        if role is None:
            return api_error(404, "NOT_FOUND", "角色不存在")
        return JSONResponse({"role": role})

    async def _check_avatar_ready_on_gpu_worker(avatar_id: str) -> Response | None:
        import sys

        if hasattr(state, "maybe_refresh_worker_health"):
            state.maybe_refresh_worker_health()
        worker_url = str(state.config.lipsync.livetalking.base_url or "").strip()
        if state.runtime_mode.get("mode") != "gpu" or not worker_url:
            return None
        av = state.store.get_avatar(avatar_id)
        if av is None:
            return None
        manifest = av.get("manifest") if isinstance(av.get("manifest"), dict) else {}
        if not manifest.get("states"):
            key = str(av.get("avatar_key") or "").strip()
            if key and hasattr(state, "demo_manifest"):
                live = state.demo_manifest(key)
                if isinstance(live, dict) and live.get("states"):
                    manifest = live
        routes_mod = sys.modules.get("runtime.admin.routes")
        fetch_fn = getattr(routes_mod, "fetch_worker_baked_avatar_ids", fetch_worker_baked_avatar_ids)
        online, all_ids = await fetch_fn(worker_url=worker_url, timeout_s=1.5)
        if not online:
            return None
        info = classify_avatar_worker_bake(
            av,
            manifest,
            worker_online=True,
            worker_baked_known=True,
            all_worker_ids=all_ids,
        )
        if info["needs_bake"]:
            return api_error(
                422,
                "AVATAR_NEEDS_BAKE",
                "所选形象尚未完成全部底片口型烘焙，请先在形象画廊「烘焙」页完成烘焙后再绑定角色",
            )
        return None

    @admin_router.post("/roles")
    async def admin_create_role(request: Request, body: RoleCreateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        av = state.store.get_avatar(body.avatar_id)
        if av is not None and av["is_enabled"]:
            bake_err = await _check_avatar_ready_on_gpu_worker(body.avatar_id)
            if bake_err is not None:
                return bake_err
        try:
            role = state.store.create_role(
                name=body.name,
                description=body.description,
                avatar_id=body.avatar_id,
                voice_id=body.voice_id,
                knowledge_base_id=body.knowledge_base_id,
                knowledge_bindings=body.knowledge_bindings,
                asr_config_id=body.asr_config_id,
                llm_config_id=body.llm_config_id,
                tts_config_id=body.tts_config_id,
                lipsync_config_id=body.lipsync_config_id,
                system_prompt=body.system_prompt,
                opening_line=body.opening_line,
                emotion_profile=body.emotion_profile,
                allowed_origins=body.allowed_origins,
                quick_prompts=body.quick_prompts,
                embed_config=body.embed_config,
                preset_key=body.preset_key,
                is_enabled=body.is_enabled,
            )
            return JSONResponse(status_code=201, content={"role": role})
        except AssetDisabledError as exc:
            return api_error(422, exc.code, str(exc))
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.put("/roles/{role_id}")
    async def admin_update_role(request: Request, role_id: str, body: RoleUpdateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        existing = state.store.get_role(role_id)
        if existing is None:
            return api_error(404, "NOT_FOUND", "角色不存在")
        if body.avatar_id and body.avatar_id != existing["avatar_id"]:
            av = state.store.get_avatar(body.avatar_id)
            if av is not None and av["is_enabled"]:
                bake_err = await _check_avatar_ready_on_gpu_worker(body.avatar_id)
                if bake_err is not None:
                    return bake_err
        kb_arg: str | None = "__KEEP__"
        if body.clear_knowledge_base:
            kb_arg = None
        elif body.knowledge_base_id is not None:
            kb_arg = body.knowledge_base_id or None
        asr_arg = None if body.clear_asr_config else (body.asr_config_id if body.asr_config_id is not None else "__KEEP__")
        llm_arg = None if body.clear_llm_config else (body.llm_config_id if body.llm_config_id is not None else "__KEEP__")
        tts_arg = None if body.clear_tts_config else (body.tts_config_id if body.tts_config_id is not None else "__KEEP__")
        ls_arg = None if body.clear_lipsync_config else (body.lipsync_config_id if body.lipsync_config_id is not None else "__KEEP__")
        ec_arg: Any = None if body.clear_embed_config else (body.embed_config if body.embed_config is not None else "__KEEP__")
        try:
            role = state.store.update_role(
                role_id,
                name=body.name,
                description=body.description,
                avatar_id=body.avatar_id,
                voice_id=body.voice_id,
                knowledge_base_id=kb_arg,
                knowledge_bindings=body.knowledge_bindings,
                asr_config_id=asr_arg,
                llm_config_id=llm_arg,
                tts_config_id=tts_arg,
                lipsync_config_id=ls_arg,
                system_prompt=body.system_prompt,
                opening_line=body.opening_line,
                emotion_profile=body.emotion_profile,
                allowed_origins=body.allowed_origins,
                quick_prompts=body.quick_prompts,
                embed_config=ec_arg,
                preset_key=body.preset_key,
                is_enabled=body.is_enabled,
            )
            return JSONResponse({"role": role})
        except KeyError:
            return api_error(404, "NOT_FOUND", "角色不存在")
        except AssetDisabledError as exc:
            return api_error(422, exc.code, str(exc))
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.delete("/roles/{role_id}")
    def admin_delete_role(request: Request, role_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            state.store.delete_role(role_id)
            return JSONResponse({"ok": True})
        except KeyError:
            return api_error(404, "NOT_FOUND", "角色不存在")
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.post("/roles/{role_id}/set-default")
    def admin_set_default_role(request: Request, role_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            role = state.store.set_default_role(role_id)
            if role.get("avatar_key"):
                state.config.server.default_avatar = role["avatar_key"]
            return JSONResponse({"role": role})
        except KeyError:
            return api_error(404, "NOT_FOUND", "角色不存在")
