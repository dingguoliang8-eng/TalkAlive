"""OpenAI-compatible HTTP Whisper ASR provider."""

from __future__ import annotations

import io
import time
import wave
from collections.abc import AsyncIterator
from typing import Any

import httpx

from runtime.contracts import AudioChunk, PCMFormat, Transcript
from runtime.providers.asr.base import BaseASRProvider
from runtime.providers.base import (
    ConfigField,
    ProbeResult,
    coerce_float,
    should_trust_env,
    validate_http_url,
)


def pcm_chunks_to_wav(chunks: list[AudioChunk]) -> bytes:
    fmt = chunks[0].format if chunks else PCMFormat()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(fmt.channels)
        wf.setsampwidth(fmt.sample_width)
        wf.setframerate(fmt.sample_rate)
        for chunk in chunks:
            wf.writeframes(chunk.data)
    return buf.getvalue()


class OpenAIWhisperASR(BaseASRProvider):
    """OpenAI-compatible /audio/transcriptions client (fresh per turn)."""

    provider_id = "openai_whisper"
    display_name = "OpenAI 兼容 Whisper ASR"
    display_name_en = "OpenAI-Compatible Whisper ASR"
    protocol = "openai-audio-transcriptions"
    mode = "hybrid"
    badge = "本地 / 云端"
    badge_en = "Local / Cloud"
    description = "兼容 OpenAI Whisper、faster-whisper-server、vLLM 等 /audio/transcriptions 接口。"
    description_en = "Compatible with OpenAI Whisper, faster-whisper-server, and vLLM transcription endpoints."
    config_schema = (
        ConfigField(
            key="base_url",
            label="Base URL",
            label_en="Base URL",
            field_type="url",
            default="https://api.openai.com/v1",
            required=True,
            placeholder="http://127.0.0.1:8000/v1",
        ),
        ConfigField(
            key="model",
            label="模型名称",
            label_en="Model",
            field_type="text",
            default="whisper-1",
            required=True,
            placeholder="whisper-1",
        ),
        ConfigField(
            key="language",
            label="识别语言",
            label_en="Language",
            field_type="text",
            default="zh",
            placeholder="zh / en / auto",
        ),
    )
    presets = (
        {"id": "openai", "label": "OpenAI Whisper", "mode": "cloud", "base_url": "https://api.openai.com/v1", "model": "whisper-1"},
        {"id": "faster_whisper_local", "label": "faster-whisper (本地)", "mode": "local", "base_url": "http://127.0.0.1:8000/v1", "model": "Systran/faster-whisper-large-v3"},
        {"id": "groq", "label": "Groq Whisper", "mode": "cloud", "base_url": "https://api.groq.com/openai/v1", "model": "whisper-large-v3-turbo"},
    )

    def __init__(
        self,
        *,
        base_url: str = "https://api.openai.com/v1",
        api_key: str = "",
        model: str = "whisper-1",
        language: str | None = "zh",
        timeout_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.language = language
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
    ) -> OpenAIWhisperASR:
        p = params or {}
        return cls(
            base_url=str(p.get("base_url") or "https://api.openai.com/v1"),
            api_key=api_key,
            model=str(p.get("model") or "whisper-1"),
            language=str(p.get("language") or "zh"),
            timeout_s=coerce_float(p.get("timeout_s"), 30.0),
        )

    async def probe(self) -> ProbeResult:
        started = time.monotonic()
        try:
            url = validate_http_url(self.base_url)
        except ValueError as exc:
            return ProbeResult(ok=False, message=str(exc))
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            async with httpx.AsyncClient(
                timeout=min(self.timeout_s, 6.0),
                transport=self.transport,
                trust_env=should_trust_env(url),
            ) as client:
                resp = await client.get(f"{url}/models", headers=headers)
            latency = (time.monotonic() - started) * 1000.0
            if resp.status_code < 400:
                return ProbeResult(ok=True, message=f"连接成功 (HTTP {resp.status_code})", latency_ms=latency)
            return ProbeResult(ok=False, message=f"服务返回 HTTP {resp.status_code}", latency_ms=latency)
        except Exception as exc:
            return ProbeResult(ok=False, message=f"连接失败：{exc}", latency_ms=(time.monotonic() - started) * 1000.0)

    async def transcribe(self, stream: AsyncIterator[AudioChunk]) -> AsyncIterator[Transcript]:
        chunks = [chunk async for chunk in stream if chunk.data]
        if not chunks:
            return
        wav_bytes = pcm_chunks_to_wav(chunks)
        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        data: dict[str, str] = {"model": self.model}
        if self.language:
            data["language"] = self.language

        async with httpx.AsyncClient(
            timeout=self.timeout_s,
            transport=self.transport,
            trust_env=should_trust_env(self.base_url),
        ) as client:
            resp = await client.post(
                f"{self.base_url}/audio/transcriptions",
                headers=headers,
                data=data,
                files={"file": ("audio.wav", wav_bytes, "audio/wav")},
            )
            resp.raise_for_status()
            payload = resp.json()

        text = str(payload.get("text", "")).strip()
        if text:
            yield Transcript(text=text, is_final=True, language=payload.get("language") or self.language)
