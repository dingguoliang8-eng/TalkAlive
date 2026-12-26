"""Avatar bake job lifecycle and stale-job recovery helpers."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from runtime.db.repos._common import BakeInProgressError, BakeQueueFullError, _new_id, _now_iso


class BakeJobsRepoMixin:
    """Mixin providing avatar bake job lifecycle and stale-job recovery helpers."""

    def _fmt_bake_job(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            parsed = json.loads(d.pop("states_json", "[]") or "[]")
            d["states"] = parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            d["states"] = []
        return d

    def _recover_stale_bake_jobs_locked(self, conn: sqlite3.Connection, now: str) -> int:
        rows = conn.execute(
            "SELECT id, avatar_id FROM avatar_bake_jobs WHERE status IN ('queued', 'baking')"
        ).fetchall()
        if not rows:
            return 0
        job_ids = [r["id"] for r in rows]
        avatar_ids = {r["avatar_id"] for r in rows}
        for jid in job_ids:
            conn.execute(
                """
                UPDATE avatar_bake_jobs
                SET status = 'failed', error_code = 'WORKER_RESTARTED',
                    error_message = '服务重启，烘焙任务已中断，请重试。',
                    finished_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (now, now, jid),
            )
        for aid in avatar_ids:
            conn.execute(
                "UPDATE avatars SET bake_status = 'failed', updated_at = ? WHERE id = ? AND bake_status IN ('queued', 'baking')",
                (now, aid),
            )
        return len(job_ids)

    def recover_stale_bake_jobs(self) -> int:
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            count = self._recover_stale_bake_jobs_locked(conn, now)
            if count:
                conn.commit()
            return count

    def count_queued_bake_jobs(self) -> int:
        with self._lock:
            return int(
                self._connect()
                .execute("SELECT COUNT(*) FROM avatar_bake_jobs WHERE status = 'queued'")
                .fetchone()[0]
            )

    def get_active_bake_job(self, avatar_id: str) -> dict[str, Any] | None:
        av = self.get_avatar(avatar_id)
        if av is None:
            return None
        with self._lock:
            row = self._connect().execute(
                """
                SELECT * FROM avatar_bake_jobs
                WHERE avatar_id = ? AND status IN ('queued', 'baking')
                ORDER BY created_at DESC LIMIT 1
                """,
                (av["id"],),
            ).fetchone()
            return self._fmt_bake_job(row) if row else None

    def create_bake_job(
        self,
        avatar_id: str,
        *,
        engine: str = "musetalk",
        states: list[dict[str, Any]] | None = None,
        worker_url: str = "",
        worker_job_id: str = "",
        status: str = "queued",
        max_queue: int = 5,
        attempt_count: int = 1,
    ) -> dict[str, Any]:
        av = self.get_avatar(avatar_id)
        if av is None:
            raise KeyError("Avatar not found")
        jid = _new_id("bake")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            existing = conn.execute(
                "SELECT id FROM avatar_bake_jobs WHERE avatar_id = ? AND status IN ('queued', 'baking') LIMIT 1",
                (av["id"],),
            ).fetchone()
            if existing is not None:
                raise BakeInProgressError(f"Avatar {av['avatar_key']} already has an active bake job")
            queued_count = int(
                conn.execute("SELECT COUNT(*) FROM avatar_bake_jobs WHERE status = 'queued'").fetchone()[0]
            )
            if status == "queued" and queued_count >= max_queue:
                raise BakeQueueFullError(f"烘焙队列已满（上限 {max_queue}），请等待当前任务完成后重试")
            conn.execute(
                """
                INSERT INTO avatar_bake_jobs (
                    id, avatar_id, engine, status, progress_pct, current_state, stage,
                    states_json, worker_url, worker_job_id, error_code, error_message,
                    attempt_count, created_at, started_at, finished_at, updated_at
                ) VALUES (?, ?, ?, ?, 0, '', ?, ?, ?, ?, '', '', ?, ?, ?, NULL, ?)
                """,
                (
                    jid,
                    av["id"],
                    (engine or "musetalk").strip()[:32],
                    status,
                    "queued" if status == "queued" else "normalizing",
                    json.dumps(states or [], ensure_ascii=False),
                    worker_url or "",
                    worker_job_id or "",
                    max(1, int(attempt_count)),
                    now,
                    now if status == "baking" else None,
                    now,
                ),
            )
            conn.execute(
                "UPDATE avatars SET bake_status = ?, bake_engine = ?, updated_at = ? WHERE id = ?",
                (status, (engine or "musetalk").strip()[:32], now, av["id"]),
            )
            conn.commit()
        created = self.get_bake_job(jid)
        assert created is not None
        return created

    def get_bake_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connect().execute(
                "SELECT * FROM avatar_bake_jobs WHERE id = ? LIMIT 1", (job_id,)
            ).fetchone()
            return self._fmt_bake_job(row) if row else None

    def list_bake_jobs(self, avatar_id: str | None = None, *, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(200, int(limit)))
        with self._lock:
            if avatar_id is not None:
                av = self.get_avatar(avatar_id)
                if av is None:
                    return []
                rows = self._connect().execute(
                    "SELECT * FROM avatar_bake_jobs WHERE avatar_id = ? ORDER BY created_at DESC LIMIT ?",
                    (av["id"], safe_limit),
                ).fetchall()
            else:
                rows = self._connect().execute(
                    "SELECT * FROM avatar_bake_jobs ORDER BY created_at DESC LIMIT ?",
                    (safe_limit,),
                ).fetchall()
            return [self._fmt_bake_job(r) for r in rows]

    def update_bake_job(
        self,
        job_id: str,
        *,
        status: str | None = None,
        progress_pct: int | None = None,
        current_state: str | None = None,
        stage: str | None = None,
        states: list[dict[str, Any]] | None = None,
        worker_url: str | None = None,
        worker_job_id: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        started_at: str | None = "__KEEP__",
        finished_at: str | None = "__KEEP__",
        sync_avatar_status: bool = True,
    ) -> dict[str, Any]:
        current = self.get_bake_job(job_id)
        if current is None:
            raise KeyError("Bake job not found")
        next_status = status if status is not None else current["status"]
        next_progress = (
            max(0, min(100, int(progress_pct)))
            if progress_pct is not None
            else current["progress_pct"]
        )
        next_state = current["current_state"] if current_state is None else str(current_state)
        next_stage = current["stage"] if stage is None else str(stage)
        next_states = current["states"] if states is None else states
        next_worker_url = current["worker_url"] if worker_url is None else str(worker_url)
        next_worker_job_id = current["worker_job_id"] if worker_job_id is None else str(worker_job_id)
        next_err_code = current["error_code"] if error_code is None else str(error_code)
        next_err_msg = current["error_message"] if error_message is None else str(error_message)
        next_started = current["started_at"] if started_at == "__KEEP__" else started_at
        next_finished = current["finished_at"] if finished_at == "__KEEP__" else finished_at
        now = _now_iso()
        if next_status == "baking" and not next_started:
            next_started = now
        if next_status in {"ready", "failed", "cancelled"} and not next_finished:
            next_finished = now
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                UPDATE avatar_bake_jobs
                SET status = ?, progress_pct = ?, current_state = ?, stage = ?,
                    states_json = ?, worker_url = ?, worker_job_id = ?,
                    error_code = ?, error_message = ?,
                    started_at = ?, finished_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    next_status,
                    next_progress,
                    next_state,
                    next_stage,
                    json.dumps(next_states, ensure_ascii=False),
                    next_worker_url,
                    next_worker_job_id,
                    next_err_code,
                    next_err_msg,
                    next_started,
                    next_finished,
                    now,
                    job_id,
                ),
            )
            if sync_avatar_status and status is not None:
                av_status = "uploaded" if next_status == "cancelled" else next_status
                conn.execute(
                    "UPDATE avatars SET bake_status = ?, updated_at = ? WHERE id = ?",
                    (av_status, now, current["avatar_id"]),
                )
            conn.commit()
        updated = self.get_bake_job(job_id)
        assert updated is not None
        return updated
