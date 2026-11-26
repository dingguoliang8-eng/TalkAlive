"""Local SenseVoice HTTP ASR provider."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from runtime.contracts import AudioChunk, Transcript
from runtime.providers.asr.openai_whisper import pcm_chunks_to_wav


class SenseVoiceLocalASR:
    """Adapter for a locally hosted SenseVoice HTTP ASR service."""

    def __init__(
        self,
        *,
        url: str = "http://127.0.0.1:50000/api/v1/asr",
        lang: str = "auto",
        timeout_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.url = url
        self.lang = lang
        self.timeout_s = timeout_s
        self.transport = transport

    async def transcribe(self, stream: AsyncIterator[AudioChunk]) -> AsyncIterator[Transcript]:
        chunks = [chunk async for chunk in stream if chunk.data]
        if not chunks:
            return
        wav_bytes = pcm_chunks_to_wav(chunks)

        async with httpx.AsyncClient(timeout=self.timeout_s, transport=self.transport) as client:
            resp = await client.post(
                self.url,
                data={"lang": self.lang},
                files={"files": ("audio.wav", wav_bytes, "audio/wav")},
            )
            resp.raise_for_status()
            payload = resp.json()

        text = ""
        if isinstance(payload.get("result"), list) and payload["result"]:
            text = str(payload["result"][0].get("text", "")).strip()
        elif "text" in payload:
            text = str(payload.get("text", "")).strip()
        if text:
            yield Transcript(text=text, is_final=True, language=self.lang)
