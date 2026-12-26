"""No-op ASR provider used when asr.enabled=false (text-only mode)."""

from __future__ import annotations

from collections.abc import AsyncIterator

from runtime.contracts import AudioChunk, Transcript
from runtime.providers.asr.base import BaseASRProvider


class OffASRProvider(BaseASRProvider):
    """Consumes nothing and emits no transcripts."""

    provider_id = "off"
    display_name = "关闭语音识别"
    display_name_en = "ASR Off"
    protocol = "none"
    mode = "local"
    badge = "纯文本"
    badge_en = "Text-only"
    description = "仅通过文本输入对话，不启用麦克风识别。"
    description_en = "Text chat only with microphone recognition disabled."

    async def transcribe(self, stream: AsyncIterator[AudioChunk]) -> AsyncIterator[Transcript]:
        if False:  # pragma: no cover - async generator signature
            yield Transcript(text="")
        return
