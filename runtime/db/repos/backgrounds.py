"""Background asset CRUD and cross-table reference guard helpers."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from runtime.db.repos._common import BackgroundInUseError, _new_id, _now_iso, validate_safe_filename


class BackgroundsRepoMixin:
    """Mixin providing background asset crud and cross-table reference guard helpers."""

    def _fmt_background(self, row: sqlite3.Row, ref_count: int = 0) -> dict[str, Any]:
        d = dict(row)
        fname = str(d.get("filename") or "")
        bg_id = str(d.get("id") or "")
        is_builtin_bg = bg_id.startswith("bg_official_") or (
            bool(fname)
            and "/" not in fname
            and "\\" not in fname
            and ".." not in fname
            and (self.base_dir / "assets" / "backgrounds" / fname).is_file()
        )
        d["url"] = f"/assets/backgrounds/{fname}" if is_builtin_bg else f"/data/backgrounds/{fname}"
        d["is_builtin"] = is_builtin_bg
        d["ref_count"] = int(ref_count)
        return d

    def list_roles_using_background(self, bg_id: str) -> list[dict[str, str]]:
        refs: list[dict[str, str]] = []
        with self._lock:
            rows = self._connect().execute(
                "SELECT id, name, background_config_json FROM roles WHERE background_config_json IS NOT NULL"
            ).fetchall()
        for row in rows:
            raw = row["background_config_json"]
            if not raw:
                continue
            try:
                cfg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(cfg, dict) and str(cfg.get("background_id") or "") == bg_id:
                refs.append({"id": str(row["id"]), "name": str(row["name"])})
        return refs

    def list_avatars_using_background(self, bg_id: str) -> list[dict[str, str]]:
        refs: list[dict[str, str]] = []
        with self._lock:
            rows = self._connect().execute(
                "SELECT id, display_name, default_background_config_json FROM avatars WHERE default_background_config_json IS NOT NULL"
            ).fetchall()
        for row in rows:
            raw = row["default_background_config_json"]
            if not raw:
                continue
            try:
                cfg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(cfg, dict) and str(cfg.get("background_id") or "") == bg_id:
                refs.append({"id": str(row["id"]), "name": str(row["display_name"])})
        return refs

    def list_backgrounds(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connect().execute(
                "SELECT * FROM backgrounds ORDER BY created_at DESC"
            ).fetchall()
            role_rows = self._connect().execute(
                "SELECT background_config_json FROM roles WHERE background_config_json IS NOT NULL"
            ).fetchall()
            av_rows = self._connect().execute(
                "SELECT default_background_config_json FROM avatars WHERE default_background_config_json IS NOT NULL"
            ).fetchall()
        role_counts: dict[str, int] = {}
        for r in role_rows:
            try:
                cfg = json.loads(r["background_config_json"] or "{}")
            except json.JSONDecodeError:
                continue
            if isinstance(cfg, dict):
                bid = str(cfg.get("background_id") or "").strip()
                if bid:
                    role_counts[bid] = role_counts.get(bid, 0) + 1
        av_counts: dict[str, int] = {}
        for r in av_rows:
            try:
                cfg = json.loads(r["default_background_config_json"] or "{}")
            except json.JSONDecodeError:
                continue
            if isinstance(cfg, dict):
                bid = str(cfg.get("background_id") or "").strip()
                if bid:
                    av_counts[bid] = av_counts.get(bid, 0) + 1
        result: list[dict[str, Any]] = []
        for r in rows:
            bid = r["id"]
            rc = role_counts.get(bid, 0)
            ac = av_counts.get(bid, 0)
            item = self._fmt_background(r, rc + ac)
            item["role_ref_count"] = rc
            item["avatar_ref_count"] = ac
            result.append(item)
        return result

    def get_background(self, bg_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connect().execute(
                "SELECT * FROM backgrounds WHERE id = ? LIMIT 1", (bg_id,)
            ).fetchone()
        if row is None:
            return None
        role_refs = self.list_roles_using_background(row["id"])
        av_refs = self.list_avatars_using_background(row["id"])
        item = self._fmt_background(row, len(role_refs) + len(av_refs))
        item["role_ref_count"] = len(role_refs)
        item["avatar_ref_count"] = len(av_refs)
        return item

    def get_background_by_filename(self, filename: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connect().execute(
                "SELECT * FROM backgrounds WHERE filename = ? LIMIT 1", (filename,)
            ).fetchone()
        if row is None:
            return None
        role_refs = self.list_roles_using_background(row["id"])
        av_refs = self.list_avatars_using_background(row["id"])
        item = self._fmt_background(row, len(role_refs) + len(av_refs))
        item["role_ref_count"] = len(role_refs)
        item["avatar_ref_count"] = len(av_refs)
        return item

    def create_background(
        self,
        *,
        display_name: str,
        filename: str,
        mime_type: str,
        width: int,
        height: int,
        size_bytes: int,
    ) -> dict[str, Any]:
        clean_name = (display_name or "").strip()
        if not clean_name:
            raise ValueError("display_name is required")
        bg_id = _new_id("bg")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO backgrounds (
                        id, display_name, filename, mime_type, width, height, size_bytes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        bg_id,
                        clean_name[:120],
                        filename,
                        mime_type,
                        int(width),
                        int(height),
                        int(size_bytes),
                        now,
                        now,
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Background filename {filename!r} already exists") from exc
        created = self.get_background(bg_id)
        assert created is not None
        return created

    def update_background(self, bg_id: str, *, display_name: str) -> dict[str, Any]:
        if self.get_background(bg_id) is None:
            raise KeyError("Background not found")
        clean = (display_name or "").strip()
        if not clean:
            raise ValueError("display_name is required")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                "UPDATE backgrounds SET display_name = ?, updated_at = ? WHERE id = ?",
                (clean[:120], now, bg_id),
            )
            conn.commit()
        updated = self.get_background(bg_id)
        assert updated is not None
        return updated

    def delete_background(self, bg_id: str) -> dict[str, Any]:
        current = self.get_background(bg_id)
        if current is None:
            raise KeyError("Background not found")
        role_refs = self.list_roles_using_background(bg_id)
        av_refs = self.list_avatars_using_background(bg_id)
        if role_refs or av_refs:
            parts: list[str] = []
            if av_refs:
                av_names = ", ".join(r["name"] for r in av_refs[:5])
                parts.append(f"形象（{av_names}）")
            if role_refs:
                r_names = ", ".join(r["name"] for r in role_refs[:5])
                parts.append(f"角色（{r_names}）")
            raise BackgroundInUseError(
                f"该背景正被{'、'.join(parts)}引用，请先解绑或切换背景后再删除",
                roles=role_refs,
                avatars=av_refs,
            )
        with self._lock:
            conn = self._connect()
            conn.execute("DELETE FROM backgrounds WHERE id = ?", (bg_id,))
            conn.commit()
        return current
