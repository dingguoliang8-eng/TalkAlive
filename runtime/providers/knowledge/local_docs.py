"""Lightweight local Markdown/JSON document retriever (zero external DB dependencies)."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from runtime.config import resolve_repo_path
from runtime.contracts import KnowledgeHit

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


class LocalDocsKnowledge:
    """BM25-like keyword retriever over local .md, .txt, and .json documents."""

    def __init__(self, docs_dir: Path | str | None = None) -> None:
        self.docs_dir = Path(docs_dir) if docs_dir is not None else resolve_repo_path("examples/knowledge")
        self._chunks: list[_DocChunk] = []
        self._df: Counter[str] = Counter()
        self._avg_len: float = 1.0
        self.reload()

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
