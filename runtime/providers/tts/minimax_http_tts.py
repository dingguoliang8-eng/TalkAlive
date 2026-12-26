"""MiniMax HTTP SSE streaming TTS v2 provider.

Protocol mapping referenced from `xinnan-tech/xiaozhi-esp32-server`
(`core/providers/tts/minimax_httpstream.py`).
Copyright (c) 2025 xinnan-tech (MIT)
"""

from __future__ import annotations

import json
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
from runtime.providers.tts.clone_common import iter_pcm_chunks, normalize_audio_to_pcm16le


class MiniMaxHTTPTTSProvider(BaseTTSProvider):
    """MiniMax t2a_v2 SSE hex-encoded PCM streaming TTS provider."""

    provider_id = "minimax_http_tts"
    display_name = "MiniMax 流式 TTS (v2 SSE)"
    display_name_en = "MiniMax Streaming TTS (v2 SSE)"
    protocol = "minimax-t2a-v2-sse"
    mode = "cloud"
    badge = "低延迟 SSE"
    badge_en = "SSE Stream"
    description = "通过 MiniMax t2a_v2 SSE 接口流式获取 hex PCM 并实时重采样至 16kHz。"
    description_en = "MiniMax t2a_v2 SSE hex PCM streaming TTS resampled to 16 kHz PCM16LE."
    requires_api_key = True
    config_schema = (
        ConfigField(key="host", label="接口域名", label_en="API Host", field_type="text", default="api.minimaxi.com", required=True),
        ConfigField(key="group_id", label="Group ID", label_en="Group ID", field_type="text", default="", required=True, placeholder="MINIMAX_GROUP_ID"),
        ConfigField(key="api_key", label="API Key", label_en="API Key", field_type="password", default="", required=True, secret=True, placeholder="MINIMAX_API_KEY"),
        ConfigField(key="model", label="模型名称", label_en="Model", field_type="text", default="speech-01-turbo", required=True),
        ConfigField(key="voice_id", label="音色 ID", label_en="Voice ID", field_type="text", default="female-shaonv", required=True),
        ConfigField(key="speed", label="语速 (0.5~2.0)", label_en="Speed", field_type="number", default=1.0, min_value=0.5, max_value=2.0, step=0.1, advanced=True),
        ConfigField(key="vol", label="音量 (0.1~10)", label_en="Volume", field_type="number", default=1.0, min_value=0.1, max_value=10.0, step=0.1, advanced=True),
        ConfigField(key="pitch", label="音高 (-12~12)", label_en="Pitch", field_type="integer", default=0, min_value=-12, max_value=12, advanced=True),
        ConfigField(key="emotion", label="情感（可选）", label_en="Emotion", field_type="text", default="", advanced=True),
        ConfigField(key="sample_rate", label="采样率 (Hz)", label_en="Sample Rate", field_type="integer", default=24000, min_value=8000, max_value=48000, advanced=True),
        ConfigField(key="timeout_s", label="超时（秒）", label_en="Timeout (s)", field_type="number", default=30.0, min_value=3.0, max_value=120.0, advanced=True),
    )
    presets = (
        {
            "id": "minimax_cn",
            "label": "MiniMax 国内站",
            "mode": "cloud",
            "host": "api.minimaxi.com",
            "model": "speech-01-turbo",
            "voice_id": "female-shaonv",
            "api_key_env": "MINIMAX_API_KEY",
        },
        {
            "id": "minimax_io",
            "label": "MiniMax 国际站",
            "mode": "cloud",
            "host": "api.minimax.io",
            "model": "speech-01-turbo",
            "voice_id": "female-shaonv",
            "api_key_env": "MINIMAX_API_KEY",
        },
    )

    def __init__(
        self,
        *,
        host: str = "api.minimaxi.com",
        group_id: str = "",
        api_key: str = "",
        model: str = "speech-01-turbo",
        voice_id: str = "female-shaonv",
        speed: float = 1.0,
        vol: float = 1.0,
        pitch: int = 0,
        emotion: str = "",
        sample_rate: int = 24000,
        timeout_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.host = str(host or "api.minimaxi.com").strip().removeprefix("https://").removeprefix("http://").strip("/")
        self.group_id = str(group_id or "").strip()
        self.api_key = str(api_key or "").strip()
        self.model = str(model or "speech-01-turbo").strip()
        self.voice_id = str(voice_id or "female-shaonv").strip()
        self.speed = max(0.5, min(2.0, float(speed)))
        self.vol = max(0.1, min(10.0, float(vol)))
        self.pitch = max(-12, min(12, int(pitch)))
        self.emotion = str(emotion or "").strip()
        self.sample_rate = int(sample_rate) if int(sample_rate) >= 8000 else 24000
        self.timeout_s = max(3.0, float(timeout_s))
        self._transport = transport
        self.format = PCMFormat(sample_rate=16000, channels=1, sample_width=2)

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> MiniMaxHTTPTTSProvider:
        p = params or {}
        return cls(
            host=str(p.get("host") or "api.minimaxi.com"),
            group_id=str(p.get("group_id") or ""),
            api_key=str(p.get("api_key") or api_key or ""),
            model=str(p.get("model") or "speech-01-turbo"),
            voice_id=str(p.get("voice_id") or "female-shaonv"),
            speed=coerce_float(p.get("speed"), 1.0),
            vol=coerce_float(p.get("vol"), 1.0),
            pitch=coerce_int(p.get("pitch"), 0),
            emotion=str(p.get("emotion") or ""),
            sample_rate=coerce_int(p.get("sample_rate"), 24000),
            timeout_s=max(3.0, coerce_float(p.get("timeout_s"), 30.0)),
        )

    def _endpoint_url(self) -> str:
        base = validate_http_url(f"https://{self.host}")
        return f"{base}/v1/t2a_v2?GroupId={self.group_id}"

    async def probe(self) -> ProbeResult:
        started = time.monotonic()
        if not self.api_key or not self.group_id:
            return ProbeResult(ok=False, message="缺少 API Key 或 Group ID")
        try:
            url = validate_http_url(f"https://{self.host}")
        except ValueError as exc:
            return ProbeResult(ok=False, message=str(exc))
        return ProbeResult(
            ok=True,
            message=f"参数与地址校验通过 ({url})",
            latency_ms=(time.monotonic() - started) * 1000.0,
        )

    async def synthesize(self, text: str, voice: str = "") -> AsyncIterator[AudioChunk]:
        clean = str(text or "").strip()
        if not clean:
            return
        url = self._endpoint_url()
        voice_setting: dict[str, Any] = {
            "voice_id": (voice or self.voice_id).strip(),
            "speed": self.speed,
            "vol": self.vol,
            "pitch": self.pitch,
        }
        if self.emotion:
            voice_setting["emotion"] = self.emotion
        payload: dict[str, Any] = {
            "model": self.model,
            "text": clean,
            "stream": True,
            "voice_setting": voice_setting,
            "audio_setting": {
                "sample_rate": self.sample_rate,
                "bitrate": 128000,
                "format": "pcm",
                "channel": 1,
            },
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        raw_pcm = bytearray()
        async with httpx.AsyncClient(
            timeout=self.timeout_s,
            transport=self._transport,
            trust_env=should_trust_env(url),
        ) as client:
            async with client.stream("POST", url, headers=headers, json=payload) as resp:
                resp.raise_for_status()
                async for raw_line in resp.aiter_lines():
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
                    base_resp = frame.get("base_resp") or {}
                    status_code = base_resp.get("status_code", 0)
                    if status_code != 0:
                        msg = base_resp.get("status_msg") or "MiniMax TTS error"
                        raise RuntimeError(f"MiniMax TTS error {status_code}: {msg}")
                    data = frame.get("data") or {}
                    # Only status == 1 contains incremental PCM chunks; ignore status == 2 final summary.
                    if data.get("status") == 1 and isinstance(data.get("audio"), str) and data["audio"]:
                        raw_pcm.extend(bytes.fromhex(data["audio"]))

        if raw_pcm:
            pcm_16k = await normalize_audio_to_pcm16le(
                bytes(raw_pcm),
                content_type=f"audio/pcm; rate={self.sample_rate}",
                target_format=self.format,
                provider=self.provider_id,
                pcm_sample_rate=self.sample_rate,
            )
            for chunk in iter_pcm_chunks(pcm_16k, self.format, frame_ms=20):
                yield chunk
