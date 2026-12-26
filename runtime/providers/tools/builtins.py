"""Built-in TalkAlive tools: time, web search, weather, news, and optional webhook."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from runtime.contracts import ToolSchema
from runtime.providers.base import URLValidationError, validate_safe_http_url
from runtime.providers.tools.base import ToolRegistry
from runtime.providers.tools.info_tools import (
    make_get_news_handler,
    make_get_weather_handler,
    make_web_search_handler,
)

logger = logging.getLogger(__name__)


def register_builtin_tools(
    registry: ToolRegistry,
    *,
    time_enabled: bool = True,
    default_timezone: str = "Asia/Shanghai",
    webhook_enabled: bool = False,
    allowed_hosts: list[str] | None = None,
    webhook_timeout_s: float = 8.0,
    webhook_transport: httpx.AsyncBaseTransport | None = None,
    web_search_enabled: bool = False,
    web_search_provider: str = "auto",
    web_search_api_key: str = "",
    searxng_url: str = "",
    web_search_timeout_s: float = 10.0,
    weather_enabled: bool = False,
    weather_provider: str = "open_meteo",
    weather_api_key: str = "",
    weather_api_host: str = "",
    weather_timeout_s: float = 8.0,
    news_enabled: bool = False,
    news_rss_url: str = "",
    news_timeout_s: float = 8.0,
    http_transport: httpx.AsyncBaseTransport | None = None,
    resolve_host: Callable[[str], list[str]] | None = None,
    clock: Callable[[], float] | None = None,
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
        clean_allowed = [host.strip().lower().rstrip(".") for host in (allowed_hosts or []) if host and host.strip()]

        async def http_webhook(args: dict[str, Any]) -> str:
            raw_url = str(args.get("url") or "").strip()
            validated_url = validate_safe_http_url(
                raw_url,
                label="http_webhook",
                allowed_hosts=clean_allowed,
                allow_private_hosts=False,
                require_allowlist=True,
                resolve_host=resolve_host,
            )
            payload = args.get("payload")
            if payload is None:
                payload = {}
            try:
                async with httpx.AsyncClient(
                    timeout=webhook_timeout_s,
                    transport=webhook_transport,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    resp = await client.post(validated_url, json=payload)
                    if 300 <= resp.status_code < 400:
                        raise URLValidationError("Webhook redirects are disallowed.", code="ssrf_blocked")
                    if resp.status_code >= 400:
                        raise RuntimeError(f"Webhook request returned HTTP {resp.status_code}.")
                    return resp.text[:2000]
            except URLValidationError:
                raise
            except httpx.TimeoutException:
                logger.warning("http_webhook timed out after %.1fs", webhook_timeout_s)
                raise RuntimeError("Webhook request timed out.") from None
            except httpx.HTTPError as exc:
                logger.warning("http_webhook transport error: %s", exc.__class__.__name__)
                raise RuntimeError("Webhook request failed due to network error.") from None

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

    if web_search_enabled:
        registry.register(
            ToolSchema(
                name="web_search",
                description="Search the web for up-to-date information and return concise summaries with source URLs.",
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query keywords in the user's language (use Chinese keywords for Chinese questions).",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of results to return (1-8, default 5).",
                            "minimum": 1,
                            "maximum": 8,
                        },
                    },
                    "required": ["query"],
                },
            ),
            make_web_search_handler(
                provider=web_search_provider,
                api_key=web_search_api_key,
                searxng_url=searxng_url,
                timeout_s=web_search_timeout_s,
                http_transport=http_transport,
                resolve_host=resolve_host,
            ),
        )

    if weather_enabled:
        registry.register(
            ToolSchema(
                name="get_weather",
                description="Get current weather conditions and a multi-day forecast. Omit location to auto-detect the user's current city via IP.",
                parameters={
                    "type": "object",
                    "properties": {
                        "location": {
                            "type": "string",
                            "description": "Optional city or place name, e.g. 上海, 北京, Tokyo. Leave empty to auto-detect the local city.",
                        },
                        "days": {
                            "type": "integer",
                            "description": "Number of forecast days (1-7, default 3).",
                            "minimum": 1,
                            "maximum": 7,
                        },
                        "lang": {
                            "type": "string",
                            "enum": ["zh", "en"],
                            "description": "Response language (zh or en, default zh).",
                        },
                    },
                    "required": [],
                },
            ),
            make_get_weather_handler(
                provider=weather_provider,
                api_key=weather_api_key,
                api_host=weather_api_host,
                default_timezone=default_timezone,
                timeout_s=weather_timeout_s,
                http_transport=http_transport,
                resolve_host=resolve_host,
                clock=clock,
            ),
        )

    if news_enabled:
        registry.register(
            ToolSchema(
                name="get_news",
                description="Fetch recent news headlines with brief summaries and publication timestamps by category.",
                parameters={
                    "type": "object",
                    "properties": {
                        "category": {
                            "type": "string",
                            "enum": ["general", "society", "finance", "tech", "world", "sports"],
                            "description": "News category (default general).",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum number of news items to return (1-10, default 5).",
                            "minimum": 1,
                            "maximum": 10,
                        },
                    },
                    "required": [],
                },
            ),
            make_get_news_handler(
                custom_rss_url=news_rss_url,
                default_timezone=default_timezone,
                timeout_s=news_timeout_s,
                http_transport=http_transport,
                resolve_host=resolve_host,
            ),
        )

    return registry
