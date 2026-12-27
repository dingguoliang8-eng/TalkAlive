"""WebSocket chat handler, deterministic local rehearsal, and fallback Q&A."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from runtime.admin.routers.deps import authenticate_client_credentials
from runtime.admin.security import (
    constant_time_equals,
    extract_admin_token,
    is_origin_allowed_for_embed,
    is_origin_in_allowlist,
    is_same_origin,
)
from runtime.contracts import AgentEvent, AgentRequest
from runtime.session_service import (
    SessionRecord,
    cancel_session_speak_queue,
    reset_session_context,
    set_avatar_with_recovery,
)

logger = logging.getLogger(__name__)


def serialize_event(ev: AgentEvent) -> dict[str, Any]:
    return {"kind": ev.kind, "text": ev.text, "metadata": ev.metadata}


def normalize_lang(lang: str | None) -> str:
    raw = str(lang or "zh").strip().lower()
    return "en" if raw.startswith("en") else "zh"


def match_fixed_fallback_reply(text: str, lang: str = "zh") -> tuple[str, str]:
    """Deterministic bilingual Q&A fallback when no LLM API key is configured."""
    low = text.strip().lower()
    is_en = normalize_lang(lang) == "en"
    if not is_en and not any("\u4e00" <= ch <= "\u9fff" for ch in text) and any("a" <= ch <= "z" for ch in low):
        is_en = True

    if any(k in low for k in ("部署", "安装", "docker", "cpu", "deploy", "install")):
        return (
            "explain",
            "Run TalkAlive on CPU with zero GPU: docker compose --profile mock up. Enable sensevoice_local for zh/en ASR and edge_tts for TTS."
            if is_en
            else "无需显卡即可在 CPU 上一键启动：docker compose --profile mock up。本地语音支持 sensevoice_local 中英文识别与 edge_tts 语音合成。",
        )
    if any(k in low for k in ("llm", "byok", "key", "配置", "ollama", "deepseek", "openai")):
        return (
            "nod",
            "Configure OpenAI, Claude, DeepSeek, OpenRouter, or local Ollama in Studio (/admin#models) or via POST /api/v1/config. Fixed replies are used until then."
            if is_en
            else "可在 Studio 后台（/admin#models）或 POST /api/v1/config 动态配置 OpenAI、Claude、DeepSeek、OpenRouter 或本地 Ollama；未配置时自动使用内置固定回答兜底。",
        )
    if any(k in low for k in ("时间", "几点", "time", "clock")):
        return (
            "thinking",
            "I can check the local clock via the built-in get_current_time tool once you connect an LLM, or try the One-Click Rehearsal."
            if is_en
            else "接入 LLM 后可调用内置 get_current_time 工具查询实时时间；也可直接点击「一键演练」体验完整工具调用流程。",
        )
    if any(k in low for k in ("你好", "hi", "hello", "欢迎", "welcome")):
        return (
            "welcome",
            "Hello! Welcome to TalkAlive. No LLM key is configured yet, so I am responding with built-in bilingual scripts."
            if is_en
            else "你好！欢迎体验 TalkAlive。当前未配置 LLM Key，正在使用内置中英文固定剧本兜底。",
        )
    if any(k in low for k in ("谢谢", "棒", "开心", "great", "thanks", "happy", "awesome")):
        return (
            "happy",
            "Glad you like it! You can switch between Record (half-duplex) and Call (continuous barge-in) voice modes anytime."
            if is_en
            else "很开心帮到你！可以随时切换「录音」半双工或「连接」持续通话打断模式体验中英文语音对话。",
        )
    return (
        "explain",
        "TalkAlive decouples 9-state motion choreography from lip-sync. Add an LLM key anytime in Studio (/admin#models) to switch from fixed replies to live chat."
        if is_en
        else "TalkAlive 将 9 态动作编排与底层口型推流解耦，支持 CPU 免显卡体验与中英文语音。在 Studio 后台（/admin#models）配置 LLM 后即可从固定回答切换为自由对话。",
    )


async def run_local_rehearsal(
    state: Any,
    rec: SessionRecord,
    turn_id: str,
    thinking_delay_ms: int = 550,
    lang: str = "zh",
) -> AsyncIterator[AgentEvent]:
    """Deterministic zero-key local rehearsal exercising 5 core emotions / 9-state [emo:*] + tool thinking + clean text."""
    profile = state.profile
    resolved_lang = normalize_lang(lang)
    if resolved_lang == "en":
        steps: list[tuple[str, str, str]] = [
            ("welcome", "Hello! Welcome to TalkAlive, the open-source real-time digital human runtime. ", "llm"),
            ("explain", "We are running in zero-GPU Mock mode with all 6 core modules pluggable on demand. ", "llm"),
        ]
        followups: list[tuple[str, str]] = [
            (
                "explain",
                "The canvas on the left syncs 5 core emotions, 9-state variant rotation, and the N-1 frame-anchor state machine; ",
            ),
            ("nod", "the right panel streams sanitized spoken subtitles and tool calls in real time. "),
            ("happy", "Rehearsal complete! Click Interrupt anytime to snap back to idle breathing."),
        ]
    else:
        steps = [
            ("welcome", "你好！欢迎来到 TalkAlive 开源实时数字人引擎。", "llm"),
            ("explain", "当前运行在零显卡 Mock 模式，六个核心模块全部支持按需热插拔。", "llm"),
        ]
        followups = [
            ("explain", "左侧画布实时同步 5 核心情绪与 9 态变体轮换、N-1 帧锚点防抖状态机；"),
            ("nod", "右侧实时呈现净化后的口语字幕与工具调用过程。"),
            ("happy", "演练完成！你也可以随时点击下方打断按钮，测试秒级回到呼吸待机态。"),
        ]
    seq = 0
    for emo, text, source in steps:
        seq += 1
        avatar_id = profile.avatar_id_for(emo) or profile.idle_avatar_id
        await rec.lipsync.set_avatar(avatar_id, immediate=(seq == 1))
        yield AgentEvent(
            kind="avatar.emotion",
            metadata={
                "emo": emo,
                "source": source,
                "seq": seq,
                "turn_id": turn_id,
                "avatar_id": avatar_id,
                "lang": resolved_lang,
            },
        )
        yield AgentEvent(kind="delta", text=text, metadata={"turn_id": turn_id, "lang": resolved_lang})
        await asyncio.sleep(0.05)

    yield AgentEvent(
        kind="tool.start",
        metadata={"turn_id": turn_id, "tool_call_id": "demo_tc_1", "name": "get_current_time", "arguments": {}},
    )
    await asyncio.sleep(max(0.01, thinking_delay_ms / 1000.0))

    seq += 1
    think_avatar = profile.avatar_id_for("thinking") or profile.idle_avatar_id
    await rec.lipsync.set_avatar(think_avatar, immediate=False)
    yield AgentEvent(
        kind="avatar.emotion",
        metadata={
            "emo": "thinking",
            "source": "tool",
            "seq": seq,
            "turn_id": turn_id,
            "tool": "get_current_time",
            "avatar_id": think_avatar,
            "lang": resolved_lang,
        },
    )
    tool_res = await state.tools.execute("get_current_time", {}, tool_call_id="demo_tc_1")
    yield AgentEvent(
        kind="tool.end",
        text=tool_res.content,
        metadata={
            "turn_id": turn_id,
            "tool_call_id": "demo_tc_1",
            "name": "get_current_time",
            "ok": tool_res.ok,
            "duration_ms": float(thinking_delay_ms),
            "thinking_triggered": True,
        },
    )

    full_parts = [s[1] for s in steps]
    for emo, text in followups:
        seq += 1
        avatar_id = profile.avatar_id_for(emo) or profile.idle_avatar_id
        await rec.lipsync.set_avatar(avatar_id, immediate=False)
        yield AgentEvent(
            kind="avatar.emotion",
            metadata={
                "emo": emo,
                "source": "llm",
                "seq": seq,
                "turn_id": turn_id,
                "avatar_id": avatar_id,
                "lang": resolved_lang,
            },
        )
        yield AgentEvent(kind="delta", text=text, metadata={"turn_id": turn_id, "lang": resolved_lang})
        full_parts.append(text)
        await asyncio.sleep(0.05)

    full_text = "".join(full_parts)
    yield AgentEvent(
        kind="completed",
        text=full_text,
        metadata={"turn_id": turn_id, "text_chars": len(full_text), "lang": resolved_lang},
    )


async def handle_ws_chat(websocket: WebSocket, session_id: str, state: Any) -> None:
    """Handle full-duplex chat/rehearsal/config WebSocket lifecycle with disconnect grace."""
    await websocket.accept()
    principal = authenticate_client_credentials(
        websocket.headers,
        websocket.cookies,
        websocket.query_params,
        state,
        allow_query_device_token=False,
        allow_query_session_token=True,
        require_embed_referer=False,
    )
    if principal is None:
        await websocket.close(code=4401, reason="Authentication required")
        return

    rec = state.sessions.get(session_id)
    if rec is None:
        if principal.get("kind") == "session_token":
            # Browser WS upgrades may omit Referer only when attaching to an established HTTP session.
            # Without an existing session, reject non-allowlisted / same-origin synergy handshakes.
            allowed_list = list(principal.get("allowed_origins") or [])
            if allowed_list and not is_origin_in_allowlist(websocket.headers.get("origin"), allowed_list):
                await websocket.close(code=4403, reason="ORIGIN_NOT_ALLOWED")
                return
        if state.auth_mode == "token" or principal.get("kind") in {"session_token", "device"}:
            await websocket.close(code=4404, reason="Session not found")
            return
        await state.reap_idle_sessions()
        if len(state.sessions) >= state.max_sessions:
            await websocket.close(code=1013, reason="Maximum concurrent sessions reached")
            return
        query_role_id = str(websocket.query_params.get("role_id") or "").strip() or None
        if query_role_id is not None and state.store.get_role(query_role_id) is None:
            query_role_id = None
        provider = state.registries.create_lipsync("mock")
        ls_sess = await provider.open_session(state.profile.idle_avatar_id, pcm_v1=True, session_id=session_id)
        rec = SessionRecord(session_id=session_id, lipsync=ls_sess, role_id=query_role_id)
        state.sessions[session_id] = rec
    else:
        if (
            (state.auth_mode == "token" or rec.owner_kind == "session_token")
            and principal.get("kind") != "admin"
            and rec.owner_token_hash
            and not constant_time_equals(principal.get("token_hash"), rec.owner_token_hash)
        ):
            await websocket.close(code=4403, reason="Session forbidden")
            return
        if principal.get("kind") == "session_token":
            if (
                rec.owner_kind != "session_token"
                or rec.locked_role_id != principal.get("locked_role_id")
                or list(rec.allowed_origins or []) != list(principal.get("allowed_origins") or [])
            ):
                await websocket.close(code=4403, reason="Session forbidden")
                return
            if not principal.get("origin_allowed", True):
                await websocket.close(code=4403, reason="ORIGIN_NOT_ALLOWED")
                return
        if rec.allowed_origins and principal.get("kind") != "admin":
            role_row = state.store.get_role(rec.locked_role_id) if rec.locked_role_id else None
            role_allowed_origins = list(role_row.get("allowed_origins") or []) if role_row else []
            if not is_origin_allowed_for_embed(
                websocket.headers,
                list(rec.allowed_origins),
                query_parent_origin=str(websocket.query_params.get("parent_origin") or "").strip() or None,
                allow_same_origin_get_without_origin=False,
                expected_role_id=rec.locked_role_id,
                role_allowed_origins=role_allowed_origins,
                require_embed_referer=False,
            ):
                await websocket.close(code=4403, reason="ORIGIN_NOT_ALLOWED")
                return
        query_role_id = str(websocket.query_params.get("role_id") or "").strip() or None
        if (
            query_role_id is not None
            and not rec.role_id
            and not rec.locked_role_id
            and state.store.get_role(query_role_id) is not None
        ):
            rec.role_id = query_role_id
    effective_locked_role = rec.locked_role_id or (
        str(principal.get("locked_role_id") or "").strip() or None
        if principal is not None
        else None
    )
    if effective_locked_role and not rec.role_id:
        rec.role_id = effective_locked_role
    rec.ws_epoch += 1
    my_epoch = rec.ws_epoch
    rec.active_ws = websocket
    rec.ws_connected = True
    rec.ws_disconnected_at = None
    rec.touch()

    send_lock = asyncio.Lock()

    async def _send(payload: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_json(payload)

    async def _run_turn_stream(
        turn_id: str,
        text: str,
        turn_role_id: str | None = None,
        lang: str | None = None,
    ) -> None:
        effective_role_id = turn_role_id or rec.role_id
        turn_role = state.store.get_role(effective_role_id) if effective_role_id else state.store.get_default_role()
        turn_profile = state._resolve_emotion_profile(turn_role)
        active_pipe, leased_llm = state.acquire_pipeline(role_id=effective_role_id)
        rec.active_turn_id = turn_id
        rec.active_pipe = active_pipe
        rec.touch()
        req = AgentRequest(
            session_id=session_id,
            turn_id=turn_id,
            text=text,
            input_mode="text",
            emotion_profile=turn_profile,
            history=list(rec.history),
            lang=lang,
        )
        full_answer = ""
        turn_reasoning = ""
        try:
            async for ev in active_pipe.run_turn(req, lipsync_session=rec.lipsync):
                await _send(serialize_event(ev))
                if ev.kind == "completed":
                    full_answer = ev.text
                    turn_reasoning = str((ev.metadata or {}).get("reasoning_content") or "")
            if full_answer:
                rec.history.append({"role": "user", "content": text})
                assistant_entry: dict[str, Any] = {"role": "assistant", "content": full_answer}
                if turn_reasoning:
                    assistant_entry["reasoning_content"] = turn_reasoning
                rec.history.append(assistant_entry)
                if len(rec.history) > 40:
                    del rec.history[:-40]
        except (asyncio.CancelledError, WebSocketDisconnect):
            return
        except Exception as exc:
            if rec.ws_connected and rec.active_ws is websocket:
                try:
                    await _send({"kind": "error", "text": str(exc), "metadata": {"turn_id": turn_id}})
                except Exception:
                    pass
        finally:
            rec.touch()
            if rec.active_turn_id == turn_id:
                rec.active_turn_id = None
                rec.active_pipe = None
            await state.release_model_instance(leased_llm)

    async def _run_rehearsal_stream(turn_id: str, thinking_delay_ms: int, lang: str = "zh") -> None:
        rec.active_turn_id = turn_id
        try:
            async for ev in run_local_rehearsal(
                state,
                rec,
                turn_id,
                thinking_delay_ms=thinking_delay_ms,
                lang=lang,
            ):
                await _send(serialize_event(ev))
        except (asyncio.CancelledError, WebSocketDisconnect):
            return
        except Exception:
            if not rec.ws_connected or rec.active_ws is not websocket:
                return
            raise
        finally:
            if rec.active_turn_id == turn_id:
                rec.active_turn_id = None

    try:
        while True:
            try:
                msg = await websocket.receive_json()
            except (ValueError, KeyError):
                await _send(
                    {
                        "kind": "error",
                        "text": "Invalid JSON message.",
                        "metadata": {"code": "INVALID_JSON"},
                    }
                )
                continue
            if not isinstance(msg, dict):
                await _send(
                    {
                        "kind": "error",
                        "text": "WebSocket payload must be a JSON object.",
                        "metadata": {"code": "INVALID_PAYLOAD"},
                    }
                )
                continue
            rec.touch()
            msg_type = msg.get("type")

            if msg_type == "ping":
                await _send({"kind": "pong", "metadata": {"ts": msg.get("ts")}})
            elif msg_type in {"reset_context", "new_chat"}:
                target_turn = msg.get("turn_id") or rec.active_turn_id
                await reset_session_context(state, session_id, turn_id=target_turn)
                await _send(
                    {
                        "kind": "context.cleared",
                        "text": "",
                        "metadata": {
                            "turn_id": target_turn,
                            "avatar_id": rec.lipsync.current_avatar_id,
                        },
                    }
                )
            elif msg_type == "interrupt":
                target_turn = msg.get("turn_id") or rec.active_turn_id
                await cancel_session_speak_queue(rec)
                leased_llm = None
                if rec.active_pipe is not None:
                    target_pipe = rec.active_pipe
                else:
                    target_pipe, leased_llm = state.acquire_pipeline(role_id=rec.role_id)
                try:
                    await target_pipe.barge_in(session_id, turn_id=target_turn, lipsync_session=rec.lipsync)
                finally:
                    await state.release_model_instance(leased_llm)
                if rec.active_task is not None and not rec.active_task.done():
                    rec.active_task.cancel()
                    await asyncio.gather(rec.active_task, return_exceptions=True)
                await _send(
                    {
                        "kind": "interrupted",
                        "text": "",
                        "metadata": {
                            "turn_id": target_turn,
                            "avatar_id": rec.lipsync.current_avatar_id,
                        },
                    }
                )
            elif msg_type == "set_avatar":
                avatar_id = str(msg.get("avatar_id") or "")
                if avatar_id in state.valid_avatar_ids():
                    immediate = bool(msg.get("immediate", False))
                    result = await set_avatar_with_recovery(
                        state, rec, avatar_id, immediate=immediate, seq=msg.get("seq")
                    )
                    await _send(
                        {
                            "kind": "avatar.applied",
                            "text": "",
                            "metadata": {
                                "avatar_id": result["avatar_id"],
                                "requested_avatar": result["requested_avatar"],
                                "resolved_avatar": result["resolved_avatar"],
                                "immediate": immediate,
                                "degraded": result["degraded"],
                                "skipped": result["skipped"],
                                "reason": result["reason"],
                            },
                        }
                    )
            elif msg_type == "config":
                if effective_locked_role:
                    await _send(
                        {
                            "kind": "error",
                            "text": "Runtime config update is forbidden for locked embed/device sessions.",
                            "metadata": {"code": "CONFIG_FORBIDDEN"},
                        }
                    )
                    continue
                if state.auth_mode == "token":
                    ws_token, _from_query = extract_admin_token(
                        websocket.headers,
                        websocket.cookies,
                        websocket.query_params,
                    )
                    if not constant_time_equals(ws_token, state.admin_token):
                        await _send(
                            {
                                "kind": "error",
                                "text": "Valid TALKALIVE_ADMIN_TOKEN required to update runtime config.",
                                "metadata": {"code": "ADMIN_TOKEN_REQUIRED"},
                            }
                        )
                        continue
                if not is_same_origin(
                    websocket.headers.get("origin"),
                    websocket.headers.get("referer"),
                    websocket.headers.get("host"),
                ):
                    await _send(
                        {
                            "kind": "error",
                            "text": "Cross-origin config update rejected.",
                            "metadata": {"code": "ORIGIN_INVALID"},
                        }
                    )
                    continue
                state.llm.configure(
                    base_url=msg.get("base_url"),
                    api_key=msg.get("api_key"),
                    model=msg.get("model"),
                )
                await _send(
                    {
                        "kind": "config.updated",
                        "text": "",
                        "metadata": {
                            "has_llm_key": state.has_configured_llm(),
                            "model": state.llm.model,
                            "base_url": state.llm.base_url,
                            "api_key_persisted": False,
                        },
                    }
                )
            elif msg_type == "set_role":
                new_role_id = str(msg.get("role_id") or "").strip() or None
                if effective_locked_role and new_role_id != effective_locked_role:
                    await _send(
                        {
                            "kind": "error",
                            "text": "Role switching is locked for this device session.",
                            "metadata": {
                                "code": "ROLE_LOCKED",
                                "locked_role_id": effective_locked_role,
                            },
                        }
                    )
                    continue
                target_role = state.store.get_role(new_role_id) if new_role_id is not None else state.store.get_default_role()
                if new_role_id is None or target_role is not None:
                    rec.role_id = new_role_id
                    prof, src = state._resolve_emotion_profile_with_source(target_role)
                    await _send(
                        {
                            "kind": "role.applied",
                            "text": "",
                            "metadata": {
                                "role_id": rec.role_id,
                                "emotion_profile": prof.to_client_payload(),
                                "emotion_profile_source": src,
                            },
                        }
                    )
            elif msg_type == "rehearsal":
                if rec.active_task is not None and not rec.active_task.done():
                    if rec.active_pipe is not None:
                        await rec.active_pipe.barge_in(
                            session_id,
                            turn_id=rec.active_turn_id,
                            lipsync_session=rec.lipsync,
                        )
                    rec.active_task.cancel()
                    await asyncio.gather(rec.active_task, return_exceptions=True)
                turn_id = str(msg.get("turn_id") or f"rehearsal-{secrets.token_hex(4)}")
                raw_delay = msg.get("thinking_delay_ms", 550)
                try:
                    delay_ms = (
                        550
                        if raw_delay is None or isinstance(raw_delay, bool)
                        else max(0, min(10_000, int(raw_delay)))
                    )
                except (TypeError, ValueError):
                    delay_ms = 550
                lang = normalize_lang(msg.get("lang"))
                rec.active_task = asyncio.create_task(_run_rehearsal_stream(turn_id, delay_ms, lang))
            elif msg_type == "chat":
                text = str(msg.get("text") or "").strip()
                if not text:
                    continue
                if rec.active_task is not None and not rec.active_task.done():
                    if rec.active_pipe is not None:
                        await rec.active_pipe.barge_in(
                            session_id,
                            turn_id=rec.active_turn_id,
                            lipsync_session=rec.lipsync,
                        )
                    rec.active_task.cancel()
                    await asyncio.gather(rec.active_task, return_exceptions=True)
                turn_id = str(msg.get("turn_id") or f"turn-{secrets.token_hex(4)}")
                lang = normalize_lang(msg.get("lang"))
                requested_role_id = str(msg.get("role_id") or "").strip() or None
                if effective_locked_role and requested_role_id is not None and requested_role_id != effective_locked_role:
                    await _send(
                        {
                            "kind": "error",
                            "text": "Role switching is locked for this device session.",
                            "metadata": {
                                "turn_id": turn_id,
                                "code": "ROLE_LOCKED",
                                "locked_role_id": effective_locked_role,
                            },
                        }
                    )
                    continue
                turn_role_id = effective_locked_role or requested_role_id or rec.role_id
                turn_role = (
                    state.store.get_role(turn_role_id)
                    if turn_role_id
                    else state.store.get_default_role()
                )
                effective_llm = state._resolve_llm_for_role(turn_role)
                if not bool(getattr(effective_llm, "is_configured", True)):
                    no_key_msg = (
                        "No LLM API Key detected. Configure an LLM provider in Studio (/admin#models) (or point to local Ollama), or click Local Rehearsal to try 9-state motions without a key."
                        if lang == "en"
                        else "未检测到 LLM Key。请前往 Studio 后台（/admin#models）配置模型 API Key（或指向本地 Ollama），或点击「本地演练」免 Key 体验 9 态动作。"
                    )
                    await _send(
                        {
                            "kind": "error",
                            "text": no_key_msg,
                            "metadata": {"turn_id": turn_id, "code": "NO_LLM_KEY", "lang": lang},
                        }
                    )
                    continue
                rec.active_task = asyncio.create_task(_run_turn_stream(turn_id, text, turn_role_id, lang))
    except WebSocketDisconnect:
        pass
    finally:
        current = state.sessions.get(session_id)
        if current is rec and rec.active_ws is websocket and rec.ws_epoch == my_epoch:
            rec.active_ws = None
            rec.ws_connected = False
            rec.ws_disconnected_at = time.monotonic()
            rec.touch()
            if rec.active_task is not None and not rec.active_task.done():
                rec.active_task.cancel()
                try:
                    if rec.active_pipe is not None and rec.active_turn_id:
                        await rec.active_pipe.barge_in(
                            session_id,
                            turn_id=rec.active_turn_id,
                            lipsync_session=rec.lipsync,
                        )
                except Exception as exc:
                    logger.debug("WS disconnect barge_in ignored for %s: %s", session_id, exc)
