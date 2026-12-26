"""Silent TTS provider used when tts.enabled=false (subtitle-only mode)."""

from __future__ import annotations

from collections.abc import AsyncIterator

from runtime.contracts import AudioChunk
from runtime.providers.tts.base import BaseTTSProvider


class OffTTSProvider(BaseTTSProvider):
    """Emits no audio chunks."""

    provider_id = "off"
    display_name = "静音字幕（关闭 TTS）"
    display_name_en = "TTS Off (Subtitles Only)"
    protocol = "none"
    mode = "local"
    badge = "静音"
    badge_en = "Silent"
    description = "仅输出字幕与动作，不合成语音。"
    description_en = "Render subtitles and motion only without speech synthesis."

    async def synthesize(self, text: str, voice: str = "") -> AsyncIterator[AudioChunk]:
        if False:  # pragma: no cover - async generator signature
            yield AudioChunk(data=b"")
        return
