"""Async GPU Worker bake dispatcher, HTTP polling, cancel, retry & cache eviction."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

import httpx

from runtime.config import resolve_repo_path
from runtime.providers.base import should_trust_env, validate_http_url

logger = logging.getLogger(__name__)

DEFAULT_MAX_BAKE_QUEUE = 5
DEFAULT_POLL_INTERVAL_S = 2.0
DEFAULT_BAKE_ENGINE = "musetalk"


def _worker_headers() -> dict[str, str]:
    token = os.environ.get("TALKALIVE_WORKER_TOKEN", "").strip() or os.environ.get("WORKER_TOKEN", "").strip()
    return {"X-Worker-Token": token} if token else {}


def _build_worker_states_payload(avatar: dict[str, Any], state_filter: list[str] | None, data_root: Path) -> list[dict[str, Any]]:
    manifest = avatar.get("manifest") if isinstance(avatar.get("manifest"), dict) else {}
    raw_states = manifest.get("states") if isinstance(manifest.get("states"), dict) else {}
    candidate_dirs: list[Path] = []
    storage_dir = str(avatar.get("storage_dir") or "").strip().lstrip("/")
    if avatar.get("source_type") == "builtin":
        if storage_dir:
            candidate_dirs.append(resolve_repo_path(storage_dir).resolve())
        candidate_dirs.append((data_root / "avatars" / avatar["avatar_key"]).resolve())
    else:
        candidate_dirs.append((data_root / "avatars" / avatar["avatar_key"]).resolve())
        if storage_dir:
            candidate_dirs.append(resolve_repo_path(storage_dir).resolve())
    wanted = set(state_filter) if state_filter else None
    out: list[dict[str, Any]] = []
    for sid, meta in raw_states.items():
        if wanted is not None and sid not in wanted:
            continue
        if not isinstance(meta, dict):
            continue
        video_name = str(meta.get("video") or "").strip()
        if not video_name:
            continue
        vname = Path(video_name).name
        vpath_str = ""
        for base_dir in candidate_dirs:
            cand = (base_dir / vname).resolve()
            if cand.is_relative_to(base_dir) and cand.is_file():
                vpath_str = str(cand)
                break
        out.append(
            {
                "state_id": str(sid),
                "avatar_id": str(meta.get("avatar_id") or f"{avatar['avatar_key']}_{sid}"),
                "video_path": vpath_str,
                "video_name": vname,
                "status": "queued",
                "progress": 0,
                "error_code": "",
                "error_msg": "",
            }
        )
    return out


async def fetch_worker_baked_avatar_ids(
    *,
    worker_url: str,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float = 1.5,
) -> tuple[bool, set[str]]:
    """Query GPU Worker GET /api/avatars with short timeout; return (online, avatar_id_set)."""
    try:
        url = validate_http_url(worker_url)
    except ValueError:
        return False, set()
    try:
        async with httpx.AsyncClient(
            timeout=timeout_s,
            transport=transport,
            trust_env=should_trust_env(url),
        ) as client:
            resp = await client.get(f"{url}/api/avatars", headers=_worker_headers())
            resp.raise_for_status()
            payload = resp.json()
    except Exception as exc:
        logger.debug("fetch_worker_baked_avatar_ids(%s) failed: %s", url, exc)
        return False, set()

    if not isinstance(payload, dict) or payload.get("code", 0) != 0:
        return False, set()
    data = payload.get("data")
    if isinstance(data, dict) and isinstance(data.get("avatars"), list):
        items = data["avatars"]
    elif isinstance(payload.get("avatars"), list):
        items = payload["avatars"]
    else:
        return False, set()

    baked: set[str] = set()
    for item in items:
        if isinstance(item, dict):
            aid = str(item.get("avatar_id") or "").strip()
        else:
            aid = str(item or "").strip()
        if aid:
            baked.add(aid)
    return True, baked


def classify_avatar_worker_bake(
    avatar: dict[str, Any],
    manifest: dict[str, Any] | None,
    *,
    worker_online: bool,
    worker_baked_known: bool,
    all_worker_ids: set[str],
) -> dict[str, Any]:
    """Match an avatar's manifest states against Worker /api/avatars truth."""
    m = manifest if isinstance(manifest, dict) else {}
    raw_states = m.get("states") if isinstance(m.get("states"), dict) else {}
    avatar_key = str(avatar.get("avatar_key") or "").strip()
    db_enabled = bool(avatar.get("is_enabled", True))
    lip_mode = str(avatar.get("lip_mode") or m.get("lip_mode") or "").strip().lower()
    lip_sync_required = (
        avatar.get("lip_sync_req") is not False
        and m.get("lip_sync_required") is not False
        and lip_mode != "animated_talk"
    )

    if not worker_baked_known:
        return {
            "worker_baked_ids": [],
            "worker_baked_known": False,
            "worker_online": bool(worker_online),
            "worker_baked_state": "unknown",
            "needs_bake": False,
            "effective_enabled": db_enabled,
        }

    matched_ids: list[str] = []
    seen_ids: set[str] = set()
    total_states = 0
    ready_states = 0
    for sid, meta in raw_states.items():
        total_states += 1
        meta_dict = meta if isinstance(meta, dict) else {}
        aid = str(meta_dict.get("avatar_id") or (f"{avatar_key}_{sid}" if avatar_key else sid)).strip()
        in_worker = bool(aid and aid in all_worker_ids)
        if in_worker and aid not in seen_ids:
            seen_ids.add(aid)
            matched_ids.append(aid)
        st_bake = str(meta_dict.get("bake_status") or "").strip().lower()
        if in_worker and st_bake != "uploaded":
            ready_states += 1

    if total_states > 0 and ready_states == total_states:
        baked_state = "ready"
    elif ready_states > 0:
        baked_state = "partial"
    else:
        baked_state = "unbaked"

    needs_bake = bool(lip_sync_required and baked_state != "ready")
    return {
        "worker_baked_ids": matched_ids,
        "worker_baked_known": True,
        "worker_online": bool(worker_online),
        "worker_baked_state": baked_state,
        "needs_bake": needs_bake,
        "effective_enabled": bool(db_enabled and not needs_bake),
    }


async def submit_bake_to_worker(
    *,
    worker_url: str,
    job_id: str,
    avatar_key: str,
    engine: str,
    states: list[dict[str, Any]],
    shared_root: str = "",
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    """Send POST /api/bake to GPU Worker via multipart/form-data (default) or shared path fast-path."""
    url = validate_http_url(worker_url)
    headers = _worker_headers()
    meta_states = [
        {"state_id": s["state_id"], "avatar_id": s["avatar_id"], "video_name": s["video_name"]}
        for s in states
    ]
    use_shared = bool(shared_root and all(s.get("video_path") for s in states))
    form_data: dict[str, str] = {
        "job_id": job_id,
        "avatar_key": avatar_key,
        "engine": engine,
        "states_json": json.dumps(meta_states, ensure_ascii=False),
    }

    async with httpx.AsyncClient(
        timeout=timeout_s,
        transport=transport,
        trust_env=should_trust_env(url),
    ) as client:
        if use_shared:
            shared_root_path = Path(shared_root).resolve()
            rel_paths: dict[str, str] = {}
            all_inside = True
            for s in states:
                vp = Path(s["video_path"]).resolve()
                try:
                    rel_paths[s["state_id"]] = vp.relative_to(shared_root_path).as_posix()
                except ValueError:
                    all_inside = False
                    break
            if all_inside:
                form_data["shared_paths_json"] = json.dumps(rel_paths, ensure_ascii=False)
                resp = await client.post(f"{url}/api/bake", data=form_data, headers=headers)
                resp.raise_for_status()
                return resp.json()

        # Default cross-host route (D1): stream standardized 25fps videos via multipart/form-data
        open_handles = []
        files: list[tuple[str, tuple[str, Any, str]]] = []
        try:
            for s in states:
                vp = Path(s["video_path"]) if s.get("video_path") else None
                if vp is not None and vp.is_file():
                    fh = vp.open("rb")
                    open_handles.append(fh)
                    files.append((f"video_{s['state_id']}", (s["video_name"], fh, "video/mp4")))
            resp = await client.post(f"{url}/api/bake", data=form_data, files=files or None, headers=headers)
            resp.raise_for_status()
            return resp.json()
        finally:
            for fh in open_handles:
                try:
                    fh.close()
                except Exception as exc:
                    logger.debug("Ignored error during cleanup/optional op: %s", exc)


async def poll_worker_bake_job(
    *,
    worker_url: str,
    worker_job_id: str,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    url = validate_http_url(worker_url)
    async with httpx.AsyncClient(
        timeout=timeout_s,
        transport=transport,
        trust_env=should_trust_env(url),
    ) as client:
        resp = await client.get(f"{url}/api/bake/{worker_job_id}", headers=_worker_headers())
        resp.raise_for_status()
        return resp.json()


async def cancel_worker_bake_job(
    *,
    worker_url: str,
    worker_job_id: str,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    url = validate_http_url(worker_url)
    async with httpx.AsyncClient(
        timeout=timeout_s,
        transport=transport,
        trust_env=should_trust_env(url),
    ) as client:
        resp = await client.post(f"{url}/api/bake/{worker_job_id}/cancel", headers=_worker_headers())
        resp.raise_for_status()
        return resp.json()


async def evict_worker_avatar(
    *,
    worker_url: str,
    avatar_id: str,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    url = validate_http_url(worker_url)
    async with httpx.AsyncClient(
        timeout=timeout_s,
        transport=transport,
        trust_env=should_trust_env(url),
    ) as client:
        resp = await client.post(f"{url}/api/avatars/{avatar_id}/evict", headers=_worker_headers())
        resp.raise_for_status()
        return resp.json()


async def run_bake_job_monitor(
    *,
    state: Any,
    job_id: str,
    avatar: dict[str, Any],
    states_payload: list[dict[str, Any]],
    worker_url: str,
    poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
    transport: httpx.AsyncBaseTransport | None = None,
) -> None:
    """Background task: submit job to GPU Worker, poll every 2s, update DB & evict cache on ready."""
    store = state.store
    shared_root = os.environ.get("TALKALIVE_BAKE_SHARED_ROOT", "").strip()
    try:
        submit_resp = await submit_bake_to_worker(
            worker_url=worker_url,
            job_id=job_id,
            avatar_key=avatar["avatar_key"],
            engine=DEFAULT_BAKE_ENGINE,
            states=states_payload,
            shared_root=shared_root,
            transport=transport,
        )
        data = submit_resp.get("data") if isinstance(submit_resp.get("data"), dict) else submit_resp
        worker_job_id = str(data.get("job_id") or job_id)
        store.update_bake_job(
            job_id,
            worker_url=worker_url,
            worker_job_id=worker_job_id,
            status=str(data.get("status") or "queued"),
            stage=str(data.get("stage") or "queued"),
        )
    except httpx.HTTPStatusError as exc:
        code = "BAKE_QUEUE_FULL" if exc.response.status_code == 429 else "WORKER_REJECTED"
        msg = f"GPU Worker 拒绝烘焙请求 (HTTP {exc.response.status_code})"
        try:
            body = exc.response.json()
            if isinstance(body, dict):
                code = str(body.get("error_code") or body.get("code") or code)
                msg = str(body.get("msg") or body.get("error_message") or msg)
        except Exception as exc:
            logger.debug("Ignored error during cleanup/optional op: %s", exc)
        store.update_bake_job(job_id, status="failed", error_code=code, error_message=msg)
        return
    except Exception as exc:
        store.update_bake_job(
            job_id,
            status="failed",
            error_code="WORKER_OFFLINE",
            error_message=f"无法连接 GPU Worker 发起烘焙：{exc}",
        )
        return

    while True:
        current = store.get_bake_job(job_id)
        if current is None or current["status"] in {"cancelled", "ready", "failed"}:
            return
        await asyncio.sleep(poll_interval_s)
        try:
            poll_resp = await poll_worker_bake_job(
                worker_url=worker_url,
                worker_job_id=current["worker_job_id"] or job_id,
                transport=transport,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                store.update_bake_job(
                    job_id,
                    status="failed",
                    error_code="WORKER_JOB_NOT_FOUND",
                    error_message="GPU Worker 上未找到该烘焙任务（Worker 可能已重启），请重新发起烘焙。",
                )
                return
            logger.warning("Bake job %s poll HTTP error (%s): %s", job_id, exc.response.status_code, exc)
            continue
        except Exception as exc:
            logger.warning("Bake job %s poll failed: %s", job_id, exc)
            continue

        data = poll_resp.get("data") if isinstance(poll_resp.get("data"), dict) else poll_resp
        w_status = str(data.get("status") or current["status"])
        store.update_bake_job(
            job_id,
            status=w_status,
            progress_pct=int(data.get("progress_pct") or current["progress_pct"]),
            current_state=str(data.get("current_state") or ""),
            stage=str(data.get("stage") or ""),
            states=data.get("states") if isinstance(data.get("states"), list) else None,
            error_code=str(data.get("error_code") or ""),
            error_message=str(data.get("error_message") or ""),
        )
        if w_status == "ready":
            # Mark baked states ready inside custom avatar manifest
            fresh_av = store.get_avatar(avatar["id"])
            if fresh_av and fresh_av.get("source_type") != "builtin" and isinstance(fresh_av.get("manifest"), dict):
                manifest_copy = dict(fresh_av["manifest"])
                states_map = dict(manifest_copy.get("states") or {})
                changed = False
                for s in states_payload:
                    sid = str(s.get("state_id") or "")
                    if sid and isinstance(states_map.get(sid), dict) and states_map[sid].get("bake_status") != "ready":
                        states_map[sid] = {**states_map[sid], "bake_status": "ready"}
                        changed = True
                if changed:
                    manifest_copy["states"] = states_map
                    store.update_avatar(fresh_av["id"], manifest=manifest_copy)
                    manifest_file = (state.data_root / "avatars" / fresh_av["avatar_key"] / "manifest.json").resolve()
                    if manifest_file.parent.is_dir():
                        try:
                            manifest_file.write_text(json.dumps(manifest_copy, ensure_ascii=False, indent=2), encoding="utf-8")
                        except OSError:
                            pass
            for s in states_payload:
                aid = s.get("avatar_id")
                if aid:
                    try:
                        await evict_worker_avatar(worker_url=worker_url, avatar_id=aid, transport=transport)
                    except Exception as exc:
                        logger.warning("Post-bake evict failed for %s: %s", aid, exc)
            return
        if w_status in {"failed", "cancelled"}:
            return
