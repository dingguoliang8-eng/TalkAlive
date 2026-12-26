###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Removed admin UI and business-specific avatar groups
#    - Added /api/pcm_stream WebSocket route (PCM v1)
#    - Added immediate boolean support on /set_avatar for frame-anchor switching
#    - Added QuickTalk engine label on /api/avatars and /health probe
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
###############################################################################

import json

import aiohttp
from aiohttp import web

from server.session_manager import session_manager
from utils.logger import logger


def json_ok(data=None):
    body = {"code": 0, "msg": "ok"}
    if data is not None:
        body["data"] = data
    return web.Response(
        content_type="application/json",
        text=json.dumps(body),
    )


def json_error(msg: str, code: int = -1):
    return web.Response(
        content_type="application/json",
        text=json.dumps({"code": code, "msg": str(msg)}),
    )


def get_session(request, sessionid: str):
    return session_manager.get_session(sessionid)


async def health(request):
    opt = request.app.get("opt")
    return json_ok(
        {
            "status": "ok",
            "model": getattr(opt, "model", ""),
            "default_avatar": getattr(opt, "avatar_id", ""),
            "active_sessions": len(session_manager.sessions),
        }
    )


async def interrupt_talk(request):
    try:
        params = await request.json()
        sessionid = str(params.get("sessionid", "")).strip()
        avatar_session = get_session(request, sessionid)
        if avatar_session is None:
            return json_error("session not found")
        avatar_session.flush_talk()
        return json_ok()
    except Exception as exc:
        logger.exception("interrupt_talk exception:")
        return json_error(str(exc))


async def set_avatar(request):
    """Switch avatar pose inside an active session with frame-anchor or immediate mode."""
    try:
        params = await request.json()
        immediate = params.get("immediate", False)
        if not isinstance(immediate, bool):
            return json_error("immediate must be a boolean")
        sessionid = str(params.get("sessionid", "")).strip()
        avatar_session = get_session(request, sessionid)
        if avatar_session is None:
            return json_error("session not found")
        if hasattr(avatar_session, "set_active_avatar"):
            active = avatar_session.set_active_avatar(
                str(params.get("avatarid") or "").strip(),
                immediate=immediate,
            )
        else:
            active = getattr(avatar_session.opt, "avatar_id", "")
        return json_ok({"avatar_id": active})
    except Exception as exc:
        logger.exception("set_avatar exception:")
        return json_error(str(exc))


async def is_speaking(request):
    try:
        params = await request.json()
        sessionid = str(params.get("sessionid", "")).strip()
        avatar_session = get_session(request, sessionid)
        if avatar_session is None:
            return json_error("session not found")
        return json_ok({"speaking": bool(avatar_session.is_speaking())})
    except Exception as exc:
        logger.exception("is_speaking exception:")
        return json_error(str(exc))


async def list_avatars(request):
    opt = request.app["opt"]
    detect_model = request.app.get("detect_avatar_model")
    avatar_root = request.app.get("avatar_root")
    if detect_model is None or avatar_root is None or not avatar_root.is_dir():
        return json_ok({"default_avatar": opt.avatar_id, "avatars": [], "groups": []})

    engine_labels = {
        "musetalk": "MuseTalk",
        "quicktalk": "QuickTalk",
        "wav2lip": "Wav2Lip",
    }
    avatars = []
    for folder in sorted(avatar_root.iterdir()):
        if not folder.is_dir():
            continue
        try:
            model = detect_model(folder.name)
        except ValueError as exc:
            if folder.is_symlink() or "escapes" in str(exc):
                logger.warning("Skipping avatar '%s': %s", folder.name, exc)
            continue
        avatars.append(
            {
                "avatar_id": folder.name,
                "model": model,
                "label": f"[{engine_labels.get(model, model)}] {folder.name}",
            }
        )

    groups = [{"label": "Available Avatars", "avatars": avatars}] if avatars else []
    return json_ok({"default_avatar": opt.avatar_id, "avatars": avatars, "groups": groups})


async def close_session(request):
    try:
        params = await request.json()
    except (ValueError, aiohttp.ContentTypeError):
        return json_error("Invalid JSON")
    raw_sid = params.get("sessionid") if isinstance(params, dict) else None
    sessionid = str(raw_sid).strip() if raw_sid is not None else ""
    if not sessionid:
        return json_error("sessionid is required")
    closed = await request.app["rtc_manager"].close_session(sessionid)
    return json_ok({"closed": closed})


def setup_routes(app):
    """Register all minimal TalkAlive LiveTalking worker routes."""
    from server.bake_routes import setup_bake_routes
    from server.pcm_stream import pcm_stream

    app.router.add_get("/health", health)
    app.router.add_get("/api/pcm_stream", pcm_stream)
    app.router.add_post("/set_avatar", set_avatar)
    app.router.add_post("/interrupt_talk", interrupt_talk)
    app.router.add_post("/is_speaking", is_speaking)
    app.router.add_get("/api/avatars", list_avatars)
    app.router.add_post("/api/close_session", close_session)
    setup_bake_routes(app)
