"""Voice asset CRUD and reference-count guard helpers."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from runtime.db.repos._common import ALLOWED_VOICE_PROVIDERS_P1, VoiceInUseError, _new_id, _now_iso


class VoicesRepoMixin:
    """Mixin providing voice asset crud and reference-count guard helpers."""

    def _fmt_voice(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["is_builtin"] = bool(d["is_builtin"])
        d["is_enabled"] = bool(d["is_enabled"])
        try:
            d["config"] = json.loads(d.pop("config_json") or "{}")
        except json.JSONDecodeError:
            d["config"] = {}
        return d

    def list_voices(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM voices"
        if enabled_only:
            sql += " WHERE is_enabled = 1"
        sql += " ORDER BY is_builtin DESC, created_at ASC"
        with self._lock:
            rows = self._connect().execute(sql).fetchall()
            return [self._fmt_voice(r) for r in rows]

    def get_voice(self, voice_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connect().execute(
                "SELECT * FROM voices WHERE id = ? OR voice_key = ? LIMIT 1", (voice_id, voice_id)
            ).fetchone()
            return self._fmt_voice(row) if row else None

    def create_voice(
        self,
        *,
        voice_key: str,
        display_name: str,
        provider: str,
        provider_voice: str,
        language: str = "zh",
        rate: str = "+0%",
        sample_text: str = "",
        config: dict[str, Any] | None = None,
        is_enabled: bool = True,
        allowed_providers: set[str] | frozenset[str] | None = None,
    ) -> dict[str, Any]:
        allowed = allowed_providers if allowed_providers is not None else ALLOWED_VOICE_PROVIDERS_P1
        if provider not in allowed:
            raise ValueError(
                f"Provider {provider!r} is not supported (allowed: {', '.join(sorted(allowed))})"
            )
        clean_key = (voice_key or "").strip().lower()
        if not re.match(r"^[a-z0-9][a-z0-9_\-]{1,63}$", clean_key):
            raise ValueError("voice_key must match [a-z0-9][a-z0-9_-]{1,63}")
        vid = _new_id("vc")
        now = _now_iso()
        config_json = json.dumps(config or {}, ensure_ascii=False)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO voices (
                        id, voice_key, display_name, provider, provider_voice,
                        language, rate, sample_text, config_json, is_builtin, is_enabled,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (
                        vid,
                        clean_key,
                        (display_name or clean_key).strip()[:120],
                        provider,
                        provider_voice.strip()[:120],
                        (language or "zh").strip()[:16],
                        (rate or "+0%").strip()[:16],
                        (sample_text or "")[:500],
                        config_json,
                        1 if is_enabled else 0,
                        now,
                        now,
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Voice key {clean_key!r} already exists") from exc
        result = self.get_voice(vid)
        assert result is not None
        return result

    def update_voice(
        self,
        voice_id: str,
        *,
        display_name: str | None = None,
        provider_voice: str | None = None,
        language: str | None = None,
        rate: str | None = None,
        sample_text: str | None = None,
        is_enabled: bool | None = None,
    ) -> dict[str, Any]:
        current = self.get_voice(voice_id)
        if current is None:
            raise KeyError("Voice not found")
        if is_enabled is False and current["is_enabled"]:
            with self._lock:
                ref_rows = self._connect().execute(
                    "SELECT id, name FROM roles WHERE voice_id = ? ORDER BY is_default DESC, created_at ASC",
                    (current["id"],),
                ).fetchall()
            if ref_rows:
                ref_roles = [{"id": r["id"], "name": r["name"]} for r in ref_rows]
                names = "、".join(r["name"] for r in ref_roles[:3])
                suffix = f" 等 {len(ref_roles)} 个角色" if len(ref_roles) > 3 else ""
                raise VoiceInUseError(
                    f"该音色正被角色「{names}」{suffix}引用，请先为相关角色切换其他音色后再停用",
                    code="VOICE_IN_USE",
                    roles=ref_roles,
                )
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                UPDATE voices
                SET display_name = ?, provider_voice = ?, language = ?, rate = ?,
                    sample_text = ?, is_enabled = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    display_name.strip()[:120] if display_name is not None and display_name.strip() else current["display_name"],
                    provider_voice.strip()[:120] if provider_voice is not None and provider_voice.strip() else current["provider_voice"],
                    language.strip()[:16] if language is not None and language.strip() else current["language"],
                    rate.strip()[:16] if rate is not None and rate.strip() else current["rate"],
                    sample_text[:500] if sample_text is not None else current["sample_text"],
                    1 if (current["is_enabled"] if is_enabled is None else bool(is_enabled)) else 0,
                    now,
                    current["id"],
                ),
            )
            conn.commit()
        updated = self.get_voice(current["id"])
        assert updated is not None
        return updated

    def delete_voice(self, voice_id: str) -> None:
        current = self.get_voice(voice_id)
        if current is None:
            raise KeyError("Voice not found")
        if current["is_builtin"]:
            raise ValueError("Built-in voices cannot be deleted")
        with self._lock:
            conn = self._connect()
            used = conn.execute("SELECT COUNT(*) FROM roles WHERE voice_id = ?", (current["id"],)).fetchone()[0]
            if used > 0:
                raise VoiceInUseError("该音色正被角色引用，请先为相关角色切换其他音色后再删除")
            conn.execute("DELETE FROM voices WHERE id = ?", (current["id"],))
            conn.commit()
