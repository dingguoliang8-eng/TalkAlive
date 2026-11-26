"""Zero-key Edge-TTS provider (default for 60-second GPU-free quickstart)."""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import AsyncIterator

from runtime.contracts import AudioChunk, PCMFormat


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
        aligned_len = (len(pcm_bytes) // self.format.frame_size) * self.format.frame_size
        pcm_bytes = pcm_bytes[:aligned_len]
        seq = 0
        for offset in range(0, len(pcm_bytes), frame_bytes):
            chunk_data = pcm_bytes[offset : offset + frame_bytes]
            is_last = offset + frame_bytes >= len(pcm_bytes)
            yield AudioChunk(data=chunk_data, format=self.format, seq=seq, final=is_last)
            seq += 1
