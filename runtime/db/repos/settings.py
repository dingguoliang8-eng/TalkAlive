"""Non-sensitive key/value runtime settings CRUD helpers."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from runtime.db.repos._common import _KEY_LIKE_NAME_RE, _SECRET_VALUE_RE, _now_iso


class SettingsRepoMixin:
    """Mixin providing non-sensitive key/value runtime settings crud helpers."""

    def _guard_non_secret(self, key: str, value: Any, is_secret: bool) -> None:
        if is_secret:
            raise ValueError("Phase 1 forbids persisting secrets (is_secret=1) to SQLite; API keys stay in memory/env only")
        if _KEY_LIKE_NAME_RE.search(key):
            raise ValueError(f"Refusing to persist secret/API key setting {key!r} to SQLite")
        serialized = json.dumps(value, ensure_ascii=False)
        if _SECRET_VALUE_RE.search(serialized):
            raise ValueError("Refusing to persist plaintext API key value to SQLite")

    def set_setting(self, key: str, value: Any, *, is_secret: bool = False) -> None:
        clean_key = (key or "").strip()
        if not clean_key:
            raise ValueError("Setting key is required")
        self._guard_non_secret(clean_key, value, is_secret)
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                INSERT INTO settings (key, value_json, is_secret, updated_at)
                VALUES (?, ?, 0, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, is_secret = 0, updated_at = excluded.updated_at
                """,
                (clean_key, json.dumps(value, ensure_ascii=False), now),
            )
            conn.commit()

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._connect().execute(
                "SELECT value_json FROM settings WHERE key = ? AND is_secret = 0 LIMIT 1", (key,)
            ).fetchone()
            if row is None:
                return default
            try:
                return json.loads(row["value_json"])
            except json.JSONDecodeError:
                return default

    def list_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._connect().execute(
                "SELECT key, value_json FROM settings WHERE is_secret = 0 ORDER BY key ASC"
            ).fetchall()
            out: dict[str, Any] = {}
            for row in rows:
                try:
                    out[row["key"]] = json.loads(row["value_json"])
                except json.JSONDecodeError:
                    continue
            return out
