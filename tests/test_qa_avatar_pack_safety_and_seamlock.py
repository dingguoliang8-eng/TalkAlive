"""Pure-logic boundary tests for skills/avatar-pack (_http_safety.py SSRF/streaming and seamlock.py)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image
from yarl import URL

import runtime

REPO_ROOT = Path(runtime.__file__).resolve().parent.parent
AVATAR_PACK_DIR = str(REPO_ROOT / "skills" / "avatar-pack")
if AVATAR_PACK_DIR not in sys.path:
    sys.path.insert(0, AVATAR_PACK_DIR)

from avatar_pack.errors import InputError, RuntimeFailure  # noqa: E402
from avatar_pack.providers._http_safety import (  # noqa: E402
    PublicResolver,
    _is_trusted_host,
    download_public_file,
    encode_rgb_bytes,
    is_public_ip,
    sanitize_error_text,
    validate_download_target,
)
from avatar_pack.seamlock import cosine_weights, seamlock_frames  # noqa: E402


def test_http_safety_redaction_url_validation_and_trusted_suffix_boundaries() -> None:
    # 1. Secret redaction strips Bearer, AIza, sk-, and query params
    leaked = (
        "Failed auth Bearer eyJhbGciOiJIUzI1NiJ9.secret "
        "AIzaSyD1234567890abcdef1234 sk-proj1234567890abcdef "
        "https://api.example.com/v1?api_key=TOPSECRET&token=TOK123"
    )
    cleaned = sanitize_error_text(leaked, max_len=400)
    for secret in ("eyJhbGciOiJIUzI1NiJ9", "AIzaSyD1234567890", "sk-proj1234567890", "TOPSECRET", "TOK123"):
        assert secret not in cleaned
    assert "[REDACTED]" in cleaned

    # 2. Strict public IP checks including IPv4-mapped IPv6
    assert is_public_ip("93.184.216.34") is True
    for non_pub in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "::1", "::ffff:127.0.0.1", "224.0.0.1"):
        assert is_public_ip(non_pub) is False

    # 3. validate_download_target enforces HTTPS port 443, no creds, no control/backslash, no private IP, strips fragment
    valid = validate_download_target("https://cdn.example.com/file.mp4?x=1#frag")
    assert str(valid) == "https://cdn.example.com/file.mp4?x=1"
    for bad_url in (
        "http://cdn.example.com/file.mp4",
        "https://cdn.example.com:8443/file.mp4",
        "https://user:pass@cdn.example.com/file.mp4",
        "https://169.254.169.254/latest",
        "https://[::ffff:127.0.0.1]/x",
        "https://cdn.example.com\\evil",
        "https://cdn.example.com/file\nheader",
        "https://evil%25host/file",
    ):
        with pytest.raises(RuntimeFailure):
            validate_download_target(bad_url)

    # 4. Trusted suffix enforces exact domain boundary and rejects literal IPs
    assert _is_trusted_host("oss.aliyuncs.com", ("aliyuncs.com",)) is True
    assert _is_trusted_host("aliyuncs.com.", ("aliyuncs.com",)) is True
    assert _is_trusted_host("evil-aliyuncs.com", ("aliyuncs.com",)) is False
    assert _is_trusted_host("198.18.0.1", ("198.18.0.1",)) is False


@pytest.mark.asyncio
async def test_public_resolver_blocks_private_dns_and_allows_trusted_suffix_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolver = PublicResolver(trusted_suffixes=("aliyuncs.com",))

    async def _fake_resolve(self, host: str, port: int = 0, family: int = 0):
        return [{"hostname": host, "host": "198.18.0.55", "port": port, "family": family, "proto": 0, "flags": 0}]

    monkeypatch.setattr(PublicResolver.__mro__[1], "resolve", _fake_resolve)

    # Trusted provider domain allowed even under TUN Fake-IP
    ok = await resolver.resolve("dashscope.aliyuncs.com", 443)
    assert ok[0]["host"] == "198.18.0.55"

    # Spoofed/untrusted host resolving to Fake-IP / private IP rejected fail-closed
    with pytest.raises(OSError, match="non-public"):
        await resolver.resolve("evil-aliyuncs.com", 443)
    with pytest.raises(OSError, match="non-public"):
        await resolver.resolve("attacker.example.com", 443)


@pytest.mark.asyncio
async def test_download_public_file_enforces_streaming_max_bytes_and_cleans_partial(tmp_path: Path) -> None:
    class _FakeContent:
        def __init__(self, chunks: list[bytes]) -> None:
            self._chunks = chunks

        async def iter_chunked(self, _n: int):
            for c in self._chunks:
                yield c

    class _FakeResp:
        def __init__(self, *, status: int = 200, chunks: list[bytes], content_length: int | None = None) -> None:
            self.status = status
            self.content = _FakeContent(chunks)
            self.content_length = content_length

        async def text(self, errors: str = "replace") -> str:
            return "Bearer secret-upstream-token error"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

    class _FakeSession:
        def __init__(self, resp: _FakeResp) -> None:
            self._resp = resp

        def get(self, *_a, **_kw):
            return self._resp

    deadline = asyncio.get_running_loop().time() + 10.0

    # 1. Streaming payload exceeds max_bytes without Content-Length header -> aborted & zero .part files left
    out_over = tmp_path / "over.bin"
    with pytest.raises(RuntimeFailure, match="exceeds the 10 byte limit"):
        await download_public_file(
            _FakeSession(_FakeResp(chunks=[b"123456", b"78901"], content_length=None)),  # type: ignore[arg-type]
            URL("https://cdn.example.com/big.bin"),
            out_over,
            deadline=deadline,
            max_bytes=10,
        )
    assert not out_over.exists()
    assert list(tmp_path.glob("*.part")) == []

    # 2. Empty 200 body rejected
    out_empty = tmp_path / "empty.bin"
    with pytest.raises(RuntimeFailure, match="empty file"):
        await download_public_file(
            _FakeSession(_FakeResp(chunks=[])),  # type: ignore[arg-type]
            URL("https://cdn.example.com/empty.bin"),
            out_empty,
            deadline=deadline,
        )
    assert not out_empty.exists()

    # 3. Non-200 response redacts Bearer token in error message
    with pytest.raises(RuntimeFailure) as exc_403:
        await download_public_file(
            _FakeSession(_FakeResp(status=403, chunks=[])),  # type: ignore[arg-type]
            URL("https://cdn.example.com/denied.bin"),
            tmp_path / "denied.bin",
            deadline=deadline,
        )
    assert "secret-upstream-token" not in str(exc_403.value)
    assert "[REDACTED]" in str(exc_403.value)


def test_encode_rgb_bytes_strips_alpha_and_jpeg_fallback_and_seamlock_guards(tmp_path: Path) -> None:
    # 1. RGBA transparent PNG -> white RGB PNG, and small max_bytes forces JPEG fallback
    rgba_path = tmp_path / "rgba.png"
    img = Image.new("RGBA", (64, 64), (255, 0, 0, 0))
    img.putpixel((32, 32), (0, 128, 255, 255))
    img.save(rgba_path, format="PNG")

    mime_png, raw_png = encode_rgb_bytes(rgba_path, max_bytes=1024 * 1024)
    assert mime_png == "image/png"
    assert raw_png[:8] == b"\x89PNG\r\n\x1a\n"

    mime_jpg, raw_jpg = encode_rgb_bytes(rgba_path, max_bytes=10)
    assert mime_jpg == "image/jpeg"
    assert raw_jpg[:3] == b"\xff\xd8\xff"

    # 2. seamlock_frames empty input raises InputError
    anchor = np.zeros((32, 32, 3), dtype=np.uint8)
    anchor[8:24, 8:24] = [100, 120, 140]  # foreground block on pure-black backdrop (>50% black)
    with pytest.raises(InputError):
        seamlock_frames([], anchor)

    assert len(cosine_weights(0)) == 0
    assert float(cosine_weights(1)[0]) == pytest.approx(1.0)

    # 3. Pure-black backdrop protection + motion-gated anti-ghosting + exact endpoint lock
    frames: list[np.ndarray] = []
    for _ in range(10):
        f = anchor.copy()
        # Foreground shifted brighter (+20) to trigger endpoint color alignment
        f[8:24, 8:24] = [120, 140, 160]
        # Unreturned moving limb pixel patch (diff >> 28) at [2:6, 2:6]
        f[2:6, 2:6] = [220, 220, 220]
        frames.append(f)

    # Pass differently sized anchor to verify automatic resize
    anchor_small = np.zeros((16, 16, 3), dtype=np.uint8)
    anchor_small[4:12, 4:12] = [100, 120, 140]
    locked = seamlock_frames(frames, anchor_small, blend_frames=3)
    assert len(locked) == 10
    assert np.array_equal(locked[0], locked[-1])
    # Pure-black corner [0, 0] in interior blended frame [1] must NOT be brightness-lifted
    assert locked[1][0, 0].tolist() == [0, 0, 0]
    # High-diff moving patch at frame [1] is motion-gated (alpha damped -> stays close to 220, not ghosted to 110)
    assert float(locked[1][3, 3].mean()) > 190.0
