"""RAGFlow HTTP knowledge retriever plugin (local Docker or self-hosted RAGFlow)."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from runtime.contracts import KnowledgeHit
from runtime.providers.base import (
    ConfigField,
    ProbeResult,
    coerce_float,
    coerce_int,
    parse_csv_or_list,
    should_trust_env,
    validate_http_url,
)
from runtime.providers.knowledge.base import BaseKnowledgeProvider

logger = logging.getLogger(__name__)


class RAGFlowKnowledgeProvider(BaseKnowledgeProvider):
    """Retrieves context chunks from a RAGFlow server via its REST API."""

    provider_id = "ragflow"
    exclusive_group = "primary_kb"
    display_name = "RAGFlow (Docker / 自建)"
    display_name_en = "RAGFlow (Docker / Self-hosted)"
    protocol = "ragflow-rest"
    mode = "local"
    badge = "企业级 RAG"
    badge_en = "RAG Engine"
    description = "接入本地 Docker 或自建 RAGFlow，支持文档深度解析与混合召回。"
    description_en = "Connect local Docker or self-hosted RAGFlow for hybrid document retrieval."
    requires_api_key = True
    config_schema = (
        ConfigField(
            key="base_url",
            label="RAGFlow 服务地址",
            label_en="RAGFlow Base URL",
            field_type="url",
            default="http://127.0.0.1:9380",
            required=True,
            placeholder="http://127.0.0.1:9380",
        ),
        ConfigField(
            key="dataset_ids",
            label="默认数据集 ID（逗号分隔）",
            label_en="Default Dataset IDs (comma-separated)",
            field_type="csv",
            default="",
            placeholder="ds_id_1, ds_id_2",
        ),
        ConfigField(
            key="similarity_threshold",
            label="相似度阈值",
            label_en="Similarity Threshold",
            field_type="number",
            default=0.2,
            min_value=0.0,
            max_value=1.0,
            step=0.05,
        ),
        ConfigField(
            key="top_k",
            label="召回 Top K",
            label_en="Top K",
            field_type="integer",
            default=3,
            min_value=1,
            max_value=20,
        ),
        ConfigField(
            key="timeout_s",
            label="超时（秒）",
            label_en="Timeout (s)",
            field_type="number",
            default=10.0,
            min_value=1.0,
            max_value=60.0,
            step=1.0,
        ),
    )

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:9380",
        api_key: str = "",
        dataset_ids: list[str] | None = None,
        similarity_threshold: float = 0.2,
        top_k: int = 3,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sync_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = validate_http_url(base_url, allow_empty=True)
        self.api_key = api_key.strip()
        self.dataset_ids = [d.strip() for d in (dataset_ids or []) if d and d.strip()]
        self.similarity_threshold = similarity_threshold
        self.top_k = top_k
        self.timeout_s = timeout_s
        self._transport = transport
        self._sync_transport = sync_transport
        self._async_client: httpx.AsyncClient | None = None
        self._async_client_url: str = ""

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> RAGFlowKnowledgeProvider:
        p = params or {}
        return cls(
            base_url=str(p.get("base_url") or "http://127.0.0.1:9380"),
            api_key=api_key,
            dataset_ids=parse_csv_or_list(p.get("dataset_ids")),
            similarity_threshold=max(0.0, min(1.0, coerce_float(p.get("similarity_threshold"), 0.2))),
            top_k=max(1, min(20, coerce_int(p.get("top_k"), 3))),
            timeout_s=max(1.0, coerce_float(p.get("timeout_s"), 10.0)),
        )

    def _get_async_client(self, base_url: str) -> httpx.AsyncClient:
        if self._async_client is None or self._async_client.is_closed or self._async_client_url != base_url:
            self._async_client_url = base_url
            self._async_client = httpx.AsyncClient(
                timeout=self.timeout_s,
                trust_env=should_trust_env(base_url),
                transport=self._transport,
            )
        return self._async_client

    async def aclose(self) -> None:
        client = self._async_client
        self._async_client = None
        if client is not None and not client.is_closed:
            await client.aclose()

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _parse_hits(self, body: Any, limit: int) -> list[KnowledgeHit]:
        if not isinstance(body, dict) or body.get("code", 0) != 0:
            logger.warning(
                "RAGFlow retrieval returned non-zero code: %s",
                body.get("message") if isinstance(body, dict) else body,
            )
            return []
        data = body.get("data") or {}
        chunks = data.get("chunks") if isinstance(data, dict) else []
        if not isinstance(chunks, list):
            return []
        hits: list[KnowledgeHit] = []
        for ch in chunks[:limit]:
            if not isinstance(ch, dict):
                continue
            content = str(ch.get("content") or ch.get("content_with_weight") or "").strip()
            if not content:
                continue
            source = str(ch.get("document_keyword") or ch.get("document_id") or "ragflow")
            title = str(ch.get("document_keyword") or ch.get("id") or "RAGFlow Chunk")
            try:
                score = float(ch.get("similarity") or ch.get("vector_similarity") or 0.0)
            except (TypeError, ValueError):
                score = 0.0
            hits.append(KnowledgeHit(source=source, title=title, content=content, score=score))
        return hits

    def _parse_datasets(self, body: Any) -> list[dict[str, Any]]:
        if not isinstance(body, dict) or body.get("code", 0) != 0:
            msg = body.get("message") if isinstance(body, dict) else "Invalid RAGFlow response"
            raise RuntimeError(str(msg or "RAGFlow API error"))
        raw_items = body.get("data") or []
        if not isinstance(raw_items, list):
            return []
        result: list[dict[str, Any]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            result.append(
                {
                    "id": str(item.get("id") or ""),
                    "name": str(item.get("name") or ""),
                    "document_count": int(item.get("document_count") or 0),
                    "chunk_count": int(item.get("chunk_count") or 0),
                }
            )
        return result

    def _build_retrieval_payload(self, clean_query: str, limit: int, dataset_ids: list[str] | None = None) -> dict[str, Any]:
        ds_ids = [d.strip() for d in (dataset_ids if dataset_ids is not None else self.dataset_ids) if d and d.strip()]
        return {
            "question": clean_query,
            "dataset_ids": ds_ids,
            "page": 1,
            "page_size": limit,
            "similarity_threshold": self.similarity_threshold,
            "top_k": limit,
        }

    def retrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
        clean_query = (query or "").strip()
        if not clean_query or not self.base_url or not self.dataset_ids:
            return []
        limit = top_k if top_k > 0 else self.top_k
        payload = self._build_retrieval_payload(clean_query, limit)
        url = f"{self.base_url}/api/v1/retrieval"
        try:
            with httpx.Client(
                timeout=self.timeout_s,
                trust_env=should_trust_env(self.base_url),
                transport=self._sync_transport,
            ) as client:
                resp = client.post(url, json=payload, headers=self._headers())
                resp.raise_for_status()
                body = resp.json()
        except Exception as exc:
            logger.warning("RAGFlow retrieval failed (%s): %s", url, exc)
            return []
        return self._parse_hits(body, limit)

    async def aretrieve(
        self,
        query: str,
        top_k: int = 3,
        *,
        dataset_ids: list[str] | None = None,
    ) -> list[KnowledgeHit]:
        clean_query = (query or "").strip()
        ds_ids = [d.strip() for d in (dataset_ids if dataset_ids is not None else self.dataset_ids) if d and d.strip()]
        if not clean_query or not self.base_url or not ds_ids:
            return []
        limit = top_k if top_k > 0 else self.top_k
        payload = self._build_retrieval_payload(clean_query, limit, dataset_ids=ds_ids)
        url = f"{self.base_url}/api/v1/retrieval"
        client = self._get_async_client(self.base_url)
        resp = await client.post(url, json=payload, headers=self._headers())
        resp.raise_for_status()
        body = resp.json()
        return self._parse_hits(body, limit)

    def list_datasets(self, page_size: int = 50) -> list[dict[str, Any]]:
        """Synchronously query available datasets from RAGFlow."""
        url_base = validate_http_url(self.base_url)
        url = f"{url_base}/api/v1/datasets"
        with httpx.Client(
            timeout=self.timeout_s,
            trust_env=should_trust_env(url_base),
            transport=self._sync_transport,
        ) as client:
            resp = client.get(url, params={"page": 1, "page_size": page_size}, headers=self._headers())
            resp.raise_for_status()
            body = resp.json()
        return self._parse_datasets(body)

    async def alist_datasets(self, page_size: int = 50) -> list[dict[str, Any]]:
        """Asynchronously query available datasets from RAGFlow (safe inside FastAPI async routes)."""
        url_base = validate_http_url(self.base_url)
        url = f"{url_base}/api/v1/datasets"
        client = self._get_async_client(url_base)
        resp = await client.get(url, params={"page": 1, "page_size": page_size}, headers=self._headers())
        resp.raise_for_status()
        body = resp.json()
        return self._parse_datasets(body)

    async def probe(self) -> ProbeResult:
        started = time.monotonic()
        try:
            datasets = await self.alist_datasets(page_size=50)
            latency = (time.monotonic() - started) * 1000.0
            return ProbeResult(
                ok=True,
                message=f"连接成功，发现 {len(datasets)} 个数据集",
                latency_ms=latency,
                details={"datasets": datasets},
            )
        except Exception as exc:
            return ProbeResult(
                ok=False,
                message=f"无法连接 RAGFlow ({self.base_url})：{exc}",
                latency_ms=(time.monotonic() - started) * 1000.0,
            )
