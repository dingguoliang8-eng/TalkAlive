"""CPU-only zero-GPU Mock LipSync backend for 60-second quickstart and deterministic tests."""

from __future__ import annotations

import secrets
from typing import Any

from runtime.contracts import AudioChunk
from runtime.providers.lipsync.base import BaseLipSyncProvider, BaseLipSyncSession


class MockLipSyncSession(BaseLipSyncSession):
    """In-memory LipSync session synchronizing 9-state avatar switches and virtual PCM progress."""

    def __init__(self, session_id: str, avatar_id: str, *, pcm_v1: bool = True) -> None:
        self.session_id = session_id
        self.backend = "mock"
        self.pcm_v1 = pcm_v1
        self.current_avatar_id = avatar_id
        self.last_immediate: bool = True
        self.last_seq: int = 0
        self.avatar_history: list[str] = [avatar_id]
        self.pushed_samples: int = 0
        self.cancelled_count: int = 0
        self.closed: bool = False

    async def push_pcm(self, frame: AudioChunk) -> None:
        if self.closed:
            return
        self.pushed_samples += frame.sample_count

    async def set_avatar(
        self,
        avatar_id: str,
        *,
        immediate: bool = False,
        seq: int | None = None,
    ) -> None:
        if self.closed:
            return
        if seq is not None and seq < self.last_seq:
            return
        if seq is not None:
            self.last_seq = seq
        self.current_avatar_id = avatar_id
        self.last_immediate = immediate
        self.avatar_history.append(avatar_id)

    async def cancel(self) -> None:
        if self.closed:
            return
        self.cancelled_count += 1

    async def close(self) -> None:
        self.closed = True


class MockLipSyncProvider(BaseLipSyncProvider):
    """Zero-GPU pre-baked/canvas mock LipSync provider."""

    provider_id = "mock"
    display_name = "CPU Mock 渲染器"
    display_name_en = "CPU Mock Renderer"
    protocol = "mock-9state"
    mode = "local"
    badge = "零显卡推荐"
    badge_en = "CPU Zero-GPU"
    description = "无需 GPU，播放 9 态无缝动作视频并实时同步情绪状态机。"
    description_en = "Zero-GPU playback of 9-state seamless loops synced with the emotion state machine."

    async def open_session(
        self,
        avatar_id: str,
        *,
        pcm_v1: bool = True,
        **kwargs: Any,
    ) -> MockLipSyncSession:
        session_id = kwargs.get("session_id") or f"mock-{secrets.token_hex(6)}"
        return MockLipSyncSession(session_id=session_id, avatar_id=avatar_id, pcm_v1=pcm_v1)
