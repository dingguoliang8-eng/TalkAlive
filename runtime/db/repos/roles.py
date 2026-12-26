"""Role CRUD, default switching, emotion override, and background binding."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from runtime.db.repos._common import (
    DEFAULT_SYSTEM_PROMPT,
    AssetDisabledError,
    _new_id,
    _now_iso,
    _parse_knowledge_bindings,
)


class RolesRepoMixin:
    """Mixin providing role crud, default switching, emotion override, and background binding."""

    def _fmt_role(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["is_default"] = bool(d["is_default"])
        d["is_enabled"] = bool(d["is_enabled"])
        d["asr_config_id"] = d.get("asr_config_id") or None
        d["llm_config_id"] = d.get("llm_config_id") or None
        d["tts_config_id"] = d.get("tts_config_id") or None
        d["lipsync_config_id"] = d.get("lipsync_config_id") or None
        raw_voice_cfg = d.pop("voice_config_json", "{}")
        try:
            parsed_vc = json.loads(raw_voice_cfg or "{}")
            d["voice_config"] = parsed_vc if isinstance(parsed_vc, dict) else {}
        except json.JSONDecodeError:
            d["voice_config"] = {}
        raw_bindings = d.pop("knowledge_bindings_json", "[]")
        d["knowledge_bindings"] = _parse_knowledge_bindings(raw_bindings, d.get("knowledge_base_id"))
        raw_eo = d.get("emotion_override_json")
        if isinstance(raw_eo, str) and raw_eo.strip():
            try:
                parsed_eo = json.loads(raw_eo)
                d["emotion_override"] = parsed_eo if isinstance(parsed_eo, dict) else None
            except json.JSONDecodeError:
                d["emotion_override"] = None
        else:
            d["emotion_override_json"] = None
            d["emotion_override"] = None
        raw_bg = d.get("background_config_json")
        if isinstance(raw_bg, str) and raw_bg.strip():
            try:
                parsed_bg = json.loads(raw_bg)
                d["background_config"] = parsed_bg if isinstance(parsed_bg, dict) else None
            except json.JSONDecodeError:
                d["background_config"] = None
        else:
            d["background_config_json"] = None
            d["background_config"] = None
        raw_av_bg = d.get("avatar_default_background_config_json")
        if isinstance(raw_av_bg, str) and raw_av_bg.strip():
            try:
                parsed_av_bg = json.loads(raw_av_bg)
                d["avatar_default_background_config"] = parsed_av_bg if isinstance(parsed_av_bg, dict) else None
            except json.JSONDecodeError:
                d["avatar_default_background_config"] = None
        else:
            d["avatar_default_background_config_json"] = None
            d["avatar_default_background_config"] = None
        return d

    def _role_select(self, where: str = "", params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        sql = f"""
            SELECT r.*,
                   a.avatar_key, a.display_name AS avatar_name, a.avatar_style, a.lip_mode,
                   a.background_preset AS avatar_background_preset,
                   a.default_background_config_json AS avatar_default_background_config_json,
                   a.bake_status AS avatar_bake_status,
                   v.voice_key, v.display_name AS voice_name, v.provider AS tts_provider,
                   v.provider_voice, v.language AS voice_language, v.config_json AS voice_config_json,
                   kb.name AS knowledge_base_name, kb.docs_dir AS knowledge_docs_dir, kb.top_k AS knowledge_top_k
            FROM roles r
            JOIN avatars a ON a.id = r.avatar_id
            JOIN voices v ON v.id = r.voice_id
            LEFT JOIN knowledge_bases kb ON kb.id = r.knowledge_base_id
            {where}
            ORDER BY r.is_default DESC, r.created_at ASC
        """
        rows = self._connect().execute(sql, params).fetchall()
        return [self._fmt_role(r) for r in rows]

    def list_roles(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            return self._role_select("WHERE r.is_enabled = 1" if enabled_only else "")

    def get_role(self, role_id: str) -> dict[str, Any] | None:
        with self._lock:
            rows = self._role_select("WHERE r.id = ?", (role_id,))
            return rows[0] if rows else None

    def get_default_role(self) -> dict[str, Any] | None:
        with self._lock:
            rows = self._role_select("WHERE r.is_default = 1")
            if rows:
                return rows[0]
            all_rows = self._role_select("WHERE r.is_enabled = 1")
            return all_rows[0] if all_rows else None

    def create_role(
        self,
        *,
        name: str,
        avatar_id: str,
        voice_id: str,
        system_prompt: str,
        description: str = "",
        knowledge_base_id: str | None = None,
        knowledge_bindings: list[dict[str, Any]] | None = None,
        asr_config_id: str | None = None,
        llm_config_id: str | None = None,
        tts_config_id: str | None = None,
        lipsync_config_id: str | None = None,
        opening_line: str = "",
        emotion_profile: str = "demo_9state",
        is_enabled: bool = True,
    ) -> dict[str, Any]:
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Role name is required")
        rid = _new_id("role")
        now = _now_iso()
        norm_bindings = _parse_knowledge_bindings(knowledge_bindings, knowledge_base_id, strict=True)
        if knowledge_base_id and any(b["type"] == "ragflow" for b in norm_bindings):
            raise ValueError("不能同时开启本地知识库和 RAGFlow，请只选择其中一种知识库来源。")
        local_first = next((b["id"] for b in norm_bindings if b["type"] == "local"), None)
        kb_val = knowledge_base_id or local_first or None
        av = self.get_avatar(avatar_id)
        if av is not None and not av["is_enabled"]:
            raise AssetDisabledError("所选形象已停用，请先启用或选择其他形象", code="AVATAR_DISABLED")
        vc = self.get_voice(voice_id)
        if vc is not None and not vc["is_enabled"]:
            raise AssetDisabledError("所选音色已停用，请先启用或选择其他音色", code="VOICE_DISABLED")
        checked_kbs: set[str] = set()
        if kb_val:
            checked_kbs.add(kb_val)
        for b in norm_bindings:
            if b["type"] == "local":
                checked_kbs.add(b["id"])
        for kb_id in sorted(checked_kbs):
            kb = self.get_knowledge_base(kb_id)
            if kb is not None and not kb["is_enabled"]:
                raise AssetDisabledError(
                    f"知识库「{kb['name']}」已停用，请先启用或选择其他知识库",
                    code="KB_DISABLED",
                )
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO roles (
                        id, name, description, avatar_id, voice_id, knowledge_base_id,
                        system_prompt, opening_line, emotion_profile, is_default, is_enabled,
                        asr_config_id, llm_config_id, tts_config_id, lipsync_config_id,
                        knowledge_bindings_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid,
                        clean_name[:120],
                        (description or "")[:500],
                        avatar_id,
                        voice_id,
                        kb_val,
                        (system_prompt or DEFAULT_SYSTEM_PROMPT)[:8000],
                        (opening_line or "")[:500],
                        (emotion_profile or "demo_9state")[:64],
                        1 if is_enabled else 0,
                        asr_config_id or None,
                        llm_config_id or None,
                        tts_config_id or None,
                        lipsync_config_id or None,
                        json.dumps(norm_bindings, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Cannot create role (duplicate name or invalid asset reference): {exc}") from exc
        res = self.get_role(rid)
        assert res is not None
        return res

    def update_role(
        self,
        role_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        avatar_id: str | None = None,
        voice_id: str | None = None,
        knowledge_base_id: str | None = "__KEEP__",
        knowledge_bindings: list[dict[str, Any]] | None = None,
        asr_config_id: str | None = "__KEEP__",
        llm_config_id: str | None = "__KEEP__",
        tts_config_id: str | None = "__KEEP__",
        lipsync_config_id: str | None = "__KEEP__",
        system_prompt: str | None = None,
        opening_line: str | None = None,
        emotion_profile: str | None = None,
        is_enabled: bool | None = None,
    ) -> dict[str, Any]:
        current = self.get_role(role_id)
        if current is None:
            raise KeyError("Role not found")
        if is_enabled is False and current["is_default"]:
            raise ValueError("默认角色不能停用，请先将其他角色设为默认")
        if knowledge_bindings is not None:
            norm_bindings = _parse_knowledge_bindings(knowledge_bindings, None, strict=True)
            local_first = next((b["id"] for b in norm_bindings if b["type"] == "local"), None)
            next_kb = local_first
        else:
            next_kb = current["knowledge_base_id"] if knowledge_base_id == "__KEEP__" else (knowledge_base_id or None)
            if knowledge_base_id == "__KEEP__":
                norm_bindings = current["knowledge_bindings"]
            elif next_kb:
                other_ragflow = [b for b in current["knowledge_bindings"] if b["type"] == "ragflow"]
                if other_ragflow:
                    raise ValueError("该角色已开启 RAGFlow，不能同时开启本地知识库，请先关闭 RAGFlow。")
                norm_bindings = [{"type": "local", "id": next_kb}]
            else:
                norm_bindings = [b for b in current["knowledge_bindings"] if b["type"] == "ragflow"]
        next_avatar_id = avatar_id or current["avatar_id"]
        if next_avatar_id != current["avatar_id"]:
            av = self.get_avatar(next_avatar_id)
            if av is not None and not av["is_enabled"]:
                raise AssetDisabledError("所选形象已停用，请先启用或选择其他形象", code="AVATAR_DISABLED")
        next_voice_id = voice_id or current["voice_id"]
        if next_voice_id != current["voice_id"]:
            vc = self.get_voice(next_voice_id)
            if vc is not None and not vc["is_enabled"]:
                raise AssetDisabledError("所选音色已停用，请先启用或选择其他音色", code="VOICE_DISABLED")
        prev_local_kbs = {b["id"] for b in current["knowledge_bindings"] if b["type"] == "local"}
        if current.get("knowledge_base_id"):
            prev_local_kbs.add(str(current["knowledge_base_id"]))
        next_local_kbs = {b["id"] for b in norm_bindings if b["type"] == "local"}
        if next_kb:
            next_local_kbs.add(str(next_kb))
        for added_kb_id in sorted(next_local_kbs - prev_local_kbs):
            kb = self.get_knowledge_base(added_kb_id)
            if kb is not None and not kb["is_enabled"]:
                raise AssetDisabledError(
                    f"知识库「{kb['name']}」已停用，请先启用或选择其他知识库",
                    code="KB_DISABLED",
                )
        next_asr = current["asr_config_id"] if asr_config_id == "__KEEP__" else (asr_config_id or None)
        next_llm = current["llm_config_id"] if llm_config_id == "__KEEP__" else (llm_config_id or None)
        next_tts = current["tts_config_id"] if tts_config_id == "__KEEP__" else (tts_config_id or None)
        next_lipsync = current["lipsync_config_id"] if lipsync_config_id == "__KEEP__" else (lipsync_config_id or None)
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE roles
                    SET name = ?, description = ?, avatar_id = ?, voice_id = ?,
                        knowledge_base_id = ?, system_prompt = ?, opening_line = ?,
                        emotion_profile = ?, is_enabled = ?,
                        asr_config_id = ?, llm_config_id = ?, tts_config_id = ?, lipsync_config_id = ?,
                        knowledge_bindings_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        name.strip()[:120] if name is not None and name.strip() else current["name"],
                        description[:500] if description is not None else current["description"],
                        avatar_id or current["avatar_id"],
                        voice_id or current["voice_id"],
                        next_kb,
                        system_prompt[:8000] if system_prompt is not None else current["system_prompt"],
                        opening_line[:500] if opening_line is not None else current["opening_line"],
                        emotion_profile[:64] if emotion_profile is not None and emotion_profile.strip() else current["emotion_profile"],
                        1 if (current["is_enabled"] if is_enabled is None else bool(is_enabled)) else 0,
                        next_asr,
                        next_llm,
                        next_tts,
                        next_lipsync,
                        json.dumps(norm_bindings, ensure_ascii=False),
                        now,
                        role_id,
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Cannot update role: {exc}") from exc
        updated = self.get_role(role_id)
        assert updated is not None
        return updated

    def set_default_role(self, role_id: str) -> dict[str, Any]:
        if self.get_role(role_id) is None:
            raise KeyError("Role not found")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute("UPDATE roles SET is_default = 0 WHERE is_default = 1")
            conn.execute(
                "UPDATE roles SET is_default = 1, is_enabled = 1, updated_at = ? WHERE id = ?",
                (now, role_id),
            )
            conn.commit()
        updated = self.get_role(role_id)
        assert updated is not None
        return updated

    def delete_role(self, role_id: str) -> None:
        current = self.get_role(role_id)
        if current is None:
            raise KeyError("Role not found")
        if current["is_default"]:
            raise ValueError("Default role cannot be deleted; set another role as default first")
        with self._lock:
            conn = self._connect()
            conn.execute("DELETE FROM roles WHERE id = ?", (role_id,))
            conn.commit()

    def set_role_emotion_override(self, role_id: str, profile: dict[str, Any] | None) -> dict[str, Any]:
        if self.get_role(role_id) is None:
            raise KeyError("Role not found")
        raw = json.dumps(profile, ensure_ascii=False) if profile is not None else None
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                "UPDATE roles SET emotion_override_json = ?, updated_at = ? WHERE id = ?",
                (raw, now, role_id),
            )
            conn.commit()
        updated = self.get_role(role_id)
        assert updated is not None
        return updated

    def set_role_background_config(self, role_id: str, config: dict[str, Any] | None) -> dict[str, Any]:
        if self.get_role(role_id) is None:
            raise KeyError("Role not found")
        raw = json.dumps(config, ensure_ascii=False) if config is not None else None
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                "UPDATE roles SET background_config_json = ?, updated_at = ? WHERE id = ?",
                (raw, now, role_id),
            )
            conn.commit()
        updated = self.get_role(role_id)
        assert updated is not None
        return updated
