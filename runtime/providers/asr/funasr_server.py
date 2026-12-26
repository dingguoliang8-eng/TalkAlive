"""Self-hosted FunASR WebSocket Server ASR provider (verify_ssl=True by default).

Protocol framing referenced from `xinnan-tech/xiaozhi-esp32-server`
(`core/providers/asr/fun_server.py`), hardened to enforce TLS verification by default.
Copyright (c) 2025 xinnan-tech (MIT)
"""

from __future__ import annotations

import logging

import asyncio
import json
import ssl
import time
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

class FunASRServerProvider(BaseASRProvider):
    """Connects to an independent FunASR WebSocket Server (zero weights bundled)."""

    provider_id = "funasr_server"
    display_name = "FunASR Server (独立 WS)"
    display_name_en = "FunASR Server (Self-hosted WS)"
    protocol = "funasr-ws"
    mode = "local"
    badge = "零权重自建"
    badge_en = "Self-hosted WS"
    description = "连接独立部署的 FunASR WebSocket 服务，默认开启 TLS 证书校验。"
    description_en = "Connect self-hosted FunASR WebSocket server with TLS verification enabled by default."
    config_schema = (
        ConfigField(key="host", label="服务主机", label_en="Host", field_type="text", default="127.0.0.1", required=True),
        ConfigField(key="port", label="端口", label_en="Port", field_type="integer", default=10096, required=True, min_value=1, max_value=65535),
        ConfigField(key="is_ssl", label="启用 WSS (TLS)", label_en="Use WSS (TLS)", field_type="boolean", default=True),
        ConfigField(key="verify_ssl", label="校验 TLS 证书", label_en="Verify TLS Certificate", field_type="boolean", default=True),
        ConfigField(key="api_key", label="访问令牌（可选）", label_en="API Key (optional)", field_type="password", default="", secret=True, placeholder="ASR_API_KEY"),
        ConfigField(
            key="mode",
            label="识别模式",
            label_en="Mode",
            field_type="select",
            default="offline",
            options=(
                {"value": "offline", "label": "offline"},
                {"value": "2pass", "label": "2pass"},
                {"value": "online", "label": "online"},
            ),
            advanced=True,
        ),
        ConfigField(key="itn", label="逆文本归一化 (ITN)", label_en="ITN", field_type="boolean", default=False, advanced=True),
        ConfigField(key="timeout_s", label="超时（秒）", label_en="Timeout (s)", field_type="number", default=30.0, min_value=3.0, max_value=120.0, advanced=True),
        ConfigField(key="allow_private_hosts", label="允许私网/本地地址", label_en="Allow Private Hosts", field_type="boolean", default=False, advanced=True),
    )

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 10096,
        is_ssl: bool = True,
        verify_ssl: bool = True,
        api_key: str = "",
        mode: str = "offline",
        itn: bool = False,
        timeout_s: float = 30.0,
        allow_private_hosts: bool = False,
        ws_connect: Callable[..., Any] | None = None,
    ) -> None:
        self.host = str(host or "127.0.0.1").strip()
        self.port = int(port)
        self.is_ssl = bool(is_ssl)
        self.verify_ssl = bool(verify_ssl)
        self.api_key = str(api_key or "").strip()
        self.mode = str(mode or "offline").strip()
        self.itn = bool(itn)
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
    ) -> FunASRServerProvider:
        p = params or {}
        return cls(
            host=str(p.get("host") or "127.0.0.1"),
            port=coerce_int(p.get("port"), 10096),
            is_ssl=coerce_bool(p.get("is_ssl"), True),
            verify_ssl=coerce_bool(p.get("verify_ssl"), True),
            api_key=str(p.get("api_key") or api_key or ""),
            mode=str(p.get("mode") or "offline"),
            itn=coerce_bool(p.get("itn"), False),
            timeout_s=max(3.0, coerce_float(p.get("timeout_s"), 30.0)),
            allow_private_hosts=coerce_bool(p.get("allow_private_hosts"), False),
        )

    def _ws_url(self) -> str:
        scheme = "wss" if self.is_ssl else "ws"
        return f"{scheme}://{self.host}:{self.port}"

    def _ssl_context(self) -> ssl.SSLContext | None:
        if not self.is_ssl:
            return None
        if self.verify_ssl:
            return ssl.create_default_context()
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _connect_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"subprotocols": ["binary"]}
        ssl_ctx = self._ssl_context()
        if ssl_ctx is not None:
            kwargs["ssl"] = ssl_ctx
        if self.api_key:
            kwargs["additional_headers"] = {"Authorization": f"Bearer {self.api_key}"}
        return kwargs

    async def probe(self) -> ProbeResult:
        started = time.monotonic()
        try:
            url = validate_ws_url(
                self._ws_url(),
                allow_private_hosts=self.allow_private_hosts,
                label=self.provider_id,
            )
        except ValueError as exc:
            return ProbeResult(ok=False, message=str(exc))
        ws = None
        try:
            ws = await asyncio.wait_for(
                self._ws_connect(url, **self._connect_kwargs()),
                timeout=min(self.timeout_s, 8.0),
            )
            return ProbeResult(
                ok=True,
                message="FunASR WebSocket 握手成功",
                latency_ms=(time.monotonic() - started) * 1000.0,
            )
        except Exception as exc:
            return ProbeResult(
                ok=False,
                message=f"连接失败 ({exc.__class__.__name__})",
                latency_ms=(time.monotonic() - started) * 1000.0,
            )
        finally:
            if ws is not None:
                try:
                    await ws.close()
                except Exception as exc:
                    logger.debug("Ignored error during cleanup/optional op: %s", exc)

    async def transcribe(self, stream: AsyncIterator[AudioChunk]) -> AsyncIterator[Transcript]:
        url = validate_ws_url(
            self._ws_url(),
            allow_private_hosts=self.allow_private_hosts,
            label=self.provider_id,
        )
        ws = await asyncio.wait_for(
            self._ws_connect(url, **self._connect_kwargs()),
            timeout=self.timeout_s,
        )
        try:
            await ws.send(
                json.dumps(
                    {
                        "chunk_size": [5, 10, 5],
                        "wav_name": "talkalive",
                        "is_speaking": True,
                        "chunk_interval": 10,
                        "itn": self.itn,
                        "mode": self.mode,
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
            await ws.send(json.dumps({"is_speaking": False}))
            msg = await asyncio.wait_for(ws.recv(), timeout=self.timeout_s)
            if isinstance(msg, str):
                data = json.loads(msg)
                text = str(data.get("text") or "").strip()
                if text:
                    yield Transcript(text=text, is_final=True)
        finally:
            try:
                await ws.close()
            except Exception as exc:
                logger.debug("Ignored error during cleanup/optional op: %s", exc)
