"""Zero-key Edge-TTS provider (default for 60-second GPU-free quickstart)."""

from __future__ import annotations

import array
import asyncio
import shutil
import sys
from collections.abc import AsyncIterator
from typing import Any

from runtime.contracts import AudioChunk, PCMFormat
from runtime.providers.base import ConfigField
from runtime.providers.tts.base import BaseTTSProvider


def _trim_pcm_edge_silence(
    pcm_bytes: bytes,
    *,
    sample_rate: int = 16000,
    threshold: int = 180,
    lead_pad_ms: int = 40,
    tail_pad_ms: int = 120,
) -> bytes:
    """Trim redundant leading/trailing near-silence added by MP3 encoding while keeping natural breath."""
    if len(pcm_bytes) < 4:
        return pcm_bytes
    samples = array.array("h")
    samples.frombytes(pcm_bytes[: (len(pcm_bytes) // 2) * 2])
    if sys.byteorder != "little":
        samples.byteswap()
    n = len(samples)
    first = next((i for i in range(n) if abs(samples[i]) > threshold), None)
    if first is None:
        return pcm_bytes
    last = next((i for i in range(n - 1, -1, -1) if abs(samples[i]) > threshold), n - 1)
    start = max(0, first - (sample_rate * lead_pad_ms) // 1000)
    end = min(n, last + 1 + (sample_rate * tail_pad_ms) // 1000)
    return pcm_bytes[start * 2 : end * 2]


def select_edge_voice(
    text: str,
    default_voice: str = "zh-CN-XiaoxiaoNeural",
    *,
    en_voice: str = "en-US-AriaNeural",
    zh_voice: str = "zh-CN-XiaoxiaoNeural",
) -> str:
    """Auto-select Chinese or English Edge-TTS voice based on text script."""
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in text)
    has_latin = any("a" <= ch.lower() <= "z" for ch in text)
    if has_cjk and default_voice.lower().startswith("en-"):
        return zh_voice
    if not has_cjk and has_latin and default_voice.lower().startswith("zh-"):
        return en_voice
    return default_voice


class EdgeTTSProvider(BaseTTSProvider):
    """Synthesizes speech using edge-tts (zero API key).

    - `synthesize_mp3()` returns compressed MP3 bytes suitable for direct browser playback.
    - `synthesize()` decodes MP3 to 16 kHz mono PCM16LE (20 ms / 640-byte chunks) via ffmpeg
      when ffmpeg is installed; if ffmpeg is unavailable, yields empty stream gracefully.
    """

    provider_id = "edge_tts"
    display_name = "Edge-TTS (免 Key 云端)"
    display_name_en = "Edge-TTS (Zero-Key Cloud)"
    protocol = "edge-tts-ws"
    mode = "cloud"
    badge = "默认推荐"
    badge_en = "Default"
    description = "免 API Key 直接体验自然中英文语音合成（微软 Edge 在线服务）。"
    description_en = "Zero-key natural Chinese and English voices via Microsoft Edge online TTS."
    config_schema = (
        ConfigField(
            key="voice",
            label="默认音色",
            label_en="Default Voice",
            field_type="select",
            default="zh-CN-XiaoxiaoNeural",
            options=(
                {"value": "zh-CN-XiaoxiaoNeural", "label": "晓晓（女声·默认）"},
                {"value": "zh-CN-XiaoyiNeural", "label": "晓伊（女声·亲切）"},
                {"value": "zh-CN-YunxiNeural", "label": "云希（男声·阳光）"},
                {"value": "zh-CN-YunjianNeural", "label": "云健（男声·沉稳）"},
                {"value": "en-US-AriaNeural", "label": "Aria (EN Female)"},
                {"value": "en-US-GuyNeural", "label": "Guy (EN Male)"},
            ),
        ),
        ConfigField(
            key="rate",
            label="语速偏移",
            label_en="Speech Rate",
            field_type="text",
            default="+0%",
            placeholder="+0% / +10% / -10%",
        ),
    )

    def __init__(self, *, default_voice: str = "zh-CN-XiaoxiaoNeural", rate: str = "+0%") -> None:
        self.default_voice = default_voice
        self.rate = rate
        self.format = PCMFormat(sample_rate=16000, channels=1, sample_width=2)

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> EdgeTTSProvider:
        p = params or {}
        return cls(
            default_voice=str(p.get("voice") or "zh-CN-XiaoxiaoNeural"),
            rate=str(p.get("rate") or "+0%"),
        )

    async def synthesize_mp3(self, text: str, voice: str | None = None, *, rate: str | None = None) -> bytes:
        clean = text.strip()
        if not clean:
            return b""
        import edge_tts

        communicate = edge_tts.Communicate(
            clean,
            voice or self.default_voice,
            rate=rate or self.rate or "+0%",
        )
        buf = bytearray()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                buf.extend(chunk["data"])
        return bytes(buf)

    async def synthesize(self, text: str, voice: str = "") -> AsyncIterator[AudioChunk]:
        mp3_bytes = await self.synthesize_mp3(text, voice or self.default_voice)
        if not mp3_bytes:
            return
        if not shutil.which("ffmpeg"):
            return

        from runtime.providers.tts.clone_common import TTSProviderError, normalize_audio_to_pcm16le

        try:
            pcm_bytes = await normalize_audio_to_pcm16le(
                mp3_bytes,
                content_type="audio/mpeg",
                target_format=self.format,
                provider=self.provider_id,
            )
        except TTSProviderError:
            return
        if not pcm_bytes:
            return

        frame_bytes = self.format.frame_bytes(20)
        pcm_bytes = _trim_pcm_edge_silence(pcm_bytes, sample_rate=self.format.sample_rate)
        aligned_len = (len(pcm_bytes) // self.format.frame_size) * self.format.frame_size
        pcm_bytes = pcm_bytes[:aligned_len]
        seq = 0
        for offset in range(0, len(pcm_bytes), frame_bytes):
            chunk_data = pcm_bytes[offset : offset + frame_bytes]
            is_last = offset + frame_bytes >= len(pcm_bytes)
            yield AudioChunk(data=chunk_data, format=self.format, seq=seq, final=is_last)
            seq += 1
