"""LLM provider Protocol."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol

from runtime.contracts import LLMEvent


class LLMProvider(Protocol):
    """Streaming LLM provider supporting text deltas and function calls."""

    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        deadline: float | None = None,
    ) -> AsyncIterator[LLMEvent]: ...
