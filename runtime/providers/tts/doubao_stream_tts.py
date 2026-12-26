"""Doubao (Volcengine) bidirectional streaming TTS V3 WebSocket provider.

Binary framing layout referenced from `xinnan-tech/xiaozhi-esp32-server`
(`core/providers/tts/huoshan_double_stream.py`).
Copyright (c) 2025 xinnan-tech (MIT)
"""

from __future__ import annotations

import logging

import asyncio
import json
import struct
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
# Protocol V3 binary frame constants (MIT referenced)
MSG_FULL_CLIENT_REQUEST = 0x1
MSG_AUDIO_ONLY_SERVER = 0xB
MSG_FULL_SERVER_RESPONSE = 0x9
MSG_ERROR_RESPONSE = 0xF

FLAG_WITH_EVENT = 0x4
SERIALIZATION_NONE = 0x0
SERIALIZATION_JSON = 0x1
COMPRESSION_NONE = 0x0

EVT_START_CONNECTION = 1
EVT_FINISH_CONNECTION = 2
EVT_CONNECTION_STARTED = 50
EVT_START_SESSION = 100
EVT_FINISH_SESSION = 102
EVT_SESSION_STARTED = 150
EVT_SESSION_FINISHED = 152
EVT_SESSION_FAILED = 153
EVT_TASK_REQUEST = 200
EVT_TTS_RESPONSE = 352


def encode_doubao_tts_frame(
    event_code: int,
    payload: dict[str, Any] | bytes,
    *,
    session_id: str | None = None,
) -> bytes:
    """Encode a Volcengine TTS V3 full-client event binary frame."""
    header = bytes(
        [
            (0x1 << 4) | 0x1,  # version=1, header_size=1 (4 bytes)
            (MSG_FULL_CLIENT_REQUEST << 4) | FLAG_WITH_EVENT,
            (SERIALIZATION_JSON << 4) | COMPRESSION_NONE,
            0x00,
        ]
    )
    body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    parts = [header, struct.pack(">i", event_code)]
    if session_id is not None:
        sid_bytes = session_id.encode("utf-8")
        parts.append(struct.pack(">I", len(sid_bytes)))
        parts.append(sid_bytes)
    parts.append(struct.pack(">I", len(body)))
    parts.append(body)
    return b"".join(parts)


def decode_doubao_tts_frame(raw: bytes) -> dict[str, Any]:
    """Decode a Volcengine TTS V3 server binary frame into event/audio/error dict."""
    if len(raw) < 4:
        raise ValueError("Doubao TTS frame too short")
    header_size = (raw[0] & 0x0F) * 4
    msg_type = (raw[1] >> 4) & 0x0F
    msg_flags = raw[1] & 0x0F
    pos = header_size

    if msg_type == MSG_ERROR_RESPONSE:
        err_code = struct.unpack(">i", raw[pos : pos + 4])[0]
        pos += 4
        msg_len = struct.unpack(">I", raw[pos : pos + 4])[0]
        pos += 4
        msg = raw[pos : pos + msg_len].decode("utf-8", errors="replace")
        return {"type": "error", "code": err_code, "message": msg}

    event_code = 0
    if msg_flags & FLAG_WITH_EVENT:
        event_code = struct.unpack(">i", raw[pos : pos + 4])[0]
        pos += 4
    session_id = ""
    if event_code in {EVT_SESSION_STARTED, EVT_SESSION_FINISHED, EVT_SESSION_FAILED, EVT_TTS_RESPONSE}:
        sid_len = struct.unpack(">I", raw[pos : pos + 4])[0]
        pos += 4
        session_id = raw[pos : pos + sid_len].decode("utf-8", errors="replace")
        pos += sid_len
    elif event_code in {EVT_CONNECTION_STARTED}:
        cid_len = struct.unpack(">I", raw[pos : pos + 4])[0]
        pos += 4 + cid_len

    payload_len = struct.unpack(">I", raw[pos : pos + 4])[0]
    pos += 4
    payload = raw[pos : pos + payload_len]

    if msg_type == MSG_AUDIO_ONLY_SERVER or event_code == EVT_TTS_RESPONSE:
        return {"type": "audio", "event": event_code, "session_id": session_id, "data": payload}

    parsed_json: dict[str, Any] = {}
    if payload:
        try:
            decoded = json.loads(payload.decode("utf-8"))
            if isinstance(decoded, dict):
                parsed_json = decoded
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
    return {"type": "event", "event": event_code, "session_id": session_id, "payload": parsed_json}


class DoubaoStreamTTSProvider(BaseTTSProvider):
    """Volcengine Doubao bidirectional streaming TTS V3 over WebSocket."""

    provider_id = "doubao_stream_tts"
    display_name = "豆包双向流式 TTS (V3 WS)"
    display_name_en = "Doubao Bidirectional Stream TTS (V3 WS)"
    protocol = "doubao-tts-bidir-ws-v3"
    mode = "cloud"
    badge = "国内首选"
    badge_en = "China Real-time"
    description = "火山引擎豆包 V3 双向流式 WebSocket 语音合成，低首包延迟。"
    description_en = "Volcengine Doubao V3 bidirectional WebSocket streaming TTS."
    requires_api_key = True
    config_schema = (
        ConfigField(key="ws_url", label="WebSocket 地址", label_en="WebSocket URL", field_type="url", default="wss://openspeech.bytedance.com/api/v3/tts/bidirection", required=True),
        ConfigField(key="appid", label="应用 ID (AppID)", label_en="AppID", field_type="text", default="", required=True, placeholder="VOLC_APPID"),
        ConfigField(key="access_token", label="访问令牌 (Access Token)", label_en="Access Token", field_type="password", default="", required=True, secret=True, placeholder="VOLC_ACCESS_TOKEN"),
        ConfigField(
            key="resource_id",
            label="资源 ID",
            label_en="Resource ID",
            field_type="select",
            default="volc.service_type.10029",
            required=True,
            options=(
                {"value": "volc.service_type.10029", "label": "豆包 TTS 1.0 (volc.service_type.10029)"},
                {"value": "seed-tts-2.0", "label": "豆包 Seed TTS 2.0 (seed-tts-2.0)"},
            ),
        ),
        ConfigField(key="speaker", label="音色 ID (Speaker)", label_en="Speaker", field_type="text", default="zh_female_wanwanxiaohe_moon_bigtts", required=True),
        ConfigField(key="speech_rate", label="语速 (-50~100)", label_en="Speech Rate", field_type="integer", default=0, min_value=-50, max_value=100, advanced=True),
        ConfigField(key="loudness_rate", label="音量 (-50~100)", label_en="Loudness", field_type="integer", default=0, min_value=-50, max_value=100, advanced=True),
        ConfigField(key="pitch", label="音高 (-12~12)", label_en="Pitch", field_type="integer", default=0, min_value=-12, max_value=12, advanced=True),
        ConfigField(key="enable_ws_reuse", label="复用 WebSocket 连接", label_en="Reuse WS Connection", field_type="boolean", default=True, advanced=True),
        ConfigField(key="emotion", label="情感标签（可选）", label_en="Emotion", field_type="text", default="", advanced=True),
        ConfigField(key="emotion_scale", label="情感强度 (1~5)", label_en="Emotion Scale", field_type="integer", default=4, min_value=1, max_value=5, advanced=True),
        ConfigField(key="timeout_s", label="超时（秒）", label_en="Timeout (s)", field_type="number", default=30.0, min_value=3.0, max_value=120.0, advanced=True),
        ConfigField(key="allow_private_hosts", label="允许私网/本地地址", label_en="Allow Private Hosts", field_type="boolean", default=False, advanced=True),
    )
    presets = (
        {
            "id": "doubao_tts_v1",
            "label": "豆包 TTS V1 (1.0)",
            "mode": "cloud",
            "ws_url": "wss://openspeech.bytedance.com/api/v3/tts/bidirection",
            "resource_id": "volc.service_type.10029",
            "speaker": "zh_female_wanwanxiaohe_moon_bigtts",
            "api_key_env": "VOLC_ACCESS_TOKEN",
        },
        {
            "id": "doubao_tts_v2",
            "label": "豆包 Seed TTS 2.0",
            "mode": "cloud",
            "ws_url": "wss://openspeech.bytedance.com/api/v3/tts/bidirection",
            "resource_id": "seed-tts-2.0",
            "speaker": "zh_female_xiaohe_uranus_bigtts",
            "api_key_env": "VOLC_ACCESS_TOKEN",
        },
    )

    def __init__(
        self,
        *,
        ws_url: str = "wss://openspeech.bytedance.com/api/v3/tts/bidirection",
        appid: str = "",
        access_token: str = "",
        api_key: str = "",
        resource_id: str = "volc.service_type.10029",
        speaker: str = "zh_female_wanwanxiaohe_moon_bigtts",
        speech_rate: int = 0,
        loudness_rate: int = 0,
        pitch: int = 0,
        enable_ws_reuse: bool = True,
        emotion: str = "",
        emotion_scale: int = 4,
        timeout_s: float = 30.0,
        allow_private_hosts: bool = False,
        sample_rate: int = 16000,
        ws_connect: Callable[..., Any] | None = None,
    ) -> None:
        self.ws_url = ws_url
        self.appid = str(appid or "").strip()
        self.access_token = str(access_token or api_key or "").strip()
        self.resource_id = str(resource_id or "volc.service_type.10029").strip()
        self.speaker = str(speaker or "zh_female_wanwanxiaohe_moon_bigtts").strip()
        self.speech_rate = int(speech_rate)
        self.loudness_rate = int(loudness_rate)
        self.pitch = int(pitch)
        self.enable_ws_reuse = bool(enable_ws_reuse)
        self.emotion = str(emotion or "").strip()
        self.emotion_scale = int(emotion_scale)
        self.timeout_s = max(3.0, float(timeout_s))
        self.allow_private_hosts = bool(allow_private_hosts)
        self.sample_rate = int(sample_rate) if int(sample_rate) >= 8000 else 16000
        self._ws_connect = ws_connect or websockets.connect
        self._ws: Any = None
        self.format = PCMFormat(sample_rate=16000, channels=1, sample_width=2)

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> DoubaoStreamTTSProvider:
        p = params or {}
        return cls(
            ws_url=str(p.get("ws_url") or "wss://openspeech.bytedance.com/api/v3/tts/bidirection"),
            appid=str(p.get("appid") or ""),
            access_token=str(p.get("access_token") or api_key or ""),
            resource_id=str(p.get("resource_id") or "volc.service_type.10029"),
            speaker=str(p.get("speaker") or "zh_female_wanwanxiaohe_moon_bigtts"),
            speech_rate=coerce_int(p.get("speech_rate"), 0),
            loudness_rate=coerce_int(p.get("loudness_rate"), 0),
            pitch=coerce_int(p.get("pitch"), 0),
            enable_ws_reuse=coerce_bool(p.get("enable_ws_reuse"), True),
            emotion=str(p.get("emotion") or ""),
            emotion_scale=coerce_int(p.get("emotion_scale"), 4),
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

    async def aclose(self) -> None:
        ws = self._ws
        self._ws = None
        if ws is not None:
            try:
                await ws.close()
            except Exception as exc:
                logger.debug("Ignored error during cleanup/optional op: %s", exc)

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
        session_id = str(uuid.uuid4())
        selected_voice = (voice or self.speaker).strip()

        ws = await asyncio.wait_for(
            self._ws_connect(url, additional_headers=self._headers()),
            timeout=self.timeout_s,
        )
        try:
            await ws.send(encode_doubao_tts_frame(EVT_START_CONNECTION, {}))
            audio_params: dict[str, Any] = {
                "format": "pcm",
                "sample_rate": self.sample_rate,
                "speech_rate": self.speech_rate,
                "loudness_rate": self.loudness_rate,
            }
            if self.emotion:
                audio_params["emotion"] = self.emotion
                audio_params["emotion_scale"] = self.emotion_scale
            start_payload: dict[str, Any] = {
                "user": {"uid": "talkalive"},
                "event": EVT_START_SESSION,
                "req_params": {
                    "speaker": selected_voice,
                    "audio_params": audio_params,
                    "additions": json.dumps({"pitch": self.pitch}),
                },
            }
            await ws.send(encode_doubao_tts_frame(EVT_START_SESSION, start_payload, session_id=session_id))
            await ws.send(
                encode_doubao_tts_frame(
                    EVT_TASK_REQUEST,
                    {"req_params": {"text": clean}},
                    session_id=session_id,
                )
            )
            await ws.send(encode_doubao_tts_frame(EVT_FINISH_SESSION, {}, session_id=session_id))

            raw_audio = bytearray()
            while True:
                msg = await asyncio.wait_for(ws.recv(), timeout=self.timeout_s)
                if not isinstance(msg, (bytes, bytearray)):
                    continue
                decoded = decode_doubao_tts_frame(bytes(msg))
                if decoded["type"] == "error":
                    raise RuntimeError(f"Doubao TTS error {decoded['code']}: {decoded['message']}")
                if decoded["type"] == "audio" and decoded.get("data"):
                    raw_audio.extend(decoded["data"])
                elif decoded["type"] == "event":
                    ev = decoded.get("event")
                    if ev == EVT_SESSION_FAILED:
                        raise RuntimeError(f"Doubao TTS session failed: {decoded.get('payload')}")
                    if ev == EVT_SESSION_FINISHED:
                        break
            if raw_audio:
                pcm_16k = await normalize_audio_to_pcm16le(
                    bytes(raw_audio),
                    content_type=f"audio/pcm; rate={self.sample_rate}",
                    target_format=self.format,
                    provider=self.provider_id,
                    pcm_sample_rate=self.sample_rate,
                )
                for chunk in iter_pcm_chunks(pcm_16k, self.format, frame_ms=20):
                    yield chunk
        finally:
            try:
                await ws.send(encode_doubao_tts_frame(EVT_FINISH_CONNECTION, {}))
            except Exception as exc:
                logger.debug("Ignored error during cleanup/optional op: %s", exc)
            try:
                await ws.close()
            except Exception as exc:
                logger.debug("Ignored error during cleanup/optional op: %s", exc)
