"""Backend unit tests for CPU bilingual ASR/TTS configuration and fixed fallback chat API."""

from __future__ import annotations

from fastapi.testclient import TestClient

from runtime.config import load_config
from runtime.providers.asr.sensevoice_local import SenseVoiceLocalASR
from runtime.providers.bootstrap import build_registries
from runtime.providers.tts.edge_tts import select_edge_voice
from runtime.server import create_app


def test_edge_tts_voice_auto_select_and_sensevoice_env(monkeypatch) -> None:
    assert select_edge_voice("你好，欢迎来到 TalkAlive", "zh-CN-XiaoxiaoNeural") == "zh-CN-XiaoxiaoNeural"
    assert select_edge_voice("Hello TalkAlive!", "zh-CN-XiaoxiaoNeural") == "en-US-AriaNeural"
    assert select_edge_voice("你好", "en-US-AriaNeural") == "zh-CN-XiaoxiaoNeural"
    assert select_edge_voice("12345", "zh-CN-XiaoxiaoNeural") == "zh-CN-XiaoxiaoNeural"

    monkeypatch.setenv("SENSEVOICE_URL", "http://127.0.0.1:50001/api/v1/asr")
    monkeypatch.setenv("SENSEVOICE_LANG", "zh")
    cfg = load_config()
    assert cfg.asr.sensevoice_local.url == "http://127.0.0.1:50001/api/v1/asr"
    assert cfg.asr.sensevoice_local.lang == "zh"

    regs = build_registries(cfg)
    asr = regs.create_asr("sensevoice_local")
    assert isinstance(asr, SenseVoiceLocalASR)
    assert asr.url == "http://127.0.0.1:50001/api/v1/asr"
    assert asr.lang == "zh"


def test_chat_fallback_endpoint_bilingual_and_tagged() -> None:
    app = create_app(load_config())
    with TestClient(app) as client:
        zh = client.post("/api/v1/chat/fallback", json={"text": "怎么在 CPU 上部署？", "lang": "zh"})
        assert zh.status_code == 200
        body = zh.json()
        assert body["ok"] is True
        assert body["mode"] == "fixed_fallback"
        assert body["emo"] == "explain"
        assert "[emo:explain]" in body["tagged_text"]
        assert "docker compose" in body["text"]

        en = client.post("/api/v1/chat/fallback", json={"text": "Hello!", "lang": "en"})
        assert en.status_code == 200
        eb = en.json()
        assert eb["emo"] == "welcome"
        assert "Welcome to TalkAlive" in eb["text"]

        auto_en = client.post("/api/v1/chat/fallback", json={"text": "How do I configure DeepSeek?"})
        assert auto_en.status_code == 200
        ab = auto_en.json()
        assert ab["emo"] == "nod"
        assert "POST /api/v1/config" in ab["text"]

        empty = client.post("/api/v1/chat/fallback", json={"text": ""})
        assert empty.status_code == 422


def test_tts_preview_uses_auto_selected_voice(monkeypatch) -> None:
    seen: list[tuple[str, str | None]] = []

    async def fake_synthesize_mp3(self, text: str, voice: str | None = None) -> bytes:
        seen.append((text, voice))
        return b"ID3-fake-mp3"

    monkeypatch.setattr("runtime.providers.tts.edge_tts.EdgeTTSProvider.synthesize_mp3", fake_synthesize_mp3)
    cfg = load_config()
    cfg.tts.provider = "edge_tts"
    cfg.tts.edge_tts.voice = "zh-CN-XiaoxiaoNeural"
    app = create_app(cfg)
    with TestClient(app) as client:
        r_en = client.post("/api/v1/tts/preview", json={"text": "Hello world"})
        assert r_en.status_code == 200
        assert r_en.headers["content-type"].startswith("audio/mpeg")
        assert seen[-1] == ("Hello world", "en-US-AriaNeural")

        r_explicit = client.post(
            "/api/v1/tts/preview",
            json={"text": "Hello world", "voice": "en-GB-SoniaNeural"},
        )
        assert r_explicit.status_code == 200
        assert seen[-1] == ("Hello world", "en-GB-SoniaNeural")
