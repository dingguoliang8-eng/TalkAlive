"""LipSync session and provider Protocols."""

from __future__ import annotations

from typing import Any, Protocol

from runtime.contracts import AudioChunk


class LipSyncSession(Protocol):
    """Active avatar driving session supporting PCM streaming, avatar switches, and barge-in."""

    session_id: str
    backend: str
    current_avatar_id: str

    async def push_pcm(self, frame: AudioChunk) -> None: ...

    async def set_avatar(
        self,
        avatar_id: str,
        *,
        immediate: bool = False,
        seq: int | None = None,
    ) -> None: ...

    async def cancel(self) -> None: ...

    async def close(self) -> None: ...


class LipSyncProvider(Protocol):
    """Factory for LipSync sessions."""

    async def open_session(
        self,
        avatar_id: str,
        *,
        pcm_v1: bool = True,
        **kwargs: Any,
    ) -> LipSyncSession: ...
