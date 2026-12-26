"""LipSync session and provider ABC superclasses."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from runtime.contracts import AudioChunk
from runtime.providers.base import BaseProvider


class BaseLipSyncSession(ABC):
    """Active avatar driving session supporting PCM streaming, avatar switches, and barge-in."""

    session_id: str
    backend: str
    current_avatar_id: str

    @abstractmethod
    async def push_pcm(self, frame: AudioChunk) -> None: ...

    @abstractmethod
    async def set_avatar(
        self,
        avatar_id: str,
        *,
        immediate: bool = False,
        seq: int | None = None,
    ) -> None: ...

    @abstractmethod
    async def cancel(self) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...


class BaseLipSyncProvider(BaseProvider):
    """Factory for LipSync sessions."""

    slot = "lipsync"

    @abstractmethod
    async def open_session(
        self,
        avatar_id: str,
        *,
        pcm_v1: bool = True,
        **kwargs: Any,
    ) -> BaseLipSyncSession: ...


LipSyncSession = BaseLipSyncSession
LipSyncProvider = BaseLipSyncProvider
