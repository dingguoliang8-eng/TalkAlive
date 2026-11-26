"""Knowledge provider Protocol."""

from __future__ import annotations

from typing import Protocol

from runtime.contracts import KnowledgeHit


class KnowledgeProvider(Protocol):
    """Retrieves relevant context chunks for a user query."""

    def retrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]: ...
