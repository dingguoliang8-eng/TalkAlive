"""Unified LiveTalking GPU Worker client adapter (WebRTC /offer + PCM v1 WS + /set_avatar).

Connects TalkAlive's runtime to `backends/livetalking/` covering
`musetalk-1.5`, `quicktalk`, `wav2lip-256`, and `wav2lip-384`.
"""

from __future__ import annotations

import logging

import asyncio
import json
import secrets
import struct
import time
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx
from websockets.asyncio.client import ClientConnection, connect as ws_connect

from runtime.contracts import AudioChunk
from runtime.providers.base import (
    ConfigField,
    ProbeResult,
    coerce_bool,
    should_trust_env,
    validate_http_url,
)
from runtime.providers.lipsync.base import BaseLipSyncProvider, BaseLipSyncSession


logger = logging.getLogger(__name__)
PCM_V1_VERSION = 1
PCM_V1_FRAME_BYTES = 640  # 320 samples @ 16 kHz mono PCM16LE (20 ms)
PCM_V1_MAX_WINDOW_SAMPLES = 32000

# Keep in sync with backends/livetalking/server/rtc_manager.py: the client must
# wait through the worker's cold-preparation budget (+ margin), otherwise a
# still-preparing worker looks like a failed negotiation and the session is
# reaped after the client has already given up.
WORKER_OFFER_PREP_TIMEOUT_SECONDS = 75.0
OFFER_CLIENT_TIMEOUT_SECONDS = WORKER_OFFER_PREP_TIMEOUT_SECONDS + 10.0
# Cold avatar preloading on the worker can exceed the old 3s control deadline.
WORKER_AVATAR_TIMEOUT_SECONDS = 10.0
DEFAULT_PCM_DRAIN_TIMEOUT_SECONDS = 15.0


class LiveTalkingOfferTimeout(RuntimeError):
    """Worker /offer was still preparing (cold model load / ICE) when the client deadline elapsed."""

    def __init__(self, timeout: float) -> None:
        super().__init__(
            f"LiveTalking worker /offer preparation timed out after {timeout:g}s "
            "(cold start still preparing or ICE negotiation pending)"
        )
        self.timeout = timeout
        self.retryable = True


class LiveTalkingSessionGone(RuntimeError):
    """Worker no longer owns the session; the runtime can degrade or renegotiate."""


class LiveTalkingUnsupportedAvatar(RuntimeError):
    """Worker rejected an avatar_id as unsupported or incomplete."""


_UNSUPPORTED_AVATAR_MARKER = "unsupported or incomplete avatar"


def is_unsupported_avatar_error(exc: BaseException) -> bool:
    """Return True when an exception indicates the Worker does not support the requested avatar."""
    if isinstance(exc, LiveTalkingUnsupportedAvatar):
        return True
    if _UNSUPPORTED_AVATAR_MARKER in str(exc).lower():
        return True
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        try:
            return _UNSUPPORTED_AVATAR_MARKER in (exc.response.text or "").lower()
        except Exception:
            return False
    return False


async def _fetch_worker_avatar_ids(client: httpx.AsyncClient, base_url: str) -> list[str]:
    resp = await client.get(f"{base_url.rstrip('/')}/api/avatars", timeout=3.0)
    resp.raise_for_status()
    payload = resp.json()
    _require_worker_ok(payload, "/api/avatars")
    data = payload.get("data") if isinstance(payload, dict) else {}
    items = data.get("avatars") if isinstance(data, dict) else []
    ids: list[str] = []
    for item in items if isinstance(items, list) else []:
        aid = str(item.get("avatar_id") if isinstance(item, dict) else item or "").strip()
        if aid and aid not in ids:
            ids.append(aid)
    return ids


def pack_pcm_v1_frame(seq: int, pcm_20ms: bytes) -> bytes:
    """Pack a PCM v1 binary WebSocket packet: big-endian uint32 seq + 20 ms PCM16LE frame."""
    if seq < 0 or seq > 0xFFFFFFFF:
        raise ValueError(f"PCM v1 seq out of uint32 range: {seq}")
    if len(pcm_20ms) == 0 or len(pcm_20ms) > PCM_V1_FRAME_BYTES or len(pcm_20ms) % 2 != 0:
        raise ValueError(f"Invalid PCM v1 frame byte length: {len(pcm_20ms)}")
    return struct.pack(">I", seq) + pcm_20ms


def _require_worker_ok(payload: dict[str, Any], path: str) -> None:
    if payload.get("code", 0) != 0:
        msg = payload.get("msg") or "unknown worker error"
        raise RuntimeError(f"LiveTalking {path} returned code={payload.get('code')}: {msg}")


class LiveTalkingSession(BaseLipSyncSession):
    """Client session bound to a single LiveTalking GPU worker lease."""

    def __init__(
        self,
        *,
        session_id: str,
        worker_session_id: int | str,
        base_url: str,
        avatar_id: str,
        backend: str,
        pcm_version: int,
        answer_sdp: str,
        client: httpx.AsyncClient,
        connect_pcm=ws_connect,
        pcm_drain_timeout: float = DEFAULT_PCM_DRAIN_TIMEOUT_SECONDS,
        available_avatars: list[str] | None = None,
    ) -> None:
        self.session_id = session_id
        self.worker_session_id = worker_session_id
        self.base_url = base_url.rstrip("/")
        self.current_avatar_id = avatar_id
        self.resolved_avatar = avatar_id
        self.available_avatars: list[str] | None = (
            list(available_avatars) if available_avatars is not None else None
        )
        self.backend = backend
        self.pcm_version = pcm_version
        self.answer_sdp = answer_sdp
        self._client = client
        self._connect_pcm = connect_pcm
        self._pcm_drain_timeout = pcm_drain_timeout
        self._pcm_ws: ClientConnection | None = None
        self._stream_id_counter: int = 0
        self._active_turn_id: str | None = None
        self._active_stream_id: int | None = None
        self._pending_drain: tuple[str | None, int] | None = None
        self._turn_seq: int = 0
        self._turn_submitted_samples: int = 0
        self._turn_consumed_samples: int = 0
        self._pcm_carry: bytearray = bytearray()
        self._avatar_seq: int = 0
        self._lock = asyncio.Lock()
        self._drain_lock = asyncio.Lock()
        self.closed = False

    def pcm_ws_url(self) -> str:
        parsed = urlsplit(self.base_url)
        scheme = "wss" if parsed.scheme == "https" else "ws"
        return urlunsplit(
            (
                scheme,
                parsed.netloc,
                parsed.path.rstrip("/") + "/api/pcm_stream",
                urlencode({"sessionid": str(self.worker_session_id)}),
                "",
            )
        )

    async def ensure_pcm_ws(self) -> ClientConnection:
        if self.pcm_version != PCM_V1_VERSION:
            raise RuntimeError("Worker did not negotiate PCM v1 streaming")
        if self._pcm_ws is None:
            self._pcm_ws = await self._connect_pcm(
                self.pcm_ws_url(),
                open_timeout=5,
                close_timeout=1,
                max_size=2048,
                compression=None,
            )
        return self._pcm_ws

    async def _cancel_pending_drain(self, ws: ClientConnection, turn_id: str | None, stream_id: int) -> None:
        try:
            await ws.send(
                json.dumps({"type": "pcm.cancel", "turn_id": turn_id, "stream_id": stream_id})
            )
        except Exception as exc:
            logger.debug("Ignored error during cleanup/optional op: %s", exc)
        self._pending_drain = None

    async def _wait_for_pcm_drain(self, ws: ClientConnection) -> None:
        """Wait for the worker's pcm.drained before reusing the PCM lease for a new turn."""
        pending = self._pending_drain
        if pending is None:
            return
        turn_id, stream_id = pending
        deadline = asyncio.get_running_loop().time() + self._pcm_drain_timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                await self._cancel_pending_drain(ws, turn_id, stream_id)
                return
            try:
                raw = await asyncio.wait_for(ws.recv(), remaining)
            except TimeoutError:
                await self._cancel_pending_drain(ws, turn_id, stream_id)
                return
            except Exception:
                # The WS died while feedback was pending; force a fresh lease next turn.
                self._pending_drain = None
                self._pcm_ws = None
                raise
            try:
                event = json.loads(raw) if isinstance(raw, str) else {}
            except (TypeError, ValueError):
                continue
            if isinstance(event, dict) and event.get("type") == "pcm.drained" and event.get("stream_id") == stream_id:
                self._pending_drain = None
                return

    async def _ensure_turn_started(self, ws: ClientConnection, turn_id: str | None = None) -> None:
        if self._active_stream_id is not None:
            return
        async with self._drain_lock:
            await self._wait_for_pcm_drain(ws)
            if self._active_stream_id is not None:
                return
            self._stream_id_counter += 1
            self._active_stream_id = self._stream_id_counter
            self._active_turn_id = turn_id or f"turn_{self._active_stream_id}"
            self._turn_seq = 0
            self._turn_submitted_samples = 0
            self._turn_consumed_samples = 0
            await ws.send(
                json.dumps(
                    {
                        "type": "pcm.begin",
                        "turn_id": self._active_turn_id,
                        "stream_id": self._active_stream_id,
                    }
                )
            )

    async def _wait_for_pcm_window(self, ws: ClientConnection, needed_samples: int) -> bool:
        """Respect the worker's 32,000-sample sliding playback window via pcm.progress feedback."""
        stream_id = self._active_stream_id
        if stream_id is None or self.closed:
            return False
        if self._turn_submitted_samples + needed_samples - self._turn_consumed_samples <= PCM_V1_MAX_WINDOW_SAMPLES:
            return True

        deadline = asyncio.get_running_loop().time() + self._pcm_drain_timeout
        while self._turn_submitted_samples + needed_samples - self._turn_consumed_samples > PCM_V1_MAX_WINDOW_SAMPLES:
            if self.closed or self._active_stream_id != stream_id:
                return False
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return False
            try:
                raw = await asyncio.wait_for(ws.recv(), min(0.25, remaining))
            except TimeoutError:
                continue
            except Exception:
                self._pcm_ws = None
                raise
            try:
                event = json.loads(raw) if isinstance(raw, str) else {}
            except (TypeError, ValueError):
                continue
            if not isinstance(event, dict):
                continue
            ev_type = event.get("type")
            if ev_type == "pcm.progress" and event.get("stream_id") == stream_id:
                consumed = event.get("consumed_samples")
                if isinstance(consumed, int) and consumed > self._turn_consumed_samples:
                    self._turn_consumed_samples = consumed
            elif ev_type == "pcm.drained" and event.get("stream_id") == stream_id:
                consumed = event.get("consumed_samples")
                if isinstance(consumed, int) and consumed > self._turn_consumed_samples:
                    self._turn_consumed_samples = consumed
                return False
            elif ev_type == "pcm.rejected":
                return False
        return not self.closed and self._active_stream_id == stream_id

    async def _send_pcm_slice(self, ws: ClientConnection, slice_bytes: bytes) -> bool:
        samples = len(slice_bytes) // 2
        if samples <= 0:
            return True
        if not await self._wait_for_pcm_window(ws, samples):
            return False
        await ws.send(pack_pcm_v1_frame(self._turn_seq, slice_bytes))
        self._turn_seq += 1
        self._turn_submitted_samples += samples
        return True

    async def push_pcm(self, frame: AudioChunk, *, turn_id: str | None = None) -> None:
        if self.closed:
            return
        if not frame.data and not frame.final:
            return
        ws = await self.ensure_pcm_ws()
        if frame.data:
            self._pcm_carry.extend(frame.data)
            if len(self._pcm_carry) >= PCM_V1_FRAME_BYTES:
                await self._ensure_turn_started(ws, turn_id=turn_id)
                offset = 0
                total_full = (len(self._pcm_carry) // PCM_V1_FRAME_BYTES) * PCM_V1_FRAME_BYTES
                while offset < total_full:
                    slice_bytes = bytes(self._pcm_carry[offset : offset + PCM_V1_FRAME_BYTES])
                    if not await self._send_pcm_slice(ws, slice_bytes):
                        self._pcm_carry.clear()
                        return
                    offset += PCM_V1_FRAME_BYTES
                del self._pcm_carry[:total_full]
        if frame.final:
            if len(self._pcm_carry) >= 2:
                aligned = (len(self._pcm_carry) // 2) * 2
                tail_bytes = bytes(self._pcm_carry[:aligned])
                self._pcm_carry.clear()
                await self._ensure_turn_started(ws, turn_id=turn_id)
                if not await self._send_pcm_slice(ws, tail_bytes):
                    return
            else:
                self._pcm_carry.clear()
            if self._active_stream_id is not None and self._turn_submitted_samples > 0:
                await ws.send(
                    json.dumps(
                        {
                            "type": "pcm.end",
                            "turn_id": self._active_turn_id,
                            "stream_id": self._active_stream_id,
                            "total_samples": self._turn_submitted_samples,
                        }
                    )
                )
                # Keep the stream identity until the worker confirms pcm.drained;
                # the next turn must not send pcm.begin on top of a still-active turn.
                self._pending_drain = (self._active_turn_id, self._active_stream_id)
                self._active_turn_id = None
                self._active_stream_id = None
                self._turn_seq = 0
                self._turn_submitted_samples = 0
                self._turn_consumed_samples = 0

    async def list_avatars(self) -> list[str]:
        """Fetch available avatar IDs from Worker `/api/avatars`."""
        return await _fetch_worker_avatar_ids(self._client, self.base_url)

    async def set_avatar(
        self,
        avatar_id: str,
        *,
        immediate: bool = False,
        seq: int | None = None,
    ) -> None:
        if self.closed:
            return
        async with self._lock:
            if seq is not None:
                if seq < self._avatar_seq:
                    return
                self._avatar_seq = seq
            if self.available_avatars is not None and avatar_id not in self.available_avatars:
                fallback = (
                    self.resolved_avatar
                    if self.resolved_avatar in self.available_avatars
                    else (self.available_avatars[0] if self.available_avatars else self.current_avatar_id)
                )
                if not self.available_avatars or fallback == self.current_avatar_id:
                    return
                avatar_id = fallback
            resp = await self._client.post(
                f"{self.base_url}/set_avatar",
                json={
                    "sessionid": str(self.worker_session_id),
                    "avatarid": avatar_id,
                    "immediate": immediate,
                },
                timeout=WORKER_AVATAR_TIMEOUT_SECONDS,
            )
            if resp.status_code >= 400 and _UNSUPPORTED_AVATAR_MARKER in (resp.text or "").lower():
                raise LiveTalkingUnsupportedAvatar(resp.text[:240] or f"Unsupported avatar: {avatar_id}")
            resp.raise_for_status()
            try:
                _require_worker_ok(resp.json(), "/set_avatar")
            except RuntimeError as exc:
                msg_low = str(exc).lower()
                if "session not found" in msg_low:
                    raise LiveTalkingSessionGone(str(exc)) from exc
                if _UNSUPPORTED_AVATAR_MARKER in msg_low:
                    raise LiveTalkingUnsupportedAvatar(str(exc)) from exc
                raise
            self.current_avatar_id = avatar_id

    async def cancel(self) -> None:
        if self.closed:
            return
        if self._pcm_ws is not None:
            stale_streams: list[tuple[str | None, int]] = []
            if self._active_stream_id is not None:
                stale_streams.append((self._active_turn_id, self._active_stream_id))
            if self._pending_drain is not None:
                stale_streams.append(self._pending_drain)
            for turn_id, stream_id in stale_streams:
                try:
                    await self._pcm_ws.send(
                        json.dumps(
                            {
                                "type": "pcm.cancel",
                                "turn_id": turn_id,
                                "stream_id": stream_id,
                            }
                        )
                    )
                except Exception as exc:
                    logger.debug("Ignored error during cleanup/optional op: %s", exc)
            self._active_turn_id = None
            self._active_stream_id = None
            self._pending_drain = None
            self._turn_seq = 0
            self._turn_submitted_samples = 0
            self._turn_consumed_samples = 0
            self._pcm_carry.clear()
        async with self._lock:
            resp = await self._client.post(
                f"{self.base_url}/interrupt_talk",
                json={"sessionid": str(self.worker_session_id)},
                timeout=3.0,
            )
            resp.raise_for_status()
            _require_worker_ok(resp.json(), "/interrupt_talk")

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._pending_drain = None
        self._pcm_carry.clear()
        self._turn_consumed_samples = 0
        if self._pcm_ws is not None:
            try:
                await self._pcm_ws.close()
            except Exception as exc:
                logger.debug("Ignored error during cleanup/optional op: %s", exc)
            self._pcm_ws = None
        async with self._lock:
            try:
                resp = await self._client.post(
                    f"{self.base_url}/api/close_session",
                    json={"sessionid": str(self.worker_session_id)},
                    timeout=5.0,
                )
                resp.raise_for_status()
                _require_worker_ok(resp.json(), "/api/close_session")
            finally:
                await self._client.aclose()


class LiveTalkingLipSyncProvider(BaseLipSyncProvider):
    """Creates WebRTC + PCM v1 sessions against a LiveTalking GPU worker."""

    provider_id = "livetalking"
    display_name = "LiveTalking GPU Worker"
    display_name_en = "LiveTalking GPU Worker"
    protocol = "webrtc-pcm-v1"
    mode = "local"
    badge = "GPU 推流"
    badge_en = "GPU Stream"
    description = "通过 LiveTalking Worker 驱动 MuseTalk 1.5 / QuickTalk / Wav2Lip 实时口型推流。"
    description_en = "Drive MuseTalk 1.5 / QuickTalk / Wav2Lip real-time lip-sync via LiveTalking worker."
    config_schema = (
        ConfigField(
            key="base_url",
            label="Worker 服务地址",
            label_en="Worker Base URL",
            field_type="url",
            default="http://127.0.0.1:8010",
            required=True,
            placeholder="http://127.0.0.1:8010",
        ),
        ConfigField(
            key="backend",
            label="渲染引擎",
            label_en="Backend Model",
            field_type="select",
            default="musetalk-1.5",
            options=(
                {"value": "musetalk-1.5", "label": "MuseTalk 1.5（推荐 · 可商用）"},
                {"value": "quicktalk", "label": "QuickTalk（非商用研究 · 需 ENABLE_QUICKTALK=1）"},
                {"value": "wav2lip-256", "label": "Wav2Lip 256（LRS2 非商用研究）"},
                {"value": "wav2lip-384", "label": "Wav2Lip 384（LRS2 非商用研究）"},
            ),
        ),
        ConfigField(
            key="pcm_v1_enabled",
            label="启用 PCM v1 音频通道",
            label_en="Enable PCM v1 Stream",
            field_type="boolean",
            default=True,
        ),
    )

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8010",
        backend: str = "musetalk-1.5",
        pcm_v1_enabled: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
        connect_pcm=ws_connect,
        offer_timeout: float | None = None,
        pcm_drain_timeout: float = DEFAULT_PCM_DRAIN_TIMEOUT_SECONDS,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.backend = backend
        self.pcm_v1_enabled = pcm_v1_enabled
        self.transport = transport
        self.connect_pcm = connect_pcm
        self.offer_timeout = offer_timeout
        self.pcm_drain_timeout = pcm_drain_timeout

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> LiveTalkingLipSyncProvider:
        p = params or {}
        default_backend = config.lipsync.backend if config is not None else "musetalk-1.5"
        return cls(
            base_url=str(p.get("base_url") or "http://127.0.0.1:8010"),
            backend=str(p.get("backend") or default_backend),
            pcm_v1_enabled=coerce_bool(p.get("pcm_v1_enabled"), True),
        )

    async def probe(self) -> ProbeResult:
        started = time.monotonic()
        try:
            url = validate_http_url(self.base_url)
        except ValueError as exc:
            return ProbeResult(ok=False, message=str(exc))
        try:
            async with httpx.AsyncClient(
                timeout=3.0,
                transport=self.transport,
                trust_env=should_trust_env(url),
            ) as client:
                resp = await client.get(f"{url}/health")
            latency = (time.monotonic() - started) * 1000.0
            if resp.status_code < 400:
                return ProbeResult(ok=True, message=f"Worker 在线 (HTTP {resp.status_code})", latency_ms=latency)
            return ProbeResult(ok=False, message=f"Worker 返回 HTTP {resp.status_code}", latency_ms=latency)
        except Exception as exc:
            return ProbeResult(ok=False, message=f"Worker 不可达：{exc}", latency_ms=(time.monotonic() - started) * 1000.0)

    async def list_avatars(self) -> list[str]:
        """Fetch available avatar IDs from Worker `/api/avatars`."""
        url = validate_http_url(self.base_url)
        async with httpx.AsyncClient(
            timeout=3.0,
            transport=self.transport,
            trust_env=should_trust_env(url),
        ) as client:
            return await _fetch_worker_avatar_ids(client, url)

    async def open_session(
        self,
        avatar_id: str,
        *,
        pcm_v1: bool = True,
        **kwargs: Any,
    ) -> LiveTalkingSession:
        offer_sdp = str(kwargs.get("offer_sdp", "")).strip()
        if not offer_sdp:
            raise ValueError("LiveTalking open_session requires offer_sdp")
        avatar_ids: list[str] = list(kwargs.get("avatar_ids") or [avatar_id])
        worker_model: str = str(kwargs.get("worker_model") or self.backend.split("-")[0])
        session_id = kwargs.get("session_id") or f"lt-{secrets.token_hex(6)}"

        payload: dict[str, Any] = {
            "type": "offer",
            "sdp": offer_sdp,
            "avatar": avatar_id,
            "model": worker_model,
            "auto_choreography": False,
            "multiavatar_config": [{"avatarid": aid} for aid in avatar_ids],
        }
        if pcm_v1 and self.pcm_v1_enabled:
            payload["pcm_stream_version"] = PCM_V1_VERSION

        client = httpx.AsyncClient(transport=self.transport, trust_env=False)
        timeout = self.offer_timeout if self.offer_timeout is not None else OFFER_CLIENT_TIMEOUT_SECONDS
        try:
            resp = await client.post(f"{self.base_url}/offer", json=payload, timeout=timeout)
            resp.raise_for_status()
            result = resp.json()
            _require_worker_ok(result, "/offer")
            worker_id = result.get("sessionid")
            answer_sdp = result.get("sdp")
            if worker_id is None or not isinstance(answer_sdp, str) or not answer_sdp:
                raise RuntimeError("LiveTalking /offer response missing sessionid or answer sdp")
            negotiated_pcm = (
                PCM_V1_VERSION
                if (
                    pcm_v1
                    and self.pcm_v1_enabled
                    and result.get("pcm_stream_version") == PCM_V1_VERSION
                )
                else 0
            )
            return LiveTalkingSession(
                session_id=session_id,
                worker_session_id=worker_id,
                base_url=self.base_url,
                avatar_id=avatar_id,
                backend=self.backend,
                pcm_version=negotiated_pcm,
                answer_sdp=answer_sdp,
                client=client,
                connect_pcm=self.connect_pcm,
                pcm_drain_timeout=self.pcm_drain_timeout,
                available_avatars=kwargs.get("available_avatars"),
            )
        except Exception as exc:
            await client.aclose()
            if isinstance(exc, httpx.TimeoutException):
                raise LiveTalkingOfferTimeout(timeout) from exc
            raise
