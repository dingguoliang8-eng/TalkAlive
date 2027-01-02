"""Terminal device CRUD, token rotation/revocation, and heartbeat helpers."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from datetime import datetime, timezone
from runtime.admin.security import generate_device_token, sha256_hex
from runtime.db.repos._common import ALLOWED_DEVICE_TYPES, AssetDisabledError, _new_id, _now_iso


class DevicesRepoMixin:
    """Mixin providing terminal device crud, token rotation/revocation, and heartbeat helpers."""

    def _compute_device_status(self, row: dict[str, Any], offline_after_seconds: int = 90) -> str:
        if row.get("status") == "revoked" or not row.get("token_prefix"):
            return "revoked"
        ts = row.get("last_heartbeat_at")
        if not ts:
            return "offline"
        try:
            seen = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        except ValueError:
            return "offline"
        age = (datetime.now(timezone.utc) - seen).total_seconds()
        return "online" if age <= offline_after_seconds else "offline"

    def _fmt_device(self, row: sqlite3.Row, offline_after_seconds: int = 90) -> dict[str, Any]:
        d = dict(row)
        d.pop("token_hash", None)
        d["status"] = self._compute_device_status(d, offline_after_seconds=offline_after_seconds)
        return d

    def list_devices(self, *, offline_after_seconds: int = 90) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connect().execute(
                """
                SELECT d.*,
                       r.name AS role_name,
                       pr.name AS pending_role_name
                FROM devices d
                LEFT JOIN roles r ON r.id = d.role_id
                LEFT JOIN roles pr ON pr.id = d.pending_role_id
                ORDER BY d.created_at DESC
                """
            ).fetchall()
            return [self._fmt_device(r, offline_after_seconds=offline_after_seconds) for r in rows]

    def get_device(self, device_id: str, *, offline_after_seconds: int = 90) -> dict[str, Any] | None:
        with self._lock:
            row = self._connect().execute(
                """
                SELECT d.*,
                       r.name AS role_name,
                       pr.name AS pending_role_name
                FROM devices d
                LEFT JOIN roles r ON r.id = d.role_id
                LEFT JOIN roles pr ON pr.id = d.pending_role_id
                WHERE d.id = ? LIMIT 1
                """,
                (device_id,),
            ).fetchone()
            return self._fmt_device(row, offline_after_seconds=offline_after_seconds) if row else None

    def get_device_by_token(self, raw_token: str | None, *, offline_after_seconds: int = 90) -> dict[str, Any] | None:
        if not raw_token:
            return None
        token_hash = sha256_hex(raw_token)
        with self._lock:
            row = self._connect().execute(
                """
                SELECT d.*,
                       r.name AS role_name,
                       pr.name AS pending_role_name
                FROM devices d
                LEFT JOIN roles r ON r.id = d.role_id
                LEFT JOIN roles pr ON pr.id = d.pending_role_id
                WHERE d.token_hash = ? AND d.status != 'revoked' LIMIT 1
                """,
                (token_hash,),
            ).fetchone()
            return self._fmt_device(row, offline_after_seconds=offline_after_seconds) if row else None

    def create_device(
        self,
        device_name: str,
        device_type: str = "web_kiosk",
        *,
        role_id: str | None = None,
        notes: str = "",
    ) -> tuple[dict[str, Any], str]:
        clean_name = (device_name or "").strip()
        if not clean_name:
            raise ValueError("device_name is required")
        if device_type not in ALLOWED_DEVICE_TYPES:
            raise ValueError(f"Unsupported device_type: {device_type}")
        if role_id:
            role = self.get_role(role_id)
            if role is None:
                raise ValueError("指定的角色不存在")
            if not role["is_enabled"]:
                raise AssetDisabledError(
                    f"角色「{role['name']}」已停用，不能绑定到设备",
                    code="ROLE_DISABLED",
                )
        raw_token, token_hash, prefix = generate_device_token()
        dev_id = _new_id("dev")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO devices (
                        id, device_name, device_type, token_hash, token_prefix,
                        role_id, pending_role_id, status, client_version, last_ip,
                        last_heartbeat_at, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, NULL, 'offline', '', '', NULL, ?, ?, ?)
                    """,
                    (dev_id, clean_name[:120], device_type, token_hash, prefix, role_id or None, (notes or "")[:500], now, now),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Invalid role reference: {exc}") from exc
        dev = self.get_device(dev_id)
        assert dev is not None
        return dev, raw_token

    def update_device(
        self,
        device_id: str,
        *,
        device_name: str | None = None,
        device_type: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        current = self.get_device(device_id)
        if current is None:
            raise KeyError("Device not found")
        next_type = device_type or current["device_type"]
        if next_type not in ALLOWED_DEVICE_TYPES:
            raise ValueError(f"Unsupported device_type: {next_type}")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                "UPDATE devices SET device_name = ?, device_type = ?, notes = ?, updated_at = ? WHERE id = ?",
                (
                    device_name.strip()[:120] if device_name is not None and device_name.strip() else current["device_name"],
                    next_type,
                    notes[:500] if notes is not None else current["notes"],
                    now,
                    device_id,
                ),
            )
            conn.commit()
        updated = self.get_device(device_id)
        assert updated is not None
        return updated

    def rotate_device_token(self, device_id: str) -> tuple[dict[str, Any], str]:
        if self.get_device(device_id) is None:
            raise KeyError("Device not found")
        raw_token, token_hash, prefix = generate_device_token()
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                UPDATE devices
                SET token_hash = ?, token_prefix = ?, status = 'offline', updated_at = ?
                WHERE id = ?
                """,
                (token_hash, prefix, now, device_id),
            )
            conn.commit()
        updated = self.get_device(device_id)
        assert updated is not None
        return updated, raw_token

    def revoke_device(self, device_id: str) -> dict[str, Any]:
        if self.get_device(device_id) is None:
            raise KeyError("Device not found")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                UPDATE devices
                SET token_hash = NULL, token_prefix = '', status = 'revoked', updated_at = ?
                WHERE id = ?
                """,
                (now, device_id),
            )
            conn.commit()
        updated = self.get_device(device_id)
        assert updated is not None
        return updated

    def assign_device_role(self, device_id: str, role_id: str) -> dict[str, Any]:
        if self.get_device(device_id) is None:
            raise KeyError("Device not found")
        role = self.get_role(role_id)
        if role is None:
            raise KeyError("Role not found")
        if not role["is_enabled"]:
            raise AssetDisabledError(
                f"角色「{role['name']}」已停用，不能指派给设备",
                code="ROLE_DISABLED",
            )
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                "UPDATE devices SET pending_role_id = ?, updated_at = ? WHERE id = ?",
                (role_id, now, device_id),
            )
            conn.commit()
        updated = self.get_device(device_id)
        assert updated is not None
        return updated

    def record_device_heartbeat(
        self,
        device_id: str,
        *,
        client_version: str = "",
        reported_role_id: str | None = None,
        client_ip: str = "",
    ) -> dict[str, Any]:
        current = self.get_device(device_id)
        if current is None:
            raise KeyError("Device not found")
        now = _now_iso()
        next_role = current["role_id"]
        next_pending = current["pending_role_id"]
        if next_pending:
            pending_role = self.get_role(next_pending)
            if pending_role is None or not pending_role.get("is_enabled"):
                next_pending = None
            elif reported_role_id == next_pending:
                next_role = next_pending
                next_pending = None
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                UPDATE devices
                SET status = 'online', client_version = ?, last_ip = ?,
                    last_heartbeat_at = ?, role_id = ?, pending_role_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    (client_version or current["client_version"])[:64],
                    (client_ip or current["last_ip"])[:64],
                    now,
                    next_role,
                    next_pending,
                    now,
                    device_id,
                ),
            )
            conn.commit()
        updated = self.get_device(device_id)
        assert updated is not None
        return updated

    def delete_device(self, device_id: str) -> None:
        if self.get_device(device_id) is None:
            raise KeyError("Device not found")
        with self._lock:
            conn = self._connect()
            conn.execute("DELETE FROM devices WHERE id = ?", (device_id,))
            conn.commit()
