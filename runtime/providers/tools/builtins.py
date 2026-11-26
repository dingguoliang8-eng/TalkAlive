"""Built-in TalkAlive tools: get_current_time and http_webhook."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from runtime.contracts import ToolSchema
from runtime.providers.tools.base import ToolRegistry


def register_builtin_tools(
    registry: ToolRegistry,
    *,
    time_enabled: bool = True,
    default_timezone: str = "Asia/Shanghai",
    webhook_enabled: bool = False,
    allowed_hosts: list[str] | None = None,
    webhook_timeout_s: float = 8.0,
    webhook_transport: httpx.AsyncBaseTransport | None = None,
) -> ToolRegistry:
    if time_enabled:
        async def get_current_time(args: dict[str, Any]) -> str:
            tz_name = str(args.get("timezone") or default_timezone).strip()
            try:
                tz = ZoneInfo(tz_name)
            except ZoneInfoNotFoundError:
                tz = timezone.utc
                tz_name = "UTC"
            now = datetime.now(tz)
            return json.dumps(
                {
                    "iso": now.isoformat(timespec="seconds"),
                    "timezone": tz_name,
                    "weekday": now.strftime("%A"),
                },
                ensure_ascii=False,
            )

        registry.register(
            ToolSchema(
                name="get_current_time",
                description="Return the current local date, time, and weekday for a given IANA timezone.",
                parameters={
                    "type": "object",
                    "properties": {
                        "timezone": {
                            "type": "string",
                            "description": "Optional IANA timezone such as Asia/Shanghai or UTC.",
                        }
                    },
                    "required": [],
                },
            ),
            get_current_time,
        )

    if webhook_enabled:
        allow_set = {host.strip().lower() for host in (allowed_hosts or []) if host.strip()}

        async def http_webhook(args: dict[str, Any]) -> str:
            url = str(args.get("url") or "").strip()
            parsed = urlparse(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError("Invalid webhook URL: only http/https with a valid host is allowed")
            host = parsed.hostname.lower()
            if allow_set and host not in allow_set:
                raise ValueError(f"Webhook host '{host}' is not in allowed_hosts")
            payload = args.get("payload")
            if payload is None:
                payload = {}
            async with httpx.AsyncClient(timeout=webhook_timeout_s, transport=webhook_transport) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                return resp.text[:2000]

        registry.register(
            ToolSchema(
                name="http_webhook",
                description="Send a JSON POST request to an allowed external webhook URL.",
                parameters={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "Target HTTP(S) webhook URL."},
                        "payload": {"type": "object", "description": "JSON request payload."},
                    },
                    "required": ["url"],
                },
            ),
            http_webhook,
        )

    return registry
