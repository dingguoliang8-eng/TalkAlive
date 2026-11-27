"""OpenAI-compatible streaming LLM provider (OpenAI / DeepSeek / Qwen / Ollama / vLLM)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

from runtime.contracts import LLMEvent, ToolCall
from runtime.providers.llm.base import LLMInterrupted


@dataclass(eq=False)
class _ActiveGeneration:
    """Tracks an in-flight upstream SSE response owned by this client.

    ``response`` stays ``None`` while awaiting upstream headers so an interrupt
    issued before headers arrive is remembered and applied as soon as the stream opens.
    """

    request_id: str
    response: httpx.Response | None = None
    interrupted: bool = False


class OpenAICompatLLM:
    """Singleton streaming client for any OpenAI /chat/completions compatible endpoint."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.openai.com/v1",
        api_key: str = "",
        model: str = "gpt-4o-mini",
        temperature: float = 0.7,
        timeout_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.timeout_s = timeout_s
        self._client = httpx.AsyncClient(timeout=timeout_s, transport=transport)
        self._active: set[_ActiveGeneration] = set()
        self._anonymous_seq = 0

    async def aclose(self) -> None:
        await self.interrupt(None)
        await self._client.aclose()

    def configure(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
    ) -> None:
        if base_url is not None and base_url.strip():
            self.base_url = base_url.strip().rstrip("/")
        if api_key is not None:
            self.api_key = api_key.strip()
        if model is not None and model.strip():
            self.model = model.strip()

    @property
    def is_configured(self) -> bool:
        if self.api_key:
            return True
        # Local Ollama / vLLM endpoints often require no API key.
        lower = self.base_url.lower()
        return "localhost" in lower or "127.0.0.1" in lower

    def _begin_generation(self, request_id: str | None) -> _ActiveGeneration:
        if not request_id:
            self._anonymous_seq += 1
            request_id = f"anonymous-{self._anonymous_seq}"
        gen = _ActiveGeneration(request_id=request_id)
        self._active.add(gen)
        return gen

    @staticmethod
    def _raise_if_interrupted(gen: _ActiveGeneration) -> None:
        if gen.interrupted:
            raise LLMInterrupted(f"LLM generation {gen.request_id!r} was interrupted")

    async def interrupt(self, request_id: str | None = None) -> int:
        """Close matching upstream SSE response(s) so active stream() raises LLMInterrupted."""
        targets = [
            gen
            for gen in tuple(self._active)
            if not gen.interrupted and (request_id is None or gen.request_id == request_id)
        ]
        if not targets:
            return 0
        for gen in targets:
            gen.interrupted = True
        close_coros = [
            gen.response.aclose()
            for gen in targets
            if gen.response is not None and not gen.response.is_closed
        ]
        if close_coros:
            await asyncio.gather(*close_coros, return_exceptions=True)
        return len(targets)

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

        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "stream": True,
        }
        if tools:
            payload["tools"] = tools

        pending_tool_calls: dict[int, dict[str, str]] = {}
        gen = self._begin_generation(request_id)

        try:
            async with self._client.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                headers=headers,
                json=payload,
                timeout=timeout,
            ) as response:
                gen.response = response
                self._raise_if_interrupted(gen)

                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", errors="replace")[:300]
                    self._raise_if_interrupted(gen)
                    yield LLMEvent(
                        kind="error",
                        error=f"LLM HTTP {response.status_code}: {body}",
                    )
                    return

                async for raw_line in response.aiter_lines():
                    self._raise_if_interrupted(gen)
                    line = raw_line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        frame = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue

                    choices = frame.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}

                    content = delta.get("content")
                    if isinstance(content, str) and content:
                        self._raise_if_interrupted(gen)
                        yield LLMEvent(kind="delta", text=content)

                    for tc_delta in delta.get("tool_calls") or []:
                        idx = int(tc_delta.get("index", 0))
                        entry = pending_tool_calls.setdefault(
                            idx,
                            {"id": tc_delta.get("id") or f"call_{idx}", "name": "", "arguments": ""},
                        )
                        if tc_delta.get("id"):
                            entry["id"] = str(tc_delta["id"])
                        fn = tc_delta.get("function") or {}
                        if fn.get("name"):
                            entry["name"] += str(fn["name"])
                        if fn.get("arguments"):
                            entry["arguments"] += str(fn["arguments"])

                self._raise_if_interrupted(gen)

        except LLMInterrupted:
            raise
        except (httpx.HTTPError, TimeoutError, RuntimeError) as exc:
            if gen.interrupted:
                raise LLMInterrupted(f"LLM generation {gen.request_id!r} was interrupted") from exc
            if isinstance(exc, (httpx.HTTPError, TimeoutError)):
                yield LLMEvent(kind="error", error=f"LLM request failed: {exc}")
                return
            raise
        finally:
            self._active.discard(gen)

        for idx in sorted(pending_tool_calls):
            entry = pending_tool_calls[idx]
            raw_args = entry["arguments"].strip() or "{}"
            try:
                parsed_args = json.loads(raw_args)
                if not isinstance(parsed_args, dict):
                    parsed_args = {"raw": parsed_args}
            except json.JSONDecodeError:
                parsed_args = {"raw": raw_args}
            if entry["name"]:
                yield LLMEvent(
                    kind="tool_call",
                    tool_call=ToolCall(id=entry["id"], name=entry["name"], arguments=parsed_args),
                )

        yield LLMEvent(kind="completed")
