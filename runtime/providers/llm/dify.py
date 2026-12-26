"""Dify Chat / Workflow / Completion SSE LLM provider.

Protocol mapping referenced from `xinnan-tech/xiaozhi-esp32-server`
(`core/providers/llm/dify/dify.py`).
Copyright (c) 2025 xinnan-tech (MIT)
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

from runtime.contracts import LLMEvent
from runtime.providers.base import (
    ConfigField,
    ProbeResult,
    coerce_float,
    should_trust_env,
    validate_http_url,
)
from runtime.providers.llm.base import BaseLLMProvider, LLMInterrupted

_ALLOWED_MODES = frozenset({"chat-messages", "workflows/run", "completion-messages"})


@dataclass(eq=False)
class _ActiveDifyGen:
    request_id: str
    response: httpx.Response | None = None
    interrupted: bool = False


class DifyLLMProvider(BaseLLMProvider):
    """Calls Dify REST SSE endpoints (`chat-messages`, `workflows/run`, `completion-messages`)."""

    provider_id = "dify"
    display_name = "Dify (对话 / 工作流)"
    display_name_en = "Dify (Chat / Workflow)"
    protocol = "dify-sse"
    mode = "hybrid"
    badge = "企业 RAG"
    badge_en = "Workflow"
    description = "接入 Dify 应用或工作流，按会话维护 conversation_id 并过滤 message_replace 防重复播报。"
    description_en = "Connect Dify apps/workflows over SSE with conversation state and message_replace filtering."
    requires_api_key = True
    config_schema = (
        ConfigField(key="base_url", label="Dify API 地址", label_en="Dify API Base URL", field_type="url", default="https://api.dify.ai/v1", required=True),
        ConfigField(key="api_key", label="App API Key", label_en="App API Key", field_type="password", default="", required=True, secret=True, placeholder="DIFY_API_KEY"),
        ConfigField(
            key="mode",
            label="调用模式",
            label_en="Mode",
            field_type="select",
            default="chat-messages",
            required=True,
            options=(
                {"value": "chat-messages", "label": "对话应用 (chat-messages)"},
                {"value": "workflows/run", "label": "工作流 (workflows/run)"},
                {"value": "completion-messages", "label": "文本补全 (completion-messages)"},
            ),
        ),
        ConfigField(key="timeout_s", label="超时（秒）", label_en="Timeout (s)", field_type="number", default=60.0, min_value=3.0, max_value=180.0, advanced=True),
    )
    presets = (
        {
            "id": "dify_cloud",
            "label": "Dify Cloud",
            "mode": "cloud",
            "base_url": "https://api.dify.ai/v1",
            "api_key_env": "DIFY_API_KEY",
        },
    )

    def __init__(
        self,
        *,
        base_url: str = "https://api.dify.ai/v1",
        api_key: str = "",
        mode: str = "chat-messages",
        timeout_s: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = str(base_url or "https://api.dify.ai/v1").rstrip("/")
        self.api_key = str(api_key or "").strip()
        clean_mode = str(mode or "chat-messages").strip()
        self.dify_mode = clean_mode if clean_mode in _ALLOWED_MODES else "chat-messages"
        self.timeout_s = max(3.0, float(timeout_s))
        self._transport = transport
        self._client = httpx.AsyncClient(
            timeout=self.timeout_s,
            transport=transport,
            trust_env=should_trust_env(self.base_url),
        )
        self._conversations: dict[str, str] = {}
        self._active: set[_ActiveDifyGen] = set()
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
    ) -> DifyLLMProvider:
        p = params or {}
        return cls(
            base_url=str(p.get("base_url") or "https://api.dify.ai/v1"),
            api_key=str(p.get("api_key") or api_key or ""),
            mode=str(p.get("mode") or "chat-messages"),
            timeout_s=max(3.0, coerce_float(p.get("timeout_s"), 60.0)),
        )

    async def aclose(self) -> None:
        await self.interrupt(None)
        await self._client.aclose()

    async def probe(self) -> ProbeResult:
        started = time.monotonic()
        if not self.api_key:
            return ProbeResult(ok=False, message="缺少 Dify API Key")
        try:
            url = validate_http_url(self.base_url)
        except ValueError as exc:
            return ProbeResult(ok=False, message=str(exc))
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(
                timeout=min(self.timeout_s, 8.0),
                transport=self._transport,
                trust_env=should_trust_env(url),
            ) as client:
                resp = await client.get(f"{url}/info", headers=headers)
            latency = (time.monotonic() - started) * 1000.0
            if resp.status_code < 400:
                return ProbeResult(ok=True, message="Dify 连接成功", latency_ms=latency)
            return ProbeResult(ok=False, message=f"Dify 返回 HTTP {resp.status_code}", latency_ms=latency)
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

    def reset_session(self, session_id: str) -> None:
        self._conversations.pop(session_id, None)

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        deadline: float | None = None,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
    ) -> AsyncIterator[LLMEvent]:
        timeout = self.timeout_s
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                yield LLMEvent(kind="error", error="LLM request deadline exceeded")
                return
            timeout = min(timeout, remaining)

        query = ""
        for m in reversed(messages):
            if m.get("role") == "user" and isinstance(m.get("content"), str):
                query = m["content"]
                break

        conv_key = session_id or "default"
        payload: dict[str, Any]
        if self.dify_mode == "chat-messages":
            payload = {
                "inputs": {},
                "query": query,
                "response_mode": "streaming",
                "user": conv_key,
            }
            if conv_key in self._conversations:
                payload["conversation_id"] = self._conversations[conv_key]
        elif self.dify_mode == "workflows/run":
            payload = {
                "inputs": {"query": query},
                "response_mode": "streaming",
                "user": conv_key,
            }
        else:
            payload = {
                "inputs": {"query": query},
                "response_mode": "streaming",
                "user": conv_key,
            }

        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Authorization": f"Bearer {self.api_key}",
        }
        if not request_id:
            self._anonymous_seq += 1
            request_id = f"dify-{self._anonymous_seq}"
        gen = _ActiveDifyGen(request_id=request_id)
        self._active.add(gen)

        try:
            async with self._client.stream(
                "POST",
                f"{self.base_url}/{self.dify_mode}",
                headers=headers,
                json=payload,
                timeout=timeout,
            ) as response:
                gen.response = response
                if gen.interrupted:
                    raise LLMInterrupted(f"Interrupted {request_id}")
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", errors="replace")[:300]
                    yield LLMEvent(kind="error", error=f"Dify HTTP {response.status_code}: {body}")
                    return

                async for raw_line in response.aiter_lines():
                    if gen.interrupted:
                        raise LLMInterrupted(f"Interrupted {request_id}")
                    line = raw_line.strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        frame = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue

                    cid = frame.get("conversation_id")
                    if self.dify_mode == "chat-messages" and isinstance(cid, str) and cid:
                        self._conversations[conv_key] = cid

                    event = frame.get("event")
                    if event == "message_replace":
                        # Filter duplicate full-text replacement events to prevent repeated TTS speech.
                        continue
                    if event in {"message", "agent_message"}:
                        text = frame.get("answer")
                        if isinstance(text, str) and text:
                            yield LLMEvent(kind="delta", text=text)
                    elif event == "text_chunk":
                        text = ((frame.get("data") or {}).get("text"))
                        if isinstance(text, str) and text:
                            yield LLMEvent(kind="delta", text=text)
                    elif event == "error":
                        yield LLMEvent(kind="error", error=str(frame.get("message") or "Dify error"))
                        return
        except LLMInterrupted:
            raise
        except httpx.HTTPError as exc:
            if gen.interrupted:
                raise LLMInterrupted(f"Interrupted {request_id}") from exc
            yield LLMEvent(kind="error", error=f"Dify request failed: {exc.__class__.__name__}")
            return
        finally:
            self._active.discard(gen)

        yield LLMEvent(kind="completed")
