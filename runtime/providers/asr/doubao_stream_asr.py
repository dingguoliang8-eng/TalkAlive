"""Doubao (Volcengine) streaming ASR V3 WebSocket provider.

Binary framing layout (gzip JSON + audio packets) referenced from
`xinnan-tech/xiaozhi-esp32-server` (`core/providers/asr/doubao_stream.py`).
Copyright (c) 2025 xinnan-tech (MIT)
"""

from __future__ import annotations

import logging

import asyncio
import gzip
import json
import struct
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
    validate_ws_url,
)


logger = logging.getLogger(__name__)
DEFAULT_ASYNC_URL = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async"
DEFAULT_MULTILINGUAL_URL = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream"

MSG_FULL_CLIENT_REQUEST = 0x1
MSG_AUDIO_ONLY_REQUEST = 0x2
MSG_FULL_SERVER_RESPONSE = 0x9
MSG_ERROR_RESPONSE = 0xF

FLAG_POS_NONE = 0x0
FLAG_LAST_AUDIO = 0x2

SER_NONE = 0x0
SER_JSON = 0x1
COMP_NONE = 0x0
COMP_GZIP = 0x1


def encode_doubao_asr_full_request(payload: dict[str, Any]) -> bytes:
    """Encode initial gzip-compressed JSON configuration frame."""
    compressed = gzip.compress(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    header = bytes(
        [
            (0x1 << 4) | 0x1,
            (MSG_FULL_CLIENT_REQUEST << 4) | FLAG_POS_NONE,
            (SER_JSON << 4) | COMP_GZIP,
            0x00,
        ]
    )
    return header + struct.pack(">I", len(compressed)) + compressed


def encode_doubao_asr_audio(pcm_bytes: bytes, *, is_last: bool = False) -> bytes:
    """Encode gzip-compressed raw PCM audio frame."""
    compressed = gzip.compress(pcm_bytes)
    flags = FLAG_LAST_AUDIO if is_last else FLAG_POS_NONE
    header = bytes(
        [
            (0x1 << 4) | 0x1,
            (MSG_AUDIO_ONLY_REQUEST << 4) | flags,
            (SER_NONE << 4) | COMP_GZIP,
            0x00,
        ]
    )
    return header + struct.pack(">I", len(compressed)) + compressed


def decode_doubao_asr_response(raw: bytes) -> dict[str, Any]:
    """Decode Volcengine ASR V3 server response frame."""
    if len(raw) < 4:
        raise ValueError("Doubao ASR frame too short")
    header_size = (raw[0] & 0x0F) * 4
    msg_type = (raw[1] >> 4) & 0x0F
    msg_flags = raw[1] & 0x0F
    serialization = (raw[2] >> 4) & 0x0F
    compression = raw[2] & 0x0F
    pos = header_size

    if msg_flags & 0x01:
        pos += 4  # sequence number
    is_final = bool(msg_flags & 0x02)

    if msg_type == MSG_ERROR_RESPONSE:
        code = struct.unpack(">i", raw[pos : pos + 4])[0]
        pos += 4
        size = struct.unpack(">I", raw[pos : pos + 4])[0]
        pos += 4
        msg = raw[pos : pos + size].decode("utf-8", errors="replace")
        return {"type": "error", "code": code, "message": msg}

    payload_size = struct.unpack(">I", raw[pos : pos + 4])[0]
    pos += 4
    payload = raw[pos : pos + payload_size]
    if compression == COMP_GZIP and payload:
        payload = gzip.decompress(payload)
    body: dict[str, Any] = {}
    if serialization == SER_JSON and payload:
        decoded = json.loads(payload.decode("utf-8"))
        if isinstance(decoded, dict):
            body = decoded
    text = str((body.get("result") or {}).get("text") or "").strip()
    return {"type": "result", "text": text, "is_final": is_final, "payload": body}


class DoubaoStreamASRProvider(BaseASRProvider):
    """Volcengine Doubao streaming ASR V3 over WebSocket."""

    provider_id = "doubao_stream_asr"
    display_name = "豆包流式 ASR (V3 WS)"
    display_name_en = "Doubao Streaming ASR (V3 WS)"
    protocol = "doubao-asr-ws-v3"
    mode = "cloud"
    badge = "国内首选"
    badge_en = "China Real-time"
    description = "火山引擎豆包流式语音识别 V3（支持 bigasr 1.0 / seedasr 2.0）。"
    description_en = "Volcengine Doubao streaming ASR V3 WebSocket provider."
    requires_api_key = True
    config_schema = (
        ConfigField(key="appid", label="应用 ID (AppID)", label_en="AppID", field_type="text", default="", required=True, placeholder="VOLC_APPID"),
        ConfigField(key="access_token", label="访问令牌 (Access Token)", label_en="Access Token", field_type="password", default="", required=True, secret=True, placeholder="VOLC_ACCESS_TOKEN"),
        ConfigField(
            key="resource_id",
            label="资源 ID",
            label_en="Resource ID",
            field_type="select",
            default="volc.bigasr.sauc.duration",
            required=True,
            options=(
                {"value": "volc.bigasr.sauc.duration", "label": "BigASR 1.0 (volc.bigasr.sauc.duration)"},
                {"value": "volc.seedasr.sauc.duration", "label": "SeedASR 2.0 (volc.seedasr.sauc.duration)"},
            ),
        ),
        ConfigField(key="sample_rate", label="采样率 (Hz)", label_en="Sample Rate", field_type="integer", default=16000, min_value=8000, max_value=48000, advanced=True),
        ConfigField(key="enable_multilingual", label="开启多语种模式", label_en="Multilingual Mode", field_type="boolean", default=False, advanced=True),
        ConfigField(key="language", label="指定语种（仅多语种模式）", label_en="Language", field_type="text", default="", advanced=True),
        ConfigField(key="end_window_size", label="静音判定时长 (ms)", label_en="End Window (ms)", field_type="integer", default=200, min_value=50, max_value=5000, advanced=True),
        ConfigField(key="boosting_table_name", label="热词表名（选填）", label_en="Boosting Table", field_type="text", default="", advanced=True),
        ConfigField(key="correct_table_name", label="替换词表名（选填）", label_en="Correct Table", field_type="text", default="", advanced=True),
        ConfigField(key="timeout_s", label="超时（秒）", label_en="Timeout (s)", field_type="number", default=30.0, min_value=3.0, max_value=120.0, advanced=True),
        ConfigField(key="allow_private_hosts", label="允许私网/本地地址", label_en="Allow Private Hosts", field_type="boolean", default=False, advanced=True),
    )
    presets = (
        {
            "id": "doubao_asr_v1",
            "label": "豆包 ASR V1 (bigasr)",
            "mode": "cloud",
            "resource_id": "volc.bigasr.sauc.duration",
            "api_key_env": "VOLC_ACCESS_TOKEN",
        },
        {
            "id": "doubao_asr_v2",
            "label": "豆包 ASR V2 (seedasr)",
            "mode": "cloud",
            "resource_id": "volc.seedasr.sauc.duration",
            "api_key_env": "VOLC_ACCESS_TOKEN",
        },
    )

    def __init__(
        self,
        *,
        appid: str = "",
        access_token: str = "",
        api_key: str = "",
        resource_id: str = "volc.bigasr.sauc.duration",
        ws_url: str = "",
        sample_rate: int = 16000,
        enable_multilingual: bool = False,
        language: str = "",
        end_window_size: int = 200,
        boosting_table_name: str = "",
        correct_table_name: str = "",
        timeout_s: float = 30.0,
        allow_private_hosts: bool = False,
        ws_connect: Callable[..., Any] | None = None,
    ) -> None:
        self.appid = str(appid or "").strip()
        self.access_token = str(access_token or api_key or "").strip()
        self.resource_id = str(resource_id or "volc.bigasr.sauc.duration").strip()
        self.enable_multilingual = bool(enable_multilingual)
        self.ws_url = str(ws_url or (DEFAULT_MULTILINGUAL_URL if self.enable_multilingual else DEFAULT_ASYNC_URL)).strip()
        self.sample_rate = int(sample_rate) if int(sample_rate) >= 8000 else 16000
        self.language = str(language or "").strip()
        self.end_window_size = int(end_window_size)
        self.boosting_table_name = str(boosting_table_name or "").strip()
        self.correct_table_name = str(correct_table_name or "").strip()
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
    ) -> DoubaoStreamASRProvider:
        p = params or {}
        return cls(
            appid=str(p.get("appid") or ""),
            access_token=str(p.get("access_token") or api_key or ""),
            resource_id=str(p.get("resource_id") or "volc.bigasr.sauc.duration"),
            ws_url=str(p.get("ws_url") or ""),
            sample_rate=coerce_int(p.get("sample_rate"), 16000),
            enable_multilingual=coerce_bool(p.get("enable_multilingual"), False),
            language=str(p.get("language") or ""),
            end_window_size=coerce_int(p.get("end_window_size"), 200),
            boosting_table_name=str(p.get("boosting_table_name") or ""),
            correct_table_name=str(p.get("correct_table_name") or ""),
            timeout_s=max(3.0, coerce_float(p.get("timeout_s"), 30.0)),
            allow_private_hosts=coerce_bool(p.get("allow_private_hosts"), False),
        )

    def _headers(self) -> dict[str, str]:
        return {
            "X-Api-App-Key": self.appid,
            "X-Api-Access-Key": self.access_token,
            "X-Api-Resource-Id": self.resource_id,
            "X-Api-Connect-Id": str(uuid.uuid4()),
        }

    async def probe(self) -> ProbeResult:
        started = time.monotonic()
        if not self.appid or not self.access_token:
            return ProbeResult(ok=False, message="缺少 AppID 或 Access Token")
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
        ws = await asyncio.wait_for(
            self._ws_connect(url, additional_headers=self._headers()),
            timeout=self.timeout_s,
        )
        try:
            req_cfg: dict[str, Any] = {
                "user": {"uid": "talkalive"},
                "audio": {
                    "format": "pcm",
                    "rate": self.sample_rate,
                    "bits": 16,
                    "channel": 1,
                },
                "request": {
                    "model_name": "bigmodel",
                    "enable_itn": True,
                    "enable_punc": True,
                    "end_window_size": self.end_window_size,
                },
            }
            if self.enable_multilingual and self.language:
                req_cfg["audio"]["language"] = self.language
            if self.boosting_table_name:
                req_cfg["request"]["boosting_table_name"] = self.boosting_table_name
            if self.correct_table_name:
                req_cfg["request"]["correct_table_name"] = self.correct_table_name

            await ws.send(encode_doubao_asr_full_request(req_cfg))

            pcm_all = bytearray()
            async for chunk in stream:
                if chunk.data:
                    pcm_all.extend(chunk.data)
                    await ws.send(encode_doubao_asr_audio(bytes(chunk.data), is_last=bool(chunk.final)))
            if pcm_all:
                await ws.send(encode_doubao_asr_audio(b"", is_last=True))
            else:
                return

            while True:
                msg = await asyncio.wait_for(ws.recv(), timeout=self.timeout_s)
                if not isinstance(msg, (bytes, bytearray)):
                    continue
                decoded = decode_doubao_asr_response(bytes(msg))
                if decoded["type"] == "error":
                    raise RuntimeError(f"Doubao ASR error {decoded['code']}: {decoded['message']}")
                if decoded.get("text"):
                    yield Transcript(
                        text=decoded["text"],
                        is_final=bool(decoded.get("is_final")),
                        language=self.language or None,
                    )
                if decoded.get("is_final"):
                    break
        finally:
            try:
                await ws.close()
            except Exception as exc:
                logger.debug("Ignored error during cleanup/optional op: %s", exc)
