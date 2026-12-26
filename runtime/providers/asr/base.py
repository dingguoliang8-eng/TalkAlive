"""ASR provider ABC superclass."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import AsyncIterator

from runtime.contracts import AudioChunk, Transcript
from runtime.providers.base import BaseProvider


class BaseASRProvider(BaseProvider):
    """Per-turn speech recognition interface."""

    slot = "asr"

    @abstractmethod
    def transcribe(self, stream: AsyncIterator[AudioChunk]) -> AsyncIterator[Transcript]:
        """Consume PCM audio chunks and yield transcript fragments."""
        ...


ASRProvider = BaseASRProvider
