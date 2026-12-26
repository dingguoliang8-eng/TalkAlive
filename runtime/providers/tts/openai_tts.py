"""OpenAI-compatible /audio/speech TTS provider with optional PCM resampling to 16 kHz."""

from __future__ import annotations

import array
import re
import sys
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from runtime.contracts import AudioChunk, PCMFormat
from runtime.providers.base import (
    ConfigField,
    ProbeResult,
    coerce_float,
    coerce_int,
    should_trust_env,
    validate_http_url,
)
from runtime.providers.tts.base import BaseTTSProvider
from runtime.providers.tts.clone_common import _resample_linear, pcm16le_to_mp3

_RATE_HEADER_RE = re.compile(r"rate\s*=\s*(\d{4,6})", re.IGNORECASE)


def _resample_pcm16le_mono(pcm_bytes: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Resample little-endian mono PCM16 bytes from src_rate to dst_rate."""
    aligned = pcm_bytes[: (len(pcm_bytes) // 2) * 2]
    if not aligned or src_rate <= 0 or src_rate == dst_rate:
        return aligned
    samples = array.array("h")
    samples.frombytes(aligned)
    if sys.byteorder != "little":
        samples.byteswap()
    resampled = _resample_linear(samples, src_rate, dst_rate)
    if sys.byteorder != "little":
        resampled.byteswap()
    return resampled.tobytes()


class OpenAITTSProvider(BaseTTSProvider):
    """Requests raw PCM audio from an OpenAI-compatible /audio/speech endpoint."""

    provider_id = "openai_tts"
    display_name = "OpenAI 兼容 TTS (/audio/speech)"
    display_name_en = "OpenAI-Compatible TTS"
    protocol = "openai-audio-speech"
    mode = "hybrid"
    badge = "本地 / 云端"
    badge_en = "Local / Cloud"
    description = "兼容 OpenAI TTS、Kokoro-FastAPI、vLLM-Omni、Fish-Speech 等 /audio/speech 服务。"
    description_en = "Compatible with OpenAI TTS, Kokoro-FastAPI, vLLM-Omni, and Fish-Speech endpoints."
    config_schema = (
        ConfigField(
            key="base_url",
            label="Base URL",
            label_en="Base URL",
            field_type="url",
            default="https://api.openai.com/v1",
            required=True,
            placeholder="http://127.0.0.1:8880/v1",
        ),
        ConfigField(
            key="model",
            label="模型名称",
            label_en="Model",
            field_type="text",
            default="tts-1",
            required=True,
            placeholder="tts-1 / kokoro",
        ),
        ConfigField(
            key="voice",
            label="默认音色",
            label_en="Default Voice",
            field_type="text",
            default="alloy",
            placeholder="alloy / af_heart",
        ),
        ConfigField(
            key="input_sample_rate",
            label="上游 PCM 采样率 (Hz)",
            label_en="Upstream PCM Sample Rate (Hz)",
            field_type="select",
            default="16000",
            options=(
                {"value": "16000", "label": "16000 Hz（直通）"},
                {"value": "24000", "label": "24000 Hz（OpenAI / Kokoro / vLLM-Omni，自动重采样至 16k）"},
                {"value": "22050", "label": "22050 Hz（自动重采样至 16k）"},
            ),
            help="若服务端响应头带 rate=... 会优先自动识别；否则按此值重采样到 16 kHz。",
            help_en="Auto-detects Content-Type rate=... if sent; otherwise resamples using this value to 16 kHz.",
        ),
    )
    presets = (
        {"id": "openai", "label": "OpenAI TTS (24k)", "mode": "cloud", "base_url": "https://api.openai.com/v1", "model": "tts-1", "voice": "alloy", "input_sample_rate": 24000, "api_key_env": "OPENAI_API_KEY"},
        {"id": "siliconflow", "label": "硅基流动 CosyVoice2 TTS", "mode": "cloud", "base_url": "https://api.siliconflow.cn/v1", "model": "FunAudioLLM/CosyVoice2-0.5B", "voice": "FunAudioLLM/CosyVoice2-0.5B:alex", "input_sample_rate": 24000, "api_key_env": "SILICONFLOW_API_KEY"},
        {"id": "volc_edge_gw", "label": "火山边缘网关 TTS", "mode": "cloud", "base_url": "https://ai-gateway.vei.volces.com/v1", "model": "doubao-tts", "voice": "zh_male_shaonianzixin_moon_bigtts", "input_sample_rate": 24000, "api_key_env": "VOLC_API_KEY"},
        {"id": "kokoro_local", "label": "Kokoro-FastAPI (本地 24k)", "mode": "local", "base_url": "http://127.0.0.1:8880/v1", "model": "kokoro", "voice": "af_heart", "input_sample_rate": 24000, "api_key_env": ""},
        {"id": "vllm_omni", "label": "vLLM-Omni (本地 24k)", "mode": "local", "base_url": "http://127.0.0.1:8091/v1", "model": "tts", "voice": "default", "input_sample_rate": 24000, "api_key_env": ""},
    )

    def __init__(
        self,
        *,
        base_url: str = "https://api.openai.com/v1",
        api_key: str = "",
        model: str = "tts-1",
        default_voice: str = "alloy",
        input_sample_rate: int = 16000,
        timeout_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.default_voice = default_voice
        self.input_sample_rate = max(8000, int(input_sample_rate or 16000))
        self.timeout_s = timeout_s
        self.transport = transport
        self.format = PCMFormat(sample_rate=16000, channels=1, sample_width=2)

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> OpenAITTSProvider:
        p = params or {}
        return cls(
            base_url=str(p.get("base_url") or "https://api.openai.com/v1"),
            api_key=api_key,
            model=str(p.get("model") or "tts-1"),
            default_voice=str(p.get("voice") or "alloy"),
            input_sample_rate=coerce_int(p.get("input_sample_rate"), 16000),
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

    def _detect_source_rate(self, content_type: str) -> int:
        match = _RATE_HEADER_RE.search(content_type or "")
        if match:
            try:
                rate = int(match.group(1))
                if 8000 <= rate <= 96000:
                    return rate
            except ValueError:
                pass
        return self.input_sample_rate

    async def _fetch_pcm(self, text: str, voice: str = "") -> bytes:
        clean = text.strip()
        if not clean:
            return b""
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "input": clean,
            "voice": voice or self.default_voice,
            "response_format": "pcm",
        }
        async with httpx.AsyncClient(
            timeout=self.timeout_s,
            transport=self.transport,
            trust_env=should_trust_env(self.base_url),
        ) as client:
            resp = await client.post(
                f"{self.base_url}/audio/speech",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            raw_pcm = resp.content
            src_rate = self._detect_source_rate(resp.headers.get("content-type", ""))
        return _resample_pcm16le_mono(raw_pcm, src_rate, self.format.sample_rate)

    async def synthesize_mp3(self, text: str, voice: str | None = None, *, rate: str | None = None) -> bytes:
        pcm_bytes = await self._fetch_pcm(text, voice or "")
        return await pcm16le_to_mp3(pcm_bytes, fmt=self.format, provider=self.provider_id)

    async def synthesize(self, text: str, voice: str = "") -> AsyncIterator[AudioChunk]:
        clean = text.strip()
        if not clean:
            return
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "input": clean,
            "voice": voice or self.default_voice,
            "response_format": "pcm",
        }
        frame_bytes = self.format.frame_bytes(20)
        pending_raw = bytearray()
        pending_out = bytearray()
        seq = 0
        async with httpx.AsyncClient(
            timeout=self.timeout_s,
            transport=self.transport,
            trust_env=should_trust_env(self.base_url),
        ) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/audio/speech",
                headers=headers,
                json=payload,
            ) as resp:
                resp.raise_for_status()
                src_rate = self._detect_source_rate(resp.headers.get("content-type", ""))
                async for net_chunk in resp.aiter_bytes():
                    if not net_chunk:
                        continue
                    pending_raw.extend(net_chunk)
                    aligned_raw_len = (len(pending_raw) // 2) * 2
                    if aligned_raw_len == 0:
                        continue
                    slice_raw = bytes(pending_raw[:aligned_raw_len])
                    del pending_raw[:aligned_raw_len]
                    resampled = _resample_pcm16le_mono(slice_raw, src_rate, self.format.sample_rate)
                    pending_out.extend(resampled)
                    while len(pending_out) >= frame_bytes:
                        frame = bytes(pending_out[:frame_bytes])
                        del pending_out[:frame_bytes]
                        yield AudioChunk(
                            data=frame,
                            format=self.format,
                            seq=seq,
                            final=False,
                        )
                        seq += 1
        aligned_tail = (len(pending_out) // self.format.frame_size) * self.format.frame_size
        if aligned_tail > 0:
            yield AudioChunk(
                data=bytes(pending_out[:aligned_tail]),
                format=self.format,
                seq=seq,
                final=True,
            )
