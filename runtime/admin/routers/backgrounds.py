"""Admin routes for background assets and avatar/role background bindings."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import JSONResponse

from runtime.admin.backgrounds import (
    MAX_BACKGROUND_BYTES,
    BackgroundValidationError,
    default_chroma_key,
    resolve_safe_background_path,
    save_background_file,
    validate_and_inspect_background,
    validate_avatar_background_config,
    validate_role_background_override,
)
from runtime.admin.routers.deps import (
    AvatarBackgroundPresetRequest,
    BackgroundPatchRequest,
    _sanitize_role_for_client,
    check_admin_access,
)
from runtime.admin.security import api_error
from runtime.db.store import BackgroundInUseError

logger = logging.getLogger(__name__)


def register_backgrounds_routes(admin_router: APIRouter, state: Any) -> None:
    def _backgrounds_dir() -> Path:
        return (state.data_root / "backgrounds").resolve()

    @admin_router.get("/backgrounds")
    def admin_list_backgrounds(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        return JSONResponse({"backgrounds": state.store.list_backgrounds()})

    @admin_router.post("/backgrounds")
    async def admin_upload_background(
        request: Request,
        file: UploadFile = File(...),
        display_name: str = Form(""),
    ) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        raw_bytes = await file.read(MAX_BACKGROUND_BYTES + 1)
        try:
            ext, mime_type, w, h = validate_and_inspect_background(
                filename=file.filename or "",
                content_type=file.content_type,
                raw_bytes=raw_bytes,
            )
            safe_name, dest = save_background_file(_backgrounds_dir(), raw_bytes, ext)
        except BackgroundValidationError as exc:
            return api_error(exc.status_code, exc.code, exc.message)

        label = (display_name or Path(file.filename or safe_name).stem or safe_name).strip()[:120]
        try:
            bg = state.store.create_background(
                display_name=label,
                filename=safe_name,
                mime_type=mime_type,
                width=w,
                height=h,
                size_bytes=len(raw_bytes),
            )
        except ValueError as exc:
            dest.unlink(missing_ok=True)
            return api_error(422, "VALIDATION_ERROR", str(exc))
        return JSONResponse(status_code=201, content={"background": bg})

    @admin_router.patch("/backgrounds/{bg_id}")
    def admin_patch_background(request: Request, bg_id: str, body: BackgroundPatchRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            bg = state.store.update_background(bg_id, display_name=body.display_name)
            return JSONResponse({"background": bg})
        except KeyError:
            return api_error(404, "NOT_FOUND", "背景图不存在")
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.delete("/backgrounds/{bg_id}")
    def admin_delete_background(request: Request, bg_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            removed = state.store.delete_background(bg_id)
        except KeyError:
            return api_error(404, "NOT_FOUND", "背景图不存在")
        except BackgroundInUseError as exc:
            return api_error(
                409,
                "BACKGROUND_IN_USE",
                str(exc),
                extra={"roles": exc.roles, "avatars": exc.avatars},
            )
        target = resolve_safe_background_path(_backgrounds_dir(), removed["filename"])
        if target is not None:
            target.unlink(missing_ok=True)
        return JSONResponse({"ok": True, "deleted": removed["id"]})

    def _build_avatar_background_response(av: dict[str, Any]) -> dict[str, Any]:
        preset = str(av.get("background_preset") or "unknown")
        is_green = preset == "green_screen"
        raw_cfg = av.get("default_background_config")
        if not isinstance(raw_cfg, dict):
            raw_cfg = None
        bg_id = str(raw_cfg.get("background_id") or "").strip() or None if (raw_cfg and is_green) else None
        bg_url: str | None = None
        if bg_id:
            bg = state.store.get_background(bg_id)
            if bg:
                bg_url = bg["url"]
            else:
                bg_id = None
        ck_raw = raw_cfg.get("chroma_key") if isinstance(raw_cfg, dict) else None
        ck = ck_raw if isinstance(ck_raw, dict) else default_chroma_key(enabled=False)
        if not is_green:
            ck = {**ck, "enabled": False}
        bound_roles = [r for r in state.store.list_roles() if r.get("avatar_id") == av["id"]]
        return {
            "avatar_id": av["id"],
            "background_preset": preset,
            "is_green_screen": is_green,
            "bound_role_count": len(bound_roles),
            "background_config": {
                "background_id": bg_id,
                "background_url": bg_url,
                "chroma_key": ck,
                "is_green_screen": is_green,
                "avatar_background_preset": preset,
            } if (raw_cfg is not None or is_green) else None,
            "default_background_config": raw_cfg if is_green else None,
        }

    @admin_router.get("/avatars/{avatar_id}/background")
    def admin_get_avatar_background(request: Request, avatar_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        av = state.store.get_avatar(avatar_id)
        if av is None:
            return api_error(404, "NOT_FOUND", "形象不存在")
        return JSONResponse(_build_avatar_background_response(av))

    @admin_router.put("/avatars/{avatar_id}/background")
    async def admin_put_avatar_background(request: Request, avatar_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        av = state.store.get_avatar(avatar_id)
        if av is None:
            return api_error(404, "NOT_FOUND", "形象不存在")
        raw_body = await request.body()
        if not raw_body or raw_body.strip() in {b"", b"null"}:
            updated = state.store.set_avatar_background_config(av["id"], None)
            return JSONResponse({
                "avatar": updated,
                **_build_avatar_background_response(updated),
            })
        try:
            body = json.loads(raw_body)
        except ValueError:
            return api_error(422, "INVALID_JSON", "请求体必须是有效的 JSON 或 null")
        if str(av.get("background_preset") or "") != "green_screen":
            return api_error(
                409,
                "NOT_GREEN_SCREEN",
                "当前形象不是绿幕类型，不支持设置换背景或抠像参数；如需开启，请先将形象标记为纯绿幕。",
            )
        try:
            validated = validate_avatar_background_config(body, store=state.store)
        except BackgroundValidationError as exc:
            return api_error(exc.status_code, exc.code, exc.message)
        updated = state.store.set_avatar_background_config(av["id"], validated)
        return JSONResponse({
            "avatar": updated,
            **_build_avatar_background_response(updated),
        })

    @admin_router.delete("/avatars/{avatar_id}/background")
    def admin_delete_avatar_background(request: Request, avatar_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        av = state.store.get_avatar(avatar_id)
        if av is None:
            return api_error(404, "NOT_FOUND", "形象不存在")
        updated = state.store.set_avatar_background_config(av["id"], None)
        return JSONResponse({
            "ok": True,
            "avatar": updated,
            **_build_avatar_background_response(updated),
        })

    @admin_router.patch("/avatars/{avatar_id}/background-preset")
    def admin_patch_avatar_background_preset(
        request: Request,
        avatar_id: str,
        body: AvatarBackgroundPresetRequest,
    ) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        av = state.store.get_avatar(avatar_id)
        if av is None:
            return api_error(404, "NOT_FOUND", "形象不存在")
        preset = str(body.background_preset or "").strip().lower()
        if preset not in {"green_screen", "real_scene"}:
            return api_error(
                422,
                "VALIDATION_ERROR",
                "background_preset 仅支持 'green_screen' 或 'real_scene'",
            )
        updated = state.store.set_avatar_background_preset(av["id"], preset)
        return JSONResponse({
            "avatar": updated,
            **_build_avatar_background_response(updated),
        })

    @admin_router.put("/roles/{role_id}/background")
    async def admin_put_role_background(request: Request, role_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        role = state.store.get_role(role_id)
        if role is None:
            return api_error(404, "NOT_FOUND", "角色不存在")
        raw_body = await request.body()
        if not raw_body or raw_body.strip() in {b"", b"null"}:
            updated = state.store.set_role_background_config(role_id, None)
            return JSONResponse({"role": _sanitize_role_for_client(updated, store=state.store)})
        try:
            body = json.loads(raw_body)
        except ValueError:
            return api_error(422, "INVALID_JSON", "请求体必须是有效的 JSON 或 null")
        if str(role.get("avatar_background_preset") or "") != "green_screen":
            return api_error(
                409,
                "NOT_GREEN_SCREEN",
                "当前角色绑定形象不是绿幕类型，不支持更换背景。",
            )
        try:
            validated = validate_role_background_override(body, store=state.store)
        except BackgroundValidationError as exc:
            return api_error(exc.status_code, exc.code, exc.message)
        updated = state.store.set_role_background_config(role_id, validated)
        return JSONResponse({"role": _sanitize_role_for_client(updated, store=state.store)})
