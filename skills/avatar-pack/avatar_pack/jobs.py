from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class JobLedger:
    """Atomic async job ledger (`state/jobs.json`) preventing duplicate paid POST submissions.

    Contract:
      1. Remote providers MUST NOT retry POST requests (`retries=0`).
      2. Immediately upon receiving a remote `task_id` / `interaction_id`, persist it via
         `record_submitted()` BEFORE polling GET.
      3. On resume after crash/timeout, check `get(job_key)`: if status is `submitted` /
         `pending` / `running` with a `remote_id`, skip POST and poll GET directly.
      4. Only an explicit `--force` rerun calls `clear(job_key)` to allow a fresh POST.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"schema_version": "1.0", "jobs": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {"schema_version": "1.0", "jobs": {}}
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), dict):
            return {"schema_version": "1.0", "jobs": {}}
        return data

    def _save(self, data: dict[str, Any]) -> None:
        data["updated_at"] = _utc_now()
        _atomic_write_json(self.path, data)

    def get(self, job_key: str) -> dict[str, Any] | None:
        entry = self.load()["jobs"].get(job_key)
        return dict(entry) if isinstance(entry, dict) else None

    def get_resumable_id(self, job_key: str, *, provider: str | None = None) -> str | None:
        entry = self.get(job_key)
        if not entry:
            return None
        if provider and entry.get("provider") and entry.get("provider") != provider:
            return None
        if entry.get("status") in {"submitted", "pending", "running"}:
            remote_id = str(entry.get("remote_id") or "").strip()
            if remote_id:
                return remote_id
        return None

    def record_submitted(
        self,
        job_key: str,
        *,
        provider: str,
        model: str,
        remote_id: str,
        endpoint: str = "",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data = self.load()
        now = _utc_now()
        entry: dict[str, Any] = {
            "status": "submitted",
            "provider": provider,
            "model": model,
            "remote_id": remote_id,
            "endpoint": endpoint,
            "submitted_at": now,
            "updated_at": now,
        }
        if extra:
            entry["extra"] = dict(extra)
        data["jobs"][job_key] = entry
        self._save(data)
        return entry

    def record_completed(
        self,
        job_key: str,
        *,
        out_file: str,
        remote_id: str = "",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data = self.load()
        entry = dict(data["jobs"].get(job_key) or {})
        entry["status"] = "completed"
        entry["out_file"] = out_file
        if remote_id:
            entry["remote_id"] = remote_id
        entry["completed_at"] = _utc_now()
        entry["updated_at"] = entry["completed_at"]
        if extra:
            entry["extra"] = {**(entry.get("extra") or {}), **extra}
        data["jobs"][job_key] = entry
        self._save(data)
        return entry

    def record_failed(
        self,
        job_key: str,
        *,
        error: str,
        remote_id: str = "",
    ) -> dict[str, Any]:
        data = self.load()
        entry = dict(data["jobs"].get(job_key) or {})
        entry["status"] = "failed"
        entry["error"] = error
        if remote_id:
            entry["remote_id"] = remote_id
        entry["updated_at"] = _utc_now()
        data["jobs"][job_key] = entry
        self._save(data)
        return entry

    def clear(self, job_key: str) -> None:
        data = self.load()
        if job_key in data["jobs"]:
            del data["jobs"][job_key]
            self._save(data)
