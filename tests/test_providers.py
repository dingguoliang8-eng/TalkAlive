"""Tests for all 6 pluggable provider slots (hot-swap, off switches, and protocol behavior)."""

from __future__ import annotations

import asyncio
import json
import struct
from pathlib import Path

import httpx
import pytest

from runtime.config import load_config
from runtime.contracts import AudioChunk, PCMFormat, ToolSchema
from runtime.providers.asr.off import OffASRProvider
from runtime.providers.asr.openai_whisper import OpenAIWhisperASR
from runtime.providers.asr.sensevoice_local import SenseVoiceLocalASR
from runtime.providers.bootstrap import build_registries
from runtime.providers.knowledge.local_docs import LocalDocsKnowledge
from runtime.providers.knowledge.off import OffKnowledgeProvider
from runtime.providers.lipsync.livetalking import LiveTalkingLipSyncProvider, pack_pcm_v1_frame
from runtime.providers.lipsync.mock import MockLipSyncProvider
from runtime.providers.llm.base import LLMInterrupted
from runtime.providers.llm.openai_compat import OpenAICompatLLM
from runtime.providers.tools.base import ToolRegistry
from runtime.providers.tools.builtins import register_builtin_tools
from runtime.providers.tts.off import OffTTSProvider
from runtime.providers.tts.openai_tts import OpenAITTSProvider

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_bootstrap_registers_all_6_slots_and_placeholders():
    cfg = load_config()
    regs = build_registries(cfg)
    summary = regs.summary()

    assert summary["asr"] == {
        "off": True,
        "openai_whisper": True,
        "sensevoice_local": True,
        "doubao_stream_asr": True,
        "dashscope_paraformer_ws": True,
        "funasr_server": True,
    }
    assert summary["llm"] == {
        "openai_compat": True,
        "anthropic_messages": True,
        "dify": True,
    }
    assert summary["tts"] == {
        "off": True,
        "edge_tts": True,
        "kokoro_local": True,
        "openai_tts": True,
        "f5_tts": True,
        "qwen3_tts": True,
        "doubao_stream_tts": True,
        "dashscope_cosyvoice_ws": True,
        "minimax_http_tts": True,
    }
    assert summary["lipsync"] == {"mock": True, "livetalking": True}
    assert summary["knowledge"] == {"off": True, "local_docs": True, "ragflow": True}
    assert summary["tools"] == {"off": True, "default": True}

    assert regs.create_tts("f5_tts") is not None
    assert regs.create_tts("qwen3_tts") is not None


async def _single_chunk_stream():
    yield AudioChunk(data=b"\x00\x00" * 320, format=PCMFormat(), seq=0, final=True)


async def test_asr_off_and_http_providers():
    off = OffASRProvider()
    results = [t async for t in off.transcribe(_single_chunk_stream())]
    assert results == []

    def whisper_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/audio/transcriptions")
        return httpx.Response(200, json={"text": "你好 TalkAlive"})

    whisper = OpenAIWhisperASR(
        base_url="https://api.example.test/v1",
        api_key="test-key",
        transport=httpx.MockTransport(whisper_handler),
    )
    tr_list = [t async for t in whisper.transcribe(_single_chunk_stream())]
    assert len(tr_list) == 1
    assert tr_list[0].text == "你好 TalkAlive"
    assert tr_list[0].is_final is True

    def sv_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/api/v1/asr")
        return httpx.Response(200, json={"result": [{"text": "本地语音识别成功"}]})

    sv = SenseVoiceLocalASR(
        url="http://127.0.0.1:50000/api/v1/asr",
        transport=httpx.MockTransport(sv_handler),
    )
    sv_list = [t async for t in sv.transcribe(_single_chunk_stream())]
    assert len(sv_list) == 1
    assert sv_list[0].text == "本地语音识别成功"


async def test_llm_openai_compat_streams_text_and_tool_calls():
    sse_lines = [
        'data: {"choices":[{"delta":{"content":"[emo:welcome] 你好"}}]}',
        'data: {"choices":[{"delta":{"content":"！"}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"get_current_time","arguments":"{\\"tz\\":"}}]}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"UTC\\"}"}}]}}]}',
        'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}',
        "data: [DONE]",
    ]
    body = ("\n\n".join(sse_lines) + "\n\n").encode("utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        payload = json.loads(request.content)
        assert payload["stream"] is True
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    llm = OpenAICompatLLM(
        base_url="http://localhost:11434/v1",
        api_key="",
        model="qwen2.5:7b",
        transport=httpx.MockTransport(handler),
    )
    events = [
        ev
        async for ev in llm.stream(
            messages=[{"role": "user", "content": "hi"}],
            tools=[ToolSchema(name="get_current_time", description="time").to_openai_tool()],
        )
    ]
    deltas = "".join(e.text for e in events if e.kind == "delta")
    tool_calls = [e.tool_call for e in events if e.kind == "tool_call"]
    assert deltas == "[emo:welcome] 你好！"
    assert len(tool_calls) == 1
    assert tool_calls[0].name == "get_current_time"
    assert tool_calls[0].arguments == {"tz": "UTC"}
    assert events[-1].kind == "completed"


async def test_llm_openai_compat_interrupt_closes_target_sse_without_affecting_other_turns():
    class ControllableSSEStream(httpx.AsyncByteStream):
        def __init__(self, first_text: str, gate: asyncio.Event, closed: asyncio.Event) -> None:
            self.first_text = first_text
            self.gate = gate
            self.closed = closed

        async def __aiter__(self):
            chunk1 = f'data: {{"choices":[{{"delta":{{"content":"{self.first_text}"}}}}]}}\n\n'
            yield chunk1.encode("utf-8")
            await self.gate.wait()
            if self.closed.is_set():
                raise httpx.StreamClosed()
            yield b'data: {"choices":[{"delta":{"content":"-tail"}}]}\n\ndata: [DONE]\n\n'

        async def aclose(self) -> None:
            self.closed.set()
            self.gate.set()

    gate_a, closed_a = asyncio.Event(), asyncio.Event()
    gate_b, closed_b = asyncio.Event(), asyncio.Event()

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        prompt = payload["messages"][-1]["content"]
        if prompt == "turn-a":
            stream = ControllableSSEStream("A", gate_a, closed_a)
        else:
            stream = ControllableSSEStream("B", gate_b, closed_b)
        return httpx.Response(200, stream=stream, headers={"content-type": "text/event-stream"})

    llm = OpenAICompatLLM(
        base_url="http://localhost:11434/v1",
        api_key="",
        model="qwen2.5:7b",
        transport=httpx.MockTransport(handler),
    )

    got_a = asyncio.Event()
    got_b = asyncio.Event()
    deltas_a: list[str] = []
    deltas_b: list[str] = []

    async def consume_a():
        async for ev in llm.stream([{"role": "user", "content": "turn-a"}], request_id="turn-a"):
            if ev.kind == "delta":
                deltas_a.append(ev.text)
                got_a.set()

    async def consume_b():
        async for ev in llm.stream([{"role": "user", "content": "turn-b"}], request_id="turn-b"):
            if ev.kind == "delta":
                deltas_b.append(ev.text)
                got_b.set()

    task_a = asyncio.create_task(consume_a())
    task_b = asyncio.create_task(consume_b())
    await asyncio.wait_for(asyncio.gather(got_a.wait(), got_b.wait()), timeout=2.0)

    # Interrupt only turn-a: must close upstream stream A and raise LLMInterrupted, leaving turn-b intact
    interrupted_count = await llm.interrupt("turn-a")
    assert interrupted_count == 1
    assert closed_a.is_set()
    assert not closed_b.is_set()

    with pytest.raises(LLMInterrupted):
        await asyncio.wait_for(task_a, timeout=2.0)
    assert deltas_a == ["A"]

    # Release turn-b: must complete cleanly
    gate_b.set()
    await asyncio.wait_for(task_b, timeout=2.0)
    assert "".join(deltas_b) == "B-tail"
    await llm.aclose()


async def test_tts_off_and_openai_tts_pcm():
    off = OffTTSProvider()
    assert [c async for c in off.synthesize("hello", "default")] == []

    pcm_bytes = b"\x01\x02" * 640

    def tts_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/audio/speech")
        return httpx.Response(200, content=pcm_bytes)

    tts = OpenAITTSProvider(
        base_url="https://api.example.test/v1",
        api_key="test-key",
        transport=httpx.MockTransport(tts_handler),
    )
    chunks = [c async for c in tts.synthesize("你好", "alloy")]
    assert sum(len(c.data) for c in chunks) == len(pcm_bytes)
    assert all(isinstance(c, AudioChunk) for c in chunks)


async def test_lipsync_mock_and_livetalking_adapter():
    mock_provider = MockLipSyncProvider()
    sess = await mock_provider.open_session("demo_idle", pcm_v1=True)
    assert sess.current_avatar_id == "demo_idle"
    await sess.set_avatar("demo_happy", immediate=False)
    assert sess.current_avatar_id == "demo_happy"
    await sess.push_pcm(AudioChunk(data=b"\x00\x00" * 320, format=PCMFormat(), seq=1))
    assert sess.pushed_samples == 320
    await sess.cancel()
    assert sess.cancelled_count == 1
    await sess.close()

    # LiveTalking client adapter (HTTP endpoints via MockTransport)
    calls: list[tuple[str, dict]] = []

    def worker_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append((request.url.path, payload))
        if request.url.path == "/offer":
            return httpx.Response(
                200,
                json={"code": 0, "sessionid": 42, "type": "answer", "sdp": "v=0...", "pcm_stream_version": 1},
            )
        return httpx.Response(200, json={"code": 0})

    lt_provider = LiveTalkingLipSyncProvider(
        base_url="http://127.0.0.1:8010",
        transport=httpx.MockTransport(worker_handler),
    )
    lt_sess = await lt_provider.open_session(
        "demo_idle",
        pcm_v1=True,
        offer_sdp="v=0-offer",
        avatar_ids=["demo_idle", "demo_happy"],
        worker_model="musetalk",
    )
    assert lt_sess.worker_session_id == 42
    assert lt_sess.pcm_version == 1
    await lt_sess.set_avatar("demo_happy", immediate=True, seq=1)
    await lt_sess.cancel()
    await lt_sess.close()

    assert [p for p, _ in calls] == ["/offer", "/set_avatar", "/interrupt_talk", "/api/close_session"]
    assert calls[1][1]["avatarid"] == "demo_happy"
    assert calls[1][1]["immediate"] is True

    # Verify PCM v1 binary frame packing: 4-byte big-endian seq + 640-byte 20ms frame
    packet = pack_pcm_v1_frame(7, b"\x01\x00" * 320)
    assert len(packet) == 644
    assert struct.unpack(">I", packet[:4])[0] == 7


class _FakePcmWebSocket:
    """Minimal in-memory PCM WebSocket: records sends and lets tests inject feedback events."""

    def __init__(self) -> None:
        self.sent: list[dict | bytes] = []
        self.feedback: asyncio.Queue[str] = asyncio.Queue()

    async def send(self, payload: str | bytes) -> None:
        self.sent.append(json.loads(payload) if isinstance(payload, str) else payload)

    async def recv(self) -> str:
        return await self.feedback.get()

    def controls(self) -> list[dict]:
        return [item for item in self.sent if isinstance(item, dict)]


def _livetalking_provider_with_ws(ws: _FakePcmWebSocket, drain_timeout: float = 0.2):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/offer"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "sessionid": 42,
                    "type": "answer",
                    "sdp": "v=0...",
                    "pcm_stream_version": 1,
                },
            )
        return httpx.Response(200, json={"code": 0})

    async def connect_pcm(*_args, **_kwargs):
        return ws

    return LiveTalkingLipSyncProvider(
        base_url="http://127.0.0.1:8010",
        transport=httpx.MockTransport(handler),
        connect_pcm=connect_pcm,
        pcm_drain_timeout=drain_timeout,
    )


async def test_livetalking_next_turn_waits_for_pcm_drain_before_begin():
    """D2 regression: no second pcm.begin may overlap an ended-but-not-yet-drained turn."""
    ws = _FakePcmWebSocket()
    provider = _livetalking_provider_with_ws(ws)
    session = await provider.open_session("demo_idle", pcm_v1=True, offer_sdp="v=0-offer")

    await session.push_pcm(
        AudioChunk(data=b"\x01\x00" * 320, format=PCMFormat(), seq=0, final=True),
        turn_id="turn-1",
    )
    assert [event["type"] for event in ws.controls()] == ["pcm.begin", "pcm.end"]

    pending = asyncio.create_task(
        session.push_pcm(
            AudioChunk(data=b"\x02\x00" * 320, format=PCMFormat(), seq=0, final=True),
            turn_id="turn-2",
        )
    )
    await asyncio.sleep(0.05)
    assert not pending.done()
    assert [event["type"] for event in ws.controls()] == ["pcm.begin", "pcm.end"]

    await ws.feedback.put(
        json.dumps(
            {"type": "pcm.drained", "turn_id": "turn-1", "stream_id": 1, "consumed_samples": 320}
        )
    )
    await asyncio.wait_for(pending, timeout=1.0)
    assert [event["type"] for event in ws.controls()] == [
        "pcm.begin",
        "pcm.end",
        "pcm.begin",
        "pcm.end",
    ]
    assert ws.controls()[2]["stream_id"] == 2
    assert ws.controls()[3]["stream_id"] == 2
    assert not any(event["type"] == "pcm.cancel" for event in ws.controls())


async def test_livetalking_cancels_stale_turn_when_drain_never_arrives():
    """D2 regression: bounded drain wait falls back to explicit pcm.cancel before next begin."""
    ws = _FakePcmWebSocket()
    provider = _livetalking_provider_with_ws(ws, drain_timeout=0.01)
    session = await provider.open_session("demo_idle", pcm_v1=True, offer_sdp="v=0-offer")

    await session.push_pcm(
        AudioChunk(data=b"\x01\x00" * 320, format=PCMFormat(), seq=0, final=True),
        turn_id="turn-1",
    )
    await session.push_pcm(
        AudioChunk(data=b"\x02\x00" * 320, format=PCMFormat(), seq=0, final=True),
        turn_id="turn-2",
    )

    assert [event["type"] for event in ws.controls()] == [
        "pcm.begin",
        "pcm.end",
        "pcm.cancel",
        "pcm.begin",
        "pcm.end",
    ]
    assert ws.controls()[2]["stream_id"] == 1
    assert ws.controls()[3]["stream_id"] == 2


async def test_livetalking_offer_timeout_is_retryable_with_nonblank_detail():
    """D1 regression: a cold-start timeout is classified, never surfaced as an empty detail."""
    from runtime.providers.lipsync.livetalking import LiveTalkingOfferTimeout

    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("")

    provider = LiveTalkingLipSyncProvider(
        base_url="http://127.0.0.1:8010",
        transport=httpx.MockTransport(handler),
        offer_timeout=0.01,
    )
    with pytest.raises(LiveTalkingOfferTimeout) as caught:
        await provider.open_session("demo_idle", pcm_v1=True, offer_sdp="v=0-offer")
    assert str(caught.value).strip()
    assert "0.01" in str(caught.value)
    assert caught.value.retryable is True


async def test_livetalking_avatar_switch_allows_cold_preload():
    """Low-confidence follow-up: avatar switches may take longer than 3s on a cold preload."""
    from runtime.providers.lipsync.livetalking import WORKER_AVATAR_TIMEOUT_SECONDS

    seen_timeouts: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/offer"):
            return httpx.Response(
                200,
                json={"code": 0, "sessionid": 42, "sdp": "v=0...", "pcm_stream_version": 1},
            )
        seen_timeouts.append(request.extensions.get("timeout") or {})
        return httpx.Response(200, json={"code": 0})

    provider = LiveTalkingLipSyncProvider(
        base_url="http://127.0.0.1:8010",
        transport=httpx.MockTransport(handler),
    )
    session = await provider.open_session("demo_idle", pcm_v1=True, offer_sdp="v=0-offer")
    await session.set_avatar("demo_happy", immediate=True)

    assert WORKER_AVATAR_TIMEOUT_SECONDS >= 10.0
    assert seen_timeouts[0].get("read") >= WORKER_AVATAR_TIMEOUT_SECONDS


async def test_livetalking_session_skips_unavailable_avatar_and_classifies_unsupported():
    from runtime.providers.lipsync.livetalking import LiveTalkingUnsupportedAvatar

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/offer":
            return httpx.Response(
                200,
                json={"code": 0, "sessionid": 99, "sdp": "v=0...", "pcm_stream_version": 1},
            )
        if request.url.path == "/api/avatars":
            return httpx.Response(
                200,
                json={"code": 0, "data": {"avatars": [{"avatar_id": "boss_idle_r3a"}]}},
            )
        return httpx.Response(
            500,
            text="ValueError: Unsupported or incomplete avatar: demo_explain_base",
        )

    provider = LiveTalkingLipSyncProvider(
        base_url="http://127.0.0.1:8010",
        transport=httpx.MockTransport(handler),
    )
    session = await provider.open_session(
        "boss_idle_r3a",
        pcm_v1=True,
        offer_sdp="v=0-offer",
        available_avatars=["boss_idle_r3a"],
    )
    assert await session.list_avatars() == ["boss_idle_r3a"]

    # Unavailable avatar on known Worker list is a safe no-op without calling /set_avatar
    await session.set_avatar("demo_explain_base", immediate=False)
    assert "/set_avatar" not in calls
    assert session.current_avatar_id == "boss_idle_r3a"

    # If available_avatars is stale and Worker returns HTTP 500 Unsupported or incomplete avatar -> typed error
    session.available_avatars = None
    with pytest.raises(LiveTalkingUnsupportedAvatar):
        await session.set_avatar("demo_explain_base", immediate=False)



async def test_livetalking_push_pcm_respects_sliding_window_and_unaligned_chunks():
    """Audio longer than the 32,000-sample PCM v1 window must pace against pcm.progress without drops."""
    from runtime.providers.lipsync.livetalking import PCM_V1_FRAME_BYTES, PCM_V1_MAX_WINDOW_SAMPLES

    ws = _FakePcmWebSocket()
    provider = _livetalking_provider_with_ws(ws, drain_timeout=2.0)
    session = await provider.open_session("demo_idle", pcm_v1=True, offer_sdp="v=0-offer")

    total_samples = 56_000  # 3.5s @ 16 kHz (> 2.0s window)
    raw_pcm = b"\x05\x00" * total_samples
    # Deliberately split into unaligned chunks (500 bytes, not a multiple of 640)
    chunks = [raw_pcm[i : i + 500] for i in range(0, len(raw_pcm), 500)]

    consumed = 0
    max_in_flight = 0

    async def consumer_sim():
        nonlocal consumed, max_in_flight
        while consumed < total_samples:
            binary_frames = [item for item in ws.sent if isinstance(item, bytes)]
            submitted = sum((len(frame) - 4) // 2 for frame in binary_frames)
            max_in_flight = max(max_in_flight, submitted - consumed)
            if submitted > consumed:
                consumed = min(submitted, consumed + 3200)
                await ws.feedback.put(
                    json.dumps(
                        {
                            "type": "pcm.progress",
                            "turn_id": "turn-long",
                            "stream_id": 1,
                            "consumed_samples": consumed,
                        }
                    )
                )
            await asyncio.sleep(0.005)

    sim_task = asyncio.create_task(consumer_sim())
    try:
        for idx, data in enumerate(chunks):
            await session.push_pcm(
                AudioChunk(
                    data=data,
                    format=PCMFormat(),
                    seq=idx,
                    final=(idx == len(chunks) - 1),
                ),
                turn_id="turn-long",
            )
    finally:
        await asyncio.wait_for(sim_task, timeout=2.0)

    binary_frames = [item for item in ws.sent if isinstance(item, bytes)]
    assert sum((len(f) - 4) // 2 for f in binary_frames) == total_samples
    assert all(len(f) == 4 + PCM_V1_FRAME_BYTES for f in binary_frames[:-1])
    assert max_in_flight <= PCM_V1_MAX_WINDOW_SAMPLES
    end_ctrl = [c for c in ws.controls() if c["type"] == "pcm.end"]
    assert len(end_ctrl) == 1
    assert end_ctrl[0]["total_samples"] == total_samples


def test_knowledge_local_docs_and_off():
    off = OffKnowledgeProvider()
    assert off.retrieve("TalkAlive") == []

    kb = LocalDocsKnowledge(REPO_ROOT / "examples" / "knowledge")
    hits = kb.retrieve("60-second GPU-free quickstart mock", top_k=2)
    assert len(hits) >= 1
    assert "quickstart" in hits[0].content.lower() or "mock" in hits[0].content.lower()


async def test_tools_registry_builtins_and_off():
    reg = ToolRegistry(enabled=True)
    register_builtin_tools(reg, webhook_enabled=True, allowed_hosts=["hooks.example.test"])

    names = [s.name for s in reg.schemas()]
    assert "get_current_time" in names
    assert "http_webhook" in names

    time_res = await reg.execute("get_current_time", {})
    assert time_res.ok is True
    assert "T" in time_res.content

    # Webhook blocks disallowed host
    blocked = await reg.execute("http_webhook", {"url": "https://evil.invalid/hook", "payload": {}})
    assert blocked.ok is False

    # Disabled registry returns empty schemas & refuses execution
    off_reg = ToolRegistry(enabled=False)
    register_builtin_tools(off_reg)
    assert off_reg.schemas() == []
    off_res = await off_reg.execute("get_current_time", {})
    assert off_res.ok is False


async def test_kokoro_local_default_path_and_missing_dep_hint(tmp_path: Path, monkeypatch):
    import sys

    from runtime.providers.tts.kokoro_local import DEFAULT_KOKORO_MODEL_DIR, KokoroLocalTTSProvider

    cfg = load_config()
    assert DEFAULT_KOKORO_MODEL_DIR == "weights/kokoro-onnx/kokoro-int8-multi-lang-v1_1"
    assert cfg.tts.kokoro_local.model_dir == DEFAULT_KOKORO_MODEL_DIR
    assert "已内置" not in KokoroLocalTTSProvider.description
    assert ".[kokoro]" in KokoroLocalTTSProvider.description

    missing_provider = KokoroLocalTTSProvider(model_dir=str(tmp_path / "missing"))
    probe_missing = await missing_provider.probe()
    assert probe_missing.ok is False

    # Simulate valid model files present, but optional sherpa_onnx not installed
    model_dir = tmp_path / "kokoro-int8-multi-lang-v1_1"
    model_dir.mkdir(parents=True)
    for fname in ("model.int8.onnx", "voices.bin", "tokens.txt"):
        (model_dir / fname).write_bytes(b"stub")

    monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
    provider = KokoroLocalTTSProvider(model_dir=str(model_dir))
    with pytest.raises(ModuleNotFoundError, match=r"\.\[kokoro\]"):
        provider._ensure_loaded()
