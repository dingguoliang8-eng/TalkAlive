"""FastAPI routers for TalkAlive Studio auth, 6 admin modules, device Bearer API, and zero-build UI."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from runtime.admin.avatar_import import ALLOWED_AVATAR_MEDIA_EXTS, import_avatar_payload
from runtime.admin.security import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    LoginRateLimiter,
    api_error,
    constant_time_equals,
    hash_password,
    is_same_origin,
    validate_password,
    verify_password,
)
from runtime.config import resolve_repo_path
from runtime.db.store import ALLOWED_KB_EXTENSIONS, StudioStore, validate_safe_filename
from runtime.gpu_detect import detect_nvidia_gpu, license_notice_for_backend, probe_worker_health
from runtime.providers.knowledge.local_docs import LocalDocsKnowledge

MAX_KB_DOC_BYTES = 2 * 1024 * 1024  # 2 MiB
_MUTATION_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


# ── Pydantic Request Models ──────────────────────────────────────────

class SetupRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class RoleCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    avatar_id: str = Field(min_length=1)
    voice_id: str = Field(min_length=1)
    knowledge_base_id: str | None = None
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
    system_prompt: str | None = None
    opening_line: str | None = None
    emotion_profile: str | None = None
    is_enabled: bool | None = None


class AvatarPatchRequest(BaseModel):
    display_name: str | None = None
    is_enabled: bool | None = None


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


# ── Helpers ──────────────────────────────────────────────────────────

def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _set_session_cookie(response: Response, request: Request, token: str, *, ttl_days: int, cookie_secure: bool) -> None:
    is_https = cookie_secure or request.url.scheme == "https"
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=ttl_days * 86400,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/", samesite="lax", httponly=True)


def check_admin_access(request: Request, state: Any, *, require_csrf: bool = True) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """Verify admin authentication & CSRF for protected endpoints."""
    auth_mode: str = state.auth_mode
    store: StudioStore = state.store
    is_mutation = request.method.upper() in _MUTATION_METHODS

    if auth_mode == "off":
        if is_mutation and not is_same_origin(
            request.headers.get("origin"),
            request.headers.get("referer"),
            request.headers.get("host"),
        ):
            return None, api_error(403, "ORIGIN_INVALID", "跨源请求被拒绝")
        return {"username": "local-loopback", "role": "admin", "csrf_token": ""}, None

    # auth_mode == 'on'
    if store.count_admins() == 0:
        return None, api_error(403, "SETUP_REQUIRED", "请先前往 /setup 创建管理员账号")

    raw_cookie = request.cookies.get(SESSION_COOKIE_NAME)
    session = store.get_session_by_token(raw_cookie)
    if session is None:
        return None, api_error(401, "AUTH_REQUIRED", "请先登录管理后台")

    if is_mutation and require_csrf:
        if not is_same_origin(
            request.headers.get("origin"),
            request.headers.get("referer"),
            request.headers.get("host"),
        ):
            return None, api_error(403, "ORIGIN_INVALID", "跨源请求被拒绝")
        supplied_csrf = request.headers.get(CSRF_HEADER_NAME)
        if not constant_time_equals(supplied_csrf, session.get("csrf_token")):
            return None, api_error(403, "CSRF_INVALID", "CSRF 校验失败，请刷新页面后重试")

    return session, None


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


def _sanitize_role_for_client(role: dict[str, Any] | None) -> dict[str, Any] | None:
    if role is None:
        return None
    return {
        "id": role["id"],
        "name": role["name"],
        "description": role.get("description", ""),
        "avatar_id": role["avatar_id"],
        "avatar_key": role.get("avatar_key", ""),
        "avatar_name": role.get("avatar_name", ""),
        "avatar_style": role.get("avatar_style", "realistic"),
        "lip_mode": role.get("lip_mode", "closed_lips"),
        "voice_id": role["voice_id"],
        "voice_key": role.get("voice_key", ""),
        "voice_name": role.get("voice_name", ""),
        "tts_provider": role.get("tts_provider", "edge_tts"),
        "provider_voice": role.get("provider_voice", "zh-CN-XiaoxiaoNeural"),
        "voice_language": role.get("voice_language", "zh"),
        "knowledge_base_id": role.get("knowledge_base_id"),
        "knowledge_base_name": role.get("knowledge_base_name"),
        "system_prompt": role.get("system_prompt", ""),
        "opening_line": role.get("opening_line", ""),
        "emotion_profile": role.get("emotion_profile", "demo_9state"),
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


def _get_kb_retriever(state: Any, kb: dict[str, Any]) -> LocalDocsKnowledge:
    existing = state.kb_retrievers.get(kb["id"])
    if existing is not None:
        return existing
    return _reload_kb_index(state, kb)


def register_studio_routes(app: Any, state: Any) -> None:
    """Attach auth, admin, device, safe avatar media, and zero-build admin UI routes."""
    limiter = LoginRateLimiter()
    admin_web_dir = resolve_repo_path("web") / "admin"

    auth_router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
    admin_router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
    device_router = APIRouter(prefix="/api/v1/device", tags=["device"])

    # ── Auth Endpoints ───────────────────────────────────────────────

    @auth_router.get("/state")
    def auth_state(request: Request) -> dict[str, Any]:
        store: StudioStore = state.store
        setup_required = store.count_admins() == 0
        if state.auth_mode == "off":
            return {
                "auth_mode": "off",
                "setup_required": False,
                "authenticated": True,
                "username": "local-loopback",
                "csrf_token": "",
            }
        session = store.get_session_by_token(request.cookies.get(SESSION_COOKIE_NAME))
        return {
            "auth_mode": "on",
            "setup_required": setup_required,
            "authenticated": session is not None,
            "username": session["username"] if session else None,
            "csrf_token": session["csrf_token"] if session else None,
        }

    @auth_router.post("/setup")
    def auth_setup(request: Request, body: SetupRequest) -> Response:
        store: StudioStore = state.store
        if store.count_admins() > 0:
            return api_error(409, "SETUP_CLOSED", "管理员已初始化，/setup 入口已永久关闭")
        try:
            validate_password(body.password)
            pw_hash = hash_password(body.password)
            admin = store.create_admin(body.username, pw_hash)
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

        raw_token, sess = store.create_session(admin["id"], ttl_days=state.config.admin.session_ttl_days)
        resp = JSONResponse(
            status_code=201,
            content={
                "ok": True,
                "authenticated": True,
                "username": admin["username"],
                "csrf_token": sess["csrf_token"],
            },
        )
        _set_session_cookie(
            resp,
            request,
            raw_token,
            ttl_days=state.config.admin.session_ttl_days,
            cookie_secure=state.config.admin.cookie_secure,
        )
        return resp

    @auth_router.post("/login")
    def auth_login(request: Request, body: LoginRequest) -> Response:
        store: StudioStore = state.store
        if store.count_admins() == 0:
            return api_error(403, "SETUP_REQUIRED", "请先前往 /setup 创建管理员账号")
        ip = _client_ip(request)
        if limiter.is_blocked(ip, body.username):
            return api_error(429, "RATE_LIMITED", "登录失败次数过多，请稍后再试")
        admin = store.get_admin_for_login(body.username)
        if admin is None or not admin.get("is_active") or not verify_password(body.password, admin["password_hash"]):
            limiter.record_failure(ip, body.username)
            return api_error(401, "INVALID_CREDENTIALS", "用户名或密码错误")

        limiter.reset(ip, body.username)
        raw_token, sess = store.create_session(admin["id"], ttl_days=state.config.admin.session_ttl_days)
        resp = JSONResponse(
            status_code=200,
            content={
                "ok": True,
                "authenticated": True,
                "username": admin["username"],
                "csrf_token": sess["csrf_token"],
            },
        )
        _set_session_cookie(
            resp,
            request,
            raw_token,
            ttl_days=state.config.admin.session_ttl_days,
            cookie_secure=state.config.admin.cookie_secure,
        )
        return resp

    @auth_router.post("/logout")
    def auth_logout(request: Request) -> Response:
        if state.auth_mode == "on":
            _sess, err = check_admin_access(request, state, require_csrf=True)
            if err is not None:
                return err
            state.store.delete_session_by_token(request.cookies.get(SESSION_COOKIE_NAME))
        resp = JSONResponse(status_code=200, content={"ok": True})
        _clear_session_cookie(resp)
        return resp

    # ── Roles ────────────────────────────────────────────────────────

    @admin_router.get("/roles")
    def admin_list_roles(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        return JSONResponse({"roles": state.store.list_roles()})

    @admin_router.post("/roles")
    def admin_create_role(request: Request, body: RoleCreateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            role = state.store.create_role(
                name=body.name,
                description=body.description,
                avatar_id=body.avatar_id,
                voice_id=body.voice_id,
                knowledge_base_id=body.knowledge_base_id,
                system_prompt=body.system_prompt,
                opening_line=body.opening_line,
                emotion_profile=body.emotion_profile,
                is_enabled=body.is_enabled,
            )
            return JSONResponse(status_code=201, content={"role": role})
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.put("/roles/{role_id}")
    def admin_update_role(request: Request, role_id: str, body: RoleUpdateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        kb_arg: str | None = "__KEEP__"
        if body.clear_knowledge_base:
            kb_arg = None
        elif body.knowledge_base_id is not None:
            kb_arg = body.knowledge_base_id or None
        try:
            role = state.store.update_role(
                role_id,
                name=body.name,
                description=body.description,
                avatar_id=body.avatar_id,
                voice_id=body.voice_id,
                knowledge_base_id=kb_arg,
                system_prompt=body.system_prompt,
                opening_line=body.opening_line,
                emotion_profile=body.emotion_profile,
                is_enabled=body.is_enabled,
            )
            return JSONResponse({"role": role})
        except KeyError:
            return api_error(404, "NOT_FOUND", "角色不存在")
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

    # ── Avatars ──────────────────────────────────────────────────────

    @admin_router.get("/avatars")
    def admin_list_avatars(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        return JSONResponse({"avatars": state.store.list_avatars()})

    @admin_router.post("/avatars/import")
    async def admin_import_avatar(
        request: Request,
        file: UploadFile = File(...),
        avatar_key: str = Form(...),
        display_name: str = Form(""),
        avatar_style: str = Form("realistic"),
        lip_mode: str = Form("closed_lips"),
    ) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        max_bytes = 200 * 1024 * 1024
        raw = await file.read(max_bytes + 1)
        if len(raw) > max_bytes:
            return api_error(422, "PAYLOAD_TOO_LARGE", "上传文件超过 200 MiB 限制")
        try:
            imported = import_avatar_payload(
                filename=file.filename or "",
                raw_bytes=raw,
                avatar_key=avatar_key,
                display_name=display_name or avatar_key,
                data_root=state.data_root,
                avatar_style=avatar_style,
                lip_mode=lip_mode,
            )
            av = state.store.create_avatar(**imported)
            return JSONResponse(status_code=201, content={"avatar": av})
        except ValueError as exc:
            return api_error(422, "IMPORT_INVALID", str(exc))

    @admin_router.patch("/avatars/{avatar_id}")
    def admin_patch_avatar(request: Request, avatar_id: str, body: AvatarPatchRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            av = state.store.update_avatar(
                avatar_id, display_name=body.display_name, is_enabled=body.is_enabled
            )
            return JSONResponse({"avatar": av})
        except KeyError:
            return api_error(404, "NOT_FOUND", "形象不存在")

    @admin_router.delete("/avatars/{avatar_id}")
    def admin_delete_avatar(request: Request, avatar_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            removed = state.store.delete_avatar(avatar_id)
            if removed["source_type"] == "local_import":
                target = (state.store.base_dir / removed["storage_dir"]).resolve()
                avatars_root = (state.data_root / "avatars").resolve()
                if avatars_root in target.parents and target.exists():
                    shutil.rmtree(target, ignore_errors=True)
            return JSONResponse({"ok": True})
        except KeyError:
            return api_error(404, "NOT_FOUND", "形象不存在")
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    # ── Voices ───────────────────────────────────────────────────────

    @admin_router.get("/voices")
    def admin_list_voices(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        return JSONResponse(
            {
                "voices": state.store.list_voices(),
                "openai_tts_configured": bool(state.config.tts.openai_tts.api_key),
            }
        )

    @admin_router.post("/voices")
    def admin_create_voice(request: Request, body: VoiceCreateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            vc = state.store.create_voice(
                voice_key=body.voice_key,
                display_name=body.display_name,
                provider=body.provider,
                provider_voice=body.provider_voice,
                language=body.language,
                rate=body.rate,
                sample_text=body.sample_text,
                is_enabled=body.is_enabled,
            )
            return JSONResponse(status_code=201, content={"voice": vc})
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.put("/voices/{voice_id}")
    def admin_update_voice(request: Request, voice_id: str, body: VoiceUpdateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            vc = state.store.update_voice(
                voice_id,
                display_name=body.display_name,
                provider_voice=body.provider_voice,
                language=body.language,
                rate=body.rate,
                sample_text=body.sample_text,
                is_enabled=body.is_enabled,
            )
            return JSONResponse({"voice": vc})
        except KeyError:
            return api_error(404, "NOT_FOUND", "音色不存在")
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.delete("/voices/{voice_id}")
    def admin_delete_voice(request: Request, voice_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            state.store.delete_voice(voice_id)
            return JSONResponse({"ok": True})
        except KeyError:
            return api_error(404, "NOT_FOUND", "音色不存在")
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    # ── Knowledge Bases & Docs ───────────────────────────────────────

    @admin_router.get("/knowledge-bases")
    def admin_list_kbs(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        return JSONResponse({"knowledge_bases": state.store.list_knowledge_bases()})

    @admin_router.post("/knowledge-bases")
    def admin_create_kb(request: Request, body: KBCreateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            kb = state.store.create_knowledge_base(
                name=body.name,
                description=body.description,
                top_k=body.top_k,
                is_enabled=body.is_enabled,
            )
            _kb_abs_dir(state, kb)
            return JSONResponse(status_code=201, content={"knowledge_base": kb})
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.put("/knowledge-bases/{kb_id}")
    def admin_update_kb(request: Request, kb_id: str, body: KBUpdateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            kb = state.store.update_knowledge_base(
                kb_id,
                name=body.name,
                description=body.description,
                top_k=body.top_k,
                is_enabled=body.is_enabled,
            )
            return JSONResponse({"knowledge_base": kb})
        except KeyError:
            return api_error(404, "NOT_FOUND", "知识库不存在")
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.delete("/knowledge-bases/{kb_id}")
    def admin_delete_kb(request: Request, kb_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            removed = state.store.delete_knowledge_base(kb_id)
            state.kb_retrievers.pop(kb_id, None)
            target = (state.data_root / "knowledge" / kb_id).resolve()
            kb_root = (state.data_root / "knowledge").resolve()
            if kb_root in target.parents and target.exists():
                shutil.rmtree(target, ignore_errors=True)
            return JSONResponse({"ok": True, "deleted": removed["id"]})
        except KeyError:
            return api_error(404, "NOT_FOUND", "知识库不存在")

    @admin_router.get("/knowledge-bases/{kb_id}/docs")
    def admin_list_kb_docs(request: Request, kb_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        kb = state.store.get_knowledge_base(kb_id)
        if kb is None:
            return api_error(404, "NOT_FOUND", "知识库不存在")
        return JSONResponse({"docs": state.store.list_knowledge_docs(kb_id)})

    @admin_router.post("/knowledge-bases/{kb_id}/docs")
    async def admin_upload_kb_doc(request: Request, kb_id: str, file: UploadFile = File(...)) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        kb = state.store.get_knowledge_base(kb_id)
        if kb is None:
            return api_error(404, "NOT_FOUND", "知识库不存在")
        try:
            safe_name = validate_safe_filename(file.filename or "", allowed_exts=ALLOWED_KB_EXTENSIONS)
        except ValueError as exc:
            return api_error(422, "INVALID_FILENAME", str(exc))

        raw = await file.read(MAX_KB_DOC_BYTES + 1)
        if not raw:
            return api_error(422, "EMPTY_FILE", "文档内容不能为空")
        if len(raw) > MAX_KB_DOC_BYTES:
            return api_error(422, "FILE_TOO_LARGE", "单文件大小不得超过 2 MiB")
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError:
            return api_error(422, "INVALID_ENCODING", "仅支持 UTF-8 编码的 .md / .txt / .json 文件")

        docs_dir = _kb_abs_dir(state, kb)
        dest = (docs_dir / safe_name).resolve()
        if dest.parent != docs_dir:
            return api_error(422, "INVALID_FILENAME", "检测到非法路径")
        dest.write_bytes(raw)
        doc = state.store.upsert_knowledge_doc(kb_id, safe_name, raw)
        _reload_kb_index(state, kb)
        return JSONResponse(status_code=201, content={"doc": doc})

    def _read_doc_impl(kb_id: str | None, doc_id: str) -> Response:
        doc = state.store.get_knowledge_doc(doc_id, kb_id=kb_id)
        if doc is None:
            return api_error(404, "NOT_FOUND", "文档不存在")
        kb = state.store.get_knowledge_base(doc["kb_id"])
        if kb is None:
            return api_error(404, "NOT_FOUND", "知识库不存在")
        docs_dir = _kb_abs_dir(state, kb)
        path = (docs_dir / doc["filename"]).resolve()
        content = path.read_text(encoding="utf-8", errors="ignore") if path.is_file() else ""
        return JSONResponse({"doc": {**doc, "content": content}})

    def _update_doc_impl(kb_id: str | None, doc_id: str, body: KBDocUpdateRequest) -> Response:
        doc = state.store.get_knowledge_doc(doc_id, kb_id=kb_id)
        if doc is None:
            return api_error(404, "NOT_FOUND", "文档不存在")
        kb = state.store.get_knowledge_base(doc["kb_id"])
        if kb is None:
            return api_error(404, "NOT_FOUND", "知识库不存在")
        target_name = body.filename or doc["filename"]
        try:
            safe_name = validate_safe_filename(target_name, allowed_exts=ALLOWED_KB_EXTENSIONS)
        except ValueError as exc:
            return api_error(422, "INVALID_FILENAME", str(exc))
        raw = body.content.encode("utf-8")
        if len(raw) > MAX_KB_DOC_BYTES:
            return api_error(422, "FILE_TOO_LARGE", "单文件大小不得超过 2 MiB")
        docs_dir = _kb_abs_dir(state, kb)
        old_path = (docs_dir / doc["filename"]).resolve()
        new_path = (docs_dir / safe_name).resolve()
        if new_path.parent != docs_dir:
            return api_error(422, "INVALID_FILENAME", "检测到非法路径")
        try:
            updated = state.store.update_knowledge_doc_meta(doc_id, filename=safe_name, raw_bytes=raw)
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))
        if old_path != new_path and old_path.is_file():
            old_path.unlink(missing_ok=True)
        new_path.write_bytes(raw)
        _reload_kb_index(state, kb)
        return JSONResponse({"doc": {**updated, "content": body.content}})

    def _delete_doc_impl(kb_id: str | None, doc_id: str) -> Response:
        doc = state.store.get_knowledge_doc(doc_id, kb_id=kb_id)
        if doc is None:
            return api_error(404, "NOT_FOUND", "文档不存在")
        kb = state.store.get_knowledge_base(doc["kb_id"])
        state.store.delete_knowledge_doc(doc_id)
        if kb is not None:
            docs_dir = _kb_abs_dir(state, kb)
            (docs_dir / doc["filename"]).resolve().unlink(missing_ok=True)
            _reload_kb_index(state, kb)
        return JSONResponse({"ok": True})

    @admin_router.get("/knowledge-bases/{kb_id}/docs/{doc_id}")
    def admin_get_kb_doc(request: Request, kb_id: str, doc_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        return err if err is not None else _read_doc_impl(kb_id, doc_id)

    @admin_router.put("/knowledge-bases/{kb_id}/docs/{doc_id}")
    def admin_put_kb_doc(request: Request, kb_id: str, doc_id: str, body: KBDocUpdateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        return err if err is not None else _update_doc_impl(kb_id, doc_id, body)

    @admin_router.delete("/knowledge-bases/{kb_id}/docs/{doc_id}")
    def admin_del_kb_doc(request: Request, kb_id: str, doc_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        return err if err is not None else _delete_doc_impl(kb_id, doc_id)

    # Shorthand aliases per PRD §6.2
    @admin_router.get("/docs/{doc_id}")
    def admin_get_doc_alias(request: Request, doc_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        return err if err is not None else _read_doc_impl(None, doc_id)

    @admin_router.put("/docs/{doc_id}")
    def admin_put_doc_alias(request: Request, doc_id: str, body: KBDocUpdateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        return err if err is not None else _update_doc_impl(None, doc_id, body)

    @admin_router.delete("/docs/{doc_id}")
    def admin_del_doc_alias(request: Request, doc_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        return err if err is not None else _delete_doc_impl(None, doc_id)

    @admin_router.post("/knowledge-bases/{kb_id}/search")
    def admin_search_kb(request: Request, kb_id: str, body: KBSearchRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        kb = state.store.get_knowledge_base(kb_id)
        if kb is None:
            return api_error(404, "NOT_FOUND", "知识库不存在")
        retriever = _get_kb_retriever(state, kb)
        hits = retriever.retrieve(body.query, top_k=body.top_k or kb["top_k"])
        return JSONResponse(
            {
                "hits": [
                    {
                        "source": h.source,
                        "title": h.title,
                        "score": h.score,
                        "content": h.content,
                    }
                    for h in hits
                ]
            }
        )

    # ── Devices ──────────────────────────────────────────────────────

    @admin_router.get("/devices")
    def admin_list_devices(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        devs = state.store.list_devices(
            offline_after_seconds=state.config.admin.device_offline_seconds
        )
        return JSONResponse({"devices": devs})

    @admin_router.post("/devices")
    def admin_create_device(request: Request, body: DeviceCreateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            dev, raw_token = state.store.create_device(
                body.device_name,
                body.device_type,
                role_id=body.role_id,
                notes=body.notes,
            )
            return JSONResponse(status_code=201, content={"device": dev, "device_token": raw_token})
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.patch("/devices/{device_id}")
    def admin_patch_device(request: Request, device_id: str, body: DevicePatchRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            dev = state.store.update_device(
                device_id,
                device_name=body.device_name,
                device_type=body.device_type,
                notes=body.notes,
            )
            return JSONResponse({"device": dev})
        except KeyError:
            return api_error(404, "NOT_FOUND", "设备不存在")
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.delete("/devices/{device_id}")
    def admin_delete_device(request: Request, device_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            state.store.delete_device(device_id)
            return JSONResponse({"ok": True})
        except KeyError:
            return api_error(404, "NOT_FOUND", "设备不存在")

    @admin_router.post("/devices/{device_id}/rotate-token")
    def admin_rotate_device_token(request: Request, device_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            dev, raw_token = state.store.rotate_device_token(device_id)
            return JSONResponse({"device": dev, "device_token": raw_token})
        except KeyError:
            return api_error(404, "NOT_FOUND", "设备不存在")

    @admin_router.post("/devices/{device_id}/revoke")
    def admin_revoke_device(request: Request, device_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            dev = state.store.revoke_device(device_id)
            return JSONResponse({"device": dev})
        except KeyError:
            return api_error(404, "NOT_FOUND", "设备不存在")

    @admin_router.post("/devices/{device_id}/role")
    def admin_assign_device_role(request: Request, device_id: str, body: DeviceRoleAssignRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            dev = state.store.assign_device_role(device_id, body.role_id)
            return JSONResponse({"device": dev})
        except KeyError as exc:
            return api_error(404, "NOT_FOUND", str(exc))

    # ── Workers Health ───────────────────────────────────────────────

    @admin_router.get("/workers/health")
    def admin_workers_health(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        local_gpu = detect_nvidia_gpu(timeout_s=2.0)
        worker_url = state.config.lipsync.livetalking.base_url
        worker_info = (
            probe_worker_health(worker_url, timeout_s=1.5)
            if state.config.lipsync.backend != "mock"
            else {
                "reachable": False,
                "url": worker_url,
                "status_code": 0,
                "model": "",
                "active_sessions": 0,
                "license_notice": None,
                "error": "running in mock mode",
            }
        )
        return JSONResponse(
            {
                "backend": state.config.lipsync.backend,
                "runtime_mode": state.runtime_mode,
                "active_sessions": len(state.sessions),
                "license_notice": license_notice_for_backend(state.config.lipsync.backend),
                "local_gpu": local_gpu,
                "worker": worker_info,
            }
        )

    # ── Settings (non-sensitive persisted; API key memory-only) ──────

    @admin_router.get("/settings")
    def admin_get_settings(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        saved = state.store.list_settings()
        return JSONResponse(
            {
                "settings": saved,
                "runtime": {
                    "llm_base_url": state.llm.base_url,
                    "llm_model": state.llm.model,
                    "has_llm_key": state.llm.is_configured,
                    "tts_provider": state.config.active_tts_provider,
                    "lipsync_backend": state.config.lipsync.backend,
                    "default_avatar": state.config.server.default_avatar,
                    "auth_mode": state.auth_mode,
                    "api_key_persistence": "memory_only",
                },
            }
        )

    @admin_router.put("/settings")
    async def admin_put_settings(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            body = await request.json()
        except ValueError:
            return api_error(422, "INVALID_JSON", "请求体必须是有效的 JSON")
        if not isinstance(body, dict):
            return api_error(422, "INVALID_JSON", "请求体必须是对象")

        # Update in-memory API key only (D2 red line: NEVER persisted to SQLite/disk)
        api_key_updated = False
        if "api_key" in body and body["api_key"] is not None:
            key_val = str(body["api_key"]).strip()
            state.llm.configure(api_key=key_val)
            state.config.tts.openai_tts.api_key = key_val
            state.config.asr.openai_whisper.api_key = key_val
            api_key_updated = True

        allowed_persistent_keys = {
            "runtime.llm_base_url",
            "runtime.llm_model",
            "runtime.tts_provider",
            "runtime.default_avatar",
            "ui.lang",
        }
        persisted_keys: list[str] = []
        for k, v in body.items():
            if k == "api_key":
                continue
            if k not in allowed_persistent_keys:
                continue
            try:
                state.store.set_setting(k, v, is_secret=False)
                persisted_keys.append(k)
            except ValueError as exc:
                return api_error(422, "SECRET_FORBIDDEN", str(exc))

            if k == "runtime.llm_base_url" and v:
                state.llm.configure(base_url=str(v).strip())
            elif k == "runtime.llm_model" and v:
                state.llm.configure(model=str(v).strip())
            elif k == "runtime.tts_provider" and v:
                prov = str(v).strip()
                if not state.registries.tts.available(prov):
                    return api_error(422, "VALIDATION_ERROR", f"TTS provider '{prov}' is not available")
                state.config.tts.provider = prov
                state.config.tts.enabled = prov != "off"
            elif k == "runtime.default_avatar" and v:
                state.config.server.default_avatar = str(v).strip()

        return JSONResponse(
            {
                "ok": True,
                "persisted_keys": persisted_keys,
                "api_key_updated": api_key_updated,
                "api_key_persisted": False,
                "has_llm_key": state.llm.is_configured,
            }
        )

    # ── Device Endpoints (Bearer Token ONLY) ─────────────────────────

    @device_router.post("/heartbeat")
    def device_heartbeat(request: Request, body: DeviceHeartbeatRequest) -> Response:
        dev, err = _authenticate_device(request, state)
        if err is not None:
            return err
        assert dev is not None
        updated = state.store.record_device_heartbeat(
            dev["id"],
            client_version=body.client_version,
            reported_role_id=body.role_id,
            client_ip=_client_ip(request),
        )
        assigned_role = state.store.get_role(updated["role_id"]) if updated.get("role_id") else state.store.get_default_role()
        return JSONResponse(
            {
                "ok": True,
                "device_id": updated["id"],
                "status": updated["status"],
                "assigned_role": _sanitize_role_for_client(assigned_role),
                "pending_role_id": updated.get("pending_role_id"),
                "server_mode": state.runtime_mode.get("mode", "mock"),
            }
        )

    @device_router.get("/role")
    def device_get_role(request: Request) -> Response:
        dev, err = _authenticate_device(request, state)
        if err is not None:
            return err
        assert dev is not None
        role_id = dev.get("pending_role_id") or dev.get("role_id")
        role = state.store.get_role(role_id) if role_id else state.store.get_default_role()
        return JSONResponse(
            {
                "ok": True,
                "device_id": dev["id"],
                "role": _sanitize_role_for_client(role),
                "pending_role_id": dev.get("pending_role_id"),
            }
        )

    app.include_router(auth_router)
    app.include_router(admin_router)
    app.include_router(device_router)

    # ── Safe read-only imported avatar media (NEVER expose data/talkalive.db!) ─

    @app.get("/data/avatars/{avatar_slug}/{filename}")
    def serve_imported_avatar_media(avatar_slug: str, filename: str) -> Response:
        if "/" in avatar_slug or "\\" in avatar_slug or ".." in avatar_slug:
            return api_error(422, "INVALID_PATH", "非法路径")
        try:
            safe_name = validate_safe_filename(filename, allowed_exts=ALLOWED_AVATAR_MEDIA_EXTS)
        except ValueError:
            return api_error(422, "INVALID_PATH", "非法文件名")
        avatars_root = (state.data_root / "avatars").resolve()
        file_path = (avatars_root / avatar_slug / safe_name).resolve()
        if avatars_root not in file_path.parents or not file_path.is_file():
            return api_error(404, "NOT_FOUND", "文件不存在")
        return FileResponse(file_path)

    # ── Zero-build Admin HTML Routes (mounted BEFORE catch-all `/`) ──

    @app.get("/setup")
    def setup_page(request: Request) -> Response:
        if state.auth_mode == "on" and state.store.count_admins() > 0:
            return RedirectResponse(url="/admin/login", status_code=302)
        return FileResponse(admin_web_dir / "setup.html")

    @app.get("/admin/login")
    def login_page(request: Request) -> Response:
        if state.auth_mode == "off":
            return RedirectResponse(url="/admin", status_code=302)
        if state.store.count_admins() == 0:
            return RedirectResponse(url="/setup", status_code=302)
        if state.store.get_session_by_token(request.cookies.get(SESSION_COOKIE_NAME)) is not None:
            return RedirectResponse(url="/admin", status_code=302)
        return FileResponse(admin_web_dir / "login.html")

    @app.get("/admin")
    @app.get("/admin/")
    def admin_index(request: Request) -> Response:
        if state.auth_mode == "on":
            if state.store.count_admins() == 0:
                return RedirectResponse(url="/setup", status_code=302)
            if state.store.get_session_by_token(request.cookies.get(SESSION_COOKIE_NAME)) is None:
                return RedirectResponse(url="/admin/login", status_code=302)
        return FileResponse(admin_web_dir / "index.html")

    @app.get("/admin/static/{asset_name}")
    def admin_static(asset_name: str) -> Response:
        if "/" in asset_name or "\\" in asset_name or ".." in asset_name:
            return api_error(404, "NOT_FOUND", "资源不存在")
        target = (admin_web_dir / asset_name).resolve()
        if target.parent != admin_web_dir.resolve() or not target.is_file():
            return api_error(404, "NOT_FOUND", "资源不存在")
        return FileResponse(target)
