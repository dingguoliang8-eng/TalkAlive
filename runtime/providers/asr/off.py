"""No-op ASR provider used when asr.enabled=false (text-only mode)."""

from __future__ import annotations

from collections.abc import AsyncIterator

from runtime.contracts import AudioChunk, Transcript


class OffASRProvider:
    """Consumes nothing and emits no transcripts."""

    async def transcribe(self, stream: AsyncIterator[AudioChunk]) -> AsyncIterator[Transcript]:
        if False:  # pragma: no cover - async generator signature
            yield Transcript(text="")
        return
