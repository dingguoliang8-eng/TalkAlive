"""Lightweight 3-Tool MCP Server (JSON-RPC 2.0) for TalkAlive v1.1 Sprint A.

Supports:
1. Streamable HTTP `POST /mcp` (disabled by default via TALKALIVE_MCP_ENABLED=0;
   ALWAYS rejects cross-origin browser requests even on loopback).
2. `stdio` transport: `python -m runtime.mcp_server --base-url http://127.0.0.1:8000 [--token-env TALKALIVE_ADMIN_TOKEN]`.

Strictly exposes 3 tools only: `speak`, `set_emotion`, `interrupt`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from runtime import __version__
from runtime.admin.security import (
    ADMIN_TOKEN_HEADER_NAME,
    api_error,
    constant_time_equals,
    is_cross_origin_header_present,
    is_loopback_host,
)
from runtime.api_v1_ext import enqueue_speak
from runtime.session_service import set_avatar_with_recovery

MCP_PROTOCOL_VERSION = "2024-11-05"

MCP_TOOLS: tuple[dict[str, Any], ...] = (
    {
        "name": "speak",
        "description": "Make the active TalkAlive digital human speak text (echo bypasses LLM, or chat runs full dialogue).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "minLength": 1, "maxLength": 2000, "description": "Spoken text or user prompt."},
                "session_id": {"type": "string", "description": "Optional target session_id; auto-selected when exactly 1 session is active."},
                "mode": {"type": "string", "enum": ["echo", "chat"], "default": "echo"},
                "emo": {"type": "string", "description": "Optional emotion name from the active role EmotionProfile."},
                "interrupt": {"type": "boolean", "default": False, "description": "Interrupt current speech and clear pending queue."},
                "lang": {"type": "string", "enum": ["zh", "en"], "default": "zh"},
            },
            "required": ["text"],
        },
    },
    {
        "name": "set_emotion",
        "description": "Switch the active TalkAlive digital human emotion/action state (e.g. idle, welcome, explain, nod, happy, thinking).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "emo": {"type": "string", "minLength": 1, "description": "Target emotion name in active role EmotionProfile."},
                "session_id": {"type": "string", "description": "Optional target session_id; auto-selected when exactly 1 session is active."},
                "immediate": {"type": "boolean", "default": False},
            },
            "required": ["emo"],
        },
    },
    {
        "name": "interrupt",
        "description": "Immediately interrupt current speech playback (barge-in stop <300ms after trigger) and return to idle.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Optional target session_id; auto-selected when exactly 1 session is active."},
            },
        },
    },
)


def _mcp_enabled() -> bool:
    return os.environ.get("TALKALIVE_MCP_ENABLED", "0").strip().lower() in {"1", "true", "yes", "on"}


def _mcp_token() -> str:
    return os.environ.get("TALKALIVE_MCP_TOKEN", "").strip()


def _extract_mcp_caller_token(request: Request) -> str:
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    for hdr in ("x-mcp-token", ADMIN_TOKEN_HEADER_NAME, ADMIN_TOKEN_HEADER_NAME.lower()):
        val = (request.headers.get(hdr) or "").strip()
        if val:
            return val
    return ""


def _tool_result(payload: Any, *, is_error: bool = False) -> dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return {"content": [{"type": "text", "text": text}], "isError": bool(is_error)}


def _jsonrpc_ok(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _resolve_target_session(state: Any, session_id: str | None) -> tuple[Any | None, dict[str, Any] | None]:
    sid = str(session_id or "").strip()
    if sid:
        rec = state.sessions.get(sid)
        if rec is None:
            return None, _tool_result({"code": "SESSION_NOT_FOUND", "message": f"Unknown session: {sid}"}, is_error=True)
        return rec, None
    sids = list(state.sessions.keys())
    if len(sids) == 0:
        return None, _tool_result(
            {"code": "NO_ACTIVE_SESSION", "message": "No active TalkAlive session found. Open the stage or create a session first."},
            is_error=True,
        )
    if len(sids) > 1:
        return None, _tool_result(
            {
                "code": "AMBIGUOUS_SESSION",
                "message": "Multiple active sessions found; pass session_id explicitly.",
                "sessions": sids,
            },
            is_error=True,
        )
    return state.sessions[sids[0]], None


async def handle_mcp_jsonrpc(state: Any, body: dict[str, Any]) -> dict[str, Any] | None:
    req_id = body.get("id")
    method = str(body.get("method") or "").strip()
    params = body.get("params") if isinstance(body.get("params"), dict) else {}

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return _jsonrpc_ok(
            req_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "talkalive-mcp", "version": __version__},
            },
        )
    if method == "ping":
        return _jsonrpc_ok(req_id, {})
    if method == "tools/list":
        return _jsonrpc_ok(req_id, {"tools": list(MCP_TOOLS)})
    if method != "tools/call":
        return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")

    tool_name = str(params.get("name") or "").strip()
    args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    if tool_name not in {"speak", "set_emotion", "interrupt"}:
        return _jsonrpc_error(req_id, -32602, f"Unknown tool: {tool_name}")

    rec, sess_err = _resolve_target_session(state, args.get("session_id"))
    if sess_err is not None:
        return _jsonrpc_ok(req_id, sess_err)
    assert rec is not None

    if tool_name == "speak":
        text = str(args.get("text") or "").strip()
        if not text:
            return _jsonrpc_ok(req_id, _tool_result({"code": "INVALID_ARGUMENTS", "message": "text is required"}, is_error=True))
        mode = str(args.get("mode") or "echo").strip().lower()
        if mode not in {"echo", "chat"}:
            return _jsonrpc_ok(req_id, _tool_result({"code": "INVALID_ARGUMENTS", "message": "mode must be echo or chat"}, is_error=True))
        payload, err_resp = await enqueue_speak(
            state,
            rec,
            text=text,
            mode=mode,
            emo=args.get("emo"),
            interrupt=bool(args.get("interrupt", False)),
            lang=args.get("lang"),
        )
        if err_resp is not None:
            return _jsonrpc_ok(req_id, _tool_result(err_resp.body.decode("utf-8", errors="replace"), is_error=True))
        return _jsonrpc_ok(req_id, _tool_result(payload, is_error=False))

    if tool_name == "set_emotion":
        emo = str(args.get("emo") or "").strip()
        role = state.store.get_role(rec.role_id) if rec.role_id else state.store.get_default_role()
        profile = state._resolve_emotion_profile(role)
        if not emo or emo not in profile.emotions:
            return _jsonrpc_ok(
                req_id,
                _tool_result(
                    {
                        "code": "INVALID_EMOTION",
                        "message": f"Unknown emotion '{emo}'. Available: {sorted(profile.emotions.keys())}",
                    },
                    is_error=True,
                ),
            )
        avatar_id = profile.avatar_id_for(emo) or profile.idle_avatar_id
        res = await set_avatar_with_recovery(state, rec, avatar_id, immediate=bool(args.get("immediate", False)))
        if rec.active_ws is not None and rec.ws_connected:
            try:
                await rec.active_ws.send_json(
                    {
                        "kind": "avatar.emotion",
                        "text": "",
                        "metadata": {
                            "emo": emo,
                            "source": "mcp",
                            "avatar_id": res["avatar_id"],
                        },
                    }
                )
            except Exception:
                pass
        return _jsonrpc_ok(
            req_id,
            _tool_result({"ok": True, "session_id": rec.session_id, "emo": emo, "avatar_id": res["avatar_id"]}, is_error=False),
        )

    # tool_name == "interrupt"
    leased_llm = None
    if rec.active_pipe is not None:
        target_pipe = rec.active_pipe
    else:
        target_pipe, leased_llm = state.acquire_pipeline(role_id=rec.role_id)
    try:
        await target_pipe.barge_in(rec.session_id, turn_id=rec.active_turn_id, lipsync_session=rec.lipsync)
    finally:
        await state.release_model_instance(leased_llm)
    if rec.active_task is not None and not rec.active_task.done():
        rec.active_task.cancel()
    if rec.speak_worker_task is not None and not rec.speak_worker_task.done():
        rec.speak_worker_task.cancel()
    if getattr(rec, "speak_queue", None) is not None:
        rec.speak_queue.clear()
    return _jsonrpc_ok(
        req_id,
        _tool_result({"ok": True, "session_id": rec.session_id, "avatar_id": rec.lipsync.current_avatar_id}, is_error=False),
    )


def register_mcp_routes(app: FastAPI, state: Any) -> None:
    @app.post("/mcp")
    async def mcp_http_endpoint(request: Request) -> Response:
        if not _mcp_enabled():
            return api_error(404, "MCP_DISABLED", "MCP HTTP endpoint is disabled (set TALKALIVE_MCP_ENABLED=1 to enable)")

        # Always reject cross-origin browser requests EVEN on loopback (prevents DNS rebinding / CSRF under CORS *)
        if is_cross_origin_header_present(request.headers.get("origin"), request.headers.get("host")):
            return api_error(403, "CROSS_ORIGIN_FORBIDDEN", "Cross-origin MCP requests are forbidden")

        mcp_tok = _mcp_token()
        require_auth = bool(mcp_tok) or state.auth_mode == "token" or not is_loopback_host(state.config.server.host)
        if require_auth:
            supplied = _extract_mcp_caller_token(request)
            valid_mcp = bool(mcp_tok) and constant_time_equals(supplied, mcp_tok)
            valid_admin = bool(state.admin_token) and constant_time_equals(supplied, state.admin_token)
            if not (valid_mcp or valid_admin):
                return api_error(401, "MCP_AUTH_REQUIRED", "Valid TALKALIVE_MCP_TOKEN or TALKALIVE_ADMIN_TOKEN required")

        try:
            body = await request.json()
        except Exception:
            return JSONResponse(_jsonrpc_error(None, -32700, "Parse error"), status_code=400)
        if not isinstance(body, dict):
            return JSONResponse(_jsonrpc_error(None, -32600, "Invalid Request"), status_code=400)

        reply = await handle_mcp_jsonrpc(state, body)
        if reply is None:
            return Response(status_code=202)
        return JSONResponse(reply)


async def _stdio_call_tool(base_url: str, token: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    import httpx

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    base = base_url.rstrip("/")

    async with httpx.AsyncClient(timeout=15.0) as client:
        sid = str(arguments.get("session_id") or "").strip()
        if not sid:
            r_list = await client.get(f"{base}/api/v1/admin/sessions", headers=headers)
            if r_list.status_code != 200:
                return _tool_result({"code": "HTTP_ERROR", "status": r_list.status_code, "detail": r_list.text}, is_error=True)
            sessions = r_list.json().get("sessions") or []
            if len(sessions) == 0:
                return _tool_result({"code": "NO_ACTIVE_SESSION", "message": "No active session found"}, is_error=True)
            if len(sessions) > 1:
                return _tool_result(
                    {"code": "AMBIGUOUS_SESSION", "sessions": [s["session_id"] for s in sessions]},
                    is_error=True,
                )
            sid = str(sessions[0]["session_id"])

        if name == "speak":
            resp = await client.post(
                f"{base}/api/v1/session/{sid}/speak",
                headers=headers,
                json={
                    "text": arguments.get("text", ""),
                    "mode": arguments.get("mode", "echo"),
                    "emo": arguments.get("emo"),
                    "interrupt": bool(arguments.get("interrupt", False)),
                    "lang": arguments.get("lang", "zh"),
                },
            )
            return _tool_result(resp.text, is_error=resp.status_code >= 400)
        if name == "set_emotion":
            emo = str(arguments.get("emo") or "").strip()
            r_emo = await client.get(f"{base}/api/v1/emotions", headers=headers)
            avatar_id = emo
            if r_emo.status_code == 200:
                emap = r_emo.json().get("emotions") or {}
                if emo in emap and emap[emo].get("variants"):
                    avatar_id = emap[emo]["variants"][0].get("avatar_id") or emo
            resp = await client.post(
                f"{base}/api/v1/session/{sid}/avatar",
                headers=headers,
                json={"avatar_id": avatar_id, "immediate": bool(arguments.get("immediate", False))},
            )
            return _tool_result(resp.text, is_error=resp.status_code >= 400)
        if name == "interrupt":
            resp = await client.post(f"{base}/api/v1/session/{sid}/interrupt", headers=headers)
            return _tool_result(resp.text, is_error=resp.status_code >= 400)
        return _tool_result({"code": "UNKNOWN_TOOL", "message": name}, is_error=True)


async def run_stdio_server(base_url: str, token: str) -> None:
    """Line-delimited JSON-RPC 2.0 stdio transport for local MCP clients (Claude Desktop / Cursor)."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            sys.stdout.write(json.dumps(_jsonrpc_error(None, -32700, "Parse error")) + "\n")
            sys.stdout.flush()
            continue
        req_id = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        if method == "notifications/initialized":
            continue
        if method == "initialize":
            out = _jsonrpc_ok(
                req_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "talkalive-mcp", "version": __version__},
                },
            )
        elif method == "ping":
            out = _jsonrpc_ok(req_id, {})
        elif method == "tools/list":
            out = _jsonrpc_ok(req_id, {"tools": list(MCP_TOOLS)})
        elif method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            if tname not in {"speak", "set_emotion", "interrupt"}:
                out = _jsonrpc_error(req_id, -32602, f"Unknown tool: {tname}")
            else:
                out = _jsonrpc_ok(req_id, await _stdio_call_tool(base_url, token, tname, targs))
        else:
            out = _jsonrpc_error(req_id, -32601, f"Method not found: {method}")
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description="TalkAlive lightweight 3-Tool MCP stdio server")
    parser.add_argument("--base-url", default=os.environ.get("TALKALIVE_BASE_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--token-env", default="TALKALIVE_ADMIN_TOKEN")
    args = parser.parse_args()
    token = os.environ.get(args.token_env, "").strip()
    asyncio.run(run_stdio_server(args.base_url, token))


if __name__ == "__main__":
    main()
