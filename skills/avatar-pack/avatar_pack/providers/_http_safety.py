from __future__ import annotations

import asyncio
import base64
import io
import ipaddress
import socket
from pathlib import Path
from tempfile import NamedTemporaryFile

import aiohttp
from aiohttp.resolver import AsyncResolver
from PIL import Image
from yarl import URL

from ..errors import InputError, RuntimeFailure


DEFAULT_MAX_DATA_URI_BYTES = 7 * 1024 * 1024


def is_public_ip(address: str) -> bool:
    """Return True only for globally routable unicast IP addresses (SSRF guard)."""
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not (
        ip.is_multicast or ip.is_reserved or getattr(ip, "is_site_local", False)
    )


class PublicResolver(AsyncResolver):
    """Return only validated public DNS results to aiohttp TCPConnector."""

    async def resolve(self, host: str, port: int = 0, family: int = socket.AF_INET):
        answers = await super().resolve(host, port, family)
        if not answers or any(not is_public_ip(answer["host"]) for answer in answers):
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
) -> None:
    """Atomically download a file from a validated public HTTPS URL."""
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
                raise RuntimeFailure(f"{provider_name} download HTTP {response.status}")
            with NamedTemporaryFile(dir=out_file.parent, suffix=".part", delete=False) as partial:
                temp_path = Path(partial.name)
                async for chunk in response.content.iter_chunked(64 * 1024):
                    partial.write(chunk)
                if not partial.tell():
                    raise RuntimeFailure(f"{provider_name} download returned an empty file")
        request_timeout(deadline)
        temp_path.replace(out_file)
    except TimeoutError:
        raise
    except (aiohttp.ClientError, OSError):
        raise RuntimeFailure(f"{provider_name} download failed") from None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def encode_rgb_bytes(
    path: Path,
    *,
    max_bytes: int = DEFAULT_MAX_DATA_URI_BYTES,
    jpeg_quality: int = 95,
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
) -> str:
    """Encode a local image file as a 3-channel RGB data URI (auto-JPEG q95 over 7 MB)."""
    mime, raw = encode_rgb_bytes(path, max_bytes=max_bytes, jpeg_quality=jpeg_quality)
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{b64}"
