"""Session lifecycle, disconnect grace reaping, WebRTC offer, and avatar recovery service."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException

from runtime.admin.security import utc_iso_now
from runtime.config import resolve_repo_path
from runtime.emotions import EmotionProfile, load_emotion_profile, resolve_emotion_profile_3level
from runtime.pipeline import TurnPipeline
from runtime.providers.factory import (
    CompositeKnowledgeProvider,
    build_provider_instance,
    resolve_secret,
    tts_supports_voice_clone,
)
from runtime.providers.knowledge.local_docs import LocalDocsKnowledge
from runtime.providers.knowledge.ragflow import RAGFlowKnowledgeProvider
from runtime.providers.lipsync.base import LipSyncSession
from runtime.providers.lipsync.livetalking import (
    LiveTalkingOfferTimeout,
    LiveTalkingSessionGone,
    is_unsupported_avatar_error,
)
from runtime.providers.tts.clone_common import TTSProviderError, safe_ref_audio_file_path

logger = logging.getLogger(__name__)

DEFAULT_SESSION_DISCONNECT_GRACE_S = 30.0


def resolve_disconnect_grace_s() -> float:
    """Resolve WS disconnect reconnect grace period from TALKALIVE_SESSION_DISCONNECT_GRACE_S."""
    raw = os.environ.get("TALKALIVE_SESSION_DISCONNECT_GRACE_S", "").strip()
    if not raw:
        return DEFAULT_SESSION_DISCONNECT_GRACE_S
    try:
        return max(0.0, float(raw))
    except ValueError:
        return DEFAULT_SESSION_DISCONNECT_GRACE_S


@dataclass
class SessionRecord:
    session_id: str
    lipsync: LipSyncSession
    history: list[dict[str, Any]] = field(default_factory=list)
    active_task: asyncio.Task[None] | None = None
    active_turn_id: str | None = None
    active_pipe: TurnPipeline | None = None
    role_id: str | None = None
    locked_role_id: str | None = None
    owner_kind: str = "anonymous"
    owner_token_hash: str | None = None
    device_id: str | None = None
    allowed_origins: list[str] = field(default_factory=list)
    expires_at: float | None = None
    allow_speak_inject: bool = True
    channel: str = "stage"
    session_token_hash: str | None = None
    speak_queue: Any = None
    speak_worker_task: asyncio.Task[None] | None = None
    resolved_avatar: str | None = None
    active_ws: Any = None
    ws_epoch: int = 0
    ws_connected: bool = False
    ws_disconnected_at: float | None = None
    worker_avatars: list[str] | None = None
    worker_avatars_ts: float = 0.0
    created_ts: float = field(default_factory=time.monotonic)
    last_active_ts: float = field(default_factory=time.monotonic)
    created_at: str = field(default_factory=utc_iso_now)
    last_active_at: str = field(default_factory=utc_iso_now)

    def touch(self) -> None:
        self.last_active_ts = time.monotonic()
        self.last_active_at = utc_iso_now()


async def cancel_session_speak_queue(rec: SessionRecord) -> int:
    """Clear pending /speak queue items and cancel any running speak worker task."""
    cleared = 0
    q = getattr(rec, "speak_queue", None)
    if q is not None:
        cleared = len(q)
        q.clear()
    task = getattr(rec, "speak_worker_task", None)
    if task is not None and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    rec.speak_worker_task = None
    return cleared


async def close_session(state: Any, session_id: str) -> bool:
    rec = state.sessions.pop(session_id, None)
    if rec is None:
        return False
    if rec.active_turn_id:
        try:
            if rec.active_pipe is not None:
                await rec.active_pipe.barge_in(session_id, turn_id=rec.active_turn_id)
            else:
                await state.llm.interrupt(rec.active_turn_id)
        except Exception as exc:
            logger.debug("close_session barge_in ignored for %s: %s", session_id, exc)
    if rec.active_task is not None and not rec.active_task.done():
        rec.active_task.cancel()
    await cancel_session_speak_queue(rec)
    if rec.session_token_hash and isinstance(getattr(state, "session_tokens", None), dict):
        tok_rec = state.session_tokens.get(rec.session_token_hash)
        if tok_rec is not None and getattr(tok_rec, "active_session_id", None) == session_id:
            tok_rec.active_session_id = None
    ws = rec.active_ws
    rec.active_ws = None
    rec.ws_connected = False
    if ws is not None:
        try:
            await ws.close(code=1000, reason="Session closed")
        except Exception as exc:
            logger.debug("close_session ws.close ignored for %s: %s", session_id, exc)
    try:
        await rec.lipsync.close()
    except Exception as exc:
        logger.debug("close_session lipsync.close ignored for %s: %s", session_id, exc)
    return True


async def reset_session_context(
    state: Any,
    session_id: str,
    *,
    turn_id: str | None = None,
) -> SessionRecord | None:
    """Clear conversation context in-place without closing WebSocket or WebRTC."""
    rec = state.sessions.get(session_id)
    if rec is None:
        return None
    target_turn = turn_id or rec.active_turn_id
    active_pipe = rec.active_pipe
    active_task = rec.active_task
    active_llm = getattr(active_pipe, "llm", None) if active_pipe is not None else None
    leased_llm = None
    if active_pipe is not None:
        target_pipe = active_pipe
    elif target_turn:
        target_pipe, leased_llm = state.acquire_pipeline(role_id=rec.role_id)
    else:
        target_pipe = None
    if target_pipe is not None and target_turn:
        try:
            await target_pipe.barge_in(session_id, turn_id=target_turn, lipsync_session=rec.lipsync)
        except Exception as exc:
            logger.debug("reset_session_context barge_in ignored for %s: %s", session_id, exc)
        finally:
            await state.release_model_instance(leased_llm)
    if active_task is not None and not active_task.done():
        active_task.cancel()
        await asyncio.gather(active_task, return_exceptions=True)
    await cancel_session_speak_queue(rec)
    rec.active_turn_id = None
    rec.active_pipe = None
    rec.history.clear()
    seen_llms: set[int] = set()
    candidates: list[Any] = [active_llm, getattr(state, "llm", None)]
    try:
        role = state.store.get_role(rec.role_id) if rec.role_id else state.store.get_default_role()
        candidates.append(state._resolve_llm_for_role(role))
    except Exception as exc:
        logger.debug("reset_session_context llm resolve skipped for %s: %s", session_id, exc)
    for llm in candidates:
        if llm is None or id(llm) in seen_llms:
            continue
        seen_llms.add(id(llm))
        reset_fn = getattr(llm, "reset_session", None)
        if callable(reset_fn):
            try:
                reset_fn(session_id)
            except Exception as exc:
                logger.debug("reset_session_context llm.reset_session ignored for %s: %s", session_id, exc)
    rec.touch()
    return rec


def _is_session_expired(state: Any, rec: SessionRecord, now: float) -> bool:
    if rec.expires_at is not None and now >= rec.expires_at:
        return True
    if rec.active_task is not None and not rec.active_task.done():
        return False
    has_ws = bool(getattr(rec, "ws_connected", False))
    grace_s = float(getattr(state, "session_disconnect_grace_s", DEFAULT_SESSION_DISCONNECT_GRACE_S))
    if not has_ws and rec.ws_disconnected_at is not None:
        return (now - rec.ws_disconnected_at) >= grace_s
    idle_for = now - rec.last_active_ts
    orphan_ttl_s = min(state.session_idle_ttl_s, 60.0)
    ttl = state.session_idle_ttl_s if has_ws else orphan_ttl_s
    return idle_for >= ttl


async def reap_idle_sessions(state: Any) -> int:
    now = time.monotonic()
    reaped = 0
    for sid, rec in list(state.sessions.items()):
        if _is_session_expired(state, rec, now):
            if await close_session(state, sid):
                reaped += 1
    return reaped


async def list_sessions_summary(state: Any) -> dict[str, Any]:
    """Reap expired sessions first, then return structured metadata for /api/v1/admin/sessions."""
    await reap_idle_sessions(state)
    now = time.monotonic()
    items: list[dict[str, Any]] = []
    for sid, rec in list(state.sessions.items()):
        role = state.store.get_role(rec.role_id) if rec.role_id else state.store.get_default_role()
        role_id = role["id"] if role else (rec.role_id or "")
        role_name = str(role.get("display_name") or role.get("name") or "") if role else ""
        avatar_key = str((role.get("avatar_key") if role else "") or rec.resolved_avatar or "")
        lipsync_backend = str(
            getattr(rec.lipsync, "backend", None)
            or state.runtime_mode.get("effective_backend")
            or state.config.lipsync.backend
        )
        items.append(
            {
                "session_id": sid,
                "role_id": role_id,
                "role_name": role_name,
                "avatar_key": avatar_key,
                "backend": lipsync_backend,
                "ws_connected": bool(rec.ws_connected),
                "created_at": getattr(rec, "created_at", utc_iso_now()),
                "last_active_at": getattr(rec, "last_active_at", utc_iso_now()),
                "idle_seconds": round(max(0.0, now - rec.last_active_ts), 1),
            }
        )
    return {
        "sessions": items,
        "total": len(items),
        "max_sessions": state.max_sessions,
        "idle_ttl_s": state.session_idle_ttl_s,
    }


async def cleanup_sessions(state: Any) -> dict[str, Any]:
    """Close every disconnected or timed-out session immediately."""
    now = time.monotonic()
    to_remove: list[str] = []
    for sid, rec in list(state.sessions.items()):
        if not bool(getattr(rec, "ws_connected", False)) or _is_session_expired(state, rec, now):
            to_remove.append(sid)
    removed = 0
    for sid in to_remove:
        if await close_session(state, sid):
            removed += 1
    return {
        "ok": True,
        "removed": removed,
        "remaining": len(state.sessions),
    }


def get_session_or_404(state: Any, session_id: str) -> SessionRecord:
    rec = state.sessions.get(session_id)
    if rec is None:
        raise HTTPException(404, f"Unknown session: {session_id}")
    return rec


async def get_session_worker_avatars(
    rec: SessionRecord,
    *,
    ttl_s: float = 30.0,
    force_refresh: bool = False,
) -> list[str] | None:
    if (
        not force_refresh
        and rec.worker_avatars is not None
        and (time.monotonic() - rec.worker_avatars_ts) < ttl_s
    ):
        return rec.worker_avatars
    if not hasattr(rec.lipsync, "list_avatars"):
        return rec.worker_avatars
    try:
        refreshed = await rec.lipsync.list_avatars()
    except Exception as exc:
        logger.warning("Failed to refresh Worker /api/avatars for session %s: %s", rec.session_id, exc)
        return rec.worker_avatars
    rec.worker_avatars = list(refreshed)
    rec.worker_avatars_ts = time.monotonic()
    if hasattr(rec.lipsync, "available_avatars"):
        rec.lipsync.available_avatars = list(refreshed)
    return rec.worker_avatars


async def degrade_session_to_mock(
    state: Any,
    rec: SessionRecord,
    avatar_id: str,
    *,
    immediate: bool = False,
    seq: int | None = None,
) -> None:
    try:
        await rec.lipsync.close()
    except Exception as exc:
        logger.debug("degrade_session_to_mock lipsync.close ignored for %s: %s", rec.session_id, exc)
    fallback = await state.registries.create_lipsync("mock").open_session(
        rec.lipsync.current_avatar_id, pcm_v1=True, session_id=rec.session_id
    )
    rec.lipsync = fallback
    rec.worker_avatars = None
    rec.worker_avatars_ts = 0.0
    rec.resolved_avatar = avatar_id
    await fallback.set_avatar(avatar_id, immediate=immediate, seq=seq)


async def set_avatar_with_recovery(
    state: Any,
    rec: SessionRecord,
    avatar_id: str,
    *,
    immediate: bool = False,
    seq: int | None = None,
) -> dict[str, Any]:
    """Switch avatar with Worker asset guard; zero-bake 3D switches cleanly to local mock mode."""
    requested = avatar_id
    if hasattr(state, "is_zero_bake_avatar_id") and state.is_zero_bake_avatar_id(requested):
        if getattr(rec.lipsync, "backend", "mock") != "mock":
            await degrade_session_to_mock(state, rec, requested, immediate=immediate, seq=seq)
        else:
            await rec.lipsync.set_avatar(requested, immediate=immediate, seq=seq)
            rec.resolved_avatar = requested
        return {
            "avatar_id": rec.lipsync.current_avatar_id,
            "requested_avatar": requested,
            "resolved_avatar": rec.lipsync.current_avatar_id,
            "degraded": False,
            "skipped": False,
            "reason": "zero_bake_local_mode",
        }

    worker_avatars = await get_session_worker_avatars(rec)
    fallback_avatar = rec.resolved_avatar or rec.lipsync.current_avatar_id

    if worker_avatars is not None and requested not in worker_avatars:
        target = (
            fallback_avatar
            if fallback_avatar in worker_avatars
            else (worker_avatars[0] if worker_avatars else "")
        )
        if not target or target == rec.lipsync.current_avatar_id:
            return {
                "avatar_id": rec.lipsync.current_avatar_id,
                "requested_avatar": requested,
                "resolved_avatar": rec.lipsync.current_avatar_id,
                "degraded": False,
                "skipped": True,
                "reason": "avatar_unavailable_on_worker",
            }
        try:
            await rec.lipsync.set_avatar(target, immediate=immediate, seq=seq)
            return {
                "avatar_id": rec.lipsync.current_avatar_id,
                "requested_avatar": requested,
                "resolved_avatar": rec.lipsync.current_avatar_id,
                "degraded": False,
                "skipped": True,
                "reason": "avatar_fallback_to_resolved",
            }
        except LiveTalkingSessionGone:
            await degrade_session_to_mock(state, rec, requested, immediate=immediate, seq=seq)
            return {
                "avatar_id": rec.lipsync.current_avatar_id,
                "requested_avatar": requested,
                "resolved_avatar": rec.lipsync.current_avatar_id,
                "degraded": True,
                "skipped": False,
                "reason": "worker_session_gone",
            }
        except Exception as exc:
            if is_unsupported_avatar_error(exc):
                logger.warning(
                    "Worker rejected fallback avatar %s (requested=%s); keeping %s: %s",
                    target,
                    requested,
                    rec.lipsync.current_avatar_id,
                    exc,
                )
                return {
                    "avatar_id": rec.lipsync.current_avatar_id,
                    "requested_avatar": requested,
                    "resolved_avatar": rec.lipsync.current_avatar_id,
                    "degraded": False,
                    "skipped": True,
                    "reason": "worker_unsupported_avatar",
                }
            raise

    try:
        await rec.lipsync.set_avatar(requested, immediate=immediate, seq=seq)
        return {
            "avatar_id": rec.lipsync.current_avatar_id,
            "requested_avatar": requested,
            "resolved_avatar": rec.lipsync.current_avatar_id,
            "degraded": False,
            "skipped": False,
            "reason": "",
        }
    except LiveTalkingSessionGone:
        await degrade_session_to_mock(state, rec, requested, immediate=immediate, seq=seq)
        return {
            "avatar_id": rec.lipsync.current_avatar_id,
            "requested_avatar": requested,
            "resolved_avatar": rec.lipsync.current_avatar_id,
            "degraded": True,
            "skipped": False,
            "reason": "worker_session_gone",
        }
    except Exception as exc:
        if not is_unsupported_avatar_error(exc):
            raise
        refreshed = await get_session_worker_avatars(rec, force_refresh=True)
        safe_avatar = (
            rec.resolved_avatar
            if (rec.resolved_avatar and (not refreshed or rec.resolved_avatar in refreshed))
            else (refreshed[0] if refreshed else rec.lipsync.current_avatar_id)
        )
        logger.warning(
            "Worker rejected avatar %s as unsupported/incomplete; falling back to %s: %s",
            requested,
            safe_avatar,
            exc,
        )
        if safe_avatar and safe_avatar != rec.lipsync.current_avatar_id:
            try:
                await rec.lipsync.set_avatar(safe_avatar, immediate=immediate, seq=seq)
            except LiveTalkingSessionGone:
                await degrade_session_to_mock(state, rec, safe_avatar, immediate=immediate, seq=seq)
                return {
                    "avatar_id": rec.lipsync.current_avatar_id,
                    "requested_avatar": requested,
                    "resolved_avatar": rec.lipsync.current_avatar_id,
                    "degraded": True,
                    "skipped": True,
                    "reason": "worker_unsupported_avatar",
                }
            except Exception as fallback_exc:
                if not is_unsupported_avatar_error(fallback_exc):
                    raise
        return {
            "avatar_id": rec.lipsync.current_avatar_id,
            "requested_avatar": requested,
            "resolved_avatar": safe_avatar or rec.lipsync.current_avatar_id,
            "degraded": False,
            "skipped": True,
            "reason": "worker_unsupported_avatar",
        }


def resolve_worker_avatar(
    requested_avatar: str,
    preferred_default: str,
    worker_avatars: list[str],
) -> str:
    if not worker_avatars:
        return ""
    if requested_avatar in worker_avatars:
        return requested_avatar
    if preferred_default and preferred_default in worker_avatars:
        return preferred_default
    return worker_avatars[0]


async def negotiate_offer_impl(
    state: Any,
    session_id: str,
    sdp: str,
    *,
    avatar_id: str | None = None,
) -> dict[str, Any]:
    rec = get_session_or_404(state, session_id)
    if state.runtime_mode.get("mode") != "gpu":
        await asyncio.to_thread(state.maybe_refresh_worker_health)
    role = state.store.get_role(rec.role_id) if rec.role_id else state.store.get_default_role()
    backend_name, provider = state._resolve_lipsync_for_role(role)
    if backend_name == "mock":
        provider = state.registries.create_lipsync("livetalking")
        backend_name = state.config.lipsync.backend

    explicit_avatar = str(avatar_id or "").strip()
    if explicit_avatar and (
        explicit_avatar not in state.valid_avatar_ids()
        or (hasattr(state, "is_zero_bake_avatar_id") and state.is_zero_bake_avatar_id(explicit_avatar))
    ):
        explicit_avatar = ""

    role_avatar_key = str((role.get("avatar_key") if role else None) or "").strip()
    role_idle_avatar = ""
    if role_avatar_key:
        role_manifest = state.demo_manifest(role_avatar_key)
        role_idle_avatar = str(
            (role_manifest.get("states") or {}).get("idle", {}).get("avatar_id")
            or (role_manifest.get("emotion_slots") or {}).get("neutral", {}).get("primary")
            or ""
        ).strip()
    requested_avatar = explicit_avatar or role_idle_avatar or str(state.profile.idle_avatar_id or "").strip()
    resolved_avatar = requested_avatar
    target_avatar_ids = list(state.profile.avatar_ids)
    worker_avatars: list[str] | None = None

    if hasattr(provider, "list_avatars"):
        try:
            worker_avatars = await provider.list_avatars()
        except Exception as exc:
            logger.warning("Failed to query GPU Worker /api/avatars before /offer: %s", exc)
            worker_avatars = None

    if worker_avatars is not None:
        if not worker_avatars:
            raise HTTPException(
                502,
                "GPU Worker has no available avatars; falling back to rehearsal mode.",
            )
        resolved_avatar = resolve_worker_avatar(
            requested_avatar,
            str(state.config.server.default_avatar or "").strip(),
            worker_avatars,
        )
        matched = [aid for aid in target_avatar_ids if aid in worker_avatars]
        target_avatar_ids = matched if matched else [resolved_avatar]
        if resolved_avatar != requested_avatar:
            logger.info(
                "GPU Worker avatar fallback: requested_avatar=%s -> resolved_avatar=%s",
                requested_avatar,
                resolved_avatar,
            )

    try:
        lt_sess = await provider.open_session(
            resolved_avatar,
            pcm_v1=True,
            session_id=session_id,
            offer_sdp=sdp,
            avatar_ids=target_avatar_ids,
            worker_model=backend_name.split("-")[0],
        )
    except LiveTalkingOfferTimeout as exc:
        raise HTTPException(
            503,
            f"GPU Worker is still preparing the offer: {exc}",
            headers={"Retry-After": "5"},
        ) from exc
    except Exception as exc:
        detail = str(exc).strip() or type(exc).__name__
        if (
            worker_avatars is None
            and "unsupported or incomplete avatar" in detail.lower()
            and hasattr(provider, "list_avatars")
        ):
            try:
                retry_avatars = await provider.list_avatars()
            except Exception as list_exc:
                logger.debug("Retry /api/avatars failed for session %s: %s", session_id, list_exc)
                retry_avatars = []
            if not retry_avatars:
                raise HTTPException(
                    502,
                    "GPU Worker has no available avatars; falling back to rehearsal mode.",
                ) from exc
            fallback_avatar = resolve_worker_avatar(
                requested_avatar,
                str(state.config.server.default_avatar or "").strip(),
                retry_avatars,
            )
            matched = [aid for aid in state.profile.avatar_ids if aid in retry_avatars]
            logger.info(
                "GPU Worker avatar retry fallback: requested_avatar=%s -> resolved_avatar=%s",
                requested_avatar,
                fallback_avatar,
            )
            try:
                lt_sess = await provider.open_session(
                    fallback_avatar,
                    pcm_v1=True,
                    session_id=session_id,
                    offer_sdp=sdp,
                    avatar_ids=matched if matched else [fallback_avatar],
                    worker_model=backend_name.split("-")[0],
                )
                resolved_avatar = fallback_avatar
                worker_avatars = retry_avatars
            except Exception as retry_exc:
                retry_detail = str(retry_exc).strip() or type(retry_exc).__name__
                raise HTTPException(502, f"GPU Worker /offer failed: {retry_detail}") from retry_exc
        else:
            raise HTTPException(502, f"GPU Worker /offer failed: {detail}") from exc

    await rec.lipsync.close()
    rec.lipsync = lt_sess
    rec.resolved_avatar = resolved_avatar
    rec.worker_avatars = list(worker_avatars) if worker_avatars is not None else None
    rec.worker_avatars_ts = time.monotonic() if worker_avatars is not None else 0.0
    if worker_avatars is not None and hasattr(lt_sess, "available_avatars"):
        lt_sess.available_avatars = list(worker_avatars)
    if hasattr(lt_sess, "resolved_avatar"):
        lt_sess.resolved_avatar = resolved_avatar
    resp_payload: dict[str, Any] = {
        "type": "answer",
        "sdp": lt_sess.answer_sdp,
        "pcm_stream_version": lt_sess.pcm_version,
        "avatar_id": lt_sess.current_avatar_id,
        "requested_avatar": requested_avatar,
        "resolved_avatar": resolved_avatar,
    }
    if worker_avatars is not None:
        resp_payload["available_avatars"] = list(worker_avatars)
    return resp_payload


def resolve_knowledge_for_role(state: Any, role: dict[str, Any] | None):
    bindings = (role.get("knowledge_bindings") if role else None) or []
    local_ids: list[str] = []
    ragflow_by_cfg: dict[str, list[str]] = {}
    first_kind: str | None = None
    for b in bindings:
        if not isinstance(b, dict):
            continue
        b_type = str(b.get("type") or "local").lower()
        b_id = str(b.get("id") or "").strip()
        if not b_id or b_type not in {"local", "ragflow"}:
            continue
        if first_kind is None:
            first_kind = b_type
        elif b_type != first_kind:
            continue
        if b_type == "local":
            if b_id not in local_ids:
                local_ids.append(b_id)
        else:
            cfg_key = str(b.get("config_id") or "").strip()
            ragflow_by_cfg.setdefault(cfg_key, [])
            if b_id not in ragflow_by_cfg[cfg_key]:
                ragflow_by_cfg[cfg_key].append(b_id)

    sources: list[tuple[Any, int]] = []
    if first_kind == "local":
        for b_id in local_ids:
            kb = state.store.get_knowledge_base(b_id)
            if kb and kb.get("is_enabled"):
                kb_id = kb["id"]
                if kb_id not in state.kb_retrievers:
                    docs_dir = (state.data_root / "knowledge" / kb_id).resolve()
                    docs_dir.mkdir(parents=True, exist_ok=True)
                    state.kb_retrievers[kb_id] = LocalDocsKnowledge(docs_dir, top_k=int(kb.get("top_k") or 3))
                sources.append((state.kb_retrievers[kb_id], int(kb.get("top_k") or state.config.knowledge.local_docs.top_k)))
    elif first_kind == "ragflow":
        for cfg_key, ds_ids in ragflow_by_cfg.items():
            mc = state.resolve_slot_config("knowledge", cfg_key or None)
            if mc and mc["provider_id"] == "ragflow":
                p = mc.get("params") or {}
                api_key, _ = resolve_secret(mc, state.secret_store)
                top_k = max(1, min(20, int(p.get("top_k") or state.config.knowledge.ragflow.top_k)))
                sources.append(
                    (
                        RAGFlowKnowledgeProvider(
                            base_url=str(p.get("base_url") or state.config.knowledge.ragflow.base_url),
                            api_key=api_key,
                            dataset_ids=ds_ids,
                            similarity_threshold=float(p.get("similarity_threshold") or state.config.knowledge.ragflow.similarity_threshold),
                            top_k=top_k,
                            timeout_s=float(p.get("timeout_s") or state.config.knowledge.ragflow.timeout_s),
                        ),
                        top_k,
                    )
                )
            elif state.config.knowledge.ragflow.base_url:
                top_k = state.config.knowledge.ragflow.top_k
                sources.append(
                    (
                        RAGFlowKnowledgeProvider(
                            base_url=state.config.knowledge.ragflow.base_url,
                            api_key=state.config.knowledge.ragflow.api_key,
                            dataset_ids=ds_ids,
                            similarity_threshold=state.config.knowledge.ragflow.similarity_threshold,
                            top_k=top_k,
                            timeout_s=state.config.knowledge.ragflow.timeout_s,
                        ),
                        top_k,
                    )
                )
    if len(sources) == 1:
        return sources[0]
    if len(sources) > 1:
        return CompositeKnowledgeProvider(sources), max(tk for _, tk in sources)

    if role and role.get("knowledge_base_id"):
        kb = state.store.get_knowledge_base(role["knowledge_base_id"])
        if kb and kb.get("is_enabled"):
            kb_id = kb["id"]
            if kb_id not in state.kb_retrievers:
                docs_dir = (state.data_root / "knowledge" / kb_id).resolve()
                docs_dir.mkdir(parents=True, exist_ok=True)
                state.kb_retrievers[kb_id] = LocalDocsKnowledge(docs_dir, top_k=int(kb.get("top_k") or 3))
            return state.kb_retrievers[kb_id], int(kb.get("top_k") or state.config.knowledge.local_docs.top_k)

    global_mc = state.resolve_slot_config("knowledge", None)
    if global_mc is not None:
        try:
            inst = state._get_or_create_singleton_instance(global_mc)
            top_k = int((global_mc.get("params") or {}).get("top_k") or state.config.knowledge.ragflow.top_k)
            return inst, max(1, min(20, top_k))
        except Exception as exc:
            logger.warning(
                "Knowledge binding failed (code=kb_resolve_failed, config_id=%s, provider=%s): %s; falling back to global knowledge",
                global_mc.get("id"),
                global_mc.get("provider_id"),
                exc,
            )
    active_kb = state.config.active_knowledge_provider
    default_top_k = (
        state.config.knowledge.ragflow.top_k
        if active_kb == "ragflow"
        else state.config.knowledge.local_docs.top_k
    )
    return state.knowledge, default_top_k


def base_tts_params_from_config(config: Any, provider_id: str) -> dict[str, Any]:
    if provider_id == "edge_tts":
        return {"voice": config.tts.edge_tts.voice, "rate": config.tts.edge_tts.rate}
    if provider_id == "kokoro_local":
        c = config.tts.kokoro_local
        return {"model_dir": c.model_dir, "voice": c.voice, "speed": c.speed, "num_threads": c.num_threads}
    if provider_id == "openai_tts":
        return {
            "base_url": config.tts.openai_tts.base_url,
            "model": config.tts.openai_tts.model,
            "voice": config.tts.openai_tts.voice,
            "input_sample_rate": config.tts.openai_tts.input_sample_rate,
        }
    if provider_id == "f5_tts":
        c = config.tts.f5_tts
        return {
            "base_url": c.base_url,
            "model": c.model,
            "speaker": c.speaker,
            "speed": c.speed,
            "timeout_s": c.timeout_s,
            "allowed_hosts": list(c.allowed_hosts),
            "allow_private_hosts": c.allow_private_hosts,
            "endpoint_path": c.endpoint_path,
            "pcm_sample_rate": c.pcm_sample_rate,
            "ref_audio_path": c.ref_audio_path,
            "ref_audio_root": c.ref_audio_root,
            "ref_text": c.ref_text,
        }
    if provider_id == "qwen3_tts":
        c = config.tts.qwen3_tts
        return {
            "base_url": c.base_url,
            "model": c.model,
            "speaker": c.speaker,
            "language": c.language,
            "instruct": c.instruct,
            "speed": c.speed,
            "timeout_s": c.timeout_s,
            "allowed_hosts": list(c.allowed_hosts),
            "allow_private_hosts": c.allow_private_hosts,
            "endpoint_path": c.endpoint_path,
            "pcm_sample_rate": c.pcm_sample_rate,
            "ref_audio_path": c.ref_audio_path,
            "ref_audio_root": c.ref_audio_root,
            "ref_text": c.ref_text,
        }
    return {}


def resolve_voice_clone_overrides(state: Any, voice_config: dict[str, Any] | None, provider_id: str) -> dict[str, str]:
    if not tts_supports_voice_clone(state.registries, provider_id):
        return {}
    cfg = voice_config if isinstance(voice_config, dict) else {}
    ref_name = str(cfg.get("ref_audio_path") or "").strip()
    if not ref_name:
        return {}
    ref_root = (state.data_root / "ref_audio").resolve()
    safe_path = safe_ref_audio_file_path(ref_root, ref_name, provider=provider_id)
    if not safe_path.is_file():
        raise TTSProviderError(
            code="invalid_ref_audio",
            provider=provider_id,
            message="参考音频文件不存在，请重新上传克隆音色或切换其他音色。",
        )
    return {
        "ref_audio_path": str(safe_path),
        "ref_audio_root": str(ref_root),
        "ref_text": str(cfg.get("ref_text") or ""),
    }


def resolve_tts_factory_for_role(state: Any, role: dict[str, Any] | None) -> tuple[Any, str]:
    role_tts_mc = state.resolve_slot_config("tts", role.get("tts_config_id") if role else None)
    tts_voice = (role.get("provider_voice") if role else None) or ""
    voice_config = role.get("voice_config") if role else None

    if role and role.get("tts_config_id") and role_tts_mc is not None:
        provider_id = role_tts_mc["provider_id"]
        api_key, _ = resolve_secret(role_tts_mc, state.secret_store)
        base_params = state._params_with_secrets(role_tts_mc)
        api_key_env = role_tts_mc.get("api_key_env") or ""
        if not tts_voice:
            tts_voice = str(base_params.get("voice") or base_params.get("speaker") or "")

        def _build_role_tts():
            params = dict(base_params)
            overrides = resolve_voice_clone_overrides(state, voice_config, provider_id)
            if overrides:
                params.update(overrides)
            return build_provider_instance(
                "tts",
                provider_id,
                params,
                api_key=api_key,
                api_key_env=api_key_env,
                config=state.config,
                registries=state.registries,
            )

        return _build_role_tts, tts_voice

    tts_name = state.config.active_tts_provider
    if role and role.get("tts_provider") and state.registries.tts.available(role["tts_provider"]):
        tts_name = role["tts_provider"]
    if role_tts_mc is not None and role_tts_mc["provider_id"] == tts_name:
        api_key, _ = resolve_secret(role_tts_mc, state.secret_store)
        base_params = state._params_with_secrets(role_tts_mc)
        api_key_env = role_tts_mc.get("api_key_env") or ""
        if not tts_voice:
            tts_voice = str(base_params.get("voice") or base_params.get("speaker") or "")

        def _build_default_mc_tts():
            params = dict(base_params)
            overrides = resolve_voice_clone_overrides(state, voice_config, tts_name)
            if overrides:
                params.update(overrides)
            return build_provider_instance(
                "tts",
                tts_name,
                params,
                api_key=api_key,
                api_key_env=api_key_env,
                config=state.config,
                registries=state.registries,
            )

        return _build_default_mc_tts, tts_voice
    if not tts_voice:
        if tts_name == "edge_tts":
            tts_voice = state.config.tts.edge_tts.voice
        elif tts_name == "kokoro_local":
            tts_voice = state.config.tts.kokoro_local.voice
        elif tts_name == "f5_tts":
            tts_voice = state.config.tts.f5_tts.speaker
        elif tts_name == "qwen3_tts":
            tts_voice = state.config.tts.qwen3_tts.speaker
        else:
            tts_voice = state.config.tts.openai_tts.voice

    has_ref_audio = isinstance(voice_config, dict) and bool(str(voice_config.get("ref_audio_path") or "").strip())
    if has_ref_audio and tts_supports_voice_clone(state.registries, tts_name):
        base_params = base_tts_params_from_config(state.config, tts_name)
        api_key_env = (
            state.config.tts.f5_tts.api_key_env
            if tts_name == "f5_tts"
            else (state.config.tts.qwen3_tts.api_key_env if tts_name == "qwen3_tts" else "")
        )

        def _build_isolated_clone_tts():
            params = dict(base_params)
            params.update(resolve_voice_clone_overrides(state, voice_config, tts_name))
            return build_provider_instance(
                "tts",
                tts_name,
                params,
                api_key_env=api_key_env,
                config=state.config,
                registries=state.registries,
            )

        return _build_isolated_clone_tts, tts_voice

    return (lambda: state.registries.create_tts(tts_name)), tts_voice


def resolve_emotion_profile_with_source(state: Any, role: dict[str, Any] | None) -> tuple[EmotionProfile, str]:
    """3-level emotion profile resolution with per-role/avatar caching."""
    if role is None:
        return state.profile, "builtin_default"
    role_id = str(role.get("id") or "")
    role_updated = str(role.get("updated_at") or "")
    av = state.store.get_avatar(role["avatar_id"]) if role.get("avatar_id") else None
    av_updated = str(av.get("updated_at") or "") if av else ""
    cache_key = (role_id, role_updated, av_updated)
    if role_id:
        cached = state._role_profile_cache.get(cache_key)
        if cached is not None:
            return cached

    manifest = (av.get("manifest") if (av and isinstance(av.get("manifest"), dict)) else {}) or {}
    if not manifest.get("states") and av and av.get("avatar_key"):
        manifest = state.demo_manifest(av["avatar_key"]) or manifest

    has_custom = bool(role.get("emotion_override")) or bool(av.get("default_emotion_profile") if av else False)
    if has_custom or manifest.get("emotion_slots") or manifest.get("emotion_routing"):
        prof, src = resolve_emotion_profile_3level(
            role_override=role.get("emotion_override"),
            avatar_default=av.get("default_emotion_profile") if av else None,
            avatar_manifest=manifest,
            default_profile=state.profile,
        )
        if role_id:
            state._role_profile_cache[cache_key] = (prof, src)
        return prof, src

    profile_name = str(role.get("emotion_profile") or "").strip()
    if profile_name and profile_name != state.config.emotions.profile_name:
        cached_named = state._profile_cache.get(profile_name)
        if cached_named is not None:
            return cached_named, "builtin_default"
        try:
            loaded = load_emotion_profile(
                resolve_repo_path(state.config.emotions.profile_path),
                profile_name=profile_name,
            )
            state._profile_cache[profile_name] = loaded
            return loaded, "builtin_default"
        except Exception as exc:
            logger.warning(
                "Emotion profile '%s' unavailable (code=emotion_profile_fallback): %s; using default '%s'",
                profile_name,
                exc,
                state.config.emotions.profile_name,
            )

    if manifest.get("states"):
        prof, src = resolve_emotion_profile_3level(
            role_override=None,
            avatar_default=None,
            avatar_manifest=manifest,
            default_profile=state.profile,
        )
        if role_id:
            state._role_profile_cache[cache_key] = (prof, src)
        return prof, src

    return state.profile, "builtin_default"

