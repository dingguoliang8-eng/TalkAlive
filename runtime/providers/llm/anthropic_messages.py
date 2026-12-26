"""Anthropic Messages native streaming LLM provider (with thinking block isolation)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

from runtime.contracts import LLMEvent, ToolCall
from runtime.providers.base import (
    ConfigField,
    ProbeResult,
    coerce_float,
    coerce_int,
    should_trust_env,
    validate_http_url,
)
from runtime.providers.llm.base import BaseLLMProvider, LLMInterrupted

_ANTHROPIC_VERSION = "2023-06-01"


@dataclass(eq=False)
class _ActiveAnthropicGen:
    request_id: str
    response: httpx.Response | None = None
    interrupted: bool = False


class AnthropicMessagesLLM(BaseLLMProvider):
    """Native Anthropic /v1/messages SSE streaming LLM provider."""

    provider_id = "anthropic_messages"
    display_name = "Anthropic Messages (原生)"
    display_name_en = "Anthropic Messages (Native)"
    protocol = "anthropic-messages-sse"
    mode = "cloud"
    badge = "原生思考"
    badge_en = "Native Thinking"
    description = "原生支持 Anthropic Messages API 及兼容网关，支持 thinking_budget_tokens 并严格隔离思考块。"
    description_en = "Native Anthropic /v1/messages SSE client with thinking_budget_tokens and thinking block filtering."
    requires_api_key = True
    config_schema = (
        ConfigField(key="base_url", label="Base URL", label_en="Base URL", field_type="url", default="https://api.anthropic.com", required=True),
        ConfigField(key="model", label="模型名称", label_en="Model", field_type="text", default="claude-sonnet-4-5", required=True),
        ConfigField(key="max_tokens", label="最大输出 Tokens", label_en="Max Tokens", field_type="integer", default=1024, required=True, min_value=1, max_value=128000),
        ConfigField(key="temperature", label="温度 (Temperature)", label_en="Temperature", field_type="number", default=0.7, min_value=0.0, max_value=1.0, step=0.1, advanced=True),
        ConfigField(
            key="thinking_mode",
            label="思考模式",
            label_en="Thinking Mode",
            field_type="select",
            default="off",
            options=(
                {"value": "off", "label": "关闭（低延迟，推荐）"},
                {"value": "on", "label": "开启（Extended Thinking）"},
                {"value": "auto", "label": "自动（不注入参数）"},
            ),
        ),
        ConfigField(key="thinking_budget_tokens", label="思考预算 Tokens (≥1024)", label_en="Thinking Budget Tokens", field_type="integer", default=2048, min_value=0, max_value=64000, advanced=True),
        ConfigField(key="timeout_s", label="超时（秒）", label_en="Timeout (s)", field_type="number", default=60.0, min_value=3.0, max_value=180.0, advanced=True),
    )
    presets = (
        {
            "id": "anthropic",
            "label": "Anthropic Official",
            "mode": "cloud",
            "base_url": "https://api.anthropic.com",
            "model": "claude-sonnet-4-5",
            "max_tokens": 1024,
            "thinking_mode": "off",
            "api_key_env": "ANTHROPIC_API_KEY",
        },
    )

    def __init__(
        self,
        *,
        base_url: str = "https://api.anthropic.com",
        api_key: str = "",
        model: str = "claude-sonnet-4-5",
        max_tokens: int = 1024,
        temperature: float = 0.7,
        thinking_mode: str = "off",
        thinking_budget_tokens: int = 2048,
        timeout_s: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = str(base_url or "https://api.anthropic.com").rstrip("/")
        self.api_key = str(api_key or "").strip()
        self.model = str(model or "claude-sonnet-4-5").strip()
        self.max_tokens = max(1, int(max_tokens))
        self.temperature = max(0.0, min(1.0, float(temperature)))
        mode = str(thinking_mode or "off").strip().lower()
        self.thinking_mode = mode if mode in {"off", "on", "auto"} else "off"
        self.thinking_budget_tokens = max(0, int(thinking_budget_tokens))
        self.timeout_s = max(3.0, float(timeout_s))
        self._transport = transport
        self._client = httpx.AsyncClient(
            timeout=self.timeout_s,
            transport=transport,
            trust_env=should_trust_env(self.base_url),
        )
        self._active: set[_ActiveAnthropicGen] = set()
        self._anonymous_seq = 0

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> AnthropicMessagesLLM:
        p = params or {}
        return cls(
            base_url=str(p.get("base_url") or "https://api.anthropic.com"),
            api_key=str(p.get("api_key") or api_key or ""),
            model=str(p.get("model") or "claude-sonnet-4-5"),
            max_tokens=max(1, coerce_int(p.get("max_tokens"), 1024)),
            temperature=max(0.0, min(1.0, coerce_float(p.get("temperature"), 0.7))),
            thinking_mode=str(p.get("thinking_mode") or "off"),
            thinking_budget_tokens=max(0, coerce_int(p.get("thinking_budget_tokens"), 2048)),
            timeout_s=max(3.0, coerce_float(p.get("timeout_s"), 60.0)),
        )

    async def aclose(self) -> None:
        await self.interrupt(None)
        await self._client.aclose()

    async def probe(self) -> ProbeResult:
        started = time.monotonic()
        if not self.api_key:
            return ProbeResult(ok=False, message="缺少 Anthropic API Key")
        try:
            url = validate_http_url(self.base_url)
        except ValueError as exc:
            return ProbeResult(ok=False, message=str(exc))
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": _ANTHROPIC_VERSION,
        }
        try:
            async with httpx.AsyncClient(
                timeout=min(self.timeout_s, 8.0),
                transport=self._transport,
                trust_env=should_trust_env(url),
            ) as client:
                resp = await client.get(f"{url}/v1/models", headers=headers)
            latency = (time.monotonic() - started) * 1000.0
            if resp.status_code < 400:
                return ProbeResult(ok=True, message=f"连接成功 (HTTP {resp.status_code})", latency_ms=latency)
            return ProbeResult(ok=False, message=f"上游返回 HTTP {resp.status_code}", latency_ms=latency)
        except Exception as exc:
            return ProbeResult(ok=False, message=f"连接失败 ({exc.__class__.__name__})", latency_ms=(time.monotonic() - started) * 1000.0)

    async def interrupt(self, request_id: str | None = None) -> int:
        targets = [
            g for g in tuple(self._active)
            if not g.interrupted and (request_id is None or g.request_id == request_id)
        ]
        for g in targets:
            g.interrupted = True
        coros = [g.response.aclose() for g in targets if g.response is not None and not g.response.is_closed]
        if coros:
            await asyncio.gather(*coros, return_exceptions=True)
        return len(targets)

    @staticmethod
    def _convert_messages(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
        system_parts: list[str] = []
        converted: list[dict[str, Any]] = []
        for msg in messages:
            role = msg.get("role")
            content = msg.get("content")
            if role == "system" and isinstance(content, str):
                system_parts.append(content)
            elif role == "assistant" and msg.get("tool_calls"):
                blocks: list[dict[str, Any]] = []
                if isinstance(content, str) and content:
                    blocks.append({"type": "text", "text": content})
                for tc in msg["tool_calls"]:
                    fn = tc.get("function") or {}
                    try:
                        parsed_in = json.loads(fn.get("arguments") or "{}")
                    except (TypeError, json.JSONDecodeError):
                        parsed_in = {}
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": tc.get("id") or "tool_1",
                            "name": fn.get("name") or "",
                            "input": parsed_in if isinstance(parsed_in, dict) else {},
                        }
                    )
                converted.append({"role": "assistant", "content": blocks})
            elif role in {"user", "assistant"} and isinstance(content, str):
                converted.append({"role": role, "content": content})
            elif role == "tool":
                converted.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": msg.get("tool_call_id") or "",
                                "content": str(content or ""),
                            }
                        ],
                    }
                )
        return "\n\n".join(system_parts), converted

    @staticmethod
    def _convert_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        if not tools:
            return []
        out: list[dict[str, Any]] = []
        for t in tools:
            fn = t.get("function") if t.get("type") == "function" else t
            if not isinstance(fn, dict) or not fn.get("name"):
                continue
            out.append(
                {
                    "name": fn["name"],
                    "description": fn.get("description") or "",
                    "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
                }
            )
        return out

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        deadline: float | None = None,
        *,
        request_id: str | None = None,
    ) -> AsyncIterator[LLMEvent]:
        timeout = self.timeout_s
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                yield LLMEvent(kind="error", error="LLM request deadline exceeded")
                return
            timeout = min(timeout, remaining)

        system_text, conv_messages = self._convert_messages(messages)
        max_tok = self.max_tokens
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": conv_messages,
            "stream": True,
        }
        if system_text:
            payload["system"] = system_text
        if self.thinking_mode == "on":
            budget = max(1024, self.thinking_budget_tokens or 2048)
            max_tok = max(max_tok, budget + 256)
            payload["thinking"] = {"type": "enabled", "budget_tokens": budget}
        else:
            payload["temperature"] = self.temperature
        payload["max_tokens"] = max_tok

        anthropic_tools = self._convert_tools(tools)
        if anthropic_tools:
            payload["tools"] = anthropic_tools

        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "x-api-key": self.api_key,
            "anthropic-version": _ANTHROPIC_VERSION,
        }

        if not request_id:
            self._anonymous_seq += 1
            request_id = f"anthropic-{self._anonymous_seq}"
        gen = _ActiveAnthropicGen(request_id=request_id)
        self._active.add(gen)

        active_blocks: dict[int, dict[str, Any]] = {}
        prompt_tokens = 0
        completion_tokens = 0
        cached_tokens = 0

        try:
            async with self._client.stream(
                "POST",
                f"{self.base_url}/v1/messages",
                headers=headers,
                json=payload,
                timeout=timeout,
            ) as response:
                gen.response = response
                if gen.interrupted:
                    raise LLMInterrupted(f"Interrupted {request_id}")
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", errors="replace")[:300]
                    yield LLMEvent(kind="error", error=f"Anthropic HTTP {response.status_code}: {body}")
                    return

                async for raw_line in response.aiter_lines():
                    if gen.interrupted:
                        raise LLMInterrupted(f"Interrupted {request_id}")
                    line = raw_line.strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str:
                        continue
                    try:
                        frame = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue

                    ev_type = frame.get("type")
                    if ev_type == "message_start":
                        usage = ((frame.get("message") or {}).get("usage") or {})
                        prompt_tokens = int(usage.get("input_tokens") or 0)
                        cached_tokens = int(usage.get("cache_read_input_tokens") or 0)
                    elif ev_type == "message_delta":
                        usage = frame.get("usage") or {}
                        completion_tokens = int(usage.get("output_tokens") or completion_tokens)
                    elif ev_type == "content_block_start":
                        idx = int(frame.get("index", 0))
                        blk = frame.get("content_block") or {}
                        active_blocks[idx] = {
                            "type": blk.get("type"),
                            "id": blk.get("id") or f"tool_{idx}",
                            "name": blk.get("name") or "",
                            "input_json": "",
                        }
                    elif ev_type == "content_block_delta":
                        idx = int(frame.get("index", 0))
                        delta = frame.get("delta") or {}
                        dtype = delta.get("type")
                        if dtype == "thinking_delta":
                            text = delta.get("thinking")
                            if isinstance(text, str) and text:
                                yield LLMEvent(kind="reasoning", text=text)
                        elif dtype == "text_delta":
                            text = delta.get("text")
                            if isinstance(text, str) and text:
                                yield LLMEvent(kind="delta", text=text)
                        elif dtype == "input_json_delta":
                            blk = active_blocks.get(idx)
                            if blk is not None:
                                blk["input_json"] += str(delta.get("partial_json") or "")
                    elif ev_type == "content_block_stop":
                        idx = int(frame.get("index", 0))
                        blk = active_blocks.pop(idx, None)
                        if blk and blk.get("type") == "tool_use" and blk.get("name"):
                            try:
                                parsed_args = json.loads(blk["input_json"] or "{}")
                                if not isinstance(parsed_args, dict):
                                    parsed_args = {"raw": parsed_args}
                            except json.JSONDecodeError:
                                parsed_args = {"raw": blk["input_json"]}
                            yield LLMEvent(
                                kind="tool_call",
                                tool_call=ToolCall(id=blk["id"], name=blk["name"], arguments=parsed_args),
                            )
                    elif ev_type == "error":
                        err_msg = (frame.get("error") or {}).get("message") or "Anthropic stream error"
                        yield LLMEvent(kind="error", error=err_msg)
                        return
        except LLMInterrupted:
            raise
        except httpx.HTTPError as exc:
            if gen.interrupted:
                raise LLMInterrupted(f"Interrupted {request_id}") from exc
            yield LLMEvent(kind="error", error=f"Anthropic request failed: {exc.__class__.__name__}")
            return
        finally:
            self._active.discard(gen)

        yield LLMEvent(
            kind="completed",
            usage={
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cached_tokens": cached_tokens,
            },
        )
