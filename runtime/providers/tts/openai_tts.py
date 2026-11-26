"""OpenAI-compatible /audio/speech TTS provider."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from runtime.contracts import AudioChunk, PCMFormat


class OpenAITTSProvider:
    """Requests raw PCM audio from an OpenAI-compatible /audio/speech endpoint."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.openai.com/v1",
        api_key: str = "",
        model: str = "tts-1",
        default_voice: str = "alloy",
        timeout_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.default_voice = default_voice
        self.timeout_s = timeout_s
        self.transport = transport
        self.format = PCMFormat(sample_rate=16000, channels=1, sample_width=2)

    async def synthesize(self, text: str, voice: str = "") -> AsyncIterator[AudioChunk]:
        clean = text.strip()
        if not clean:
            return
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "input": clean,
            "voice": voice or self.default_voice,
            "response_format": "pcm",
        }
        async with httpx.AsyncClient(timeout=self.timeout_s, transport=self.transport) as client:
            resp = await client.post(
                f"{self.base_url}/audio/speech",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            pcm_bytes = resp.content

        frame_bytes = self.format.frame_bytes(20)
        aligned_len = (len(pcm_bytes) // self.format.frame_size) * self.format.frame_size
        pcm_bytes = pcm_bytes[:aligned_len]
        seq = 0
        for offset in range(0, len(pcm_bytes), frame_bytes):
            chunk_data = pcm_bytes[offset : offset + frame_bytes]
            yield AudioChunk(
                data=chunk_data,
                format=self.format,
                seq=seq,
                final=offset + frame_bytes >= len(pcm_bytes),
            )
            seq += 1
