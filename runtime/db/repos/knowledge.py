"""Local knowledge base and document metadata CRUD helpers."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from runtime.admin.security import sha256_hex
from runtime.db.repos._common import (
    ALLOWED_KB_EXTENSIONS,
    AssetInUseError,
    _new_id,
    _now_iso,
    _row_to_dict,
    validate_rel_storage_dir,
    validate_safe_filename,
)


class KnowledgeRepoMixin:
    """Mixin providing local knowledge base and document metadata crud helpers."""

    def _fmt_kb(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["is_enabled"] = bool(d["is_enabled"])
        return d

    def list_knowledge_bases(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connect().execute(
                """
                SELECT kb.*, (SELECT COUNT(*) FROM knowledge_docs kd WHERE kd.kb_id = kb.id) AS doc_count
                FROM knowledge_bases kb
                ORDER BY kb.created_at ASC
                """
            ).fetchall()
            return [self._fmt_kb(r) for r in rows]

    def get_knowledge_base(self, kb_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connect().execute(
                """
                SELECT kb.*, (SELECT COUNT(*) FROM knowledge_docs kd WHERE kd.kb_id = kb.id) AS doc_count
                FROM knowledge_bases kb
                WHERE kb.id = ? LIMIT 1
                """,
                (kb_id,),
            ).fetchone()
            return self._fmt_kb(row) if row else None

    def create_knowledge_base(
        self,
        *,
        name: str,
        description: str = "",
        top_k: int = 3,
        is_enabled: bool = True,
    ) -> dict[str, Any]:
        clean = (name or "").strip()
        if not clean:
            raise ValueError("Knowledge base name is required")
        kb_id = _new_id("kb")
        docs_dir = validate_rel_storage_dir(f"data/knowledge/{kb_id}")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO knowledge_bases (id, name, description, docs_dir, top_k, is_enabled, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (kb_id, clean[:120], (description or "")[:500], docs_dir, max(1, min(int(top_k), 20)), 1 if is_enabled else 0, now, now),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Knowledge base {clean!r} already exists") from exc
        result = self.get_knowledge_base(kb_id)
        assert result is not None
        return result

    def _roles_referencing_kb(self, kb_id: str) -> list[dict[str, str]]:
        with self._lock:
            rows = self._connect().execute(
                """
                SELECT id, name, knowledge_base_id, knowledge_bindings_json
                FROM roles
                WHERE knowledge_base_id = ?
                   OR (knowledge_bindings_json IS NOT NULL AND knowledge_bindings_json != '[]')
                ORDER BY is_default DESC, created_at ASC
                """,
                (kb_id,),
            ).fetchall()
        matched: list[dict[str, str]] = []
        for r in rows:
            hit = r["knowledge_base_id"] == kb_id
            if not hit:
                raw_json = r["knowledge_bindings_json"] or "[]"
                try:
                    bindings = json.loads(raw_json)
                except json.JSONDecodeError:
                    bindings = []
                if isinstance(bindings, list):
                    hit = any(
                        isinstance(b, dict)
                        and str(b.get("type") or "local").strip().lower() == "local"
                        and str(b.get("id") or "").strip() == kb_id
                        for b in bindings
                    )
            if hit:
                matched.append({"id": r["id"], "name": r["name"]})
        return matched

    def update_knowledge_base(
        self,
        kb_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        top_k: int | None = None,
        is_enabled: bool | None = None,
    ) -> dict[str, Any]:
        current = self.get_knowledge_base(kb_id)
        if current is None:
            raise KeyError("Knowledge base not found")
        if is_enabled is False and current["is_enabled"]:
            ref_roles = self._roles_referencing_kb(kb_id)
            if ref_roles:
                names = "、".join(r["name"] for r in ref_roles[:3])
                suffix = f" 等 {len(ref_roles)} 个角色" if len(ref_roles) > 3 else ""
                raise AssetInUseError(
                    f"该知识库正被角色「{names}」{suffix}引用，请先解绑相关角色后再停用",
                    code="KB_IN_USE",
                    roles=ref_roles,
                )
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE knowledge_bases
                    SET name = ?, description = ?, top_k = ?, is_enabled = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        name.strip()[:120] if name is not None and name.strip() else current["name"],
                        description[:500] if description is not None else current["description"],
                        max(1, min(int(top_k), 20)) if top_k is not None else current["top_k"],
                        1 if (current["is_enabled"] if is_enabled is None else bool(is_enabled)) else 0,
                        now,
                        kb_id,
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Knowledge base {name!r} already exists") from exc
        updated = self.get_knowledge_base(kb_id)
        assert updated is not None
        return updated

    def delete_knowledge_base(self, kb_id: str) -> dict[str, Any]:
        current = self.get_knowledge_base(kb_id)
        if current is None:
            raise KeyError("Knowledge base not found")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            role_rows = conn.execute(
                """
                SELECT id, knowledge_base_id, knowledge_bindings_json
                FROM roles
                WHERE knowledge_base_id = ?
                   OR (knowledge_bindings_json IS NOT NULL AND knowledge_bindings_json != '[]')
                """,
                (kb_id,),
            ).fetchall()
            for r in role_rows:
                raw_json = r["knowledge_bindings_json"] or "[]"
                try:
                    bindings = json.loads(raw_json)
                except json.JSONDecodeError:
                    bindings = []
                if not isinstance(bindings, list):
                    bindings = []
                filtered = [
                    b for b in bindings
                    if not (
                        isinstance(b, dict)
                        and str(b.get("type") or "local").strip().lower() == "local"
                        and str(b.get("id") or "").strip() == kb_id
                    )
                ]
                next_kb_id = r["knowledge_base_id"]
                if next_kb_id == kb_id:
                    next_kb_id = next(
                        (
                            str(b.get("id") or "").strip()
                            for b in filtered
                            if isinstance(b, dict)
                            and str(b.get("type") or "local").strip().lower() == "local"
                            and str(b.get("id") or "").strip()
                        ),
                        None,
                    )
                if len(filtered) != len(bindings) or next_kb_id != r["knowledge_base_id"]:
                    conn.execute(
                        "UPDATE roles SET knowledge_base_id = ?, knowledge_bindings_json = ?, updated_at = ? WHERE id = ?",
                        (next_kb_id, json.dumps(filtered, ensure_ascii=False), now, r["id"]),
                    )
            conn.execute("DELETE FROM knowledge_bases WHERE id = ?", (kb_id,))
            conn.commit()
        return current

    def list_knowledge_docs(self, kb_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connect().execute(
                "SELECT * FROM knowledge_docs WHERE kb_id = ? ORDER BY filename ASC", (kb_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_knowledge_doc(self, doc_id: str, *, kb_id: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            if kb_id:
                row = self._connect().execute(
                    "SELECT * FROM knowledge_docs WHERE id = ? AND kb_id = ? LIMIT 1", (doc_id, kb_id)
                ).fetchone()
            else:
                row = self._connect().execute(
                    "SELECT * FROM knowledge_docs WHERE id = ? LIMIT 1", (doc_id,)
                ).fetchone()
            return dict(row) if row else None

    def upsert_knowledge_doc(self, kb_id: str, filename: str, raw_bytes: bytes) -> dict[str, Any]:
        safe_name = validate_safe_filename(filename, allowed_exts=ALLOWED_KB_EXTENSIONS)
        ext = Path(safe_name).suffix.lower()
        content_sha = sha256_hex(raw_bytes.decode("utf-8"))
        size_bytes = len(raw_bytes)
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            existing = conn.execute(
                "SELECT id FROM knowledge_docs WHERE kb_id = ? AND filename = ? LIMIT 1", (kb_id, safe_name)
            ).fetchone()
            if existing is not None:
                doc_id = existing["id"]
                conn.execute(
                    """
                    UPDATE knowledge_docs SET ext = ?, content_sha256 = ?, size_bytes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (ext, content_sha, size_bytes, now, doc_id),
                )
            else:
                doc_id = _new_id("doc")
                conn.execute(
                    """
                    INSERT INTO knowledge_docs (id, kb_id, filename, ext, content_sha256, size_bytes, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (doc_id, kb_id, safe_name, ext, content_sha, size_bytes, now, now),
                )
            conn.commit()
        res = self.get_knowledge_doc(doc_id)
        assert res is not None
        return res

    def update_knowledge_doc_meta(
        self,
        doc_id: str,
        *,
        filename: str,
        raw_bytes: bytes,
    ) -> dict[str, Any]:
        safe_name = validate_safe_filename(filename, allowed_exts=ALLOWED_KB_EXTENSIONS)
        ext = Path(safe_name).suffix.lower()
        content_sha = sha256_hex(raw_bytes.decode("utf-8"))
        size_bytes = len(raw_bytes)
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE knowledge_docs
                    SET filename = ?, ext = ?, content_sha256 = ?, size_bytes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (safe_name, ext, content_sha, size_bytes, now, doc_id),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Document {safe_name!r} already exists in this knowledge base") from exc
        res = self.get_knowledge_doc(doc_id)
        if res is None:
            raise KeyError("Document not found")
        return res

    def delete_knowledge_doc(self, doc_id: str) -> dict[str, Any]:
        doc = self.get_knowledge_doc(doc_id)
        if doc is None:
            raise KeyError("Document not found")
        with self._lock:
            conn = self._connect()
            conn.execute("DELETE FROM knowledge_docs WHERE id = ?", (doc_id,))
            conn.commit()
        return doc
