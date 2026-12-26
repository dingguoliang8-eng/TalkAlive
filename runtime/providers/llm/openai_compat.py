"""OpenAI-compatible streaming LLM provider (OpenAI / DeepSeek / Qwen / Ollama / vLLM)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from runtime.contracts import LLMEvent, ToolCall
from runtime.providers.base import (
    ConfigField,
    ProbeResult,
    coerce_float,
    coerce_int,
    is_local_or_private_host,
    should_trust_env,
    validate_http_url,
)
from runtime.providers.llm.base import BaseLLMProvider, LLMInterrupted

_VALID_THINKING_MODES = frozenset({"off", "on", "auto"})
_VALID_THINKING_DIALECTS = frozenset(
    {
        "auto",
        "passthrough",
        "none",
        "enable_thinking",
        "thinking_object",
        "chat_template_kwargs",
        "openai_effort",
        "openrouter_reasoning",
    }
)
_VALID_THINKING_EFFORTS = frozenset({"low", "medium", "high"})

_DOMAIN_THINKING_DIALECTS: tuple[tuple[str, str], ...] = (
    ("dashscope.aliyuncs.com", "enable_thinking"),
    ("api.siliconflow.cn", "enable_thinking"),
    ("api.deepseek.com", "thinking_object"),
    ("open.bigmodel.cn", "thinking_object"),
    ("ark.cn-beijing.volces.com", "thinking_object"),
    ("api.moonshot.cn", "thinking_object"),
    ("ai-gateway.vei.volces.com", "thinking_object"),
    ("openrouter.ai", "openrouter_reasoning"),
    ("api.openai.com", "openai_effort"),
    ("generativelanguage.googleapis.com", "openai_effort"),
)


def resolve_thinking_dialect(base_url: str, configured_dialect: str = "auto") -> str:
    """Resolve effective thinking dialect from explicit setting or base_url host."""
    dialect = str(configured_dialect or "auto").strip().lower()
    if dialect not in _VALID_THINKING_DIALECTS:
        dialect = "auto"
    if dialect != "auto":
        return dialect
    host = (urlparse(str(base_url or "")).hostname or "").strip().lower().rstrip(".")
    for suffix, mapped in _DOMAIN_THINKING_DIALECTS:
        if host == suffix or host.endswith(f".{suffix}"):
            return mapped
    return "passthrough"


def build_thinking_payload(
    base_url: str,
    *,
    thinking_mode: str = "off",
    thinking_dialect: str = "auto",
    thinking_effort: str = "",
) -> dict[str, Any]:
    """Return top-level JSON parameters for thinking control (never wrapped in extra_body)."""
    mode = str(thinking_mode or "off").strip().lower()
    if mode not in _VALID_THINKING_MODES:
        mode = "off"
    if mode == "auto":
        return {}
    dialect = resolve_thinking_dialect(base_url, thinking_dialect)
    if dialect in {"passthrough", "none"}:
        return {}
    enabled = mode == "on"
    effort = str(thinking_effort or "").strip().lower()
    if effort == "default":
        effort = ""
    if dialect == "enable_thinking":
        return {"enable_thinking": enabled}
    if dialect == "thinking_object":
        return {"thinking": {"type": "enabled" if enabled else "disabled"}}
    if dialect == "chat_template_kwargs":
        return {"chat_template_kwargs": {"enable_thinking": enabled}}
    if dialect == "openai_effort":
        return {
            "reasoning_effort": (effort if effort in _VALID_THINKING_EFFORTS else "medium")
            if enabled
            else "none"
        }
    if dialect == "openrouter_reasoning":
        if enabled:
            return {
                "reasoning": {
                    "effort": effort if effort in _VALID_THINKING_EFFORTS else "medium"
                }
            }
        return {"reasoning": {"enabled": False}}
    return {}


class _ThinkTagStripper:
    """Streaming state machine that strips <think>...</think> across chunk boundaries."""

    _OPEN = "<think>"
    _CLOSE = "</think>"

    def __init__(self) -> None:
        self._buf = ""
        self._in_think = False

    def feed(self, text: str) -> tuple[str, str]:
        """Return ``(spoken_text, reasoning_text)`` stripped from incoming chunk."""
        if not text:
            return "", ""
        self._buf += text
        spoken: list[str] = []
        reasoning: list[str] = []
        while self._buf:
            tag = self._CLOSE if self._in_think else self._OPEN
            low = self._buf.lower()
            idx = low.find(tag)
            if idx != -1:
                segment = self._buf[:idx]
                if segment:
                    (reasoning if self._in_think else spoken).append(segment)
                self._buf = self._buf[idx + len(tag) :]
                self._in_think = not self._in_think
                continue
            # Hold back any suffix that could be a partial match of `tag`
            max_partial = min(len(tag) - 1, len(self._buf))
            hold = 0
            for k in range(max_partial, 0, -1):
                if low.endswith(tag[:k]):
                    hold = k
                    break
            if hold > 0:
                emit = self._buf[:-hold]
                self._buf = self._buf[-hold:]
            else:
                emit = self._buf
                self._buf = ""
            if emit:
                (reasoning if self._in_think else spoken).append(emit)
            break
        return "".join(spoken), "".join(reasoning)

    def flush(self) -> tuple[str, str]:
        if not self._buf:
            return "", ""
        tail = self._buf
        self._buf = ""
        if self._in_think:
            return "", tail
        return tail, ""


@dataclass(eq=False)
class _ActiveGeneration:
    """Tracks an in-flight upstream SSE response owned by this client.

    ``response`` stays ``None`` while awaiting upstream headers so an interrupt
    issued before headers arrive is remembered and applied as soon as the stream opens.
    """

    request_id: str
    response: httpx.Response | None = None
    interrupted: bool = False


class OpenAICompatLLM(BaseLLMProvider):
    """Singleton streaming client for any OpenAI /chat/completions compatible endpoint."""

    provider_id = "openai_compat"
    display_name = "OpenAI 兼容对话模型"
    display_name_en = "OpenAI-Compatible LLM"
    protocol = "openai-chat-completions"
    mode = "hybrid"
    badge = "通用协议"
    badge_en = "Universal"
    description = "兼容 OpenAI、DeepSeek、通义千问、火山方舟、智谱 GLM、硅基流动、Kimi、MiniMax、Gemini、讯飞星火、OpenRouter、Ollama、vLLM、SGLang、LM Studio、Xinference。"
    description_en = "Supports OpenAI, DeepSeek, Qwen, Doubao Ark, Zhipu GLM, SiliconFlow, Moonshot, MiniMax, Gemini, Spark, OpenRouter, Ollama, vLLM, SGLang, LM Studio, and Xinference."
    config_schema = (
        ConfigField(
            key="base_url",
            label="Base URL",
            label_en="Base URL",
            field_type="url",
            default="https://api.openai.com/v1",
            required=True,
            placeholder="http://127.0.0.1:8000/v1",
            help="本地 Ollama / vLLM / SGLang 或局域网地址无需填写 API Key。",
            help_en="Local Ollama / vLLM / SGLang or LAN addresses work without an API key.",
        ),
        ConfigField(
            key="model",
            label="模型名称",
            label_en="Model",
            field_type="text",
            default="gpt-4o-mini",
            required=True,
            placeholder="Qwen/Qwen2.5-7B-Instruct",
        ),
        ConfigField(
            key="temperature",
            label="温度 (Temperature)",
            label_en="Temperature",
            field_type="number",
            default=0.7,
            min_value=0.0,
            max_value=2.0,
            step=0.1,
        ),
        ConfigField(
            key="max_tokens",
            label="最大输出 Tokens（0=不限制）",
            label_en="Max Tokens (0 = unlimited)",
            field_type="integer",
            default=1024,
            min_value=0,
            max_value=128000,
        ),
        ConfigField(
            key="thinking_mode",
            label="思考模式 (Thinking)",
            label_en="Thinking Mode",
            field_type="select",
            default="off",
            options=(
                {"value": "off", "label": "关闭（低延迟，推荐）"},
                {"value": "on", "label": "开启（深度推理）"},
                {"value": "auto", "label": "自动（不注入参数）"},
            ),
            help="实时数字人建议关闭；强制思考模型若报 400 请改为自动。",
            help_en="Keep off for low-latency live avatars; switch to auto if forced-thinking models return 400.",
        ),
        ConfigField(
            key="thinking_dialect",
            label="思考协议方言",
            label_en="Thinking Dialect",
            field_type="select",
            default="auto",
            options=(
                {"value": "auto", "label": "自动（按域名匹配）"},
                {"value": "passthrough", "label": "透传（不发送参数）"},
                {"value": "enable_thinking", "label": "enable_thinking (DashScope/SiliconFlow)"},
                {"value": "thinking_object", "label": "thinking.type (DeepSeek/GLM/Doubao/Kimi)"},
                {"value": "chat_template_kwargs", "label": "chat_template_kwargs (vLLM/SGLang)"},
                {"value": "openai_effort", "label": "reasoning_effort (OpenAI/Gemini)"},
                {"value": "openrouter_reasoning", "label": "reasoning (OpenRouter)"},
            ),
        ),
        ConfigField(
            key="thinking_effort",
            label="思考强度（可选）",
            label_en="Thinking Effort (optional)",
            field_type="select",
            default="default",
            options=(
                {"value": "default", "label": "默认"},
                {"value": "low", "label": "low"},
                {"value": "medium", "label": "medium"},
                {"value": "high", "label": "high"},
            ),
        ),
        ConfigField(
            key="timeout_s",
            label="超时（秒）",
            label_en="Timeout (s)",
            field_type="number",
            default=30.0,
            min_value=3.0,
            max_value=180.0,
            step=1.0,
        ),
    )
    presets = (
        {"id": "openai", "label": "OpenAI", "mode": "cloud", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini", "api_key_env": "OPENAI_API_KEY", "thinking_dialect": "openai_effort"},
        {"id": "deepseek", "label": "DeepSeek", "mode": "cloud", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "api_key_env": "DEEPSEEK_API_KEY", "thinking_dialect": "thinking_object"},
        {"id": "dashscope", "label": "通义千问 (DashScope)", "mode": "cloud", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus", "api_key_env": "DASHSCOPE_API_KEY", "thinking_dialect": "enable_thinking"},
        {"id": "openrouter", "label": "OpenRouter", "mode": "cloud", "base_url": "https://openrouter.ai/api/v1", "model": "openai/gpt-4o-mini", "api_key_env": "OPENROUTER_API_KEY", "thinking_dialect": "openrouter_reasoning"},
        {"id": "doubao_ark", "label": "火山方舟 (Doubao)", "mode": "cloud", "base_url": "https://ark.cn-beijing.volces.com/api/v3", "model": "doubao-seed-2-0-lite-260215", "api_key_env": "DOUBAO_API_KEY", "thinking_dialect": "thinking_object"},
        {"id": "zhipu_glm", "label": "智谱 GLM (BigModel)", "mode": "cloud", "base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-flash", "api_key_env": "ZHIPU_API_KEY", "thinking_dialect": "thinking_object"},
        {"id": "siliconflow", "label": "硅基流动 (SiliconFlow)", "mode": "cloud", "base_url": "https://api.siliconflow.cn/v1", "model": "Qwen/Qwen2.5-7B-Instruct", "api_key_env": "SILICONFLOW_API_KEY", "thinking_dialect": "enable_thinking"},
        {"id": "moonshot", "label": "月之暗面 (Kimi)", "mode": "cloud", "base_url": "https://api.moonshot.cn/v1", "model": "", "api_key_env": "MOONSHOT_API_KEY", "thinking_dialect": "thinking_object"},
        {"id": "minimax", "label": "MiniMax LLM", "mode": "cloud", "base_url": "https://api.minimax.io/v1", "model": "MiniMax-M2", "api_key_env": "MINIMAX_API_KEY", "thinking_dialect": "passthrough"},
        {"id": "gemini_openai", "label": "Google Gemini (兼容端点)", "mode": "cloud", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-2.5-flash", "api_key_env": "GEMINI_API_KEY", "thinking_dialect": "openai_effort"},
        {"id": "xfyun_spark", "label": "讯飞星火 (OpenAI 兼容)", "mode": "cloud", "base_url": "https://spark-api-open.xf-yun.com/v1", "model": "lite", "api_key_env": "XFYUN_API_KEY", "thinking_dialect": "none"},
        {"id": "volc_edge_gw", "label": "火山边缘大模型网关", "mode": "cloud", "base_url": "https://ai-gateway.vei.volces.com/v1", "model": "doubao-pro-32k-functioncall", "api_key_env": "VOLC_API_KEY", "thinking_dialect": "thinking_object"},
        {"id": "ollama", "label": "Ollama (本地)", "mode": "local", "base_url": "http://127.0.0.1:11434/v1", "model": "qwen3.5:4b", "api_key_env": "OLLAMA_API_KEY", "thinking_dialect": "openai_effort"},
        {"id": "vllm", "label": "vLLM (本地 / 内网)", "mode": "local", "base_url": "http://127.0.0.1:8000/v1", "model": "Qwen/Qwen2.5-7B-Instruct", "api_key_env": "VLLM_API_KEY", "thinking_dialect": "chat_template_kwargs"},
        {"id": "sglang", "label": "SGLang (本地 / 内网)", "mode": "local", "base_url": "http://127.0.0.1:30000/v1", "model": "Qwen/Qwen2.5-7B-Instruct", "api_key_env": "VLLM_API_KEY", "thinking_dialect": "chat_template_kwargs"},
        {"id": "lm_studio", "label": "LM Studio (本地)", "mode": "local", "base_url": "http://127.0.0.1:1234/v1", "model": "local-model", "api_key_env": "", "thinking_dialect": "passthrough"},
        {"id": "xinference", "label": "Xinference (本地 / 内网)", "mode": "local", "base_url": "http://127.0.0.1:9997/v1", "model": "qwen2.5:72b-AWQ", "api_key_env": "", "thinking_dialect": "passthrough"},
    )

    def __init__(
        self,
        *,
        base_url: str = "https://api.openai.com/v1",
        api_key: str = "",
        model: str = "gpt-4o-mini",
        temperature: float = 0.7,
        timeout_s: float = 30.0,
        max_tokens: int = 1024,
        thinking_mode: str = "off",
        thinking_dialect: str = "auto",
        thinking_effort: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.timeout_s = timeout_s
        self.max_tokens = max(0, int(max_tokens))
        mode = str(thinking_mode or "off").strip().lower()
        self.thinking_mode = mode if mode in _VALID_THINKING_MODES else "off"
        dialect = str(thinking_dialect or "auto").strip().lower()
        self.thinking_dialect = dialect if dialect in _VALID_THINKING_DIALECTS else "auto"
        effort = str(thinking_effort or "").strip().lower()
        if effort == "default":
            effort = ""
        self.thinking_effort = effort if effort in _VALID_THINKING_EFFORTS else ""
        self._transport = transport
        self._trust_env = should_trust_env(self.base_url)
        self._client = httpx.AsyncClient(
            timeout=timeout_s,
            transport=transport,
            trust_env=self._trust_env,
        )
        self._active: set[_ActiveGeneration] = set()
        self._recycle_tasks: set[asyncio.Task[None]] = set()
        self._anonymous_seq = 0

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> OpenAICompatLLM:
        p = params or {}
        return cls(
            base_url=str(p.get("base_url") or "https://api.openai.com/v1"),
            api_key=api_key,
            model=str(p.get("model") or "gpt-4o-mini"),
            temperature=max(0.0, min(2.0, coerce_float(p.get("temperature"), 0.7))),
            timeout_s=max(1.0, coerce_float(p.get("timeout_s"), 30.0)),
            max_tokens=max(0, coerce_int(p.get("max_tokens"), 1024)),
            thinking_mode=str(p.get("thinking_mode") or "off"),
            thinking_dialect=str(p.get("thinking_dialect") or "auto"),
            thinking_effort=str(p.get("thinking_effort") or ""),
        )

    async def aclose(self) -> None:
        await self.interrupt(None)
        if self._recycle_tasks:
            await asyncio.gather(*list(self._recycle_tasks), return_exceptions=True)
            self._recycle_tasks.clear()
        await self._client.aclose()

    def _rebuild_client_if_needed(self) -> None:
        desired = should_trust_env(self.base_url)
        if desired != self._trust_env:
            self._trust_env = desired
            old_client = self._client
            self._client = httpx.AsyncClient(
                timeout=self.timeout_s,
                transport=self._transport,
                trust_env=self._trust_env,
            )
            try:
                loop = asyncio.get_running_loop()
                task = loop.create_task(old_client.aclose())
                self._recycle_tasks.add(task)
                task.add_done_callback(self._recycle_tasks.discard)
            except RuntimeError:
                pass

    def configure(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        temperature: float | None = None,
        timeout_s: float | None = None,
        max_tokens: int | None = None,
        thinking_mode: str | None = None,
        thinking_dialect: str | None = None,
        thinking_effort: str | None = None,
    ) -> None:
        if base_url is not None and base_url.strip():
            self.base_url = base_url.strip().rstrip("/")
            self._rebuild_client_if_needed()
        if api_key is not None:
            self.api_key = api_key.strip()
        if model is not None and model.strip():
            self.model = model.strip()
        if temperature is not None:
            self.temperature = max(0.0, min(2.0, float(temperature)))
        if timeout_s is not None:
            self.timeout_s = max(1.0, float(timeout_s))
        if max_tokens is not None:
            try:
                self.max_tokens = max(0, int(max_tokens))
            except (TypeError, ValueError):
                pass
        if thinking_mode is not None:
            mode = str(thinking_mode).strip().lower()
            if mode in _VALID_THINKING_MODES:
                self.thinking_mode = mode
        if thinking_dialect is not None:
            dialect = str(thinking_dialect).strip().lower()
            if dialect in _VALID_THINKING_DIALECTS:
                self.thinking_dialect = dialect
        if thinking_effort is not None:
            effort = str(thinking_effort).strip().lower()
            self.thinking_effort = effort if effort in _VALID_THINKING_EFFORTS else ""

    @property
    def is_configured(self) -> bool:
        if self.api_key:
            return True
        # Local / LAN Ollama, vLLM, SGLang, LM Studio endpoints commonly require no API key.
        return is_local_or_private_host(self.base_url)

    async def probe(self) -> ProbeResult:
        started = time.monotonic()
        try:
            url = validate_http_url(self.base_url)
        except ValueError as exc:
            return ProbeResult(ok=False, message=str(exc))
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            async with httpx.AsyncClient(
                timeout=min(self.timeout_s, 8.0),
                transport=self._transport,
                trust_env=should_trust_env(url),
            ) as client:
                resp = await client.get(f"{url}/models", headers=headers)
            latency = (time.monotonic() - started) * 1000.0
            if resp.status_code >= 400:
                return ProbeResult(
                    ok=False,
                    message=f"上游返回 HTTP {resp.status_code}",
                    latency_ms=latency,
                )
            models: list[str] = []
            try:
                body = resp.json()
                raw_data = body.get("data") if isinstance(body, dict) else []
                if isinstance(raw_data, list):
                    models = [str(m.get("id")) for m in raw_data if isinstance(m, dict) and m.get("id")][:20]
            except ValueError:
                pass
            suffix = f"，检测到 {len(models)} 个模型" if models else ""
            return ProbeResult(
                ok=True,
                message=f"连接成功{suffix}",
                latency_ms=latency,
                details={"models": models},
            )
        except Exception as exc:
            return ProbeResult(
                ok=False,
                message=f"无法连接 ({url})：{exc}",
                latency_ms=(time.monotonic() - started) * 1000.0,
            )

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
            "stream_options": {"include_usage": True},
        }
        if self.max_tokens > 0:
            payload["max_tokens"] = self.max_tokens
        payload.update(
            build_thinking_payload(
                self.base_url,
                thinking_mode=self.thinking_mode,
                thinking_dialect=self.thinking_dialect,
                thinking_effort=self.thinking_effort,
            )
        )
        if tools:
            payload["tools"] = tools

        pending_tool_calls: dict[int, dict[str, str]] = {}
        usage_info: dict[str, int] | None = None
        think_stripper = _ThinkTagStripper()
        gen = self._begin_generation(request_id)

        try:
            for attempt in range(2):
                async with self._client.stream(
                    "POST",
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=timeout,
                ) as response:
                    gen.response = response
                    self._raise_if_interrupted(gen)

                    if response.status_code == 400 and attempt == 0 and "stream_options" in payload:
                        await response.aread()
                        self._raise_if_interrupted(gen)
                        payload.pop("stream_options", None)
                        continue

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

                        raw_usage = frame.get("usage")
                        if isinstance(raw_usage, dict):
                            prompt_details = raw_usage.get("prompt_tokens_details") or {}
                            cached_val = (
                                prompt_details.get("cached_tokens")
                                if isinstance(prompt_details, dict)
                                else None
                            )
                            if cached_val is None:
                                cached_val = raw_usage.get("prompt_cache_hit_tokens")
                            usage_info = {
                                "prompt_tokens": int(raw_usage.get("prompt_tokens") or 0),
                                "completion_tokens": int(raw_usage.get("completion_tokens") or 0),
                                "cached_tokens": int(cached_val or 0),
                            }

                        choices = frame.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}

                        reasoning_chunk = delta.get("reasoning_content")
                        if not isinstance(reasoning_chunk, str) or not reasoning_chunk:
                            reasoning_chunk = delta.get("reasoning")
                        if isinstance(reasoning_chunk, str) and reasoning_chunk:
                            self._raise_if_interrupted(gen)
                            yield LLMEvent(kind="reasoning", text=reasoning_chunk)

                        content = delta.get("content")
                        if isinstance(content, str) and content:
                            self._raise_if_interrupted(gen)
                            clean_spoken, stripped_think = think_stripper.feed(content)
                            if stripped_think:
                                yield LLMEvent(kind="reasoning", text=stripped_think)
                            if clean_spoken:
                                yield LLMEvent(kind="delta", text=clean_spoken)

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
                    break

                self._raise_if_interrupted(gen)

            tail_spoken, tail_think = think_stripper.flush()
            if tail_think:
                yield LLMEvent(kind="reasoning", text=tail_think)
            if tail_spoken:
                yield LLMEvent(kind="delta", text=tail_spoken)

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

        yield LLMEvent(kind="completed", usage=usage_info)
