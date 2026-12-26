"""Comprehensive Stage 2 tests for 8 xiaozhi-parity heterogeneous protocols & multi-secret store."""

from __future__ import annotations

import gzip
import json
import sqlite3
import ssl
import struct
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from runtime.config import TalkAliveConfig
from runtime.contracts import AudioChunk, PCMFormat
from runtime.providers.asr.dashscope_paraformer_ws import DashScopeParaformerWSProvider
from runtime.providers.asr.doubao_stream_asr import (
    MSG_FULL_SERVER_RESPONSE,
    MSG_ERROR_RESPONSE,
    DoubaoStreamASRProvider,
    decode_doubao_asr_response,
    encode_doubao_asr_audio,
    encode_doubao_asr_full_request,
)
from runtime.providers.asr.funasr_server import FunASRServerProvider
from runtime.providers.base import ConfigField, URLValidationError, validate_ws_url
from runtime.providers.factory import InMemorySecretStore, resolve_field_secret
from runtime.providers.llm.anthropic_messages import AnthropicMessagesLLM
from runtime.providers.llm.dify import DifyLLMProvider
from runtime.providers.tts.dashscope_cosyvoice_ws import DashScopeCosyVoiceWSProvider
from runtime.providers.tts.doubao_stream_tts import (
    EVT_SESSION_FAILED,
    EVT_SESSION_FINISHED,
    EVT_TTS_RESPONSE,
    MSG_AUDIO_ONLY_SERVER,
    MSG_ERROR_RESPONSE as TTS_ERR,
    DoubaoStreamTTSProvider,
    decode_doubao_tts_frame,
    encode_doubao_tts_frame,
)
from runtime.providers.tts.minimax_http_tts import MiniMaxHTTPTTSProvider
from runtime.server import create_app


class _FakeWS:
    def __init__(self, incoming: list[bytes | str] | None = None) -> None:
        self.sent: list[bytes | str] = []
        self._incoming = list(incoming or [])
        self.closed = False

    async def send(self, data: bytes | str) -> None:
        self.sent.append(data)

    async def recv(self) -> bytes | str:
        if not self._incoming:
            raise TimeoutError("no more messages")
        return self._incoming.pop(0)

    async def close(self) -> None:
        self.closed = True


def _make_doubao_tts_server_audio(pcm: bytes, sid: str = "s1") -> bytes:
    hdr = bytes([0x11, (MSG_AUDIO_ONLY_SERVER << 4) | 0x4, 0x00, 0x00])
    sid_b = sid.encode("utf-8")
    return hdr + struct.pack(">iI", EVT_TTS_RESPONSE, len(sid_b)) + sid_b + struct.pack(">I", len(pcm)) + pcm


def _make_doubao_tts_server_event(event: int, payload: dict[str, Any] | None = None, sid: str = "s1") -> bytes:
    hdr = bytes([0x11, (0x9 << 4) | 0x4, 0x10, 0x00])
    sid_b = sid.encode("utf-8")
    body = json.dumps(payload or {}).encode("utf-8")
    return hdr + struct.pack(">iI", event, len(sid_b)) + sid_b + struct.pack(">I", len(body)) + body


def _make_doubao_asr_server_result(text: str, *, is_final: bool = True) -> bytes:
    flags = 0x2 if is_final else 0x0
    hdr = bytes([0x11, (MSG_FULL_SERVER_RESPONSE << 4) | flags, (0x1 << 4) | 0x1, 0x00])
    body = gzip.compress(json.dumps({"result": {"text": text}}, ensure_ascii=False).encode("utf-8"))
    return hdr + struct.pack(">I", len(body)) + body


def _make_doubao_asr_server_error(code: int, message: str) -> bytes:
    hdr = bytes([0x11, (MSG_ERROR_RESPONSE << 4), 0x00, 0x00])
    msg_b = message.encode("utf-8")
    return hdr + struct.pack(">iI", code, len(msg_b)) + msg_b


def test_validate_ws_url_ssrf_and_advanced_field() -> None:
    assert validate_ws_url("wss://93.184.216.34/ws") == "wss://93.184.216.34/ws"
    with pytest.raises(URLValidationError):
        validate_ws_url("https://93.184.216.34/ws")
    with pytest.raises(URLValidationError):
        validate_ws_url("ws://169.254.169.254/latest")
    with pytest.raises(URLValidationError):
        validate_ws_url("ws://127.0.0.1:10096/")
    assert validate_ws_url("ws://127.0.0.1:10096/", allow_private_hosts=True) == "ws://127.0.0.1:10096/"
    with pytest.raises(URLValidationError):
        validate_ws_url("wss://user:pass@93.184.216.34/ws")

    f = ConfigField(key="pitch", label="Pitch", advanced=True)
    assert f.to_dict()["advanced"] is True


def test_multi_field_secret_store_and_sqlite_zero_persistence(tmp_path: Path) -> None:
    store = InMemorySecretStore()
    store.set_field("mc1", "access_token", "tok_secret_123456")
    store.set_field("mc1", "api_secret", "sec_secret_654321")
    assert store.get_field("mc1", "access_token") == "tok_secret_123456"
    assert store.get_field("mc1", "api_secret") == "sec_secret_654321"
    val, src = resolve_field_secret({"id": "mc1"}, "access_token", store)
    assert (val, src) == ("tok_secret_123456", "memory")
    store.delete_config("mc1")
    assert store.list_fields("mc1") == {}

    db_path = tmp_path / "studio.db"
    cfg = TalkAliveConfig()
    cfg.admin.db_path = str(db_path)
    app = create_app(cfg)
    secret_val = "doubao_live_token_NEVER_PERSIST"
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "tts",
                "provider_id": "doubao_stream_tts",
                "name": "豆包测试",
                "mode": "cloud",
                "params": {
                    "ws_url": "wss://93.184.216.34/api/v3/tts/bidirection",
                    "appid": "app123",
                    "access_token": secret_val,
                    "resource_id": "volc.service_type.10029",
                    "speaker": "zh_female_wanwanxiaohe_moon_bigtts",
                },
            },
        )
        assert resp.status_code == 201, resp.text
        created = resp.json()["model_config"]
        assert created["has_secret"] is True
        assert created["secret_source"] == "memory"
        assert "access_token" not in created["params"]
        assert secret_val not in json.dumps(created)

        # Verify SQLite file literally does not contain the secret string
        conn = sqlite3.connect(str(db_path))
        rows = conn.execute("SELECT params_json FROM model_configs").fetchall()
        conn.close()
        assert all(secret_val not in (r[0] or "") for r in rows)
        assert app.state.runtime.secret_store.get_field(created["id"], "access_token") == secret_val

        # Delete cleans up field secrets too
        d = client.delete(f"/api/v1/admin/model-configs/{created['id']}")
        assert d.status_code == 200
        assert app.state.runtime.secret_store.list_fields(created["id"]) == {}


@pytest.mark.asyncio
async def test_doubao_stream_tts_frames_probe_and_error() -> None:
    pcm = b"\x01\x00" * 320
    ws_ok = _FakeWS(
        [
            _make_doubao_tts_server_audio(pcm),
            _make_doubao_tts_server_event(EVT_SESSION_FINISHED),
        ]
    )
    captured_headers: dict[str, Any] = {}

    async def _connect(url: str, additional_headers: dict[str, str] | None = None):
        captured_headers.update(additional_headers or {})
        return ws_ok

    p = DoubaoStreamTTSProvider(
        ws_url="wss://93.184.216.34/api/v3/tts/bidirection",
        appid="my_app",
        access_token="my_tok",
        resource_id="seed-tts-2.0",
        ws_connect=_connect,
    )
    probe = await p.probe()
    assert probe.ok is True
    assert captured_headers["X-Api-App-Key"] == "my_app"
    assert captured_headers["X-Api-Resource-Id"] == "seed-tts-2.0"
    assert ws_ok.sent == []  # probe MUST NOT send billing text

    ws_synth = _FakeWS(
        [
            _make_doubao_tts_server_audio(pcm),
            _make_doubao_tts_server_event(EVT_SESSION_FINISHED),
        ]
    )

    async def _connect2(*_a: Any, **_kw: Any):
        return ws_synth

    p2 = DoubaoStreamTTSProvider(
        ws_url="wss://93.184.216.34/api/v3/tts/bidirection",
        appid="my_app",
        access_token="my_tok",
        ws_connect=_connect2,
    )
    chunks = [c async for c in p2.synthesize("你好")]
    assert len(chunks) == 1
    assert chunks[0].data == pcm
    assert ws_synth.closed is True

    # Failed frame raises error
    err_frame = bytes([0x11, (TTS_ERR << 4), 0x00, 0x00]) + struct.pack(">iI", 401, 3) + b"bad"
    assert decode_doubao_tts_frame(err_frame)["type"] == "error"
    assert len(encode_doubao_tts_frame(1, {"k": "v"})) > 12

    ws_fail = _FakeWS([_make_doubao_tts_server_event(EVT_SESSION_FAILED, {"msg": "boom"})])

    async def _connect_fail(*_a: Any, **_kw: Any):
        return ws_fail

    p3 = DoubaoStreamTTSProvider(
        ws_url="wss://93.184.216.34/api/v3/tts/bidirection",
        appid="a",
        access_token="b",
        ws_connect=_connect_fail,
    )
    with pytest.raises(RuntimeError, match="failed"):
        _ = [c async for c in p3.synthesize("hi")]


@pytest.mark.asyncio
async def test_dashscope_cosyvoice_ws_and_paraformer_ws() -> None:
    pcm = b"\x02\x00" * 320
    ws_tts = _FakeWS([pcm, json.dumps({"header": {"event": "task-finished"}})])

    async def _conn_tts(*_a: Any, **_kw: Any):
        return ws_tts

    tts = DashScopeCosyVoiceWSProvider(
        ws_url="wss://93.184.216.34/api-ws/v1/inference/",
        api_key="ds_key",
        ws_connect=_conn_tts,
    )
    assert (await tts.probe()).ok is True
    assert ws_tts.sent == []
    chunks = [c async for c in tts.synthesize("你好百炼")]
    assert len(chunks) == 1 and chunks[0].data == pcm
    assert ws_tts.closed is True

    ws_asr = _FakeWS(
        [
            json.dumps({"header": {"event": "result-generated"}, "payload": {"output": {"sentence": {"text": "你好", "sentence_end": False}}}}),
            json.dumps({"header": {"event": "result-generated"}, "payload": {"output": {"sentence": {"text": "你好世界", "sentence_end": True}}}}),
            json.dumps({"header": {"event": "task-finished"}}),
        ]
    )

    async def _conn_asr(*_a: Any, **_kw: Any):
        return ws_asr

    asr = DashScopeParaformerWSProvider(
        ws_url="wss://93.184.216.34/api-ws/v1/inference",
        api_key="ds_key",
        ws_connect=_conn_asr,
    )

    async def _audio() -> AsyncIterator[AudioChunk]:
        yield AudioChunk(data=pcm, format=PCMFormat(), seq=0, final=True)

    results = [t async for t in asr.transcribe(_audio())]
    assert [r.text for r in results] == ["你好", "你好世界"]
    assert results[-1].is_final is True
    assert ws_asr.closed is True


@pytest.mark.asyncio
async def test_doubao_stream_asr_framing_and_error() -> None:
    req_frame = encode_doubao_asr_full_request({"user": {"uid": "u"}})
    aud_frame = encode_doubao_asr_audio(b"\x00\x00" * 160, is_last=True)
    assert len(req_frame) > 8 and len(aud_frame) > 8
    assert decode_doubao_asr_response(_make_doubao_asr_server_error(500, "err"))["type"] == "error"

    ws = _FakeWS([_make_doubao_asr_server_result("测试识别", is_final=True)])

    async def _conn(*_a: Any, **_kw: Any):
        return ws

    asr = DoubaoStreamASRProvider(
        appid="a",
        access_token="t",
        ws_url="wss://93.184.216.34/api/v3/sauc/bigmodel_async",
        ws_connect=_conn,
    )

    async def _audio() -> AsyncIterator[AudioChunk]:
        yield AudioChunk(data=b"\x01\x00" * 160, format=PCMFormat(), seq=0, final=True)

    out = [x async for x in asr.transcribe(_audio())]
    assert len(out) == 1 and out[0].text == "测试识别" and out[0].is_final is True
    assert ws.closed is True


@pytest.mark.asyncio
async def test_funasr_server_defaults_verify_ssl_true() -> None:
    p_default = FunASRServerProvider()
    assert p_default.verify_ssl is True
    assert p_default.allow_private_hosts is False
    seen_ssl: list[Any] = []

    async def _conn(url: str, **kwargs: Any):
        seen_ssl.append(kwargs.get("ssl"))
        return _FakeWS([json.dumps({"text": "自建识别"})])

    p = FunASRServerProvider(host="93.184.216.34", port=10096, is_ssl=True, ws_connect=_conn)
    assert (await p.probe()).ok is True
    assert isinstance(seen_ssl[0], ssl.SSLContext)
    assert seen_ssl[0].verify_mode == ssl.CERT_REQUIRED


@pytest.mark.asyncio
async def test_anthropic_messages_filters_thinking_block_and_omits_temp() -> None:
    seen_body: dict[str, Any] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_body.update(json.loads(request.content.decode("utf-8")))
        sse = "\n".join(
            [
                'data: {"type":"message_start","message":{"usage":{"input_tokens":100,"cache_read_input_tokens":40}}}',
                'data: {"type":"content_block_start","index":0,"content_block":{"type":"thinking"}}',
                'data: {"type":"content_block_delta","index":0,"delta":{"type":"thinking_delta","thinking":"内部推理"}}',
                'data: {"type":"content_block_stop","index":0}',
                'data: {"type":"content_block_start","index":1,"content_block":{"type":"text"}}',
                'data: {"type":"content_block_delta","index":1,"delta":{"type":"text_delta","text":"对外回复"}}',
                'data: {"type":"content_block_stop","index":1}',
                'data: {"type":"message_delta","usage":{"output_tokens":20}}',
                "",
            ]
        )
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=sse)

    llm = AnthropicMessagesLLM(
        api_key="ant_key",
        thinking_mode="on",
        thinking_budget_tokens=1024,
        transport=httpx.MockTransport(_handler),
    )
    events = [e async for e in llm.stream([{"role": "system", "content": "SYS"}, {"role": "user", "content": "hi"}])]
    await llm.aclose()
    assert seen_body["thinking"] == {"type": "enabled", "budget_tokens": 1024}
    assert "temperature" not in seen_body
    assert "".join(e.text for e in events if e.kind == "delta") == "对外回复"
    assert "".join(e.text for e in events if e.kind == "reasoning") == "内部推理"
    done = [e for e in events if e.kind == "completed"][-1]
    assert done.usage == {"prompt_tokens": 100, "completion_tokens": 20, "cached_tokens": 40}


@pytest.mark.asyncio
async def test_dify_tracks_conversation_and_filters_message_replace() -> None:
    calls: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content.decode("utf-8")))
        sse = "\n".join(
            [
                'data: {"event":"message","conversation_id":"conv-42","answer":"你好"}',
                'data: {"event":"message_replace","conversation_id":"conv-42","answer":"你好（替换）"}',
                'data: {"event":"message","conversation_id":"conv-42","answer":"！"}',
                "",
            ]
        )
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=sse)

    llm = DifyLLMProvider(api_key="dify_k", transport=httpx.MockTransport(_handler))
    evs1 = [e async for e in llm.stream([{"role": "user", "content": "q1"}], session_id="s1")]
    assert "".join(e.text for e in evs1 if e.kind == "delta") == "你好！"
    evs2 = [e async for e in llm.stream([{"role": "user", "content": "q2"}], session_id="s1")]
    assert "".join(e.text for e in evs2 if e.kind == "delta") == "你好！"
    assert calls[1]["conversation_id"] == "conv-42"
    await llm.aclose()


@pytest.mark.asyncio
async def test_minimax_http_tts_hex_pcm_and_error_check() -> None:
    pcm = b"\x03\x00" * 320

    def _handler_ok(_request: httpx.Request) -> httpx.Response:
        sse = "\n".join(
            [
                f'data: {json.dumps({"data":{"status":1,"audio":pcm.hex()},"base_resp":{"status_code":0}})}',
                f'data: {json.dumps({"data":{"status":2,"audio":"deadbeef"},"base_resp":{"status_code":0}})}',
                "",
            ]
        )
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=sse)

    tts = MiniMaxHTTPTTSProvider(
        group_id="g1",
        api_key="k1",
        sample_rate=16000,
        transport=httpx.MockTransport(_handler_ok),
    )
    chunks = [c async for c in tts.synthesize("hi")]
    assert len(chunks) == 1 and chunks[0].data == pcm

    def _handler_err(_request: httpx.Request) -> httpx.Response:
        sse = f'data: {json.dumps({"base_resp":{"status_code":1004,"status_msg":"auth failed"}})}\n'
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=sse)

    tts_err = MiniMaxHTTPTTSProvider(
        group_id="g1",
        api_key="bad",
        transport=httpx.MockTransport(_handler_err),
    )
    with pytest.raises(RuntimeError, match="1004"):
        _ = [c async for c in tts_err.synthesize("hi")]
