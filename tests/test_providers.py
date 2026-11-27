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

    assert summary["asr"] == {"off": True, "openai_whisper": True, "sensevoice_local": True}
    assert summary["llm"] == {"openai_compat": True}
    assert summary["tts"] == {
        "off": True,
        "edge_tts": True,
        "openai_tts": True,
        "f5_tts": False,
        "qwen3_tts": False,
    }
    assert summary["lipsync"] == {"mock": True, "livetalking": True}
    assert summary["knowledge"] == {"off": True, "local_docs": True}
    assert summary["tools"] == {"off": True, "default": True}

    with pytest.raises(NotImplementedError):
        regs.create_tts("f5_tts")
    with pytest.raises(NotImplementedError):
        regs.create_tts("qwen3_tts")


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
