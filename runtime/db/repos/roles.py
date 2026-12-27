"""Role CRUD, default switching, emotion override, and background binding."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from runtime.admin.security import validate_allowed_origins
from runtime.db.repos._common import (
    DEFAULT_SYSTEM_PROMPT,
    AssetDisabledError,
    _new_id,
    _now_iso,
    _parse_knowledge_bindings,
)


def _normalize_quick_prompts(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return []
    if not isinstance(raw, list):
        raise ValueError("quick_prompts must be a list of strings")
    cleaned: list[str] = []
    for item in raw:
        text = str(item or "").strip()
        if text:
            cleaned.append(text[:160])
        if len(cleaned) >= 6:
            break
    return cleaned


def _normalize_embed_config(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        if not raw.strip():
            return None
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid embed_config_json: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("embed_config must be a JSON object or null")
    return dict(raw)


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
        raw_origins = d.get("allowed_origins_json")
        if isinstance(raw_origins, str) and raw_origins.strip():
            try:
                parsed_origins = json.loads(raw_origins)
                d["allowed_origins"] = [str(x) for x in parsed_origins if isinstance(x, str)] if isinstance(parsed_origins, list) else []
            except json.JSONDecodeError:
                d["allowed_origins"] = []
        else:
            d["allowed_origins_json"] = "[]"
            d["allowed_origins"] = []
        raw_qp = d.get("quick_prompts_json")
        if isinstance(raw_qp, str) and raw_qp.strip():
            try:
                parsed_qp = json.loads(raw_qp)
                d["quick_prompts"] = [str(x) for x in parsed_qp if isinstance(x, str)] if isinstance(parsed_qp, list) else []
            except json.JSONDecodeError:
                d["quick_prompts"] = []
        else:
            d["quick_prompts_json"] = "[]"
            d["quick_prompts"] = []
        raw_ec = d.get("embed_config_json")
        if isinstance(raw_ec, str) and raw_ec.strip():
            try:
                parsed_ec = json.loads(raw_ec)
                d["embed_config"] = parsed_ec if isinstance(parsed_ec, dict) else None
            except json.JSONDecodeError:
                d["embed_config"] = None
        else:
            d["embed_config_json"] = None
            d["embed_config"] = None
        d["preset_key"] = str(d.get("preset_key") or "")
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

    @staticmethod
    def _dedupe_role_name_locked(conn: sqlite3.Connection, base_name: str, *, start_suffix: int = 2) -> str:
        clean = (base_name or "").strip()[:120]
        if not clean:
            raise ValueError("Role name is required")
        exists = conn.execute("SELECT 1 FROM roles WHERE name = ? LIMIT 1", (clean,)).fetchone()
        if exists is None:
            return clean
        n = max(2, int(start_suffix))
        while True:
            suffix = f" ({n})"
            candidate = f"{clean[: max(1, 120 - len(suffix))]}{suffix}"
            if conn.execute("SELECT 1 FROM roles WHERE name = ? LIMIT 1", (candidate,)).fetchone() is None:
                return candidate
            n += 1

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
        allowed_origins: list[str] | None = None,
        quick_prompts: list[str] | None = None,
        embed_config: dict[str, Any] | None = None,
        preset_key: str = "",
        is_enabled: bool = True,
        dedupe_name: bool = False,
    ) -> dict[str, Any]:
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Role name is required")
        norm_origins = validate_allowed_origins(allowed_origins)
        norm_qp = _normalize_quick_prompts(quick_prompts)
        norm_ec = _normalize_embed_config(embed_config)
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
            final_name = self._dedupe_role_name_locked(conn, clean_name) if dedupe_name else clean_name[:120]
            try:
                conn.execute(
                    """
                    INSERT INTO roles (
                        id, name, description, avatar_id, voice_id, knowledge_base_id,
                        system_prompt, opening_line, emotion_profile, is_default, is_enabled,
                        asr_config_id, llm_config_id, tts_config_id, lipsync_config_id,
                        knowledge_bindings_json,
                        allowed_origins_json, quick_prompts_json, embed_config_json, preset_key,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid,
                        final_name,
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
                        json.dumps(norm_origins, ensure_ascii=False),
                        json.dumps(norm_qp, ensure_ascii=False),
                        json.dumps(norm_ec, ensure_ascii=False) if norm_ec is not None else None,
                        str(preset_key or "")[:64],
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
        allowed_origins: list[str] | None = None,
        quick_prompts: list[str] | None = None,
        embed_config: dict[str, Any] | None = "__KEEP__",  # type: ignore[assignment]
        preset_key: str | None = None,
        is_enabled: bool | None = None,
    ) -> dict[str, Any]:
        current = self.get_role(role_id)
        if current is None:
            raise KeyError("Role not found")
        if is_enabled is False and current["is_default"]:
            raise ValueError("默认角色不能停用，请先将其他角色设为默认")
        next_origins = (
            validate_allowed_origins(allowed_origins)
            if allowed_origins is not None
            else current.get("allowed_origins", [])
        )
        next_qp = (
            _normalize_quick_prompts(quick_prompts)
            if quick_prompts is not None
            else current.get("quick_prompts", [])
        )
        next_ec = (
            current.get("embed_config")
            if embed_config == "__KEEP__"
            else _normalize_embed_config(embed_config)
        )
        next_preset_key = (
            str(preset_key or "")[:64]
            if preset_key is not None
            else str(current.get("preset_key") or "")
        )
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
                        knowledge_bindings_json = ?,
                        allowed_origins_json = ?, quick_prompts_json = ?, embed_config_json = ?, preset_key = ?,
                        updated_at = ?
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
                        json.dumps(next_origins, ensure_ascii=False),
                        json.dumps(next_qp, ensure_ascii=False),
                        json.dumps(next_ec, ensure_ascii=False) if next_ec is not None else None,
                        next_preset_key,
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

    def clone_role(self, role_id: str, *, name: str | None = None) -> dict[str, Any]:
        """Deep-copy all role fields (model bindings, KB, emotion override, background, embed/origins/prompts) with auto name deduplication."""
        src = self.get_role(role_id)
        if src is None:
            raise KeyError("Role not found")
        rid = _new_id("role")
        now = _now_iso()
        base_name = (name or "").strip() or str(src["name"])
        with self._lock:
            conn = self._connect()
            final_name = self._dedupe_role_name_locked(conn, base_name)
            try:
                conn.execute(
                    """
                    INSERT INTO roles (
                        id, name, description, avatar_id, voice_id, knowledge_base_id,
                        system_prompt, opening_line, emotion_profile, is_default, is_enabled,
                        asr_config_id, llm_config_id, tts_config_id, lipsync_config_id,
                        knowledge_bindings_json, emotion_override_json, background_config_json,
                        allowed_origins_json, quick_prompts_json, embed_config_json, preset_key,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid,
                        final_name,
                        src.get("description", ""),
                        src["avatar_id"],
                        src["voice_id"],
                        src.get("knowledge_base_id"),
                        src["system_prompt"],
                        src.get("opening_line", ""),
                        src.get("emotion_profile", "demo_9state"),
                        1 if src.get("is_enabled", True) else 0,
                        src.get("asr_config_id"),
                        src.get("llm_config_id"),
                        src.get("tts_config_id"),
                        src.get("lipsync_config_id"),
                        json.dumps(src.get("knowledge_bindings") or [], ensure_ascii=False),
                        src.get("emotion_override_json"),
                        src.get("background_config_json"),
                        json.dumps(src.get("allowed_origins") or [], ensure_ascii=False),
                        json.dumps(src.get("quick_prompts") or [], ensure_ascii=False),
                        json.dumps(src.get("embed_config"), ensure_ascii=False)
                        if src.get("embed_config") is not None
                        else None,
                        str(src.get("preset_key") or ""),
                        now,
                        now,
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Cannot clone role: {exc}") from exc
        cloned = self.get_role(rid)
        assert cloned is not None
        return cloned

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
