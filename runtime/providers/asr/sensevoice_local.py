"""Local SenseVoice HTTP ASR provider."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from runtime.contracts import AudioChunk, Transcript
from runtime.providers.asr.base import BaseASRProvider
from runtime.providers.asr.openai_whisper import pcm_chunks_to_wav
from runtime.providers.base import (
    ConfigField,
    ProbeResult,
    coerce_float,
    should_trust_env,
    validate_http_url,
)


class SenseVoiceLocalASR(BaseASRProvider):
    """Adapter for a locally hosted SenseVoice HTTP ASR service."""

    provider_id = "sensevoice_local"
    display_name = "SenseVoice (本地 HTTP)"
    display_name_en = "SenseVoice (Local HTTP)"
    protocol = "sensevoice-http"
    mode = "local"
    badge = "推荐本地"
    badge_en = "Local Pick"
    description = "接入本地 SenseVoice HTTP 识别服务，低延迟支持中英文自动识别。"
    description_en = "Local SenseVoice HTTP endpoint with low-latency zh/en auto recognition."
    config_schema = (
        ConfigField(
            key="url",
            label="服务 URL",
            label_en="Endpoint URL",
            field_type="url",
            default="http://127.0.0.1:50000/api/v1/asr",
            required=True,
            placeholder="http://127.0.0.1:50000/api/v1/asr",
        ),
        ConfigField(
            key="lang",
            label="识别语言",
            label_en="Language",
            field_type="text",
            default="auto",
            placeholder="auto / zh / en",
        ),
    )

    def __init__(
        self,
        *,
        url: str = "http://127.0.0.1:50000/api/v1/asr",
        lang: str = "auto",
        timeout_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.url = url
        self.lang = lang
        self.timeout_s = timeout_s
        self.transport = transport

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> SenseVoiceLocalASR:
        p = params or {}
        return cls(
            url=str(p.get("url") or "http://127.0.0.1:50000/api/v1/asr"),
            lang=str(p.get("lang") or "auto"),
            timeout_s=coerce_float(p.get("timeout_s"), 30.0),
        )

    async def probe(self) -> ProbeResult:
        started = time.monotonic()
        try:
            url = validate_http_url(self.url)
        except ValueError as exc:
            return ProbeResult(ok=False, message=str(exc))
        try:
            async with httpx.AsyncClient(
                timeout=min(self.timeout_s, 5.0),
                transport=self.transport,
                trust_env=should_trust_env(url),
            ) as client:
                resp = await client.get(url)
            latency = (time.monotonic() - started) * 1000.0
            # POST-only ASR endpoints typically reply 405/422, which still confirms reachability.
            if resp.status_code < 500:
                return ProbeResult(ok=True, message=f"端口可达 (HTTP {resp.status_code})", latency_ms=latency)
            return ProbeResult(ok=False, message=f"服务异常 HTTP {resp.status_code}", latency_ms=latency)
        except Exception as exc:
            return ProbeResult(ok=False, message=f"无法连接：{exc}", latency_ms=(time.monotonic() - started) * 1000.0)

    async def transcribe(self, stream: AsyncIterator[AudioChunk]) -> AsyncIterator[Transcript]:
        chunks = [chunk async for chunk in stream if chunk.data]
        if not chunks:
            return
        wav_bytes = pcm_chunks_to_wav(chunks)

        async with httpx.AsyncClient(
            timeout=self.timeout_s,
            transport=self.transport,
            trust_env=should_trust_env(self.url),
        ) as client:
            resp = await client.post(
                self.url,
                data={"lang": self.lang},
                files={"files": ("audio.wav", wav_bytes, "audio/wav")},
            )
            resp.raise_for_status()
            payload = resp.json()

        text = ""
        if isinstance(payload.get("result"), list) and payload["result"]:
            text = str(payload["result"][0].get("text", "")).strip()
        elif "text" in payload:
            text = str(payload.get("text", "")).strip()
        if text:
            yield Transcript(text=text, is_final=True, language=self.lang)
