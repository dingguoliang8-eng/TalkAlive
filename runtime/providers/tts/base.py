"""TTS provider ABC superclass."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import AsyncIterator
from typing import Any

from runtime.contracts import AudioChunk
from runtime.providers.base import BaseProvider


class BaseTTSProvider(BaseProvider):
    """Per-turn speech synthesis interface emitting raw 16 kHz mono PCM16LE chunks."""

    slot = "tts"
    supports_voice_clone: bool = False

    @classmethod
    def describe(cls) -> dict[str, Any]:
        meta = super().describe()
        meta["supports_voice_clone"] = bool(cls.supports_voice_clone)
        return meta

    @abstractmethod
    def synthesize(self, text: str, voice: str = "") -> AsyncIterator[AudioChunk]:
        """Synthesize text into raw 16 kHz mono PCM16LE audio chunks."""
        ...


TTSProvider = BaseTTSProvider
