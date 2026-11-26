"""OpenAI-compatible HTTP Whisper ASR provider."""

from __future__ import annotations

import io
import wave
from collections.abc import AsyncIterator

import httpx

from runtime.contracts import AudioChunk, PCMFormat, Transcript


def pcm_chunks_to_wav(chunks: list[AudioChunk]) -> bytes:
    fmt = chunks[0].format if chunks else PCMFormat()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(fmt.channels)
        wf.setsampwidth(fmt.sample_width)
        wf.setframerate(fmt.sample_rate)
        for chunk in chunks:
            wf.writeframes(chunk.data)
    return buf.getvalue()


class OpenAIWhisperASR:
    """OpenAI-compatible /audio/transcriptions client (fresh per turn)."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.openai.com/v1",
        api_key: str = "",
        model: str = "whisper-1",
        language: str | None = "zh",
        timeout_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.language = language
        self.timeout_s = timeout_s
        self.transport = transport

    async def transcribe(self, stream: AsyncIterator[AudioChunk]) -> AsyncIterator[Transcript]:
        chunks = [chunk async for chunk in stream if chunk.data]
        if not chunks:
            return
        wav_bytes = pcm_chunks_to_wav(chunks)
        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        data: dict[str, str] = {"model": self.model}
        if self.language:
            data["language"] = self.language

        async with httpx.AsyncClient(timeout=self.timeout_s, transport=self.transport) as client:
            resp = await client.post(
                f"{self.base_url}/audio/transcriptions",
                headers=headers,
                data=data,
                files={"file": ("audio.wav", wav_bytes, "audio/wav")},
            )
            resp.raise_for_status()
            payload = resp.json()

        text = str(payload.get("text", "")).strip()
        if text:
            yield Transcript(text=text, is_final=True, language=payload.get("language") or self.language)
