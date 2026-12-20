"""Zero-cash, GPU-free unit tests for F5-TTS and Qwen3-TTS voice cloning plugins."""

from __future__ import annotations

import base64
import io
import json
import wave
from pathlib import Path

import httpx
import pytest

from runtime.config import load_config
from runtime.contracts import AudioChunk, PCMFormat
from runtime.providers.bootstrap import build_registries


def _make_wav_bytes(sample_rate: int = 16000, channels: int = 1, frames: int = 640) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x10\x00" * (frames * channels))
    return buf.getvalue()


def test_bootstrap_registers_f5_and_qwen3_as_implemented_and_keeps_edge_tts_default():
    cfg = load_config()
    assert cfg.tts.provider == "edge_tts"

    regs = build_registries(cfg)
    summary = regs.summary()
    assert summary["tts"]["edge_tts"] is True
    assert summary["tts"]["f5_tts"] is True
    assert summary["tts"]["qwen3_tts"] is True

    f5 = regs.create_tts("f5_tts")
    qwen = regs.create_tts("qwen3_tts")
    assert f5 is not None
    assert qwen is not None


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "file:///etc/passwd",
        "ftp://tts.example.test/v1",
        "javascript:alert(1)",
        "http://user:pass@tts.example.test/v1",
        "http://169.254.169.254/latest/meta-data",
        "http://metadata.google.internal/computeMetadata/v1",
        "http://127.0.0.1:9880",
        "http://10.0.0.5:8080",
        "http://192.168.1.10:8080",
        "http://[::1]:8080",
        "http://localhost:9880",
        "http://localhost.:9880",
        "http://127.0.0.1.nip.io:9880",
        "http://0177.0.0.1:9880",
        "http://2130706433:9880",
        "http://0x7f000001:9880",
        "http://[::ffff:169.254.169.254]/latest/meta-data",
        "http://[::ffff:127.0.0.1]:9880",
        "https://nonexistent-talkalive-ssrf-check.invalid/v1",
    ],
)
async def test_ssrf_and_scheme_validation_blocks_dangerous_urls(bad_url: str):
    """Uses default real DNS resolution (no mock resolve_host) and fails closed."""
    from runtime.providers.tts.clone_common import TTSProviderError
    from runtime.providers.tts.f5_tts import F5TTSProvider
    from runtime.providers.tts.qwen3_tts import Qwen3TTSProvider

    for cls in (F5TTSProvider, Qwen3TTSProvider):
        provider = cls(base_url=bad_url)
        with pytest.raises(TTSProviderError) as exc_info:
            _ = [c async for c in provider.synthesize("你好", "")]
        assert exc_info.value.code in {"invalid_config", "ssrf_blocked"}


@pytest.mark.parametrize(
    "metadata_url",
    [
        "http://169.254.169.254/latest/meta-data",
        "http://[::ffff:169.254.169.254]/latest/meta-data",
        "http://metadata.google.internal/computeMetadata/v1",
    ],
)
async def test_allow_private_hosts_still_blocks_cloud_metadata_and_link_local(metadata_url: str):
    from runtime.providers.tts.clone_common import TTSProviderError
    from runtime.providers.tts.f5_tts import F5TTSProvider

    provider = F5TTSProvider(base_url=metadata_url, allow_private_hosts=True)
    with pytest.raises(TTSProviderError) as exc_info:
        _ = [c async for c in provider.synthesize("hi", "")]
    assert exc_info.value.code == "ssrf_blocked"


async def test_default_dns_resolution_blocks_hostname_resolving_to_private_or_mapped_ipv6(monkeypatch):
    import socket

    from runtime.providers.tts.clone_common import TTSProviderError, validate_endpoint_url

    # Simulate real getaddrinfo returning IPv4-mapped metadata IPv6 without passing mock resolve_host
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::ffff:169.254.169.254", 0, 0, 0))],
    )
    with pytest.raises(TTSProviderError) as exc_info:
        validate_endpoint_url("https://mapped.example.test", allow_private_hosts=True)
    assert exc_info.value.code == "ssrf_blocked"

    # Empty DNS result must fail closed
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_kw: [])
    with pytest.raises(TTSProviderError) as exc_empty:
        validate_endpoint_url("https://empty.example.test")
    assert exc_empty.value.code == "ssrf_blocked"


async def test_redirect_302_and_oversized_response_are_blocked():
    from runtime.providers.tts.clone_common import TTSProviderError, post_tts_request

    def redirect_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})

    with pytest.raises(TTSProviderError) as e_redir:
        await post_tts_request(
            url="https://tts.example.test/v1/tts",
            headers={},
            payload={},
            timeout_s=5.0,
            api_key="",
            provider="f5_tts",
            transport=httpx.MockTransport(redirect_handler),
        )
    assert e_redir.value.code == "ssrf_blocked"
    assert e_redir.value.status_code == 302

    # Oversized Content-Length rejected
    def big_cl_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 2048, headers={"content-length": "2048"})

    with pytest.raises(TTSProviderError) as e_big:
        await post_tts_request(
            url="https://tts.example.test/v1/tts",
            headers={},
            payload={},
            timeout_s=5.0,
            api_key="",
            provider="f5_tts",
            max_response_bytes=1024,
            transport=httpx.MockTransport(big_cl_handler),
        )
    assert e_big.value.code == "response_too_large"

    # Chunked stream exceeding cap without Content-Length rejected mid-stream
    class BigStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(10):
                yield b"a" * 300

    def big_stream_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=BigStream())

    with pytest.raises(TTSProviderError) as e_stream:
        await post_tts_request(
            url="https://tts.example.test/v1/tts",
            headers={},
            payload={},
            timeout_s=5.0,
            api_key="",
            provider="qwen3_tts",
            max_response_bytes=1024,
            transport=httpx.MockTransport(big_stream_handler),
        )
    assert e_stream.value.code == "response_too_large"


async def test_ffmpeg_timeout_kills_process_and_raises_structured_error(monkeypatch):
    import asyncio

    from runtime.providers.tts.clone_common import TTSProviderError, normalize_audio_to_pcm16le

    killed = False

    class HangingProc:
        returncode = None

        async def communicate(self, _data: bytes):
            await asyncio.sleep(5.0)
            return b"", b""

        def kill(self):
            nonlocal killed
            killed = True

        async def wait(self):
            return -9

    async def fake_exec(*_args, **_kwargs):
        return HangingProc()

    monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/ffmpeg")
    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_exec)

    with pytest.raises(TTSProviderError) as exc_info:
        await normalize_audio_to_pcm16le(
            b"fake-mp3-data",
            content_type="audio/mpeg",
            target_format=PCMFormat(),
            provider="f5_tts",
            ffmpeg_timeout_s=0.05,
        )
    assert exc_info.value.code == "timeout"
    assert killed is True


async def test_allowed_hosts_and_allow_private_hosts_permit_explicit_local_endpoint():
    from runtime.providers.tts.clone_common import TTSProviderError
    from runtime.providers.tts.f5_tts import F5TTSProvider

    pcm_bytes = b"\x02\x00" * 640

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        return httpx.Response(200, content=pcm_bytes, headers={"content-type": "audio/pcm"})

    # Explicitly allow-listed loopback host works
    p_allow = F5TTSProvider(
        base_url="http://127.0.0.1:9880",
        allowed_hosts=["127.0.0.1"],
        transport=httpx.MockTransport(handler),
    )
    chunks = [c async for c in p_allow.synthesize("本地测试", "")]
    assert sum(len(c.data) for c in chunks) == len(pcm_bytes)

    # allow_private_hosts=True also permits RFC1918/loopback
    p_priv = F5TTSProvider(
        base_url="http://127.0.0.1:9880",
        allow_private_hosts=True,
        transport=httpx.MockTransport(handler),
    )
    chunks2 = [c async for c in p_priv.synthesize("本地测试", "")]
    assert sum(len(c.data) for c in chunks2) == len(pcm_bytes)

    # Non-allowlisted host is rejected even if public
    p_deny = F5TTSProvider(
        base_url="https://other.example.test",
        allowed_hosts=["tts.example.test"],
        resolve_host=lambda _h: ["93.184.216.34"],
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(TTSProviderError) as exc_info:
        _ = [c async for c in p_deny.synthesize("拒绝测试", "")]
    assert exc_info.value.code == "ssrf_blocked"


async def test_dns_rebinding_to_metadata_or_private_ip_is_blocked():
    from runtime.providers.tts.clone_common import TTSProviderError, validate_endpoint_url

    with pytest.raises(TTSProviderError) as exc_info:
        validate_endpoint_url(
            "https://evil.example.test",
            resolve_host=lambda _h: ["169.254.169.254"],
        )
    assert exc_info.value.code == "ssrf_blocked"

    with pytest.raises(TTSProviderError) as exc_info2:
        validate_endpoint_url(
            "https://rebind.example.test",
            allow_private_hosts=False,
            resolve_host=lambda _h: ["10.20.30.40"],
        )
    assert exc_info2.value.code == "ssrf_blocked"


async def test_ref_audio_path_traversal_extension_and_size_guards(tmp_path: Path):
    from runtime.providers.tts.clone_common import TTSProviderError
    from runtime.providers.tts.f5_tts import F5TTSProvider

    voices_dir = tmp_path / "voices"
    voices_dir.mkdir()
    outside = tmp_path / "secret.wav"
    outside.write_bytes(_make_wav_bytes())

    good = voices_dir / "ref.wav"
    good.write_bytes(_make_wav_bytes())

    bad_ext = voices_dir / "notes.txt"
    bad_ext.write_text("not audio", encoding="utf-8")

    too_big = voices_dir / "big.wav"
    too_big.write_bytes(b"\x00" * 2048)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"\x01\x00" * 640, headers={"content-type": "audio/pcm"})

    # Traversal outside ref_audio_root blocked
    p_trav = F5TTSProvider(
        base_url="https://tts.example.test",
        ref_audio_path=str(voices_dir / ".." / "secret.wav"),
        ref_audio_root=str(voices_dir),
        resolve_host=lambda _h: ["93.184.216.34"],
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(TTSProviderError) as e1:
        _ = [c async for c in p_trav.synthesize("hi", "")]
    assert e1.value.code == "invalid_ref_audio"

    # Non-audio extension blocked
    p_ext = F5TTSProvider(
        base_url="https://tts.example.test",
        ref_audio_path=str(bad_ext),
        ref_audio_root=str(voices_dir),
        resolve_host=lambda _h: ["93.184.216.34"],
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(TTSProviderError) as e2:
        _ = [c async for c in p_ext.synthesize("hi", "")]
    assert e2.value.code == "invalid_ref_audio"

    # Oversized file blocked
    p_big = F5TTSProvider(
        base_url="https://tts.example.test",
        ref_audio_path=str(too_big),
        ref_audio_root=str(voices_dir),
        max_ref_audio_bytes=1024,
        resolve_host=lambda _h: ["93.184.216.34"],
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(TTSProviderError) as e3:
        _ = [c async for c in p_big.synthesize("hi", "")]
    assert e3.value.code == "invalid_ref_audio"

    # Valid ref audio inside root succeeds and sends base64 payload
    captured: dict = {}

    def cap_handler(request: httpx.Request) -> httpx.Response:
        captured["json"] = json.loads(request.content)
        return httpx.Response(200, content=b"\x01\x00" * 640, headers={"content-type": "audio/pcm"})

    p_ok = F5TTSProvider(
        base_url="https://tts.example.test",
        ref_audio_path=str(good),
        ref_audio_root=str(voices_dir),
        ref_text="这是参考文本",
        speaker="demo_clone",
        speed=1.1,
        resolve_host=lambda _h: ["93.184.216.34"],
        transport=httpx.MockTransport(cap_handler),
    )
    chunks = [c async for c in p_ok.synthesize("克隆测试", "")]
    assert len(chunks) == 2
    assert captured["json"]["ref_text"] == "这是参考文本"
    assert captured["json"]["speaker"] == "demo_clone"
    assert captured["json"]["speed"] == 1.1
    assert base64.b64decode(captured["json"]["ref_audio_base64"]) == good.read_bytes()


async def test_f5_tts_and_qwen3_tts_wav_and_pcm_contract_and_error_redaction(monkeypatch):
    from runtime.providers.tts.clone_common import TTSProviderError
    from runtime.providers.tts.f5_tts import F5TTSProvider
    from runtime.providers.tts.qwen3_tts import Qwen3TTSProvider

    secret = "sk-super-secret-token-99999"
    monkeypatch.setenv("TEST_CLONE_TTS_KEY", secret)

    # Stereo 24kHz WAV returned by Qwen3-TTS must normalize to 16kHz mono PCM16LE 20ms chunks
    wav_24k_stereo = _make_wav_bytes(sample_rate=24000, channels=2, frames=2400)  # 0.1s

    def qwen_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {secret}"
        assert request.url.path == "/v1/audio/speech"
        payload = json.loads(request.content)
        assert payload["input"] == "你好 Qwen3 声音克隆"
        assert payload["language"] == "zh"
        return httpx.Response(200, content=wav_24k_stereo, headers={"content-type": "audio/wav"})

    qwen = Qwen3TTSProvider(
        base_url="https://tts.example.test",
        api_key_env="TEST_CLONE_TTS_KEY",
        model="qwen3-tts-flash",
        language="zh",
        speaker="vivian",
        resolve_host=lambda _h: ["93.184.216.34"],
        transport=httpx.MockTransport(qwen_handler),
    )
    chunks = [c async for c in qwen.synthesize("你好 Qwen3 声音克隆", "")]
    assert len(chunks) > 0
    assert all(isinstance(c, AudioChunk) for c in chunks)
    assert all(c.format == PCMFormat(sample_rate=16000, channels=1, sample_width=2) for c in chunks)
    assert chunks[-1].final is True
    # 0.1s @ 16kHz mono PCM16LE = 1600 samples = 3200 bytes (5 * 640B)
    total_bytes = sum(len(c.data) for c in chunks)
    assert 3100 <= total_bytes <= 3300

    # Timeout -> structured TTSProviderError(code="timeout")
    def timeout_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    p_to = F5TTSProvider(
        base_url="https://tts.example.test",
        api_key_env="TEST_CLONE_TTS_KEY",
        resolve_host=lambda _h: ["93.184.216.34"],
        transport=httpx.MockTransport(timeout_handler),
    )
    with pytest.raises(TTSProviderError) as eto:
        _ = [c async for c in p_to.synthesize("hello", "")]
    assert eto.value.code == "timeout"
    assert secret not in str(eto.value)

    # HTTP 500 echoing secret -> structured error MUST scrub secret value
    def err500_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text=f"Upstream rejected token {secret}")

    p_err = Qwen3TTSProvider(
        base_url="https://tts.example.test",
        api_key_env="TEST_CLONE_TTS_KEY",
        resolve_host=lambda _h: ["93.184.216.34"],
        transport=httpx.MockTransport(err500_handler),
    )
    with pytest.raises(TTSProviderError) as e500:
        _ = [c async for c in p_err.synthesize("hello", "")]
    assert e500.value.code == "http_error"
    assert e500.value.status_code == 502
    assert secret not in str(e500.value)
    assert secret not in json.dumps(e500.value.to_dict())

    # Invalid speed parameter rejected cleanly
    p_bad_speed = F5TTSProvider(
        base_url="https://tts.example.test",
        speed=5.0,
        resolve_host=lambda _h: ["93.184.216.34"],
    )
    with pytest.raises(TTSProviderError) as espeed:
        _ = [c async for c in p_bad_speed.synthesize("hello", "")]
    assert espeed.value.code == "invalid_config"


def test_config_and_bootstrap_parse_f5_and_qwen3_env_overrides(monkeypatch):
    monkeypatch.setenv("F5_TTS_BASE_URL", "http://127.0.0.1:9880")
    monkeypatch.setenv("F5_TTS_SPEAKER", "host_f5")
    monkeypatch.setenv("F5_TTS_ALLOW_PRIVATE_HOSTS", "true")
    monkeypatch.setenv("QWEN3_TTS_BASE_URL", "https://qwen-tts.example.test")
    monkeypatch.setenv("QWEN3_TTS_MODEL", "qwen3-tts-vc")
    monkeypatch.setenv("QWEN3_TTS_SPEAKER", "host_qwen")

    cfg = load_config()
    assert cfg.tts.provider == "edge_tts"  # default unchanged
    assert cfg.tts.f5_tts.base_url == "http://127.0.0.1:9880"
    assert cfg.tts.f5_tts.speaker == "host_f5"
    assert cfg.tts.f5_tts.allow_private_hosts is True
    assert cfg.tts.qwen3_tts.base_url == "https://qwen-tts.example.test"
    assert cfg.tts.qwen3_tts.model == "qwen3-tts-vc"
    assert cfg.tts.qwen3_tts.speaker == "host_qwen"

    regs = build_registries(cfg)
    f5 = regs.create_tts("f5_tts")
    qwen = regs.create_tts("qwen3_tts")
    assert f5.base_url == "http://127.0.0.1:9880"
    assert f5.allow_private_hosts is True
    assert qwen.base_url == "https://qwen-tts.example.test"
    assert qwen.model == "qwen3-tts-vc"
