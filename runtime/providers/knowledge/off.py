"""No-op Knowledge provider used when knowledge.enabled=false."""

from __future__ import annotations

from runtime.contracts import KnowledgeHit


class OffKnowledgeProvider:
    """Always returns an empty list."""

    def retrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
        return []
