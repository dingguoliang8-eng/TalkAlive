"""Alibaba DashScope Paraformer real-time streaming WebSocket ASR provider.

Protocol event flow referenced from `xinnan-tech/xiaozhi-esp32-server`
(`core/providers/asr/aliyunbl_stream.py`).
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

from runtime.contracts import AudioChunk, Transcript
from runtime.providers.asr.base import BaseASRProvider
from runtime.providers.base import (
    ConfigField,
    ProbeResult,
    coerce_bool,
    coerce_float,
    coerce_int,
    parse_csv_or_list,
    validate_ws_url,
)


logger = logging.getLogger(__name__)

class DashScopeParaformerWSProvider(BaseASRProvider):
    """Alibaba DashScope Paraformer real-time duplex WebSocket ASR provider."""

    provider_id = "dashscope_paraformer_ws"
    display_name = "阿里百炼 Paraformer (实时 WS)"
    display_name_en = "DashScope Paraformer (Real-time WS)"
    protocol = "dashscope-paraformer-ws"
    mode = "cloud"
    badge = "国内首选"
    badge_en = "China Real-time"
    description = "通过单一百炼 API Key 接入 Paraformer 实时流式语音识别。"
    description_en = "Real-time Paraformer ASR over DashScope duplex WebSocket API."
    requires_api_key = True
    config_schema = (
        ConfigField(key="ws_url", label="WebSocket 地址", label_en="WebSocket URL", field_type="url", default="wss://dashscope.aliyuncs.com/api-ws/v1/inference", required=True),
        ConfigField(key="api_key", label="百炼 API Key", label_en="DashScope API Key", field_type="password", default="", required=True, secret=True, placeholder="DASHSCOPE_API_KEY"),
        ConfigField(
            key="model",
            label="模型名称",
            label_en="Model",
            field_type="select",
            default="paraformer-realtime-v2",
            required=True,
            options=(
                {"value": "paraformer-realtime-v2", "label": "paraformer-realtime-v2"},
                {"value": "paraformer-realtime-v1", "label": "paraformer-realtime-v1"},
            ),
        ),
        ConfigField(key="sample_rate", label="采样率 (Hz)", label_en="Sample Rate", field_type="integer", default=16000, min_value=8000, max_value=48000, advanced=True),
        ConfigField(key="audio_format", label="音频格式", label_en="Format", field_type="text", default="pcm", advanced=True),
        ConfigField(key="max_sentence_silence", label="VAD 断句静音阈值 (ms)", label_en="Max Sentence Silence (ms)", field_type="integer", default=200, min_value=200, max_value=6000, advanced=True),
        ConfigField(key="semantic_punctuation_enabled", label="语义断句", label_en="Semantic Punctuation", field_type="boolean", default=False, advanced=True),
        ConfigField(key="disfluency_removal_enabled", label="过滤语气词", label_en="Remove Disfluencies", field_type="boolean", default=False, advanced=True),
        ConfigField(key="punctuation_prediction_enabled", label="自动标点", label_en="Auto Punctuation", field_type="boolean", default=True, advanced=True),
        ConfigField(key="inverse_text_normalization_enabled", label="逆文本归一化 (ITN)", label_en="ITN", field_type="boolean", default=True, advanced=True),
        ConfigField(key="vocabulary_id", label="热词表 ID（仅 v2）", label_en="Vocabulary ID", field_type="text", default="", advanced=True),
        ConfigField(key="language_hints", label="语言提示（逗号分隔）", label_en="Language Hints (CSV)", field_type="csv", default="", advanced=True),
        ConfigField(key="timeout_s", label="超时（秒）", label_en="Timeout (s)", field_type="number", default=30.0, min_value=3.0, max_value=120.0, advanced=True),
        ConfigField(key="allow_private_hosts", label="允许私网/本地地址", label_en="Allow Private Hosts", field_type="boolean", default=False, advanced=True),
    )
    presets = (
        {
            "id": "paraformer_v2",
            "label": "Paraformer Realtime v2",
            "mode": "cloud",
            "ws_url": "wss://dashscope.aliyuncs.com/api-ws/v1/inference",
            "model": "paraformer-realtime-v2",
            "api_key_env": "DASHSCOPE_API_KEY",
        },
    )

    def __init__(
        self,
        *,
        ws_url: str = "wss://dashscope.aliyuncs.com/api-ws/v1/inference",
        api_key: str = "",
        model: str = "paraformer-realtime-v2",
        sample_rate: int = 16000,
        audio_format: str = "pcm",
        max_sentence_silence: int = 200,
        semantic_punctuation_enabled: bool = False,
        disfluency_removal_enabled: bool = False,
        punctuation_prediction_enabled: bool = True,
        inverse_text_normalization_enabled: bool = True,
        vocabulary_id: str = "",
        language_hints: list[str] | str | None = None,
        timeout_s: float = 30.0,
        allow_private_hosts: bool = False,
        ws_connect: Callable[..., Any] | None = None,
    ) -> None:
        self.ws_url = ws_url
        self.api_key = str(api_key or "").strip()
        self.model = str(model or "paraformer-realtime-v2").strip()
        self.sample_rate = int(sample_rate) if int(sample_rate) >= 8000 else 16000
        self.audio_format = str(audio_format or "pcm").strip().lower()
        self.max_sentence_silence = max(200, min(6000, int(max_sentence_silence)))
        self.semantic_punctuation_enabled = bool(semantic_punctuation_enabled)
        self.disfluency_removal_enabled = bool(disfluency_removal_enabled)
        self.punctuation_prediction_enabled = bool(punctuation_prediction_enabled)
        self.inverse_text_normalization_enabled = bool(inverse_text_normalization_enabled)
        self.vocabulary_id = str(vocabulary_id or "").strip()
        if isinstance(language_hints, str):
            self.language_hints = [x.strip() for x in language_hints.split(",") if x.strip()]
        else:
            self.language_hints = [str(x).strip() for x in (language_hints or []) if str(x).strip()]
        self.timeout_s = max(3.0, float(timeout_s))
        self.allow_private_hosts = bool(allow_private_hosts)
        self._ws_connect = ws_connect or websockets.connect

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> DashScopeParaformerWSProvider:
        p = params or {}
        return cls(
            ws_url=str(p.get("ws_url") or "wss://dashscope.aliyuncs.com/api-ws/v1/inference"),
            api_key=str(p.get("api_key") or api_key or ""),
            model=str(p.get("model") or "paraformer-realtime-v2"),
            sample_rate=coerce_int(p.get("sample_rate"), 16000),
            audio_format=str(p.get("audio_format") or "pcm"),
            max_sentence_silence=coerce_int(p.get("max_sentence_silence"), 200),
            semantic_punctuation_enabled=coerce_bool(p.get("semantic_punctuation_enabled"), False),
            disfluency_removal_enabled=coerce_bool(p.get("disfluency_removal_enabled"), False),
            punctuation_prediction_enabled=coerce_bool(p.get("punctuation_prediction_enabled"), True),
            inverse_text_normalization_enabled=coerce_bool(p.get("inverse_text_normalization_enabled"), True),
            vocabulary_id=str(p.get("vocabulary_id") or ""),
            language_hints=parse_csv_or_list(p.get("language_hints")),
            timeout_s=max(3.0, coerce_float(p.get("timeout_s"), 30.0)),
            allow_private_hosts=coerce_bool(p.get("allow_private_hosts"), False),
        )

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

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
                message="WebSocket 鉴权握手成功（未发送音频）",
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

    async def transcribe(self, stream: AsyncIterator[AudioChunk]) -> AsyncIterator[Transcript]:
        url = validate_ws_url(self.ws_url, allow_private_hosts=self.allow_private_hosts, label=self.provider_id)
        task_id = uuid.uuid4().hex
        ws = await asyncio.wait_for(
            self._ws_connect(url, additional_headers=self._headers()),
            timeout=self.timeout_s,
        )
        try:
            params: dict[str, Any] = {
                "format": self.audio_format,
                "sample_rate": self.sample_rate,
                "max_sentence_silence": self.max_sentence_silence,
                "semantic_punctuation_enabled": self.semantic_punctuation_enabled,
                "disfluency_removal_enabled": self.disfluency_removal_enabled,
                "punctuation_prediction_enabled": self.punctuation_prediction_enabled,
                "inverse_text_normalization_enabled": self.inverse_text_normalization_enabled,
            }
            if self.vocabulary_id:
                params["vocabulary_id"] = self.vocabulary_id
            if self.language_hints:
                params["language_hints"] = self.language_hints

            await ws.send(
                json.dumps(
                    {
                        "header": {"action": "run-task", "task_id": task_id, "streaming": "duplex"},
                        "payload": {
                            "task_group": "audio",
                            "task": "asr",
                            "function": "recognition",
                            "model": self.model,
                            "parameters": params,
                            "input": {},
                        },
                    },
                    ensure_ascii=False,
                )
            )
            sent_any = False
            async for chunk in stream:
                if chunk.data:
                    sent_any = True
                    await ws.send(bytes(chunk.data))
            if not sent_any:
                return
            await ws.send(
                json.dumps(
                    {
                        "header": {"action": "finish-task", "task_id": task_id, "streaming": "duplex"},
                        "payload": {"input": {}},
                    },
                    ensure_ascii=False,
                )
            )

            while True:
                msg = await asyncio.wait_for(ws.recv(), timeout=self.timeout_s)
                if isinstance(msg, (bytes, bytearray)):
                    continue
                try:
                    data = json.loads(msg)
                except json.JSONDecodeError:
                    continue
                event = ((data.get("header") or {}).get("event") or "").strip()
                if event == "task-failed":
                    err_msg = (data.get("header") or {}).get("error_message") or "task-failed"
                    raise RuntimeError(f"Paraformer ASR error: {err_msg}")
                if event == "result-generated":
                    sentence = ((data.get("payload") or {}).get("output") or {}).get("sentence") or {}
                    text = str(sentence.get("text") or "").strip()
                    if text:
                        yield Transcript(
                            text=text,
                            is_final=bool(sentence.get("sentence_end")),
                        )
                if event == "task-finished":
                    break
        finally:
            try:
                await ws.close()
            except Exception as exc:
                logger.debug("Ignored error during cleanup/optional op: %s", exc)
