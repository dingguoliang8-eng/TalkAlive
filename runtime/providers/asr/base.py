"""ASR provider Protocol."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

from runtime.contracts import AudioChunk, Transcript


class ASRProvider(Protocol):
    """Per-turn speech recognition interface."""

    def transcribe(self, stream: AsyncIterator[AudioChunk]) -> AsyncIterator[Transcript]: ...
