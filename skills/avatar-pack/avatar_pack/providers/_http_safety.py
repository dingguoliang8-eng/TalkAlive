from __future__ import annotations

import asyncio
import base64
import io
import ipaddress
import json
import re
import socket
from pathlib import Path
from tempfile import NamedTemporaryFile

import aiohttp
from aiohttp.resolver import AsyncResolver
from PIL import Image, ImageOps
from yarl import URL

from ..errors import InputError, RuntimeFailure


DEFAULT_MAX_DATA_URI_BYTES = 7 * 1024 * 1024

_SECRET_REDACTION_PATTERNS = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),
    re.compile(r"AIza[0-9A-Za-z_-]{16,}"),
    re.compile(r"sk-[0-9A-Za-z_-]{16,}"),
    re.compile(r"([?&](?:key|api_key|token|access_token)=)[^&\s]+", re.IGNORECASE),
)


def sanitize_error_text(text: str, *, max_len: int = 240) -> str:
    """Strip credentials/keys from upstream error text before surfacing to users."""
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    for pat in _SECRET_REDACTION_PATTERNS:
        if pat.groups:
            cleaned = pat.sub(r"\1[REDACTED]", cleaned)
        else:
            cleaned = pat.sub("[REDACTED]", cleaned)
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


def format_http_error(provider_name: str, operation: str, status: int, body_text: str = "") -> str:
    """Build a sanitized, actionable upstream HTTP error summary."""
    code: str | None = None
    msg: str | None = None
    raw = (body_text or "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict):
                code = str(err.get("status") or err.get("code") or "").strip() or None
                msg = str(err.get("message") or "").strip() or None
            if not code and parsed.get("code") is not None:
                code = str(parsed.get("code")).strip() or None
            if not msg and parsed.get("message"):
                msg = str(parsed.get("message")).strip() or None
        if not msg and not code:
            msg = raw
    parts = [f"{provider_name} {operation} HTTP {status}"]
    if code:
        parts.append(f"({sanitize_error_text(code, max_len=64)})")
    if msg:
        parts.append(f": {sanitize_error_text(msg, max_len=240)}")
    return "".join(parts[:1]) + (" " + parts[1] if len(parts) > 1 and parts[1].startswith("(") else "") + (
        parts[-1] if parts[-1].startswith(": ") else ""
    )


def format_client_error(provider_name: str, operation: str, exc: BaseException) -> str:
    """Build a sanitized network/JSON client error summary without swallowing root cause."""
    detail = sanitize_error_text(str(exc), max_len=200)
    exc_name = type(exc).__name__
    if detail:
        return f"{provider_name} {operation} failed ({exc_name}: {detail})"
    return f"{provider_name} {operation} failed ({exc_name})"


def is_public_ip(address: str) -> bool:
    """Return True only for globally routable unicast IP addresses (strict SSRF guard)."""
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not (
        ip.is_multicast or ip.is_reserved or getattr(ip, "is_site_local", False)
    )


def _is_trusted_host(host: str, suffixes: tuple[str, ...]) -> bool:
    """Strict domain-boundary suffix match; never matches literal IPs or spoofed prefixes."""
    if not suffixes:
        return False
    cleaned = str(host or "").strip().rstrip(".").lower()
    if not cleaned:
        return False
    try:
        ipaddress.ip_address(cleaned)
    except ValueError:
        pass
    else:
        return False
    for raw_suffix in suffixes:
        suffix = str(raw_suffix or "").strip().lstrip(".").rstrip(".").lower()
        if suffix and (cleaned == suffix or cleaned.endswith("." + suffix)):
            return True
    return False


class PublicResolver(AsyncResolver):
    """Return only validated DNS results to aiohttp TCPConnector.

    When ``trusted_suffixes`` is provided, hosts strictly matching an official provider
    domain boundary (e.g. ``*.aliyuncs.com``) are permitted to resolve to transparent
    TUN proxy Fake-IP addresses (such as ``172.19.x.x`` / ``198.18.x.x`` / ``10.x.x.x``),
    relying on HTTPS SNI + CA verification + ``allow_redirects=False`` + no-literal-IP rules.
    All non-whitelisted hosts strictly enforce ``is_public_ip()``.
    """

    def __init__(self, *args, trusted_suffixes: tuple[str, ...] = (), **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.trusted_suffixes = tuple(trusted_suffixes)

    async def resolve(self, host: str, port: int = 0, family: int = socket.AF_INET):
        answers = await super().resolve(host, port, family)
        if not answers:
            raise OSError("non-public destination")
        if _is_trusted_host(host, self.trusted_suffixes):
            return answers
        if any(not is_public_ip(answer["host"]) for answer in answers):
            raise OSError("non-public destination")
        return answers


def validate_download_target(raw: str, *, provider_name: str = "provider") -> URL:
    """Validate that a remote download URL is a strict public HTTPS port-443 destination."""
    try:
        url = URL(raw, encoded=True)
        host = url.raw_host
        if (
            any(ord(char) <= 32 or ord(char) == 127 for char in raw)
            or "\\" in raw
            or url.scheme != "https"
            or not host
            or url.raw_user is not None
            or url.raw_password is not None
            or url.port != 443
            or "%" in host
        ):
            raise ValueError
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            if not is_public_ip(host):
                raise ValueError
    except ValueError:
        raise RuntimeFailure(
            f"{provider_name} download requires a public HTTPS destination"
        ) from None
    return url.with_fragment(None)


def request_timeout(deadline: float) -> aiohttp.ClientTimeout:
    remaining = deadline - asyncio.get_running_loop().time()
    if remaining <= 0:
        raise TimeoutError
    return aiohttp.ClientTimeout(total=remaining, ceil_threshold=float("inf"))


async def download_public_file(
    session: aiohttp.ClientSession,
    target: URL,
    out_file: Path,
    *,
    deadline: float,
    provider_name: str = "provider",
    headers: dict[str, str] | None = None,
    max_bytes: int | None = None,
) -> None:
    """Atomically download a file from a validated public HTTPS URL.

    With ``max_bytes`` the body is counted while streaming and the download is aborted (partial
    file removed) as soon as the limit is exceeded, instead of landing the whole payload first.
    """
    out_file.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        async with session.get(
            target,
            headers=headers,
            allow_redirects=False,
            timeout=request_timeout(deadline),
        ) as response:
            if response.status != 200:
                body = await response.text(errors="replace")
                raise RuntimeFailure(
                    format_http_error(provider_name, "download", response.status, body)
                )
            if max_bytes is not None and (response.content_length or 0) > max_bytes:
                raise RuntimeFailure(f"{provider_name} download exceeds the {max_bytes} byte limit")
            received = 0
            with NamedTemporaryFile(dir=out_file.parent, suffix=".part", delete=False) as partial:
                temp_path = Path(partial.name)
                async for chunk in response.content.iter_chunked(64 * 1024):
                    received += len(chunk)
                    if max_bytes is not None and received > max_bytes:
                        raise RuntimeFailure(f"{provider_name} download exceeds the {max_bytes} byte limit")
                    partial.write(chunk)
                if not partial.tell():
                    raise RuntimeFailure(f"{provider_name} download returned an empty file")
        request_timeout(deadline)
        temp_path.replace(out_file)
    except TimeoutError:
        raise
    except (aiohttp.ClientError, OSError) as exc:
        raise RuntimeFailure(format_client_error(provider_name, "download", exc)) from None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def encode_rgb_bytes(
    path: Path,
    *,
    max_bytes: int = DEFAULT_MAX_DATA_URI_BYTES,
    jpeg_quality: int = 95,
    orient: bool = False,
) -> tuple[str, bytes]:
    """Load an image in memory, strip any Alpha channel to 3-channel RGB, and encode.

    Encodes as PNG by default; if the encoded PNG exceeds ``max_bytes`` (default 7 MB),
    automatically falls back to high-quality JPEG (q95) to keep inline payloads compact
    without requiring temporary OSS/GCS object storage.
    """
    src = Path(path)
    if not src.is_file():
        raise InputError(f"image file not found: {src}")
    try:
        with Image.open(src) as img:
            if orient:
                img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                rgba = img.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[3])
                rgb = bg
            else:
                rgb = img.convert("RGB")
            png_buf = io.BytesIO()
            rgb.save(png_buf, format="PNG")
            png_bytes = png_buf.getvalue()
            if len(png_bytes) <= max_bytes:
                return "image/png", png_bytes
            jpg_buf = io.BytesIO()
            rgb.save(jpg_buf, format="JPEG", quality=jpeg_quality, optimize=True)
            return "image/jpeg", jpg_buf.getvalue()
    except InputError:
        raise
    except Exception as exc:
        raise InputError(f"cannot read image {src} as RGB: {exc}") from exc


def encode_rgb_data_uri(
    path: Path,
    *,
    max_bytes: int = DEFAULT_MAX_DATA_URI_BYTES,
    jpeg_quality: int = 95,
    orient: bool = False,
) -> str:
    """Encode a local image file as a 3-channel RGB data URI (auto-JPEG q95 over 7 MB)."""
    mime, raw = encode_rgb_bytes(path, max_bytes=max_bytes, jpeg_quality=jpeg_quality, orient=orient)
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{b64}"
