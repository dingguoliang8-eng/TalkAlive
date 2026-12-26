"""No-op Knowledge provider used when knowledge.enabled=false."""

from __future__ import annotations

from runtime.contracts import KnowledgeHit
from runtime.providers.knowledge.base import BaseKnowledgeProvider


class OffKnowledgeProvider(BaseKnowledgeProvider):
    """Always returns an empty list."""

    provider_id = "off"
    display_name = "关闭知识库"
    display_name_en = "Knowledge Off"
    protocol = "none"
    mode = "local"
    badge = "已关闭"
    badge_en = "Disabled"
    description = "不进行外部知识库召回。"
    description_en = "Disable external knowledge retrieval."

    def retrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
        return []
