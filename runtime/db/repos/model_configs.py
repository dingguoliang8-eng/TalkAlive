"""Multi-instance model_configs CRUD (non-secret params only)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from runtime.db.repos._common import (
    ALLOWED_MODEL_SLOTS,
    ALLOWED_PROVIDER_MODES,
    _KEY_LIKE_NAME_RE,
    _NON_SECRET_PARAM_NAMES,
    _SECRET_VALUE_RE,
    _new_id,
    _now_iso,
)
from runtime.providers.factory import validate_api_key_env


class ModelConfigsRepoMixin:
    """Mixin providing multi-instance model_configs crud (non-secret params only)."""

    def _guard_model_params(self, params: dict[str, Any] | None) -> dict[str, Any]:
        clean = dict(params or {})
        for k, v in clean.items():
            key_name = str(k)
            if key_name.lower() not in _NON_SECRET_PARAM_NAMES and _KEY_LIKE_NAME_RE.search(key_name):
                raise ValueError(f"Refusing to persist secret field {k!r} in model_configs.params_json; use api_key_env or memory-only api_key")
            serialized = json.dumps(v, ensure_ascii=False)
            if _SECRET_VALUE_RE.search(serialized):
                raise ValueError("Refusing to persist plaintext API key value in model_configs.params_json")
        return clean

    def _guard_api_key_env(self, api_key_env: str | None) -> str:
        return validate_api_key_env(api_key_env)

    def _fmt_model_config(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["params"] = json.loads(d.pop("params_json", "{}") or "{}")
        except json.JSONDecodeError:
            d["params"] = {}
        d["is_enabled"] = bool(d["is_enabled"])
        d["is_default"] = bool(d["is_default"])
        return d

    def list_model_configs(
        self,
        *,
        slot: str | None = None,
        mode: str | None = None,
        enabled_only: bool = False,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if slot:
            clauses.append("slot = ?")
            params.append(slot.strip().lower())
        if mode and mode.strip().lower() in ALLOWED_PROVIDER_MODES:
            clauses.append("mode = ?")
            params.append(mode.strip().lower())
        if enabled_only:
            clauses.append("is_enabled = 1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._connect().execute(
                f"SELECT * FROM model_configs {where} ORDER BY slot ASC, is_default DESC, created_at ASC",
                tuple(params),
            ).fetchall()
            return [self._fmt_model_config(r) for r in rows]

    def get_model_config(self, config_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connect().execute(
                "SELECT * FROM model_configs WHERE id = ? LIMIT 1", (config_id,)
            ).fetchone()
            return self._fmt_model_config(row) if row else None

    def get_default_model_config(self, slot: str) -> dict[str, Any] | None:
        slot_key = slot.strip().lower()
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT * FROM model_configs WHERE slot = ? AND is_default = 1 AND is_enabled = 1 LIMIT 1",
                (slot_key,),
            ).fetchone()
            if row is not None:
                return self._fmt_model_config(row)
            return None

    def create_model_config(
        self,
        *,
        slot: str,
        provider_id: str,
        name: str,
        mode: str = "hybrid",
        params: dict[str, Any] | None = None,
        api_key_env: str = "",
        is_enabled: bool = True,
        is_default: bool = False,
    ) -> dict[str, Any]:
        slot_key = (slot or "").strip().lower()
        if slot_key not in ALLOWED_MODEL_SLOTS:
            raise ValueError(f"Unsupported slot: {slot}")
        pid = (provider_id or "").strip()
        if not pid:
            raise ValueError("provider_id is required")
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Model config name is required")
        clean_mode = (mode or "hybrid").strip().lower()
        if clean_mode not in ALLOWED_PROVIDER_MODES:
            clean_mode = "hybrid"
        safe_params = self._guard_model_params(params)
        safe_env = self._guard_api_key_env(api_key_env)
        cid = _new_id("mc")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            if is_default:
                conn.execute("UPDATE model_configs SET is_default = 0 WHERE slot = ? AND is_default = 1", (slot_key,))
            conn.execute(
                """
                INSERT INTO model_configs (
                    id, slot, provider_id, name, mode, params_json, api_key_env,
                    is_enabled, is_default, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    slot_key,
                    pid[:64],
                    clean_name[:120],
                    clean_mode,
                    json.dumps(safe_params, ensure_ascii=False),
                    safe_env,
                    1 if (is_enabled or is_default) else 0,
                    1 if is_default else 0,
                    now,
                    now,
                ),
            )
            conn.commit()
        created = self.get_model_config(cid)
        assert created is not None
        return created

    def update_model_config(
        self,
        config_id: str,
        *,
        name: str | None = None,
        mode: str | None = None,
        params: dict[str, Any] | None = None,
        api_key_env: str | None = None,
        is_enabled: bool | None = None,
    ) -> dict[str, Any]:
        current = self.get_model_config(config_id)
        if current is None:
            raise KeyError("Model config not found")
        next_name = name.strip()[:120] if name is not None and name.strip() else current["name"]
        next_mode = (mode or current["mode"]).strip().lower()
        if next_mode not in ALLOWED_PROVIDER_MODES:
            next_mode = current["mode"]
        next_params = self._guard_model_params(params) if params is not None else current["params"]
        next_env = self._guard_api_key_env(api_key_env) if api_key_env is not None else current["api_key_env"]
        next_enabled = current["is_enabled"] if is_enabled is None else bool(is_enabled)
        next_is_default = current["is_default"]
        if current["is_default"] and not next_enabled:
            if current["slot"] == "knowledge" and current["provider_id"] in {"local_docs", "ragflow"}:
                # Allow disabling the active default knowledge source so users can switch cleanly
                # without hitting a deadlock with the local_docs <-> ragflow mutex rule.
                next_is_default = False
            else:
                raise ValueError("Default model config cannot be disabled; set another config as default first")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                UPDATE model_configs
                SET name = ?, mode = ?, params_json = ?, api_key_env = ?, is_enabled = ?, is_default = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    next_name,
                    next_mode,
                    json.dumps(next_params, ensure_ascii=False),
                    next_env,
                    1 if next_enabled else 0,
                    1 if next_is_default else 0,
                    now,
                    config_id,
                ),
            )
            conn.commit()
        updated = self.get_model_config(config_id)
        assert updated is not None
        return updated

    def duplicate_model_config(self, config_id: str) -> dict[str, Any]:
        current = self.get_model_config(config_id)
        if current is None:
            raise KeyError("Model config not found")
        return self.create_model_config(
            slot=current["slot"],
            provider_id=current["provider_id"],
            name=f"{current['name']} (副本)"[:120],
            mode=current["mode"],
            params=current["params"],
            api_key_env=current["api_key_env"],
            is_enabled=False,
            is_default=False,
        )

    def set_default_model_config(self, config_id: str) -> dict[str, Any]:
        current = self.get_model_config(config_id)
        if current is None:
            raise KeyError("Model config not found")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                "UPDATE model_configs SET is_default = 0 WHERE slot = ? AND is_default = 1",
                (current["slot"],),
            )
            conn.execute(
                "UPDATE model_configs SET is_default = 1, is_enabled = 1, updated_at = ? WHERE id = ?",
                (now, config_id),
            )
            conn.commit()
        updated = self.get_model_config(config_id)
        assert updated is not None
        return updated

    def delete_model_config(self, config_id: str) -> dict[str, Any]:
        current = self.get_model_config(config_id)
        if current is None:
            raise KeyError("Model config not found")
        if current["is_default"]:
            raise ValueError("默认模型配置不能直接删除，请先将其他配置设为默认")
        with self._lock:
            conn = self._connect()
            # Clear any nullable role bindings referencing this config before deleting
            for col in ("asr_config_id", "llm_config_id", "tts_config_id", "lipsync_config_id"):
                conn.execute(f"UPDATE roles SET {col} = NULL WHERE {col} = ?", (config_id,))
            # Prune orphan RAGFlow knowledge bindings referencing this config_id
            kb_rows = conn.execute(
                "SELECT id, knowledge_bindings_json FROM roles WHERE knowledge_bindings_json IS NOT NULL AND knowledge_bindings_json != '[]'"
            ).fetchall()
            for r in kb_rows:
                raw_json = r["knowledge_bindings_json"] or "[]"
                try:
                    bindings = json.loads(raw_json)
                except json.JSONDecodeError:
                    continue
                if not isinstance(bindings, list):
                    continue
                filtered = [
                    b for b in bindings
                    if not (isinstance(b, dict) and str(b.get("config_id") or "") == config_id)
                ]
                if len(filtered) != len(bindings):
                    conn.execute(
                        "UPDATE roles SET knowledge_bindings_json = ? WHERE id = ?",
                        (json.dumps(filtered, ensure_ascii=False), r["id"]),
                    )
            conn.execute("DELETE FROM model_configs WHERE id = ?", (config_id,))
            conn.commit()
        return current
