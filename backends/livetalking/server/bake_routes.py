"""GPU Worker HTTP routes for async single-concurrency MuseTalk baking and avatar cache eviction."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from tools.bake_avatar import (
    check_engine_preflight,
    cleanup_staging_dirs,
    kill_process_group,
)
from utils.logger import logger

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
DEFAULT_MAX_QUEUE = 5
DEFAULT_MIN_FREE_VRAM_MIB = 6144
DEFAULT_STATE_TIMEOUT_S = 300.0
DEFAULT_JOB_TIMEOUT_S = 1800.0
DEFAULT_QUEUE_TIMEOUT_S = 600.0
DEFAULT_MAX_VIDEO_BYTES = 200 * 1024 * 1024
DEFAULT_MAX_TOTAL_BYTES = 600 * 1024 * 1024
DEFAULT_MAX_RETAINED_JOBS = 50
DEFAULT_JOB_RETENTION_S = 3600.0
_TERMINAL_JOB_STATUSES = frozenset({"ready", "failed", "cancelled"})
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


class _PayloadTooLargeError(Exception):
    pass


def _json_response(payload: dict[str, Any], status: int = 200) -> web.Response:
    return web.Response(
        status=status,
        content_type="application/json",
        text=json.dumps(payload, ensure_ascii=False),
    )


def _json_ok(data: Any = None, status: int = 200) -> web.Response:
    body: dict[str, Any] = {"code": 0, "msg": "ok"}
    if data is not None:
        body["data"] = data
    return _json_response(body, status=status)


def _json_err(msg: str, *, status: int = 400, error_code: str = "BAD_REQUEST") -> web.Response:
    return _json_response({"code": -1, "error_code": error_code, "msg": str(msg)}, status=status)


def is_loopback_host(host: str | None) -> bool:
    h = (host or "127.0.0.1").strip().lower()
    return h in _LOOPBACK_HOSTS


def _configured_worker_token() -> str:
    return (
        os.environ.get("WORKER_TOKEN", "").strip()
        or os.environ.get("TALKALIVE_WORKER_TOKEN", "").strip()
    )


def check_worker_auth(request: web.Request) -> web.Response | None:
    """Enforce X-Worker-Token whenever the Worker is bound to a non-loopback host.

    Missing or invalid token returns HTTP 403.
    """
    opt = request.app.get("opt")
    listen_host = getattr(opt, "listenhost", None) or os.environ.get("LISTEN_HOST", "127.0.0.1")
    expected = _configured_worker_token()
    if is_loopback_host(listen_host):
        if expected:
            supplied = (request.headers.get("X-Worker-Token") or "").strip()
            if not supplied or not hmac.compare_digest(supplied, expected):
                return _json_err("Invalid or missing X-Worker-Token", status=403, error_code="FORBIDDEN")
        return None
    if not expected:
        return _json_err(
            "Non-loopback worker requires WORKER_TOKEN to be configured",
            status=403,
            error_code="WORKER_TOKEN_REQUIRED",
        )
    supplied = (request.headers.get("X-Worker-Token") or "").strip()
    if not supplied or not hmac.compare_digest(supplied, expected):
        return _json_err("Invalid or missing X-Worker-Token", status=403, error_code="FORBIDDEN")
    return None


def probe_free_vram_mib() -> int | None:
    """Return free VRAM in MiB on GPU 0 via nvidia-smi, or None if no CUDA GPU detected."""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return None
    try:
        proc = subprocess.run(
            [smi, "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode != 0:
            return None
        first = (proc.stdout or "").strip().splitlines()
        if not first:
            return None
        return int(float(first[0].strip()))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


@dataclass
class BakeJobRecord:
    job_id: str
    avatar_key: str
    engine: str
    states: list[dict[str, Any]]
    work_dir: Path
    status: str = "queued"
    progress_pct: int = 0
    current_state: str = ""
    stage: str = "queued"
    error_code: str = ""
    error_message: str = ""
    warnings: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.monotonic)
    finished_at: float | None = None
    cancel_requested: bool = False
    active_proc: subprocess.Popen | None = None
    task: asyncio.Task | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "avatar_key": self.avatar_key,
            "engine": self.engine,
            "status": self.status,
            "progress_pct": self.progress_pct,
            "current_state": self.current_state,
            "stage": self.stage,
            "states": self.states,
            "warnings": self.warnings,
            "error_code": self.error_code,
            "error_message": self.error_message,
        }


class BakeJobManager:
    """Single-concurrency async bake queue with VRAM guard, hard timeouts, and atomic cleanup."""

    def __init__(
        self,
        *,
        avatar_root: Path,
        models_dir: Path | None = None,
        max_queue: int = DEFAULT_MAX_QUEUE,
        min_free_vram_mib: int | None = None,
        state_timeout_s: float | None = None,
        job_timeout_s: float | None = None,
        queue_timeout_s: float | None = None,
        max_retained_jobs: int | None = None,
        job_retention_s: float | None = None,
        vram_probe_fn: Callable[[], int | None] | None = None,
        runner_fn: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.avatar_root = avatar_root
        self.models_dir = models_dir or Path(os.environ.get("MODELS_DIR", "./models"))
        self.max_queue = max_queue
        self.min_free_vram_mib = (
            min_free_vram_mib
            if min_free_vram_mib is not None
            else int(os.environ.get("BAKE_MIN_FREE_VRAM_MIB", str(DEFAULT_MIN_FREE_VRAM_MIB)))
        )
        self.state_timeout_s = (
            state_timeout_s
            if state_timeout_s is not None
            else float(os.environ.get("BAKE_STATE_TIMEOUT_S", str(DEFAULT_STATE_TIMEOUT_S)))
        )
        self.job_timeout_s = (
            job_timeout_s
            if job_timeout_s is not None
            else float(os.environ.get("BAKE_JOB_TIMEOUT_S", str(DEFAULT_JOB_TIMEOUT_S)))
        )
        self.queue_timeout_s = (
            queue_timeout_s
            if queue_timeout_s is not None
            else float(os.environ.get("BAKE_QUEUE_TIMEOUT_S", str(DEFAULT_QUEUE_TIMEOUT_S)))
        )
        self.max_retained_jobs = max(
            1,
            int(
                max_retained_jobs
                if max_retained_jobs is not None
                else os.environ.get("BAKE_MAX_RETAINED_JOBS", str(DEFAULT_MAX_RETAINED_JOBS))
            ),
        )
        self.job_retention_s = max(
            0.0,
            float(
                job_retention_s
                if job_retention_s is not None
                else os.environ.get("BAKE_JOB_RETENTION_S", str(DEFAULT_JOB_RETENTION_S))
            ),
        )
        self._vram_probe_fn = vram_probe_fn or probe_free_vram_mib
        self._runner_fn = runner_fn
        self._lock = asyncio.Lock()
        self.jobs: dict[str, BakeJobRecord] = {}
        cleanup_staging_dirs(self.avatar_root)

    def _prune_jobs(self) -> None:
        now = time.monotonic()
        terminal: list[tuple[float, str]] = []
        for jid, rec in list(self.jobs.items()):
            if rec.status not in _TERMINAL_JOB_STATUSES:
                continue
            finished = rec.finished_at if rec.finished_at is not None else rec.created_at
            if self.job_retention_s > 0.0 and (now - finished) >= self.job_retention_s:
                del self.jobs[jid]
                continue
            terminal.append((finished, jid))
        if len(terminal) > self.max_retained_jobs:
            terminal.sort(key=lambda item: item[0])
            for _, jid in terminal[: len(terminal) - self.max_retained_jobs]:
                self.jobs.pop(jid, None)

    def queued_count(self) -> int:
        return sum(1 for j in self.jobs.values() if j.status == "queued")

    def enqueue(
        self,
        *,
        job_id: str,
        avatar_key: str,
        engine: str,
        states: list[dict[str, Any]],
        work_dir: Path,
    ) -> BakeJobRecord:
        self._prune_jobs()
        if self.queued_count() >= self.max_queue:
            raise OverflowError(f"Bake queue full (max {self.max_queue})")
        rec = BakeJobRecord(
            job_id=job_id,
            avatar_key=avatar_key,
            engine=engine,
            states=states,
            work_dir=work_dir,
        )
        self.jobs[job_id] = rec
        rec.task = asyncio.create_task(self._execute_job(rec))
        return rec

    def get(self, job_id: str) -> BakeJobRecord | None:
        self._prune_jobs()
        return self.jobs.get(job_id)

    def cancel(self, job_id: str) -> BakeJobRecord | None:
        rec = self.jobs.get(job_id)
        if rec is None:
            return None
        if rec.status in _TERMINAL_JOB_STATUSES:
            return rec
        rec.cancel_requested = True
        rec.status = "cancelled"
        rec.finished_at = time.monotonic()
        rec.error_code = "CANCELLED"
        rec.error_message = "任务已取消"
        if rec.active_proc is not None:
            kill_process_group(rec.active_proc)
        self._cleanup_job_staging(rec)
        self._prune_jobs()
        return rec

    def _cleanup_job_staging(self, rec: BakeJobRecord) -> None:
        staging_job = self.avatar_root / ".staging" / rec.job_id
        if staging_job.is_dir():
            shutil.rmtree(staging_job, ignore_errors=True)
        try:
            (self.avatar_root / ".staging").rmdir()
        except OSError:
            pass

    async def _wait_for_vram(self, rec: BakeJobRecord) -> bool:
        deadline = time.monotonic() + self.queue_timeout_s
        while True:
            if rec.cancel_requested:
                return False
            free_mib = self._vram_probe_fn()
            if free_mib is None or free_mib >= self.min_free_vram_mib:
                return True
            rec.stage = "waiting_vram"
            rec.error_message = f"GPU 正在高负载推理（空闲 {free_mib} MiB < {self.min_free_vram_mib} MiB），等待空闲显存后自动开始"
            if time.monotonic() >= deadline:
                rec.status = "failed"
                rec.error_code = "QUEUE_TIMEOUT"
                rec.error_message = f"等待 GPU 空闲显存超时（>{self.queue_timeout_s:.0f}s，要求 ≥ {self.min_free_vram_mib} MiB）"
                return False
            await asyncio.sleep(min(0.5, max(0.05, deadline - time.monotonic())))

    def _run_subprocess_state(self, rec: BakeJobRecord, state_entry: dict[str, Any]) -> dict[str, Any]:
        video_path = Path(state_entry["video_path"])
        avatar_id = str(state_entry["avatar_id"])
        if self._runner_fn is not None:
            return self._runner_fn(
                job_id=rec.job_id,
                avatar_id=avatar_id,
                video_path=video_path,
                output_dir=self.avatar_root,
                models_dir=self.models_dir,
            )

        baker_script = Path(__file__).resolve().parent.parent / "tools" / "bake_avatar.py"
        cmd = [
            sys.executable,
            str(baker_script),
            "--engine",
            "musetalk",
            "--video",
            str(video_path),
            "--avatar-id",
            avatar_id,
            "--output-dir",
            str(self.avatar_root),
            "--models-dir",
            str(self.models_dir),
            "--job-id",
            rec.job_id,
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        rec.active_proc = proc
        try:
            stdout, stderr = proc.communicate(timeout=self.state_timeout_s)
        except subprocess.TimeoutExpired:
            kill_process_group(proc)
            return {
                "ok": False,
                "error_code": "BAKE_TIMEOUT",
                "error_message": f"状态 {state_entry['state_id']} 烘焙超时（>{self.state_timeout_s:.0f}s）",
            }
        finally:
            rec.active_proc = None

        if proc.returncode != 0:
            code = "BAKE_FAILED"
            msg = (stderr or stdout or f"exit {proc.returncode}").strip()[-300:]
            for line in reversed((stderr or "").splitlines()):
                line = line.strip()
                if line.startswith("{"):
                    try:
                        parsed = json.loads(line)
                        code = str(parsed.get("error_code") or code)
                        msg = str(parsed.get("error_message") or msg)
                        break
                    except ValueError:
                        pass
            return {"ok": False, "error_code": code, "error_message": msg}

        try:
            qc = json.loads(stdout.strip().splitlines()[-1]) if (stdout or "").strip() else {}
        except (ValueError, IndexError):
            qc = {}
        return {"ok": True, "qc": qc, "warnings": list(qc.get("warnings") or [])}

    async def _execute_job(self, rec: BakeJobRecord) -> None:
        try:
            async with self._lock:
                if rec.cancel_requested:
                    return
                if not await self._wait_for_vram(rec):
                    return
                if rec.cancel_requested:
                    return

                # Fast preflight weight check for musetalk
                if self._runner_fn is None:
                    pf = check_engine_preflight("musetalk", self.models_dir)
                    if pf.get("missing_weights"):
                        rec.status = "failed"
                        rec.error_code = "WEIGHTS_MISSING"
                        rec.error_message = f"缺少 MuseTalk 权重：{', '.join(pf['missing_weights'])}"
                        return

                # Start job_timeout countdown only after acquiring the lock and beginning execution.
                job_deadline = time.monotonic() + self.job_timeout_s
                rec.status = "baking"
                rec.stage = "precheck"
                rec.error_message = ""
                total = max(1, len(rec.states))
                for idx, st in enumerate(rec.states):
                    if rec.cancel_requested:
                        return
                    if time.monotonic() >= job_deadline:
                        rec.status = "failed"
                        rec.error_code = "BAKE_TIMEOUT"
                        rec.error_message = f"整包烘焙超过硬超时上限（>{self.job_timeout_s:.0f}s）"
                        return
                    rec.current_state = str(st.get("state_id") or "")
                    rec.stage = "face_det"
                    st["status"] = "baking"
                    rec.progress_pct = int((idx / total) * 100)

                    result = await asyncio.to_thread(self._run_subprocess_state, rec, st)
                    if rec.cancel_requested:
                        return
                    if not result.get("ok"):
                        st["status"] = "failed"
                        st["error_code"] = str(result.get("error_code") or "BAKE_FAILED")
                        st["error_msg"] = str(result.get("error_message") or "烘焙失败")
                        rec.status = "failed"
                        rec.error_code = st["error_code"]
                        rec.error_message = st["error_msg"]
                        self._cleanup_job_staging(rec)
                        return
                    st["status"] = "ready"
                    st["progress"] = 100
                    rec.warnings.extend(result.get("warnings") or [])
                    rec.progress_pct = int(((idx + 1) / total) * 100)

                rec.status = "ready"
                rec.stage = "ready"
                rec.progress_pct = 100
                rec.current_state = ""
        except Exception as exc:
            if not rec.cancel_requested:
                rec.status = "failed"
                rec.error_code = "BAKE_INTERNAL_ERROR"
                rec.error_message = str(exc)
            self._cleanup_job_staging(rec)
        finally:
            if rec.status in _TERMINAL_JOB_STATUSES and rec.finished_at is None:
                rec.finished_at = time.monotonic()
            if rec.work_dir.exists():
                shutil.rmtree(rec.work_dir, ignore_errors=True)
            self._prune_jobs()


def _get_bake_manager(app: web.Application) -> BakeJobManager:
    mgr = app.get("bake_manager")
    if mgr is None:
        avatar_root = app.get("avatar_root") or Path("data/avatars")
        mgr = BakeJobManager(avatar_root=Path(avatar_root))
        app["bake_manager"] = mgr
    return mgr


async def start_bake(request: web.Request) -> web.Response:
    auth_err = check_worker_auth(request)
    if auth_err is not None:
        return auth_err

    mgr = _get_bake_manager(request.app)
    if mgr.queued_count() >= mgr.max_queue:
        return _json_err(
            f"Bake queue is full (max_queue={mgr.max_queue})",
            status=429,
            error_code="BAKE_QUEUE_FULL",
        )

    work_dir = Path(tempfile.mkdtemp(prefix="lt_bake_"))
    try:
        form_fields: dict[str, str] = {}
        uploaded_videos: dict[str, Path] = {}

        if request.content_type.startswith("multipart/"):
            max_video_bytes = max(
                1, int(os.environ.get("BAKE_MAX_VIDEO_BYTES", str(DEFAULT_MAX_VIDEO_BYTES)))
            )
            max_total_bytes = max(
                max_video_bytes,
                int(os.environ.get("BAKE_MAX_TOTAL_BYTES", str(DEFAULT_MAX_TOTAL_BYTES))),
            )
            total_uploaded_bytes = 0
            reader = await request.multipart()
            async for part in reader:
                name = part.name or ""
                if name.startswith("video_"):
                    sid = name[len("video_") :]
                    if not SAFE_ID_RE.match(sid):
                        raise ValueError(f"Invalid state_id in upload field: {sid!r}")
                    fname = f"{sid}.mp4"
                    dest = work_dir / fname
                    file_bytes = 0
                    try:
                        with dest.open("wb") as fh:
                            while True:
                                chunk = await part.read_chunk(1024 * 1024)
                                if not chunk:
                                    break
                                chunk_len = len(chunk)
                                file_bytes += chunk_len
                                total_uploaded_bytes += chunk_len
                                if file_bytes > max_video_bytes:
                                    raise _PayloadTooLargeError(
                                        f"State video '{sid}' exceeds max size ({max_video_bytes} bytes)"
                                    )
                                if total_uploaded_bytes > max_total_bytes:
                                    raise _PayloadTooLargeError(
                                        f"Total bake upload exceeds max size ({max_total_bytes} bytes)"
                                    )
                                fh.write(chunk)
                    except _PayloadTooLargeError:
                        dest.unlink(missing_ok=True)
                        raise
                    uploaded_videos[sid] = dest
                else:
                    form_fields[name] = (await part.text()).strip()
        else:
            raw = await request.json()
            if not isinstance(raw, dict):
                raise ValueError("Request body must be a JSON object")
            for k, v in raw.items():
                form_fields[k] = json.dumps(v) if isinstance(v, (dict, list)) else str(v)

        job_id = (form_fields.get("job_id") or f"bake_{secrets.token_hex(6)}").strip()
        avatar_key = (form_fields.get("avatar_key") or "").strip()
        engine = (form_fields.get("engine") or "musetalk").strip().lower()
        if not SAFE_ID_RE.match(job_id):
            raise ValueError(f"Invalid job_id: {job_id!r}")
        if not SAFE_ID_RE.match(avatar_key):
            raise ValueError(f"Invalid avatar_key: {avatar_key!r}")
        if engine != "musetalk":
            return _json_err("Only musetalk engine is permitted on /api/bake", status=422, error_code="ENGINE_LOCKED")

        states_raw = json.loads(form_fields.get("states_json") or "[]")
        shared_raw = json.loads(form_fields.get("shared_paths_json") or "{}")
        shared_root_str = os.environ.get("BAKE_SHARED_ROOT", "").strip()
        shared_root = Path(shared_root_str).resolve() if shared_root_str else None

        states_payload: list[dict[str, Any]] = []
        for entry in states_raw if isinstance(states_raw, list) else []:
            if not isinstance(entry, dict):
                continue
            sid = str(entry.get("state_id") or "").strip()
            aid = str(entry.get("avatar_id") or f"{avatar_key}_{sid}").strip()
            if not SAFE_ID_RE.match(sid) or not SAFE_ID_RE.match(aid):
                raise ValueError(f"Invalid state_id or avatar_id: {sid!r} / {aid!r}")
            vpath = uploaded_videos.get(sid)
            if vpath is None and isinstance(shared_raw, dict) and shared_raw.get(sid):
                if shared_root is None:
                    raise ValueError("shared_paths_json rejected: BAKE_SHARED_ROOT is not configured")
                rel = str(shared_raw[sid]).replace("\\", "/").lstrip("/")
                cand = (shared_root / rel).resolve()
                if shared_root not in cand.parents or not cand.is_file():
                    raise ValueError(f"shared path escapes BAKE_SHARED_ROOT or missing: {rel!r}")
                vpath = cand
            if vpath is None or not vpath.is_file():
                raise ValueError(f"Missing video stream for state '{sid}'")
            states_payload.append(
                {
                    "state_id": sid,
                    "avatar_id": aid,
                    "video_path": str(vpath),
                    "status": "queued",
                    "progress": 0,
                    "error_code": "",
                    "error_msg": "",
                }
            )
        if not states_payload:
            raise ValueError("At least one state video is required")

        try:
            rec = mgr.enqueue(
                job_id=job_id,
                avatar_key=avatar_key,
                engine=engine,
                states=states_payload,
                work_dir=work_dir,
            )
        except OverflowError as exc:
            shutil.rmtree(work_dir, ignore_errors=True)
            return _json_err(str(exc), status=429, error_code="BAKE_QUEUE_FULL")

        return _json_ok(rec.to_dict(), status=202)
    except _PayloadTooLargeError as exc:
        shutil.rmtree(work_dir, ignore_errors=True)
        return _json_err(str(exc), status=413, error_code="PAYLOAD_TOO_LARGE")
    except ValueError as exc:
        shutil.rmtree(work_dir, ignore_errors=True)
        return _json_err(str(exc), status=422, error_code="VALIDATION_ERROR")
    except Exception as exc:
        shutil.rmtree(work_dir, ignore_errors=True)
        logger.exception("POST /api/bake failed")
        return _json_err(str(exc), status=500, error_code="BAKE_INTERNAL_ERROR")


async def get_bake_status(request: web.Request) -> web.Response:
    auth_err = check_worker_auth(request)
    if auth_err is not None:
        return auth_err
    job_id = (request.match_info.get("job_id") or "").strip()
    if not SAFE_ID_RE.match(job_id):
        return _json_err("Invalid job_id", status=422, error_code="INVALID_ID")
    rec = _get_bake_manager(request.app).get(job_id)
    if rec is None:
        return _json_err("Bake job not found", status=404, error_code="NOT_FOUND")
    return _json_ok(rec.to_dict())


async def cancel_bake(request: web.Request) -> web.Response:
    auth_err = check_worker_auth(request)
    if auth_err is not None:
        return auth_err
    job_id = (request.match_info.get("job_id") or "").strip()
    if not SAFE_ID_RE.match(job_id):
        return _json_err("Invalid job_id", status=422, error_code="INVALID_ID")
    rec = _get_bake_manager(request.app).cancel(job_id)
    if rec is None:
        return _json_err("Bake job not found", status=404, error_code="NOT_FOUND")
    return _json_ok(rec.to_dict())


async def evict_avatar(request: web.Request) -> web.Response:
    """Evict cached avatar entry under avatar_cache_lock (takes effect on new sessions only)."""
    auth_err = check_worker_auth(request)
    if auth_err is not None:
        return auth_err
    avatar_id = (request.match_info.get("avatar_id") or "").strip()
    if not SAFE_ID_RE.match(avatar_id):
        return _json_err("Invalid avatar_id", status=422, error_code="INVALID_ID")

    cache_dict = request.app.get("global_avatars")
    cache_lock = request.app.get("avatar_cache_lock")
    if cache_dict is None or cache_lock is None:
        import app as lt_app

        cache_dict = lt_app.global_avatars
        cache_lock = lt_app.avatar_cache_lock

    removed: list[str] = []
    with cache_lock:
        for key in list(cache_dict.keys()):
            if isinstance(key, tuple) and len(key) == 2 and key[1] == avatar_id:
                del cache_dict[key]
                removed.append(f"{key[0]}:{key[1]}")
    return _json_ok({"avatar_id": avatar_id, "evicted": removed, "evicted_count": len(removed)})


def setup_bake_routes(app: web.Application) -> None:
    app.router.add_post("/api/bake", start_bake)
    app.router.add_get("/api/bake/{job_id}", get_bake_status)
    app.router.add_post("/api/bake/{job_id}/cancel", cancel_bake)
    app.router.add_post("/api/avatars/{avatar_id}/evict", evict_avatar)
