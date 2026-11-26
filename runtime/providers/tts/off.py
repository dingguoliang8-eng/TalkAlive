"""Silent TTS provider used when tts.enabled=false (subtitle-only mode)."""

from __future__ import annotations

from collections.abc import AsyncIterator

from runtime.contracts import AudioChunk


class OffTTSProvider:
    """Emits no audio chunks."""

    async def synthesize(self, text: str, voice: str) -> AsyncIterator[AudioChunk]:
        if False:  # pragma: no cover - async generator signature
            yield AudioChunk(data=b"")
        return
