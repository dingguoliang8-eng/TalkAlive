"""Lightweight local Markdown/JSON document retriever (zero external DB dependencies)."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from runtime.config import resolve_repo_path
from runtime.contracts import KnowledgeHit
from runtime.providers.base import ConfigField, ProbeResult, coerce_int
from runtime.providers.knowledge.base import BaseKnowledgeProvider

_LATIN_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_CJK_SPAN_RE = re.compile(r"[一-鿿]+")


def _tokenize(text: str) -> list[str]:
    lower = text.lower()
    tokens = _LATIN_TOKEN_RE.findall(lower)
    for span in _CJK_SPAN_RE.findall(lower):
        if len(span) == 1:
            tokens.append(span)
        else:
            tokens.extend(span[i : i + 2] for i in range(len(span) - 1))
            tokens.extend(list(span))
    return tokens


@dataclass(frozen=True)
class _DocChunk:
    source: str
    title: str
    content: str
    tf: Counter[str]
    length: int


class LocalDocsKnowledge(BaseKnowledgeProvider):
    """BM25-like keyword retriever over local .md, .txt, and .json documents."""

    provider_id = "local_docs"
    exclusive_group = "primary_kb"
    display_name = "内置本地知识库 (BM25)"
    display_name_en = "Local Docs (BM25)"
    protocol = "local-bm25"
    mode = "local"
    badge = "零依赖"
    badge_en = "Zero-dep"
    description = "直接检索本地 Markdown / TXT / JSON 文档，无需外部向量库。"
    description_en = "Lightweight BM25 retriever over local Markdown / TXT / JSON files."
    config_schema = (
        ConfigField(
            key="docs_dir",
            label="文档目录",
            label_en="Docs Directory",
            field_type="text",
            default="examples/knowledge",
            placeholder="examples/knowledge",
        ),
        ConfigField(
            key="top_k",
            label="默认召回 Top K",
            label_en="Default Top K",
            field_type="integer",
            default=3,
            min_value=1,
            max_value=20,
        ),
    )

    def __init__(self, docs_dir: Path | str | None = None, *, top_k: int = 3) -> None:
        self.docs_dir = Path(docs_dir) if docs_dir is not None else resolve_repo_path("examples/knowledge")
        self.top_k = top_k
        self._chunks: list[_DocChunk] = []
        self._df: Counter[str] = Counter()
        self._avg_len: float = 1.0
        self.reload()

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> LocalDocsKnowledge:
        p = params or {}
        docs_dir = str(p.get("docs_dir") or "examples/knowledge")
        return cls(
            resolve_repo_path(docs_dir),
            top_k=max(1, min(20, coerce_int(p.get("top_k"), 3))),
        )

    async def probe(self) -> ProbeResult:
        exists = self.docs_dir.exists()
        return ProbeResult(
            ok=exists,
            message=f"已索引 {len(self._chunks)} 个文档片段" if exists else f"目录不存在：{self.docs_dir}",
            details={"chunk_count": len(self._chunks)},
        )

    def reload(self) -> None:
        self._chunks = []
        self._df = Counter()
        if not self.docs_dir.exists():
            return

        for file_path in sorted(self.docs_dir.rglob("*")):
            if not file_path.is_file():
                continue
            suffix = file_path.suffix.lower()
            if suffix in {".md", ".txt"}:
                self._index_markdown(file_path)
            elif suffix == ".json":
                self._index_json(file_path)

        for chunk in self._chunks:
            for term in chunk.tf:
                self._df[term] += 1
        if self._chunks:
            self._avg_len = sum(c.length for c in self._chunks) / len(self._chunks)

    def _add_chunk(self, source: str, title: str, content: str) -> None:
        clean = content.strip()
        if not clean:
            return
        tokens = _tokenize(f"{title} {clean}")
        if not tokens:
            return
        self._chunks.append(_DocChunk(source=source, title=title, content=clean, tf=Counter(tokens), length=len(tokens)))

    def _index_markdown(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8", errors="ignore")
        rel = path.relative_to(self.docs_dir).as_posix()
        current_title = path.stem
        buf: list[str] = []
        for line in text.splitlines():
            if line.startswith("#"):
                if buf:
                    self._add_chunk(rel, current_title, "\n".join(buf))
                    buf = []
                current_title = line.lstrip("#").strip() or path.stem
            else:
                buf.append(line)
        if buf:
            self._add_chunk(rel, current_title, "\n".join(buf))

    def _index_json(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return
        rel = path.relative_to(self.docs_dir).as_posix()
        items = data if isinstance(data, list) else [data]
        for idx, item in enumerate(items):
            if isinstance(item, dict):
                title = str(item.get("title") or item.get("question") or f"{path.stem}#{idx}")
                body = str(item.get("content") or item.get("answer") or json.dumps(item, ensure_ascii=False))
                self._add_chunk(rel, title, body)
            else:
                self._add_chunk(rel, f"{path.stem}#{idx}", str(item))

    def retrieve(self, query: str, top_k: int = 3) -> list[KnowledgeHit]:
        if not self._chunks or top_k <= 0:
            return []
        q_tokens = _tokenize(query)
        if not q_tokens:
            return []

        n_docs = len(self._chunks)
        k1, b = 1.5, 0.75
        scored: list[tuple[float, _DocChunk]] = []

        for chunk in self._chunks:
            score = 0.0
            for term in set(q_tokens):
                tf = chunk.tf.get(term, 0)
                if tf == 0:
                    continue
                df = self._df.get(term, 0)
                idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
                denom = tf + k1 * (1.0 - b + b * (chunk.length / max(self._avg_len, 1.0)))
                score += idf * (tf * (k1 + 1.0)) / denom
            if score > 0.0:
                scored.append((score, chunk))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            KnowledgeHit(
                source=chunk.source,
                title=chunk.title,
                content=chunk.content,
                score=round(score, 4),
            )
            for score, chunk in scored[:top_k]
        ]
