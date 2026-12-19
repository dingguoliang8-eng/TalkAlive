"""Zero-key Edge-TTS provider (default for 60-second GPU-free quickstart)."""

from __future__ import annotations

import array
import asyncio
import shutil
import sys
from collections.abc import AsyncIterator

from runtime.contracts import AudioChunk, PCMFormat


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


class EdgeTTSProvider:
    """Synthesizes speech using edge-tts (zero API key).

    - `synthesize_mp3()` returns compressed MP3 bytes suitable for direct browser playback.
    - `synthesize()` decodes MP3 to 16 kHz mono PCM16LE (20 ms / 640-byte chunks) via ffmpeg
      when ffmpeg is installed; if ffmpeg is unavailable, yields empty stream gracefully.
    """

    def __init__(self, *, default_voice: str = "zh-CN-XiaoxiaoNeural", rate: str = "+0%") -> None:
        self.default_voice = default_voice
        self.rate = rate
        self.format = PCMFormat(sample_rate=16000, channels=1, sample_width=2)

    async def synthesize_mp3(self, text: str, voice: str | None = None) -> bytes:
        clean = text.strip()
        if not clean:
            return b""
        import edge_tts

        communicate = edge_tts.Communicate(clean, voice or self.default_voice, rate=self.rate)
        buf = bytearray()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                buf.extend(chunk["data"])
        return bytes(buf)

    async def synthesize(self, text: str, voice: str = "") -> AsyncIterator[AudioChunk]:
        mp3_bytes = await self.synthesize_mp3(text, voice or self.default_voice)
        if not mp3_bytes:
            return
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            return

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
            str(self.format.channels),
            "-ar",
            str(self.format.sample_rate),
            "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        pcm_bytes, _ = await proc.communicate(mp3_bytes)
        if proc.returncode != 0 or not pcm_bytes:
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
