"""Knowledge provider ABC superclass."""

from __future__ import annotations

import asyncio
from abc import abstractmethod

from runtime.contracts import KnowledgeHit
from runtime.providers.base import BaseProvider


class BaseKnowledgeProvider(BaseProvider):
    """Retrieves relevant context chunks for a user query."""

    slot = "knowledge"
    exclusive_group: str = ""

    @abstractmethod
    def retrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
        """Synchronously retrieve top-k matching knowledge chunks."""
        ...

    async def aretrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
        """Async-safe retrieval hook; HTTP subclasses should override with AsyncClient."""
        return await asyncio.to_thread(self.retrieve, query, top_k)


KnowledgeProvider = BaseKnowledgeProvider
