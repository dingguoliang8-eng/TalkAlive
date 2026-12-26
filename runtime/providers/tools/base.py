"""Explicit ToolRegistry with schema registration, timeout enforcement, and off switch."""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable
from typing import Any

from runtime.contracts import ToolResult, ToolSchema
from runtime.providers.base import (
    BaseProvider,
    ConfigField,
    coerce_bool,
    coerce_float,
    parse_csv_or_list,
)

ToolHandler = Callable[[dict[str, Any]], str | Awaitable[str]]


class BaseToolProvider(BaseProvider):
    """Abstract base class for callable tool providers exposed to the LLM."""

    slot = "tools"
    enabled: bool = True

    def schemas(self) -> list[ToolSchema]:
        return []

    def openai_tools(self) -> list[dict[str, Any]]:
        return [schema.to_openai_tool() for schema in self.schemas()]

    async def execute(
        self,
        name: str,
        args: dict[str, Any],
        deadline: float | None = None,
        *,
        tool_call_id: str = "",
    ) -> ToolResult:
        return ToolResult(
            tool_call_id=tool_call_id,
            name=name,
            content="Tools are disabled in current configuration.",
            ok=False,
            duration_ms=0.0,
        )


class ToolRegistry:
    """Explicit registry of callable tools for LLM function calling."""

    def __init__(self, *, enabled: bool = True, default_timeout_s: float = 10.0) -> None:
        self.enabled = enabled
        self.default_timeout_s = default_timeout_s
        self._tools: dict[str, tuple[ToolSchema, ToolHandler]] = {}

    def register(self, schema: ToolSchema, handler: ToolHandler) -> None:
        if schema.name in self._tools:
            raise ValueError(f"Tool already registered: {schema.name}")
        self._tools[schema.name] = (schema, handler)

    def schemas(self) -> list[ToolSchema]:
        if not self.enabled:
            return []
        return [self._tools[name][0] for name in sorted(self._tools)]

    def openai_tools(self) -> list[dict[str, Any]]:
        return [schema.to_openai_tool() for schema in self.schemas()]

    async def execute(
        self,
        name: str,
        args: dict[str, Any],
        deadline: float | None = None,
        *,
        tool_call_id: str = "",
    ) -> ToolResult:
        started = time.monotonic()
        if not self.enabled:
            return ToolResult(
                tool_call_id=tool_call_id,
                name=name,
                content="Tools are disabled in current configuration.",
                ok=False,
                duration_ms=0.0,
            )
        entry = self._tools.get(name)
        if entry is None:
            return ToolResult(
                tool_call_id=tool_call_id,
                name=name,
                content=f"Unknown tool: {name}",
                ok=False,
                duration_ms=0.0,
            )

        _, handler = entry
        timeout = self.default_timeout_s
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return ToolResult(
                    tool_call_id=tool_call_id,
                    name=name,
                    content="Tool execution deadline exceeded",
                    ok=False,
                    duration_ms=0.0,
                )
            timeout = min(timeout, remaining)

        try:
            res = handler(args)
            if inspect.isawaitable(res):
                output = await asyncio.wait_for(res, timeout=timeout)
            else:
                output = res
            elapsed_ms = (time.monotonic() - started) * 1000.0
            return ToolResult(
                tool_call_id=tool_call_id,
                name=name,
                content=str(output),
                ok=True,
                duration_ms=round(elapsed_ms, 2),
            )
        except Exception as exc:
            elapsed_ms = (time.monotonic() - started) * 1000.0
            from runtime.providers.base import URLValidationError

            if isinstance(exc, URLValidationError) or isinstance(exc, ValueError):
                safe_msg = str(exc)
            elif isinstance(exc, RuntimeError) and str(exc).startswith(
                ("Webhook ", "Web search ", "Weather ", "News ")
            ):
                safe_msg = str(exc)
            else:
                safe_msg = f"Tool execution error ({exc.__class__.__name__})"
            return ToolResult(
                tool_call_id=tool_call_id,
                name=name,
                content=f"Tool '{name}' failed: {safe_msg}",
                ok=False,
                duration_ms=round(elapsed_ms, 2),
            )


class OffToolProvider(BaseToolProvider):
    """Disabled tool provider emitting no tool schemas."""

    provider_id = "off"
    display_name = "关闭工具调用"
    display_name_en = "Tools Off"
    protocol = "none"
    mode = "local"
    badge = "已关闭"
    badge_en = "Disabled"
    description = "不向大模型暴露任何工具函数。"
    description_en = "Do not expose any callable tools to the LLM."
    enabled = False


class BuiltinToolProvider(BaseToolProvider):
    """Wraps a ToolRegistry as a BaseToolProvider for uniform schema discovery."""

    provider_id = "default"
    display_name = "内置工具集"
    display_name_en = "Built-in Tools"
    protocol = "python-builtin"
    mode = "local"
    badge = "零依赖"
    badge_en = "Zero-dep"
    description = "内置时间、联网搜索、天气查询、新闻播报及可选白名单 HTTP Webhook 工具。"
    description_en = "Built-in time, web search, weather, news, and optional allowlisted webhook tools."
    config_schema = (
        ConfigField(
            key="time_enabled",
            label="启用时间查询工具",
            label_en="Enable get_current_time",
            field_type="boolean",
            default=True,
        ),
        ConfigField(
            key="timezone",
            label="默认时区",
            label_en="Default Timezone",
            field_type="text",
            default="Asia/Shanghai",
            placeholder="Asia/Shanghai",
        ),
        ConfigField(
            key="web_search_enabled",
            label="启用联网搜索 (web_search)",
            label_en="Enable web_search",
            field_type="boolean",
            default=True,
            help="默认免 Key 自动切换 Google News RSS / Bing RSS / DuckDuckGo；可选填入 Tavily/Metaso/Bocha Key 增强效果。",
            help_en="Keyless Google News RSS / Bing RSS / DuckDuckGo fallback by default; optional Tavily/Metaso/Bocha key.",
        ),
        ConfigField(
            key="weather_enabled",
            label="启用天气查询 (get_weather)",
            label_en="Enable get_weather",
            field_type="boolean",
            default=True,
            help="默认免 Key 使用 Open-Meteo 全球天气接口。",
            help_en="Keyless Open-Meteo global forecast by default.",
        ),
        ConfigField(
            key="news_enabled",
            label="启用新闻播报 (get_news)",
            label_en="Enable get_news",
            field_type="boolean",
            default=True,
            help="默认免 Key 读取中新网官方分频道 RSS（科技频道空源时自动回退 IT之家 RSS）。",
            help_en="Keyless Chinanews RSS feeds by default (tech falls back to ITHome RSS when empty).",
        ),
        ConfigField(
            key="web_search_provider",
            label="搜索引擎后端",
            label_en="Web Search Provider",
            field_type="select",
            default="auto",
            advanced=True,
            options=(
                {"value": "auto", "label": "自动（有 Key 用付费，无 Key 多源免 Key）"},
                {"value": "bing_rss", "label": "Bing RSS（免 Key）"},
                {"value": "google_news", "label": "Google News RSS（免 Key）"},
                {"value": "duckduckgo", "label": "DuckDuckGo（免 Key）"},
                {"value": "tavily", "label": "Tavily"},
                {"value": "metaso", "label": "秘塔 Metaso"},
                {"value": "bocha", "label": "博查 Bocha"},
                {"value": "searxng", "label": "自建 SearXNG"},
            ),
        ),
        ConfigField(
            key="web_search_api_key",
            label="联网搜索 API Key（仅存内存）",
            label_en="Web Search API Key (RAM only)",
            field_type="password",
            default="",
            secret=True,
            advanced=True,
            help="可选，不落盘数据库；也可通过环境变量 TAVILY_API_KEY / METASO_API_KEY / BOCHA_API_KEY 配置。",
            help_en="Optional, RAM-only; or set TAVILY_API_KEY / METASO_API_KEY / BOCHA_API_KEY.",
        ),
        ConfigField(
            key="searxng_url",
            label="SearXNG 实例地址",
            label_en="SearXNG URL",
            field_type="url",
            default="",
            advanced=True,
            placeholder="https://searx.example.com",
            help="仅当搜索引擎选 SearXNG 或 auto 且未配 Key 时使用（受 SSRF 防护限制）。",
            help_en="Used when provider is searxng (SSRF-checked).",
        ),
        ConfigField(
            key="weather_provider",
            label="天气数据源",
            label_en="Weather Provider",
            field_type="select",
            default="open_meteo",
            advanced=True,
            options=(
                {"value": "open_meteo", "label": "Open-Meteo（全球免 Key）"},
                {"value": "qweather", "label": "和风天气 QWeather"},
            ),
        ),
        ConfigField(
            key="weather_api_key",
            label="和风天气 API Key（仅存内存）",
            label_en="QWeather API Key (RAM only)",
            field_type="password",
            default="",
            secret=True,
            advanced=True,
            help="仅选和风天气时需要，不落盘数据库；也可设置环境变量 QWEATHER_API_KEY。",
            help_en="Required for QWeather, RAM-only; or set QWEATHER_API_KEY.",
        ),
        ConfigField(
            key="weather_api_host",
            label="和风天气 API Host",
            label_en="QWeather API Host",
            field_type="text",
            default="",
            advanced=True,
            placeholder="abc.qweatherapi.com",
            help="填写纯域名（不含 https://），仅用于和风天气。",
            help_en="Bare hostname without scheme, for QWeather.",
        ),
        ConfigField(
            key="news_rss_url",
            label="自定义新闻 RSS 地址",
            label_en="Custom News RSS URL",
            field_type="url",
            default="",
            advanced=True,
            placeholder="https://example.com/rss.xml",
            help="留空默认使用中新网官方分频道 RSS（受 SSRF 防护限制）。",
            help_en="Leave empty for Chinanews RSS (SSRF-checked).",
        ),
        ConfigField(
            key="webhook_enabled",
            label="启用 HTTP Webhook",
            label_en="Enable http_webhook",
            field_type="boolean",
            default=False,
            advanced=True,
            help="默认关闭；仅允许访问白名单主机以防 SSRF。",
            help_en="Disabled by default; requires allowed_hosts to prevent SSRF.",
        ),
        ConfigField(
            key="allowed_hosts",
            label="Webhook 白名单主机",
            label_en="Webhook Allowed Hosts",
            field_type="csv",
            default="",
            advanced=True,
            placeholder="api.example.com",
        ),
    )

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> BuiltinToolProvider:
        from runtime.providers.tools.builtins import register_builtin_tools

        p = params or {}
        return cls(
            register_builtin_tools(
                ToolRegistry(enabled=True),
                time_enabled=coerce_bool(p.get("time_enabled"), True),
                default_timezone=str(p.get("timezone") or "Asia/Shanghai"),
                webhook_enabled=coerce_bool(p.get("webhook_enabled"), False),
                allowed_hosts=parse_csv_or_list(p.get("allowed_hosts")),
                webhook_timeout_s=max(1.0, coerce_float(p.get("timeout_s"), 8.0)),
                web_search_enabled=coerce_bool(p.get("web_search_enabled"), True),
                web_search_provider=str(p.get("web_search_provider") or "auto"),
                web_search_api_key=str(p.get("web_search_api_key") or ""),
                searxng_url=str(p.get("searxng_url") or ""),
                web_search_timeout_s=min(10.0, max(1.0, coerce_float(p.get("web_search_timeout_s"), 10.0))),
                weather_enabled=coerce_bool(p.get("weather_enabled"), True),
                weather_provider=str(p.get("weather_provider") or "open_meteo"),
                weather_api_key=str(p.get("weather_api_key") or ""),
                weather_api_host=str(p.get("weather_api_host") or ""),
                weather_timeout_s=min(8.0, max(1.0, coerce_float(p.get("weather_timeout_s"), 8.0))),
                news_enabled=coerce_bool(p.get("news_enabled"), True),
                news_rss_url=str(p.get("news_rss_url") or ""),
                news_timeout_s=min(10.0, max(1.0, coerce_float(p.get("news_timeout_s"), 8.0))),
            )
        )

    @property
    def enabled(self) -> bool:
        return self._registry.enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self._registry.enabled = value

    def register(self, schema: ToolSchema, handler: ToolHandler) -> None:
        self._registry.register(schema, handler)

    def schemas(self) -> list[ToolSchema]:
        return self._registry.schemas()

    def openai_tools(self) -> list[dict[str, Any]]:
        return self._registry.openai_tools()

    async def execute(
        self,
        name: str,
        args: dict[str, Any],
        deadline: float | None = None,
        *,
        tool_call_id: str = "",
    ) -> ToolResult:
        return await self._registry.execute(
            name, args, deadline=deadline, tool_call_id=tool_call_id
        )
