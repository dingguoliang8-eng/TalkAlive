"""LLM provider ABC superclass and streaming interrupt exception."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import AsyncIterator
from typing import Any

from runtime.contracts import LLMEvent
from runtime.providers.base import BaseProvider


class LLMInterrupted(RuntimeError):
    """Raised when an active LLM generation is proactively interrupted by caller.

    This represents normal barge-in / turn-cancellation control flow rather than an
    upstream provider error; callers should terminate the turn without retrying or
    emitting an error event.
    """


class BaseLLMProvider(BaseProvider):
    """Streaming LLM provider supporting text deltas, function calls, and stream interruption."""

    slot = "llm"

    @property
    def is_configured(self) -> bool:
        """Whether this LLM provider has the minimum credentials/settings needed to serve chat turns."""
        return True

    @abstractmethod
    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        deadline: float | None = None,
        *,
        request_id: str | None = None,
    ) -> AsyncIterator[LLMEvent]:
        """Stream LLMEvent deltas, tool calls, or error/completed markers."""
        ...

    async def interrupt(self, request_id: str | None = None) -> int:
        """Abort matching active generation(s) and close their upstream SSE connection(s).

        When ``request_id`` is ``None``, all active generations on this provider are interrupted.
        Returns the number of active generations interrupted.
        """
        return 0


LLMProvider = BaseLLMProvider
