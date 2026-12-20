"""Shared security, validation, error, and PCM normalization helpers for voice-cloning TTS providers."""

from __future__ import annotations

import array
import asyncio
import base64
import io
import ipaddress
import os
import shutil
import socket
import sys
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from runtime.contracts import AudioChunk, PCMFormat

ALLOWED_REF_AUDIO_SUFFIXES = frozenset({".wav", ".mp3", ".flac", ".ogg", ".m4a"})
DEFAULT_MAX_REF_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MiB
DEFAULT_MAX_RESPONSE_BYTES = 16 * 1024 * 1024  # 16 MiB
DEFAULT_FFMPEG_TIMEOUT_S = 15.0

_BLOCKED_METADATA_HOSTS = frozenset(
    {
        "169.254.169.254",
        "metadata.google.internal",
        "metadata.goog",
        "metadata.azure.com",
    }
)


class TTSProviderError(RuntimeError):
    """Structured error raised by voice-cloning TTS providers without leaking secrets."""

    def __init__(
        self,
        *,
        code: str,
        provider: str,
        message: str,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.provider = provider
        self.message = message
        self.status_code = status_code

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": True,
            "code": self.code,
            "provider": self.provider,
            "message": self.message,
            "status_code": self.status_code,
        }


def mask_secret_value(text: str, secret: str) -> str:
    """Redact any accidental echo of a credential value from error text."""
    clean = str(text or "")
    if secret and len(secret) >= 4:
        clean = clean.replace(secret, "[REDACTED]")
    return clean


def resolve_api_key(*, api_key: str = "", api_key_env: str = "") -> str:
    if api_key:
        return api_key.strip()
    if api_key_env:
        return os.environ.get(api_key_env.strip(), "").strip()
    return ""


def _default_resolve_host(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and sockaddr[0]:
            ip_text = str(sockaddr[0]).split("%", 1)[0]
            if ip_text not in ips:
                ips.append(ip_text)
    return ips


def _try_parse_ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse standard IPv4/IPv6 plus legacy octal/hex/integer IPv4 forms (e.g. 0177.0.0.1, 2130706433)."""
    try:
        ip = ipaddress.ip_address(host)
        return getattr(ip, "ipv4_mapped", None) or ip
    except ValueError:
        pass
    # socket.inet_aton parses dotted octal/hex/short-form/integer IPv4 literals on POSIX & Windows
    if host and all(ch in "0123456789abcdefABCDEFxX." for ch in host):
        try:
            packed = socket.inet_aton(host)
            return ipaddress.IPv4Address(packed)
        except OSError:
            pass
    return None


def _check_ip_safety(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    provider: str,
    allow_private_hosts: bool,
    host_explicitly_allowed: bool,
) -> None:
    normalized = getattr(ip, "ipv4_mapped", None) or ip
    if normalized.is_link_local or normalized.is_multicast or normalized.is_unspecified or normalized.is_reserved:
        raise TTSProviderError(
            code="ssrf_blocked",
            provider=provider,
            message=f"Blocked disallowed target IP address ({'ipv6' if normalized.version == 6 else 'ipv4'} restricted range).",
        )
    if (normalized.is_private or normalized.is_loopback) and not (allow_private_hosts or host_explicitly_allowed):
        raise TTSProviderError(
            code="ssrf_blocked",
            provider=provider,
            message="Private or loopback TTS endpoint blocked by default; set allow_private_hosts=true or add host to allowed_hosts.",
        )


def validate_endpoint_url(
    base_url: str,
    *,
    provider: str = "tts_clone",
    allowed_hosts: list[str] | None = None,
    allow_private_hosts: bool = False,
    resolve_host: Callable[[str], list[str]] | None = None,
) -> str:
    """Validate TTS endpoint URL against scheme, credential, allowlist, and DNS-backed SSRF rules."""
    raw = str(base_url or "").strip().rstrip("/")
    if not raw:
        raise TTSProviderError(
            code="invalid_config",
            provider=provider,
            message=f"{provider} base_url is required.",
        )

    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise TTSProviderError(
            code="invalid_config",
            provider=provider,
            message=f"{provider} base_url must use http:// or https:// with a valid hostname.",
        )
    if parsed.username or parsed.password:
        raise TTSProviderError(
            code="invalid_config",
            provider=provider,
            message=f"{provider} base_url must not contain embedded credentials.",
        )

    host = parsed.hostname.strip().lower().rstrip(".")
    if host in _BLOCKED_METADATA_HOSTS:
        raise TTSProviderError(
            code="ssrf_blocked",
            provider=provider,
            message="Cloud metadata endpoint is blocked.",
        )

    allow_set = {h.strip().lower().rstrip(".") for h in (allowed_hosts or []) if h and h.strip()}
    if allow_set and host not in allow_set:
        raise TTSProviderError(
            code="ssrf_blocked",
            provider=provider,
            message=f"{provider} host '{host}' is not in allowed_hosts.",
        )
    host_explicitly_allowed = host in allow_set

    if (host == "localhost" or host.endswith(".localhost")) and not (allow_private_hosts or host_explicitly_allowed):
        raise TTSProviderError(
            code="ssrf_blocked",
            provider=provider,
            message="Loopback hostname 'localhost' blocked by default; set allow_private_hosts=true or add host to allowed_hosts.",
        )

    literal_ip = _try_parse_ip_literal(host)
    if literal_ip is not None:
        _check_ip_safety(
            literal_ip,
            provider=provider,
            allow_private_hosts=allow_private_hosts,
            host_explicitly_allowed=host_explicitly_allowed,
        )
        return raw

    resolver = resolve_host or _default_resolve_host
    try:
        resolved_list = list(resolver(host) or [])
    except OSError as exc:
        raise TTSProviderError(
            code="ssrf_blocked",
            provider=provider,
            message=f"DNS resolution failed for {provider} host ({exc.__class__.__name__}); request rejected (fail-closed).",
        ) from exc

    if not resolved_list:
        raise TTSProviderError(
            code="ssrf_blocked",
            provider=provider,
            message=f"DNS resolution returned no addresses for {provider} host; request rejected (fail-closed).",
        )

    checked_any = False
    for ip_text in resolved_list:
        parsed_ip = _try_parse_ip_literal(str(ip_text).split("%", 1)[0])
        if parsed_ip is None:
            raise TTSProviderError(
                code="ssrf_blocked",
                provider=provider,
                message=f"DNS resolution returned invalid IP for {provider} host; request rejected (fail-closed).",
            )
        _check_ip_safety(
            parsed_ip,
            provider=provider,
            allow_private_hosts=allow_private_hosts,
            host_explicitly_allowed=host_explicitly_allowed,
        )
        checked_any = True

    if not checked_any:
        raise TTSProviderError(
            code="ssrf_blocked",
            provider=provider,
            message=f"DNS resolution produced no verifiable IP for {provider} host.",
        )

    return raw


def validate_speed(speed: float, *, provider: str) -> float:
    val = float(speed)
    if not (0.5 <= val <= 2.0):
        raise TTSProviderError(
            code="invalid_config",
            provider=provider,
            message=f"{provider} speed must be between 0.5 and 2.0.",
        )
    return val


def validate_ref_audio_path(
    ref_audio_path: str,
    *,
    provider: str,
    allowed_root: str | Path | None = None,
    max_bytes: int = DEFAULT_MAX_REF_AUDIO_BYTES,
) -> Path:
    """Validate reference audio file path against traversal, suffix, and size limits."""
    raw = str(ref_audio_path or "").strip()
    if not raw or "\x00" in raw:
        raise TTSProviderError(
            code="invalid_ref_audio",
            provider=provider,
            message="Reference audio path is empty or contains invalid characters.",
        )

    candidate = Path(raw)
    if ".." in candidate.parts:
        raise TTSProviderError(
            code="invalid_ref_audio",
            provider=provider,
            message="Reference audio path must not contain parent traversal ('..').",
        )

    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise TTSProviderError(
            code="invalid_ref_audio",
            provider=provider,
            message=f"Reference audio file does not exist or is unreadable ({exc.__class__.__name__}).",
        ) from exc

    if allowed_root and str(allowed_root).strip():
        try:
            root_resolved = Path(allowed_root).resolve(strict=True)
        except OSError as exc:
            raise TTSProviderError(
                code="invalid_ref_audio",
                provider=provider,
                message="Configured ref_audio_root does not exist.",
            ) from exc
        if not resolved.is_relative_to(root_resolved):
            raise TTSProviderError(
                code="invalid_ref_audio",
                provider=provider,
                message="Reference audio path escapes configured ref_audio_root.",
            )

    if not resolved.is_file():
        raise TTSProviderError(
            code="invalid_ref_audio",
            provider=provider,
            message="Reference audio path must point to a regular file.",
        )
    if resolved.suffix.lower() not in ALLOWED_REF_AUDIO_SUFFIXES:
        raise TTSProviderError(
            code="invalid_ref_audio",
            provider=provider,
            message=f"Unsupported reference audio format '{resolved.suffix}'.",
        )
    size = resolved.stat().st_size
    if size <= 0 or size > max_bytes:
        raise TTSProviderError(
            code="invalid_ref_audio",
            provider=provider,
            message=f"Reference audio size must be between 1 and {max_bytes} bytes.",
        )
    return resolved


def load_ref_audio_payload(
    *,
    ref_audio_path: str,
    ref_audio_root: str | Path | None,
    max_ref_audio_bytes: int,
    provider: str,
) -> dict[str, str]:
    if not str(ref_audio_path or "").strip():
        return {}
    path = validate_ref_audio_path(
        ref_audio_path,
        provider=provider,
        allowed_root=ref_audio_root,
        max_bytes=max_ref_audio_bytes,
    )
    return {
        "ref_audio_filename": path.name,
        "ref_audio_base64": base64.b64encode(path.read_bytes()).decode("ascii"),
    }


def _pcm16_to_mono(pcm_bytes: bytes, channels: int) -> array.array:
    aligned = pcm_bytes[: (len(pcm_bytes) // 2) * 2]
    samples = array.array("h")
    samples.frombytes(aligned)
    if sys.byteorder != "little":
        samples.byteswap()
    if channels <= 1:
        return samples
    frame_count = len(samples) // channels
    mono = array.array("h", [0]) * frame_count
    for i in range(frame_count):
        base = i * channels
        total = 0
        for ch in range(channels):
            total += samples[base + ch]
        mono[i] = max(-32768, min(32767, total // channels))
    return mono


def _resample_linear(samples: array.array, src_rate: int, dst_rate: int) -> array.array:
    if src_rate == dst_rate or len(samples) == 0:
        return samples
    dst_len = max(1, int(round(len(samples) * dst_rate / src_rate)))
    out = array.array("h", [0]) * dst_len
    last_idx = len(samples) - 1
    ratio = src_rate / dst_rate
    for i in range(dst_len):
        pos = i * ratio
        idx = int(pos)
        if idx >= last_idx:
            out[i] = samples[last_idx]
        else:
            frac = pos - idx
            val = samples[idx] * (1.0 - frac) + samples[idx + 1] * frac
            out[i] = max(-32768, min(32767, int(round(val))))
    return out


async def normalize_audio_to_pcm16le(
    audio_bytes: bytes,
    *,
    content_type: str,
    target_format: PCMFormat,
    provider: str,
    ffmpeg_timeout_s: float = DEFAULT_FFMPEG_TIMEOUT_S,
) -> bytes:
    """Normalize raw PCM, WAV, or compressed audio (via ffmpeg) to 16 kHz mono PCM16LE."""
    if not audio_bytes:
        return b""

    ctype = str(content_type or "").lower()
    is_wav = len(audio_bytes) >= 12 and audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE"
    if is_wav or "audio/wav" in ctype or "audio/x-wav" in ctype:
        try:
            with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
                src_rate = wf.getframerate()
                channels = wf.getnchannels()
                width = wf.getsampwidth()
                raw_frames = wf.readframes(wf.getnframes())
        except (wave.Error, ValueError, EOFError) as exc:
            raise TTSProviderError(
                code="invalid_audio",
                provider=provider,
                message=f"Invalid WAV response from {provider}: {exc}",
            ) from exc
        if width == 2:
            mono = _pcm16_to_mono(raw_frames, channels)
            resampled = _resample_linear(mono, src_rate, target_format.sample_rate)
            if sys.byteorder != "little":
                resampled.byteswap()
            return resampled.tobytes()

    if "audio/pcm" in ctype or "audio/l16" in ctype or "application/octet-stream" in ctype:
        aligned_len = (len(audio_bytes) // target_format.frame_size) * target_format.frame_size
        return audio_bytes[:aligned_len]

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise TTSProviderError(
            code="missing_dependency",
            provider=provider,
            message=f"ffmpeg is required to decode '{ctype or 'unknown'}' audio from {provider}.",
        )
    proc = await asyncio.create_subprocess_exec(
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        "pipe:0",
        "-f",
        "s16le",
        "-acodec",
        "pcm_s16le",
        "-ac",
        str(target_format.channels),
        "-ar",
        str(target_format.sample_rate),
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        pcm_bytes, _ = await asyncio.wait_for(proc.communicate(audio_bytes), timeout=ffmpeg_timeout_s)
    except TimeoutError as exc:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()
        raise TTSProviderError(
            code="timeout",
            provider=provider,
            message=f"ffmpeg decode timed out after {ffmpeg_timeout_s}s for {provider}.",
        ) from exc
    if proc.returncode != 0 or not pcm_bytes:
        raise TTSProviderError(
            code="invalid_audio",
            provider=provider,
            message=f"Failed to decode audio response from {provider}.",
        )
    aligned_len = (len(pcm_bytes) // target_format.frame_size) * target_format.frame_size
    return pcm_bytes[:aligned_len]


async def pcm16le_to_mp3(
    pcm_bytes: bytes,
    *,
    fmt: PCMFormat,
    provider: str,
    ffmpeg_timeout_s: float = DEFAULT_FFMPEG_TIMEOUT_S,
) -> bytes:
    if not pcm_bytes:
        return b""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise TTSProviderError(
            code="missing_dependency",
            provider=provider,
            message=f"ffmpeg is required to encode MP3 preview for {provider}.",
        )
    proc = await asyncio.create_subprocess_exec(
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "s16le",
        "-ar",
        str(fmt.sample_rate),
        "-ac",
        str(fmt.channels),
        "-i",
        "pipe:0",
        "-f",
        "mp3",
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        mp3_bytes, _ = await asyncio.wait_for(proc.communicate(pcm_bytes), timeout=ffmpeg_timeout_s)
    except TimeoutError as exc:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()
        raise TTSProviderError(
            code="timeout",
            provider=provider,
            message=f"ffmpeg encode timed out after {ffmpeg_timeout_s}s for {provider}.",
        ) from exc
    if proc.returncode != 0 or not mp3_bytes:
        raise TTSProviderError(
            code="invalid_audio",
            provider=provider,
            message=f"Failed to encode MP3 preview for {provider}.",
        )
    return mp3_bytes


def iter_pcm_chunks(pcm_bytes: bytes, fmt: PCMFormat, frame_ms: int = 20) -> list[AudioChunk]:
    aligned_len = (len(pcm_bytes) // fmt.frame_size) * fmt.frame_size
    pcm_bytes = pcm_bytes[:aligned_len]
    if not pcm_bytes:
        return []
    frame_bytes = fmt.frame_bytes(frame_ms)
    chunks: list[AudioChunk] = []
    seq = 0
    for offset in range(0, len(pcm_bytes), frame_bytes):
        data = pcm_bytes[offset : offset + frame_bytes]
        chunks.append(
            AudioChunk(
                data=data,
                format=fmt,
                seq=seq,
                final=offset + frame_bytes >= len(pcm_bytes),
            )
        )
        seq += 1
    return chunks


async def post_tts_request(
    *,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_s: float,
    api_key: str,
    provider: str,
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[bytes, str]:
    """Perform streaming HTTP POST with redirects disabled, size cap, and secret-safe error mapping."""
    try:
        async with httpx.AsyncClient(
            timeout=timeout_s,
            transport=transport,
            follow_redirects=False,
        ) as client:
            async with client.stream("POST", url, headers=headers, json=payload) as resp:
                if 300 <= resp.status_code < 400:
                    raise TTSProviderError(
                        code="ssrf_blocked",
                        provider=provider,
                        status_code=resp.status_code,
                        message=f"{provider} endpoint returned disallowed HTTP redirect ({resp.status_code}).",
                    )
                if resp.status_code >= 400:
                    err_buf = bytearray()
                    async for chunk in resp.aiter_bytes():
                        err_buf.extend(chunk)
                        if len(err_buf) >= 2048:
                            break
                    detail = mask_secret_value(err_buf[:240].decode("utf-8", errors="replace"), api_key)
                    raise TTSProviderError(
                        code="http_error",
                        provider=provider,
                        status_code=resp.status_code,
                        message=f"{provider} returned HTTP {resp.status_code}: {detail}",
                    )
                content_length = resp.headers.get("content-length")
                if content_length:
                    try:
                        if int(content_length) > max_response_bytes:
                            raise TTSProviderError(
                                code="response_too_large",
                                provider=provider,
                                message=f"{provider} response Content-Length exceeds limit ({max_response_bytes} bytes).",
                            )
                    except ValueError:
                        pass
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_response_bytes:
                        raise TTSProviderError(
                            code="response_too_large",
                            provider=provider,
                            message=f"{provider} response exceeded maximum allowed size ({max_response_bytes} bytes).",
                        )
                return bytes(body), resp.headers.get("content-type", "")
    except TTSProviderError:
        raise
    except httpx.TimeoutException as exc:
        raise TTSProviderError(
            code="timeout",
            provider=provider,
            message=mask_secret_value(f"{provider} request timed out after {timeout_s}s.", api_key),
        ) from exc
    except httpx.RequestError as exc:
        raise TTSProviderError(
            code="unreachable",
            provider=provider,
            message=mask_secret_value(f"{provider} endpoint unreachable ({exc.__class__.__name__}).", api_key),
        ) from exc
