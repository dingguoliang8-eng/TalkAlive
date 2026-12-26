"""Alibaba DashScope CosyVoice duplex streaming WebSocket TTS provider.

Protocol event flow referenced from `xinnan-tech/xiaozhi-esp32-server`
(`core/providers/tts/alibl_stream.py`).
Copyright (c) 2025 xinnan-tech (MIT)
"""

from __future__ import annotations

import logging

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import websockets

from runtime.contracts import AudioChunk, PCMFormat
from runtime.providers.base import (
    ConfigField,
    ProbeResult,
    coerce_bool,
    coerce_float,
    coerce_int,
    validate_ws_url,
)
from runtime.providers.tts.base import BaseTTSProvider
from runtime.providers.tts.clone_common import iter_pcm_chunks, normalize_audio_to_pcm16le


logger = logging.getLogger(__name__)

class DashScopeCosyVoiceWSProvider(BaseTTSProvider):
    """Alibaba DashScope CosyVoice duplex WebSocket TTS provider."""

    provider_id = "dashscope_cosyvoice_ws"
    display_name = "阿里百炼 CosyVoice (WS 双工)"
    display_name_en = "DashScope CosyVoice (Duplex WS)"
    protocol = "dashscope-cosyvoice-ws"
    mode = "cloud"
    badge = "国内首选"
    badge_en = "China Real-time"
    description = "通过单一百炼 API Key 接入 CosyVoice 实时双工语音合成。"
    description_en = "Real-time duplex CosyVoice TTS via DashScope WebSocket API."
    requires_api_key = True
    config_schema = (
        ConfigField(key="ws_url", label="WebSocket 地址", label_en="WebSocket URL", field_type="url", default="wss://dashscope.aliyuncs.com/api-ws/v1/inference/", required=True),
        ConfigField(key="api_key", label="百炼 API Key", label_en="DashScope API Key", field_type="password", default="", required=True, secret=True, placeholder="DASHSCOPE_API_KEY"),
        ConfigField(key="model", label="模型名称", label_en="Model", field_type="text", default="cosyvoice-v2", required=True),
        ConfigField(key="voice", label="音色 ID", label_en="Voice ID", field_type="text", default="longcheng_v2", required=True),
        ConfigField(
            key="audio_format",
            label="音频格式",
            label_en="Audio Format",
            field_type="select",
            default="pcm",
            options=(
                {"value": "pcm", "label": "pcm"},
                {"value": "wav", "label": "wav"},
                {"value": "mp3", "label": "mp3"},
                {"value": "opus", "label": "opus"},
            ),
            advanced=True,
        ),
        ConfigField(key="sample_rate", label="采样率 (Hz)", label_en="Sample Rate", field_type="integer", default=16000, min_value=8000, max_value=48000, advanced=True),
        ConfigField(key="volume", label="音量 (0~100)", label_en="Volume", field_type="integer", default=50, min_value=0, max_value=100, advanced=True),
        ConfigField(key="rate", label="语速 (0.5~2.0)", label_en="Rate", field_type="number", default=1.0, min_value=0.5, max_value=2.0, step=0.1, advanced=True),
        ConfigField(key="pitch", label="语调 (0.5~2.0)", label_en="Pitch", field_type="number", default=1.0, min_value=0.5, max_value=2.0, step=0.1, advanced=True),
        ConfigField(key="timeout_s", label="超时（秒）", label_en="Timeout (s)", field_type="number", default=30.0, min_value=3.0, max_value=120.0, advanced=True),
        ConfigField(key="allow_private_hosts", label="允许私网/本地地址", label_en="Allow Private Hosts", field_type="boolean", default=False, advanced=True),
    )
    presets = (
        {
            "id": "cosyvoice_v2",
            "label": "CosyVoice v2 (16k PCM)",
            "mode": "cloud",
            "ws_url": "wss://dashscope.aliyuncs.com/api-ws/v1/inference/",
            "model": "cosyvoice-v2",
            "voice": "longcheng_v2",
            "audio_format": "pcm",
            "sample_rate": 16000,
            "api_key_env": "DASHSCOPE_API_KEY",
        },
    )

    def __init__(
        self,
        *,
        ws_url: str = "wss://dashscope.aliyuncs.com/api-ws/v1/inference/",
        api_key: str = "",
        model: str = "cosyvoice-v2",
        voice: str = "longcheng_v2",
        audio_format: str = "pcm",
        sample_rate: int = 16000,
        volume: int = 50,
        rate: float = 1.0,
        pitch: float = 1.0,
        timeout_s: float = 30.0,
        allow_private_hosts: bool = False,
        ws_connect: Callable[..., Any] | None = None,
    ) -> None:
        self.ws_url = ws_url
        self.api_key = str(api_key or "").strip()
        self.model = str(model or "cosyvoice-v2").strip()
        self.voice = str(voice or "longcheng_v2").strip()
        self.audio_format = str(audio_format or "pcm").strip().lower()
        self.sample_rate = int(sample_rate) if int(sample_rate) >= 8000 else 16000
        self.volume = max(0, min(100, int(volume)))
        self.rate = max(0.5, min(2.0, float(rate)))
        self.pitch = max(0.5, min(2.0, float(pitch)))
        self.timeout_s = max(3.0, float(timeout_s))
        self.allow_private_hosts = bool(allow_private_hosts)
        self._ws_connect = ws_connect or websockets.connect
        self.format = PCMFormat(sample_rate=16000, channels=1, sample_width=2)

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> DashScopeCosyVoiceWSProvider:
        p = params or {}
        return cls(
            ws_url=str(p.get("ws_url") or "wss://dashscope.aliyuncs.com/api-ws/v1/inference/"),
            api_key=str(p.get("api_key") or api_key or ""),
            model=str(p.get("model") or "cosyvoice-v2"),
            voice=str(p.get("voice") or "longcheng_v2"),
            audio_format=str(p.get("audio_format") or "pcm"),
            sample_rate=coerce_int(p.get("sample_rate"), 16000),
            volume=coerce_int(p.get("volume"), 50),
            rate=coerce_float(p.get("rate"), 1.0),
            pitch=coerce_float(p.get("pitch"), 1.0),
            timeout_s=max(3.0, coerce_float(p.get("timeout_s"), 30.0)),
            allow_private_hosts=coerce_bool(p.get("allow_private_hosts"), False),
        )

    def _headers(self) -> dict[str, str]:
        headers = {"X-DashScope-DataInspection": "enable"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def probe(self) -> ProbeResult:
        started = time.monotonic()
        if not self.api_key:
            return ProbeResult(ok=False, message="缺少百炼 API Key")
        try:
            url = validate_ws_url(self.ws_url, allow_private_hosts=self.allow_private_hosts, label=self.provider_id)
        except ValueError as exc:
            return ProbeResult(ok=False, message=str(exc))
        ws = None
        try:
            ws = await asyncio.wait_for(
                self._ws_connect(url, additional_headers=self._headers()),
                timeout=min(self.timeout_s, 8.0),
            )
            return ProbeResult(
                ok=True,
                message="WebSocket 鉴权握手成功（未发送计费文本）",
                latency_ms=(time.monotonic() - started) * 1000.0,
            )
        except Exception as exc:
            return ProbeResult(
                ok=False,
                message=f"握手失败 ({exc.__class__.__name__})",
                latency_ms=(time.monotonic() - started) * 1000.0,
            )
        finally:
            if ws is not None:
                try:
                    await ws.close()
                except Exception as exc:
                    logger.debug("Ignored error during cleanup/optional op: %s", exc)

    async def synthesize(self, text: str, voice: str = "") -> AsyncIterator[AudioChunk]:
        clean = str(text or "").strip()
        if not clean:
            return
        url = validate_ws_url(self.ws_url, allow_private_hosts=self.allow_private_hosts, label=self.provider_id)
        task_id = uuid.uuid4().hex
        selected_voice = (voice or self.voice).strip()
        ws = await asyncio.wait_for(
            self._ws_connect(url, additional_headers=self._headers()),
            timeout=self.timeout_s,
        )
        try:
            await ws.send(
                json.dumps(
                    {
                        "header": {
                            "action": "run-task",
                            "task_id": task_id,
                            "streaming": "duplex",
                        },
                        "payload": {
                            "task_group": "audio",
                            "task": "tts",
                            "function": "SpeechSynthesizer",
                            "model": self.model,
                            "parameters": {
                                "text_type": "PlainText",
                                "voice": selected_voice,
                                "format": self.audio_format,
                                "sample_rate": self.sample_rate,
                                "volume": self.volume,
                                "rate": self.rate,
                                "pitch": self.pitch,
                            },
                            "input": {},
                        },
                    },
                    ensure_ascii=False,
                )
            )
            await ws.send(
                json.dumps(
                    {
                        "header": {"action": "continue-task", "task_id": task_id, "streaming": "duplex"},
                        "payload": {"input": {"text": clean}},
                    },
                    ensure_ascii=False,
                )
            )
            await ws.send(
                json.dumps(
                    {
                        "header": {"action": "finish-task", "task_id": task_id, "streaming": "duplex"},
                        "payload": {"input": {}},
                    },
                    ensure_ascii=False,
                )
            )

            audio_buf = bytearray()
            while True:
                msg = await asyncio.wait_for(ws.recv(), timeout=self.timeout_s)
                if isinstance(msg, (bytes, bytearray)):
                    audio_buf.extend(msg)
                    continue
                try:
                    data = json.loads(msg)
                except json.JSONDecodeError:
                    continue
                event = ((data.get("header") or {}).get("event") or "").strip()
                if event == "task-failed":
                    err_msg = (data.get("header") or {}).get("error_message") or "task-failed"
                    raise RuntimeError(f"CosyVoice TTS error: {err_msg}")
                if event == "task-finished":
                    break

            if audio_buf:
                ctype = (
                    f"audio/pcm; rate={self.sample_rate}"
                    if self.audio_format == "pcm"
                    else f"audio/{self.audio_format}"
                )
                pcm_16k = await normalize_audio_to_pcm16le(
                    bytes(audio_buf),
                    content_type=ctype,
                    target_format=self.format,
                    provider=self.provider_id,
                    pcm_sample_rate=self.sample_rate,
                )
                for chunk in iter_pcm_chunks(pcm_16k, self.format, frame_ms=20):
                    yield chunk
        finally:
            try:
                await ws.close()
            except Exception as exc:
                logger.debug("Ignored error during cleanup/optional op: %s", exc)
