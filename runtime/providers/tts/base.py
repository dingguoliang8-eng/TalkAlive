"""TTS provider Protocol."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

from runtime.contracts import AudioChunk


class TTSProvider(Protocol):
    """Per-turn speech synthesis interface emitting raw 16 kHz mono PCM16LE chunks."""

    def synthesize(self, text: str, voice: str) -> AsyncIterator[AudioChunk]: ...
