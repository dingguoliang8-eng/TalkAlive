"""Avatar CRUD and emotion/background binding helpers."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from runtime.db.repos._common import AssetInUseError, _new_id, _now_iso, validate_rel_storage_dir


class AvatarsRepoMixin:
    """Mixin providing avatar crud and emotion/background binding helpers."""

    def _fmt_avatar(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["is_enabled"] = bool(d["is_enabled"])
        d["lip_sync_req"] = bool(d["lip_sync_req"])
        try:
            d["manifest"] = json.loads(d.pop("manifest_json") or "{}")
        except json.JSONDecodeError:
            d["manifest"] = {}
        raw_ep = d.get("default_emotion_profile_json")
        if isinstance(raw_ep, str) and raw_ep.strip():
            try:
                parsed_ep = json.loads(raw_ep)
                d["default_emotion_profile"] = parsed_ep if isinstance(parsed_ep, dict) else None
            except json.JSONDecodeError:
                d["default_emotion_profile"] = None
        else:
            d["default_emotion_profile_json"] = None
            d["default_emotion_profile"] = None
        raw_bg_def = d.get("default_background_config_json")
        if isinstance(raw_bg_def, str) and raw_bg_def.strip():
            try:
                parsed_bg_def = json.loads(raw_bg_def)
                d["default_background_config"] = parsed_bg_def if isinstance(parsed_bg_def, dict) else None
            except json.JSONDecodeError:
                d["default_background_config"] = None
        else:
            d["default_background_config_json"] = None
            d["default_background_config"] = None
        d.setdefault("bake_status", "ready")
        d.setdefault("bake_engine", "")
        d.setdefault("background_preset", "unknown")
        d["is_green_screen"] = str(d.get("background_preset") or "") == "green_screen"
        return d

    def list_avatars(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM avatars"
        if enabled_only:
            sql += " WHERE is_enabled = 1"
        sql += " ORDER BY CASE source_type WHEN 'builtin' THEN 0 ELSE 1 END, created_at ASC"
        with self._lock:
            rows = self._connect().execute(sql).fetchall()
            return [self._fmt_avatar(r) for r in rows]

    def get_avatar(self, avatar_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connect().execute(
                "SELECT * FROM avatars WHERE id = ? OR avatar_key = ? LIMIT 1", (avatar_id, avatar_id)
            ).fetchone()
            return self._fmt_avatar(row) if row else None

    def create_avatar(
        self,
        *,
        avatar_key: str,
        display_name: str,
        source_type: str,
        storage_dir: str,
        avatar_style: str = "realistic",
        lip_mode: str = "closed_lips",
        lip_sync_req: bool = True,
        fps: float = 25.0,
        state_count: int = 0,
        manifest: dict[str, Any] | None = None,
        bake_status: str = "ready",
        bake_engine: str = "",
        background_preset: str = "unknown",
        default_emotion_profile_json: str | None = None,
        default_background_config_json: str | None = None,
    ) -> dict[str, Any]:
        rel_dir = validate_rel_storage_dir(storage_dir)
        clean_key = (avatar_key or "").strip().lower()
        if not re.match(r"^[a-z0-9][a-z0-9_\-]{1,63}$", clean_key):
            raise ValueError("avatar_key must match [a-z0-9][a-z0-9_-]{1,63}")
        now = _now_iso()
        aid = _new_id("av")
        resolved_bg_preset = (
            str(background_preset or "").strip()
            or str((manifest or {}).get("background_preset") or "").strip()
            or "unknown"
        )
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO avatars (
                        id, avatar_key, display_name, source_type, storage_dir,
                        avatar_style, lip_mode, lip_sync_req, fps, state_count,
                        manifest_json, default_emotion_profile_json, default_background_config_json,
                        bake_status, bake_engine, background_preset,
                        is_enabled, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        aid,
                        clean_key,
                        (display_name or clean_key).strip()[:120],
                        source_type,
                        rel_dir,
                        avatar_style,
                        lip_mode,
                        1 if lip_sync_req else 0,
                        float(fps),
                        int(state_count),
                        json.dumps(manifest or {}, ensure_ascii=False),
                        default_emotion_profile_json,
                        default_background_config_json,
                        (bake_status or "ready").strip()[:32],
                        (bake_engine or "").strip()[:32],
                        resolved_bg_preset[:64],
                        now,
                        now,
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Avatar key {clean_key!r} already exists") from exc
        result = self.get_avatar(aid)
        assert result is not None
        return result

    def update_avatar(
        self,
        avatar_id: str,
        *,
        display_name: str | None = None,
        is_enabled: bool | None = None,
        bake_status: str | None = None,
        bake_engine: str | None = None,
        background_preset: str | None = None,
        manifest: dict[str, Any] | None = None,
        state_count: int | None = None,
        fps: float | None = None,
        default_emotion_profile_json: str | None = "__KEEP__",
        default_background_config_json: str | None = "__KEEP__",
    ) -> dict[str, Any]:
        current = self.get_avatar(avatar_id)
        if current is None:
            raise KeyError("Avatar not found")
        if is_enabled is False and current["is_enabled"]:
            with self._lock:
                ref_rows = self._connect().execute(
                    "SELECT id, name FROM roles WHERE avatar_id = ? ORDER BY is_default DESC, created_at ASC",
                    (current["id"],),
                ).fetchall()
            if ref_rows:
                ref_roles = [{"id": r["id"], "name": r["name"]} for r in ref_rows]
                names = "、".join(r["name"] for r in ref_roles[:3])
                suffix = f" 等 {len(ref_roles)} 个角色" if len(ref_roles) > 3 else ""
                raise AssetInUseError(
                    f"该形象正被角色「{names}」{suffix}引用，请先切换关联角色后再停用",
                    code="AVATAR_IN_USE",
                    roles=ref_roles,
                )
        next_name = display_name.strip()[:120] if display_name is not None and display_name.strip() else current["display_name"]
        next_enabled = current["is_enabled"] if is_enabled is None else bool(is_enabled)
        next_bake_status = current["bake_status"] if bake_status is None else str(bake_status).strip()[:32]
        next_bake_engine = current["bake_engine"] if bake_engine is None else str(bake_engine).strip()[:32]
        next_bg_preset = current["background_preset"] if background_preset is None else str(background_preset).strip()[:64]
        next_manifest = current["manifest"] if manifest is None else manifest
        next_state_count = current["state_count"] if state_count is None else int(state_count)
        next_fps = current["fps"] if fps is None else float(fps)
        next_ep_json = (
            current.get("default_emotion_profile_json")
            if default_emotion_profile_json == "__KEEP__"
            else default_emotion_profile_json
        )
        next_bg_def_json = (
            current.get("default_background_config_json")
            if default_background_config_json == "__KEEP__"
            else default_background_config_json
        )
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                UPDATE avatars
                SET display_name = ?, is_enabled = ?, bake_status = ?, bake_engine = ?,
                    background_preset = ?, manifest_json = ?, state_count = ?, fps = ?,
                    default_emotion_profile_json = ?, default_background_config_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    next_name,
                    1 if next_enabled else 0,
                    next_bake_status,
                    next_bake_engine,
                    next_bg_preset,
                    json.dumps(next_manifest or {}, ensure_ascii=False),
                    next_state_count,
                    next_fps,
                    next_ep_json,
                    next_bg_def_json,
                    now,
                    current["id"],
                ),
            )
            conn.commit()
        updated = self.get_avatar(current["id"])
        assert updated is not None
        return updated

    def set_avatar_emotion_profile(self, avatar_id: str, profile: dict[str, Any] | None) -> dict[str, Any]:
        raw = json.dumps(profile, ensure_ascii=False) if profile is not None else None
        return self.update_avatar(avatar_id, default_emotion_profile_json=raw)

    def set_avatar_background_config(self, avatar_id: str, config: dict[str, Any] | None) -> dict[str, Any]:
        raw = json.dumps(config, ensure_ascii=False) if config is not None else None
        return self.update_avatar(avatar_id, default_background_config_json=raw)

    def set_avatar_background_preset(self, avatar_id: str, preset: str) -> dict[str, Any]:
        clean = str(preset or "").strip().lower()
        if clean not in {"green_screen", "real_scene"}:
            raise ValueError("background_preset must be 'green_screen' or 'real_scene'")
        current = self.get_avatar(avatar_id)
        if current is None:
            raise KeyError("Avatar not found")
        next_manifest = dict(current.get("manifest") or {})
        next_manifest["background_preset"] = clean
        next_manifest["chroma_key_recommended"] = clean == "green_screen"
        if clean == "green_screen":
            next_manifest.setdefault("default_key_color", "#00FF00")
            next_bg_def_json: str | None = "__KEEP__"
        else:
            next_manifest.pop("default_key_color", None)
            existing_cfg = current.get("default_background_config")
            if isinstance(existing_cfg, dict):
                cleared_ck = dict(existing_cfg.get("chroma_key") or {})
                cleared_ck["enabled"] = False
                cleared_cfg = {"background_id": None, "chroma_key": cleared_ck}
                next_bg_def_json = json.dumps(cleared_cfg, ensure_ascii=False)
            else:
                next_bg_def_json = None
        return self.update_avatar(
            avatar_id,
            background_preset=clean,
            manifest=next_manifest,
            default_background_config_json=next_bg_def_json,
        )

    def delete_avatar(self, avatar_id: str) -> dict[str, Any]:
        current = self.get_avatar(avatar_id)
        if current is None:
            raise KeyError("Avatar not found")
        if current["source_type"] == "builtin":
            raise ValueError("Built-in avatars cannot be deleted")
        with self._lock:
            conn = self._connect()
            used = conn.execute("SELECT COUNT(*) FROM roles WHERE avatar_id = ?", (current["id"],)).fetchone()[0]
            if used > 0:
                raise ValueError("Avatar is referenced by one or more roles; reassign them first")
            conn.execute("DELETE FROM avatars WHERE id = ?", (current["id"],))
            conn.commit()
        return current
