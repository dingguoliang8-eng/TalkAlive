"""TalkAlive v1.1 Sprint A extended runtime routes: short-lived session tokens (tast_*) & REST /speak."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from runtime.admin.routers.deps import check_client_access
from runtime.admin.security import (
    api_error,
    constant_time_equals,
    extract_admin_token,
    generate_session_token,
    is_same_origin,
    validate_allowed_origins,
)
from runtime.contracts import AgentRequest
from runtime.emotions import EmotionTextFilter
from runtime.pipeline import _TurnAudioDelivery, sanitize_text_for_tts
from runtime.providers.lipsync.mock import MockLipSyncSession
from runtime.session_service import SessionRecord, get_session_or_404
from runtime.ws_handler import normalize_lang, serialize_event

logger = logging.getLogger(__name__)

ALLOWED_CHANNELS = {"stage", "embed", "obs", "kiosk", "api", "mcp"}


@dataclass
class SessionTokenRecord:
    token_hash: str
    token_prefix: str
    role_id: str
    expires_ts: float
    expires_at: str
    max_duration_s: int = 1800
    allowed_origins: list[str] = field(default_factory=list)
    allow_speak_inject: bool = False
    channel: str = "embed"
    active_session_id: str | None = None


class SessionTokenCreateRequest(BaseModel):
    role_id: str = Field(default="role_default", min_length=1, max_length=120)
    expires_in_s: int = Field(default=300, ge=30, le=3600)
    max_duration_s: int = Field(default=1800, ge=60, le=7200)
    allowed_origins: list[str] | None = None
    allow_speak_inject: bool = False
    channel: str = "embed"


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    mode: Literal["echo", "chat"] = "echo"
    emo: str | None = None
    interrupt: bool = False
    priority: Literal["normal", "high"] = "normal"
    lang: str | None = None
    turn_id: str | None = None


def prune_expired_session_tokens(state: Any) -> int:
    now = time.monotonic()
    tokens_map: dict[str, SessionTokenRecord] = state.session_tokens
    expired = [h for h, rec in list(tokens_map.items()) if rec.expires_ts <= now]
    for h in expired:
        tokens_map.pop(h, None)
    return len(expired)


def ensure_session_speak_queue(rec: SessionRecord) -> deque[dict[str, Any]]:
    q = getattr(rec, "speak_queue", None)
    if not isinstance(q, deque):
        q = deque()
        rec.speak_queue = q
    return q


async def _send_ws_event(rec: SessionRecord, payload: dict[str, Any]) -> None:
    ws = rec.active_ws
    if ws is None or not rec.ws_connected:
        return
    try:
        await ws.send_json(payload)
    except Exception as exc:
        logger.debug("speak ws broadcast ignored for %s: %s", rec.session_id, exc)


def _is_gpu_lipsync(rec: SessionRecord) -> bool:
    return (not isinstance(rec.lipsync, MockLipSyncSession)) and (
        str(getattr(rec.lipsync, "backend", "mock") or "mock").lower() != "mock"
    )


async def _execute_speak_item(state: Any, rec: SessionRecord, item: dict[str, Any]) -> None:
    turn_id = item["turn_id"]
    raw_text = str(item["text"] or "")
    mode = str(item.get("mode") or "echo")
    explicit_emo = item.get("emo")
    lang = normalize_lang(item.get("lang"))

    role = state.store.get_role(rec.role_id) if rec.role_id else state.store.get_default_role()
    profile = state._resolve_emotion_profile(role)
    rec.active_turn_id = turn_id
    rec.touch()

    if mode == "chat":
        pipe, leased_llm = state.acquire_pipeline(role_id=rec.role_id)
        rec.active_pipe = pipe
        req = AgentRequest(
            session_id=rec.session_id,
            turn_id=turn_id,
            text=raw_text,
            input_mode="text",
            emotion_profile=profile,
            history=list(rec.history),
            lang=lang,
        )
        full_answer = ""
        try:
            async for ev in pipe.run_turn(req, lipsync_session=rec.lipsync):
                await _send_ws_event(rec, serialize_event(ev))
                if ev.kind == "completed":
                    full_answer = ev.text
            if full_answer:
                rec.history.append({"role": "user", "content": raw_text})
                rec.history.append({"role": "assistant", "content": full_answer})
                if len(rec.history) > 40:
                    del rec.history[:-40]
        finally:
            if rec.active_turn_id == turn_id:
                rec.active_turn_id = None
                rec.active_pipe = None
            await state.release_model_instance(leased_llm)
        return

    # mode == "echo": bypass LLM, KB, Tools completely.
    emo_filter = EmotionTextFilter(profile)
    filtered_parts: list[str] = []
    detected_emos: list[str] = []
    for plain, cue in emo_filter.scan(raw_text, final=True):
        if plain:
            filtered_parts.append(plain)
        if cue is not None:
            detected_emos.append(cue[0])
    clean_raw = "".join(filtered_parts)
    clean_text = sanitize_text_for_tts(clean_raw) or clean_raw.strip()

    chosen_emo = explicit_emo or (
        detected_emos[0] if detected_emos else profile.fallback.default_speaking_emo
    )
    avatar_id = profile.avatar_id_for(chosen_emo) or profile.idle_avatar_id
    is_gpu = _is_gpu_lipsync(rec)

    try:
        if is_gpu:
            tts_factory, tts_voice = state._resolve_tts_factory_for_role(role)
            cancel_ev = asyncio.Event()
            delivery = _TurnAudioDelivery(
                lipsync_session=rec.lipsync,
                tts_factory=tts_factory,
                tts_voice=tts_voice,
                cancel_ev=cancel_ev,
                profile=profile,
            )
            await delivery.enqueue_emotion(avatar_id, immediate=True, emo=chosen_emo)
            await _send_ws_event(
                rec,
                {
                    "kind": "avatar.emotion",
                    "text": "",
                    "metadata": {
                        "emo": chosen_emo,
                        "source": "echo",
                        "seq": 1,
                        "turn_id": turn_id,
                        "avatar_id": avatar_id,
                        "lang": lang,
                    },
                },
            )
            await _send_ws_event(
                rec,
                {
                    "kind": "delta",
                    "text": clean_text,
                    "metadata": {"turn_id": turn_id, "lang": lang, "source": "echo"},
                },
            )
            if clean_text:
                await delivery.enqueue_sentence(clean_text)
            await delivery.finish()
            await _send_ws_event(
                rec,
                {
                    "kind": "completed",
                    "text": clean_text,
                    "metadata": {
                        "turn_id": turn_id,
                        "text_chars": len(clean_text),
                        "lang": lang,
                        "source": "echo",
                        "audio_played_by": "webrtc",
                    },
                },
            )
        else:
            # Mock mode: NEVER synthesize backend TTS (prevents double billing & double latency).
            await rec.lipsync.set_avatar(avatar_id, immediate=True)
            await _send_ws_event(
                rec,
                {
                    "kind": "avatar.emotion",
                    "text": "",
                    "metadata": {
                        "emo": chosen_emo,
                        "source": "echo",
                        "seq": 1,
                        "turn_id": turn_id,
                        "avatar_id": avatar_id,
                        "lang": lang,
                    },
                },
            )
            await _send_ws_event(
                rec,
                {
                    "kind": "delta",
                    "text": clean_text,
                    "metadata": {"turn_id": turn_id, "lang": lang, "source": "echo"},
                },
            )
            await _send_ws_event(
                rec,
                {
                    "kind": "completed",
                    "text": clean_text,
                    "metadata": {
                        "turn_id": turn_id,
                        "text_chars": len(clean_text),
                        "lang": lang,
                        "source": "echo",
                        "audio_played_by": "client_preview",
                    },
                },
            )
    finally:
        rec.touch()
        if rec.active_turn_id == turn_id:
            rec.active_turn_id = None


async def _drain_speak_queue(state: Any, rec: SessionRecord) -> None:
    q = ensure_session_speak_queue(rec)
    try:
        while q:
            item = q.popleft()
            await _execute_speak_item(state, rec, item)
    except asyncio.CancelledError:
        return
    except Exception as exc:
        logger.warning("speak queue worker error for %s: %s", rec.session_id, exc)
        await _send_ws_event(
            rec,
            {"kind": "error", "text": str(exc), "metadata": {"code": "SPEAK_ERROR"}},
        )
    finally:
        if rec.speak_worker_task is asyncio.current_task():
            rec.speak_worker_task = None


async def enqueue_speak(
    state: Any,
    rec: SessionRecord,
    *,
    text: str,
    mode: str = "echo",
    emo: str | None = None,
    interrupt: bool = False,
    priority: str = "normal",
    lang: str | None = None,
    turn_id: str | None = None,
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    role = state.store.get_role(rec.role_id) if rec.role_id else state.store.get_default_role()
    profile = state._resolve_emotion_profile(role)

    resolved_emo = (emo or "").strip() or None
    if resolved_emo is not None and resolved_emo not in profile.emotions:
        return None, api_error(
            422,
            "INVALID_EMOTION",
            f"Emotion '{resolved_emo}' is not defined in active role EmotionProfile ({sorted(profile.emotions.keys())})",
        )

    q = ensure_session_speak_queue(rec)
    max_queue = int(getattr(state, "speak_max_queue", 8) or 8)
    if not interrupt and len(q) >= max_queue:
        resp = api_error(
            429,
            "SPEAK_QUEUE_FULL",
            f"Speak queue is full ({max_queue}); retry later or pass interrupt=true.",
        )
        resp.headers["Retry-After"] = "2"
        return None, resp

    if interrupt:
        q.clear()
        if rec.speak_worker_task is not None and not rec.speak_worker_task.done():
            rec.speak_worker_task.cancel()
            await asyncio.gather(rec.speak_worker_task, return_exceptions=True)
            rec.speak_worker_task = None
        if rec.active_task is not None and not rec.active_task.done():
            rec.active_task.cancel()
            await asyncio.gather(rec.active_task, return_exceptions=True)
        leased_llm = None
        if rec.active_pipe is not None:
            target_pipe = rec.active_pipe
        else:
            target_pipe, leased_llm = state.acquire_pipeline(role_id=rec.role_id)
        try:
            await target_pipe.barge_in(rec.session_id, turn_id=rec.active_turn_id, lipsync_session=rec.lipsync)
        finally:
            await state.release_model_instance(leased_llm)

    resolved_turn_id = (turn_id or "").strip() or f"speak-{secrets.token_hex(4)}"
    item = {
        "turn_id": resolved_turn_id,
        "text": text,
        "mode": mode,
        "emo": resolved_emo,
        "lang": normalize_lang(lang),
    }

    worker_busy = rec.speak_worker_task is not None and not rec.speak_worker_task.done()
    if priority == "high":
        q.appendleft(item)
        queue_position = 1 if worker_busy else 0
    else:
        q.append(item)
        queue_position = len(q) if worker_busy else max(0, len(q) - 1)

    if not worker_busy:
        rec.speak_worker_task = asyncio.create_task(_drain_speak_queue(state, rec))

    return {
        "ok": True,
        "session_id": rec.session_id,
        "turn_id": resolved_turn_id,
        "mode": mode,
        "queued": bool(worker_busy or queue_position > 0),
        "queue_position": queue_position,
        "emo": resolved_emo or profile.fallback.default_speaking_emo,
    }, None


def _check_admin_token_only(request: Request, state: Any) -> JSONResponse | None:
    """Strictly require TALKALIVE_ADMIN_TOKEN for minting tast_*; tad_* / tast_* receive 403."""
    if state.auth_mode == "token":
        supplied, _from_query = extract_admin_token(request.headers, request.cookies, request.query_params)
        if constant_time_equals(supplied, state.admin_token):
            pass
        elif supplied or request.headers.get("authorization") or request.headers.get("x-device-token") or request.headers.get("x-session-token"):
            return api_error(
                403,
                "ADMIN_TOKEN_REQUIRED",
                "仅允许 TALKALIVE_ADMIN_TOKEN 签发短效会话令牌（禁止使用 tad_* 或 tast_*）",
            )
        else:
            return api_error(401, "ADMIN_TOKEN_REQUIRED", "请提供有效的 TALKALIVE_ADMIN_TOKEN")
    if not is_same_origin(
        request.headers.get("origin"),
        request.headers.get("referer"),
        request.headers.get("host"),
    ):
        return api_error(403, "ORIGIN_INVALID", "跨源请求被拒绝")
    return None


def register_v1_ext_routes(app: FastAPI, state: Any) -> None:
    router = APIRouter(prefix="/api/v1", tags=["v1.1"])

    @router.post("/session/token")
    def mint_session_token(request: Request, body: SessionTokenCreateRequest) -> Response:
        err = _check_admin_token_only(request, state)
        if err is not None:
            return err

        role = state.store.get_role(body.role_id)
        if role is None:
            return api_error(422, "VALIDATION_ERROR", f"Unknown role_id: {body.role_id}")
        if not role.get("is_enabled", True):
            return api_error(422, "ROLE_DISABLED", "该角色已停用，无法签发短效会话令牌")

        channel = str(body.channel or "embed").strip().lower()
        if channel not in ALLOWED_CHANNELS:
            return api_error(422, "VALIDATION_ERROR", f"Unsupported channel: {channel}")

        try:
            origins = (
                validate_allowed_origins(body.allowed_origins)
                if body.allowed_origins is not None
                else list(role.get("allowed_origins") or [])
            )
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

        prune_expired_session_tokens(state)
        if len(state.session_tokens) >= state.max_session_tokens:
            return api_error(
                429,
                "SESSION_TOKEN_CAPACITY_EXCEEDED",
                f"短效会话令牌数量已达内存上限 ({state.max_session_tokens})，请稍后重试",
            )

        raw_token, token_hash, token_prefix = generate_session_token()
        expires_ts = time.monotonic() + float(body.expires_in_s)
        expires_at = (
            datetime.now(timezone.utc) + timedelta(seconds=int(body.expires_in_s))
        ).strftime("%Y-%m-%dT%H:%M:%SZ")

        rec = SessionTokenRecord(
            token_hash=token_hash,
            token_prefix=token_prefix,
            role_id=role["id"],
            expires_ts=expires_ts,
            expires_at=expires_at,
            max_duration_s=int(body.max_duration_s),
            allowed_origins=origins,
            allow_speak_inject=bool(body.allow_speak_inject),
            channel=channel,
        )
        state.session_tokens[token_hash] = rec
        return JSONResponse(
            status_code=201,
            content={
                "token": raw_token,
                "token_prefix": token_prefix,
                "role_id": rec.role_id,
                "expires_at": expires_at,
                "max_duration_s": rec.max_duration_s,
                "allowed_origins": list(rec.allowed_origins),
                "allow_speak_inject": rec.allow_speak_inject,
                "channel": rec.channel,
            },
        )

    @router.post("/session/{session_id}/speak")
    async def speak_session(request: Request, session_id: str, body: SpeakRequest) -> Response:
        principal, err = check_client_access(request, state)
        if err is not None:
            return err
        assert principal is not None
        rec = get_session_or_404(state, session_id)
        if (
            state.auth_mode == "token"
            and principal.get("kind") != "admin"
            and rec.owner_token_hash
            and not constant_time_equals(principal.get("token_hash"), rec.owner_token_hash)
        ):
            return api_error(403, "SESSION_FORBIDDEN", "无权操作其他终端的会话")
        if not rec.allow_speak_inject or not principal.get("allow_speak_inject", True):
            return api_error(
                403,
                "SPEAK_INJECT_FORBIDDEN",
                "当前会话未授权 /speak 外部驱动播报（公开嵌入会话默认禁止）",
            )
        payload, speak_err = await enqueue_speak(
            state,
            rec,
            text=body.text,
            mode=body.mode,
            emo=body.emo,
            interrupt=body.interrupt,
            priority=body.priority,
            lang=body.lang,
            turn_id=body.turn_id,
        )
        if speak_err is not None:
            return speak_err
        assert payload is not None
        return JSONResponse(status_code=202, content=payload)

    app.include_router(router)
