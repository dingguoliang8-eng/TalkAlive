"""Explicit ToolRegistry with schema registration, timeout enforcement, and off switch."""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable
from typing import Any

from runtime.contracts import ToolResult, ToolSchema

ToolHandler = Callable[[dict[str, Any]], str | Awaitable[str]]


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
        return [schema for schema, _ in self._tools.values()]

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
            return ToolResult(
                tool_call_id=tool_call_id,
                name=name,
                content=f"Tool '{name}' failed: {exc}",
                ok=False,
                duration_ms=round(elapsed_ms, 2),
            )
