"""Admin routes for avatar import, emotion profiles, single-clip upload, and baking."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import JSONResponse

from runtime.admin.avatar_import import (
    ALLOWED_VIDEO_EXTS,
    add_avatar_clip_from_path,
    import_avatar_from_path,
    save_upload_stream_to_temp,
    validate_clip_state_id,
)
from runtime.admin.bake_scheduler import (
    DEFAULT_BAKE_ENGINE,
    DEFAULT_MAX_BAKE_QUEUE,
    _build_worker_states_payload,
    cancel_worker_bake_job,
    classify_avatar_worker_bake,
    fetch_worker_baked_avatar_ids,
    run_bake_job_monitor,
)
from runtime.admin.routers.deps import (
    AvatarPatchRequest,
    BakeStartRequest,
    check_admin_access,
)
from runtime.admin.security import api_error
from runtime.db.store import (
    AssetInUseError,
    BakeInProgressError,
    BakeQueueFullError,
)
from runtime.emotions import (
    compile_emotion_profile,
    derive_emotion_profile_from_manifest,
    profile_to_editor_payload,
    render_emotion_prompt,
    resolve_emotion_profile_3level,
)

logger = logging.getLogger(__name__)


def register_avatars_routes(admin_router: APIRouter, state: Any) -> None:
    async def _query_worker_baked_snapshot() -> tuple[bool, bool, set[str]]:
        import sys

        gpu_ok, worker_url = _worker_available_for_bake()
        if not gpu_ok or not worker_url:
            return False, False, set()
        routes_mod = sys.modules.get("runtime.admin.routes")
        fetch_fn = getattr(routes_mod, "fetch_worker_baked_avatar_ids", fetch_worker_baked_avatar_ids)
        online, all_ids = await fetch_fn(worker_url=worker_url, timeout_s=1.5)
        if not online:
            return False, False, set()
        return True, True, all_ids

    @admin_router.get("/avatars")
    async def admin_list_avatars(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        avatars = state.store.list_avatars()
        worker_online, worker_baked_known, all_worker_ids = await _query_worker_baked_snapshot()
        enriched: list[dict[str, Any]] = []
        for av in avatars:
            info = classify_avatar_worker_bake(
                av,
                _resolve_avatar_manifest(av),
                worker_online=worker_online,
                worker_baked_known=worker_baked_known,
                all_worker_ids=all_worker_ids,
            )
            enriched.append(
                {
                    **av,
                    "worker_baked_state": info["worker_baked_state"],
                    "worker_baked_known": info["worker_baked_known"],
                    "worker_online": info["worker_online"],
                    "needs_bake": info["needs_bake"],
                    "effective_enabled": info["effective_enabled"],
                }
            )
        return JSONResponse(
            {
                "avatars": enriched,
                "worker_online": worker_online,
                "worker_baked_known": worker_baked_known,
            }
        )

    def _resolve_avatar_manifest(av: dict[str, Any]) -> dict[str, Any]:
        manifest = av.get("manifest") if isinstance(av.get("manifest"), dict) else {}
        if manifest.get("states"):
            return manifest
        key = str(av.get("avatar_key") or "").strip()
        if key and hasattr(state, "demo_manifest"):
            live = state.demo_manifest(key)
            if isinstance(live, dict) and live.get("states"):
                return live
        return manifest

    def _invalidate_emotion_cache() -> None:
        if hasattr(state, "invalidate_emotion_profile_cache"):
            state.invalidate_emotion_profile_cache()
        elif hasattr(state, "_profile_cache"):
            state._profile_cache.clear()

    def _worker_available_for_bake() -> tuple[bool, str]:
        if hasattr(state, "maybe_refresh_worker_health"):
            state.maybe_refresh_worker_health()
        worker_url = str(state.config.lipsync.livetalking.base_url or "").strip()
        is_gpu = state.runtime_mode.get("mode") == "gpu"
        if not is_gpu or not worker_url:
            return False, worker_url
        return True, worker_url

    def _launch_bake_monitor(job_id: str, av: dict[str, Any], states_payload: list[dict[str, Any]], worker_url: str) -> None:
        import sys

        task_map = getattr(state, "_bake_tasks", None)
        if task_map is None:
            task_map = {}
            state._bake_tasks = task_map
        routes_mod = sys.modules.get("runtime.admin.routes")
        monitor_fn = getattr(routes_mod, "run_bake_job_monitor", run_bake_job_monitor)
        task = asyncio.create_task(
            monitor_fn(
                state=state,
                job_id=job_id,
                avatar=av,
                states_payload=states_payload,
                worker_url=worker_url,
            )
        )
        task_map[job_id] = task
        task.add_done_callback(lambda _t, jid=job_id: task_map.pop(jid, None))

    @admin_router.post("/avatars/import")
    async def admin_import_avatar(
        request: Request,
        file: UploadFile = File(...),
        avatar_key: str = Form(""),
        display_name: str = Form(""),
        avatar_style: str = Form(""),
        lip_mode: str = Form(""),
        scene: str = Form(""),
        background_preset: str = Form(""),
        auto_bake: bool = Form(False),
        normalize_videos: bool = Form(False),
    ) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        suffix = Path(file.filename or "").suffix.lower() or ".bin"
        try:
            tmp_path, _size = await save_upload_stream_to_temp(file, suffix=suffix)
        except ValueError as exc:
            msg = str(exc)
            code = "PAYLOAD_TOO_LARGE" if "200 MiB" in msg else "IMPORT_INVALID"
            status_code = 413 if "200 MiB" in msg else 422
            return api_error(status_code, code, msg)

        try:
            existing_keys = {
                str(a.get("avatar_key") or "").strip().lower()
                for a in state.store.list_avatars()
            }
            should_norm = bool(normalize_videos or auto_bake)
            imported = import_avatar_from_path(
                filename=file.filename or "",
                payload_path=tmp_path,
                avatar_key=avatar_key,
                display_name=display_name,
                data_root=state.data_root,
                avatar_style=avatar_style,
                lip_mode=lip_mode,
                scene=scene,
                background_preset=background_preset,
                existing_keys=existing_keys,
                normalize_videos=should_norm,
            )
            warnings = imported.pop("warnings", [])
            bake_skipped_reason: str | None = None
            bake_job: dict[str, Any] | None = None
            gpu_ok, worker_url = _worker_available_for_bake()

            if auto_bake:
                if not gpu_ok:
                    bake_skipped_reason = "MOCK_MODE"
                    imported["bake_status"] = "uploaded"
                else:
                    imported["bake_status"] = "queued"
                    imported["bake_engine"] = DEFAULT_BAKE_ENGINE
            elif should_norm:
                imported["bake_status"] = "uploaded"

            av = state.store.create_avatar(**imported)
            if auto_bake and gpu_ok:
                states_payload = _build_worker_states_payload(av, None, state.data_root)
                try:
                    bake_job = state.store.create_bake_job(
                        av["id"],
                        engine=DEFAULT_BAKE_ENGINE,
                        states=states_payload,
                        worker_url=worker_url,
                        max_queue=DEFAULT_MAX_BAKE_QUEUE,
                    )
                    _launch_bake_monitor(bake_job["id"], av, states_payload, worker_url)
                    av = state.store.get_avatar(av["id"]) or av
                except BakeQueueFullError:
                    bake_skipped_reason = "BAKE_QUEUE_FULL"
                    av = state.store.update_avatar(av["id"], bake_status="uploaded")

            payload: dict[str, Any] = {"avatar": av}
            if warnings:
                payload["warnings"] = warnings
            if bake_job is not None:
                payload["bake_job"] = bake_job
            if bake_skipped_reason is not None:
                payload["bake_skipped_reason"] = bake_skipped_reason
            return JSONResponse(status_code=201, content=payload)
        except ValueError as exc:
            return api_error(422, "IMPORT_INVALID", str(exc))
        finally:
            shutil.rmtree(tmp_path.parent, ignore_errors=True)

    # ── Emotion Token Mapping Editor (7 endpoints) ───────────────────

    @admin_router.get("/avatars/{avatar_id}/emotion-profile")
    def admin_get_avatar_emotion_profile(request: Request, avatar_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        av = state.store.get_avatar(avatar_id)
        if av is None:
            return api_error(404, "NOT_FOUND", "形象不存在")
        manifest = _resolve_avatar_manifest(av)
        av_default = av.get("default_emotion_profile")
        if isinstance(av_default, dict) and av_default:
            prof, errs = compile_emotion_profile(av_default, manifest)
            if prof is not None and not errs:
                source = "avatar_default"
            else:
                prof, source = derive_emotion_profile_from_manifest(manifest, default_profile=state.profile)
        else:
            prof, source = derive_emotion_profile_from_manifest(manifest, default_profile=state.profile)
        editor = profile_to_editor_payload(prof, manifest)
        return JSONResponse(
            {
                "avatar_id": av["id"],
                "source": source,
                "profile": editor,
                "states": editor["states"],
                "rendered_prompt": render_emotion_prompt(prof),
            }
        )

    @admin_router.put("/avatars/{avatar_id}/emotion-profile")
    async def admin_put_avatar_emotion_profile(request: Request, avatar_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        av = state.store.get_avatar(avatar_id)
        if av is None:
            return api_error(404, "NOT_FOUND", "形象不存在")
        try:
            body = await request.json()
        except ValueError:
            return api_error(422, "INVALID_JSON", "请求体必须是有效的 JSON")
        draft = body.get("profile") if isinstance(body, dict) and isinstance(body.get("profile"), dict) else body
        manifest = _resolve_avatar_manifest(av)
        prof, errors = compile_emotion_profile(draft, manifest)
        if prof is None or errors:
            return api_error(
                422,
                "VALIDATION_ERROR",
                errors[0]["message"] if errors else "情绪映射校验失败",
                extra={"errors": errors},
            )
        state.store.set_avatar_emotion_profile(av["id"], draft)
        _invalidate_emotion_cache()
        editor = profile_to_editor_payload(prof, manifest)
        return JSONResponse(
            {
                "avatar_id": av["id"],
                "source": "avatar_default",
                "profile": editor,
                "states": editor["states"],
                "rendered_prompt": render_emotion_prompt(prof),
            }
        )

    @admin_router.delete("/avatars/{avatar_id}/emotion-profile")
    def admin_delete_avatar_emotion_profile(request: Request, avatar_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        av = state.store.get_avatar(avatar_id)
        if av is None:
            return api_error(404, "NOT_FOUND", "形象不存在")
        state.store.set_avatar_emotion_profile(av["id"], None)
        _invalidate_emotion_cache()
        manifest = _resolve_avatar_manifest(av)
        prof, source = derive_emotion_profile_from_manifest(manifest, default_profile=state.profile)
        editor = profile_to_editor_payload(prof, manifest)
        return JSONResponse(
            {
                "ok": True,
                "avatar_id": av["id"],
                "source": source,
                "profile": editor,
                "states": editor["states"],
                "rendered_prompt": render_emotion_prompt(prof),
            }
        )

    @admin_router.get("/roles/{role_id}/emotion-profile")
    def admin_get_role_emotion_profile(request: Request, role_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        role = state.store.get_role(role_id)
        if role is None:
            return api_error(404, "NOT_FOUND", "角色不存在")
        av = state.store.get_avatar(role["avatar_id"])
        manifest = _resolve_avatar_manifest(av) if av else {}
        prof, source = resolve_emotion_profile_3level(
            role_override=role.get("emotion_override"),
            avatar_default=av.get("default_emotion_profile") if av else None,
            avatar_manifest=manifest,
            default_profile=state.profile,
        )
        editor = profile_to_editor_payload(prof, manifest)
        return JSONResponse(
            {
                "role_id": role["id"],
                "avatar_id": role["avatar_id"],
                "source": source,
                "profile": editor,
                "states": editor["states"],
                "rendered_prompt": render_emotion_prompt(prof),
            }
        )

    @admin_router.put("/roles/{role_id}/emotion-profile")
    async def admin_put_role_emotion_profile(request: Request, role_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        role = state.store.get_role(role_id)
        if role is None:
            return api_error(404, "NOT_FOUND", "角色不存在")
        try:
            body = await request.json()
        except ValueError:
            return api_error(422, "INVALID_JSON", "请求体必须是有效的 JSON")
        draft = body.get("profile") if isinstance(body, dict) and isinstance(body.get("profile"), dict) else body
        av = state.store.get_avatar(role["avatar_id"])
        manifest = _resolve_avatar_manifest(av) if av else {}
        prof, errors = compile_emotion_profile(draft, manifest)
        if prof is None or errors:
            return api_error(
                422,
                "VALIDATION_ERROR",
                errors[0]["message"] if errors else "情绪映射校验失败",
                extra={"errors": errors},
            )
        state.store.set_role_emotion_override(role["id"], draft)
        _invalidate_emotion_cache()
        editor = profile_to_editor_payload(prof, manifest)
        return JSONResponse(
            {
                "role_id": role["id"],
                "avatar_id": role["avatar_id"],
                "source": "role_override",
                "profile": editor,
                "states": editor["states"],
                "rendered_prompt": render_emotion_prompt(prof),
            }
        )

    @admin_router.delete("/roles/{role_id}/emotion-profile")
    def admin_delete_role_emotion_profile(request: Request, role_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        role = state.store.get_role(role_id)
        if role is None:
            return api_error(404, "NOT_FOUND", "角色不存在")
        state.store.set_role_emotion_override(role["id"], None)
        _invalidate_emotion_cache()
        av = state.store.get_avatar(role["avatar_id"])
        manifest = _resolve_avatar_manifest(av) if av else {}
        prof, source = resolve_emotion_profile_3level(
            role_override=None,
            avatar_default=av.get("default_emotion_profile") if av else None,
            avatar_manifest=manifest,
            default_profile=state.profile,
        )
        editor = profile_to_editor_payload(prof, manifest)
        return JSONResponse(
            {
                "ok": True,
                "role_id": role["id"],
                "avatar_id": role["avatar_id"],
                "source": source,
                "profile": editor,
                "states": editor["states"],
                "rendered_prompt": render_emotion_prompt(prof),
            }
        )

    @admin_router.post("/emotion-profile/preview")
    async def admin_preview_emotion_profile(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            body = await request.json()
        except ValueError:
            return api_error(422, "INVALID_JSON", "请求体必须是有效的 JSON")
        if not isinstance(body, dict):
            return api_error(422, "INVALID_JSON", "请求体必须是对象")
        avatar_id = str(body.get("avatar_id") or "").strip()
        manifest: dict[str, Any] = {}
        if avatar_id:
            av = state.store.get_avatar(avatar_id)
            if av is not None:
                manifest = _resolve_avatar_manifest(av)
        elif isinstance(body.get("manifest"), dict):
            manifest = body["manifest"]
        draft = body.get("profile") if isinstance(body.get("profile"), dict) else body
        lang = str(body.get("lang") or "zh")
        prof, errors = compile_emotion_profile(draft, manifest)
        if prof is None or errors:
            return JSONResponse({"valid": False, "errors": errors, "rendered_prompt": ""})
        return JSONResponse(
            {
                "valid": True,
                "errors": [],
                "rendered_prompt": render_emotion_prompt(prof, lang=lang),
                "client_payload": prof.to_client_payload(),
            }
        )

    # ── Avatar Bake Jobs (MuseTalk 1.5 locked) ───────────────────────

    @admin_router.post("/avatars/{avatar_id}/bake")
    async def admin_start_avatar_bake(
        request: Request,
        avatar_id: str,
        body: BakeStartRequest | None = None,
    ) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        av = state.store.get_avatar(avatar_id)
        if av is None:
            return api_error(404, "NOT_FOUND", "形象不存在")
        req_engine = (body.engine if body else DEFAULT_BAKE_ENGINE).strip().lower()
        if req_engine != "musetalk":
            return api_error(422, "ENGINE_LOCKED", "一键烘焙仅支持 MuseTalk 1.5 (musetalk)")
        gpu_ok, worker_url = _worker_available_for_bake()
        if not gpu_ok:
            return api_error(409, "GPU_WORKER_UNAVAILABLE", "当前为无 GPU 演练模式或 GPU Worker 未连接，无法发起口型烘焙")
        state_filter = body.states if (body and body.states) else None
        av_with_manifest = {**av, "manifest": _resolve_avatar_manifest(av)}
        states_payload = _build_worker_states_payload(av_with_manifest, state_filter, state.data_root)
        if not states_payload:
            return api_error(422, "NO_STATES_TO_BAKE", "未找到可烘焙的底片视频状态")
        try:
            job = state.store.create_bake_job(
                av["id"],
                engine="musetalk",
                states=states_payload,
                worker_url=worker_url,
                max_queue=DEFAULT_MAX_BAKE_QUEUE,
            )
        except BakeInProgressError as exc:
            return api_error(409, "BAKE_IN_PROGRESS", str(exc))
        except BakeQueueFullError as exc:
            return api_error(429, "BAKE_QUEUE_FULL", str(exc))
        _launch_bake_monitor(job["id"], av, states_payload, worker_url)
        return JSONResponse(status_code=202, content={"job": job})

    def _compute_avatar_state_bindings(av: dict[str, Any]) -> dict[str, list[str]]:
        manifest = _resolve_avatar_manifest(av)
        av_default = av.get("default_emotion_profile")
        if isinstance(av_default, dict) and av_default:
            prof, errs = compile_emotion_profile(av_default, manifest)
            if prof is None or errs:
                prof, _src = derive_emotion_profile_from_manifest(manifest, default_profile=state.profile)
        else:
            prof, _src = derive_emotion_profile_from_manifest(manifest, default_profile=state.profile)
        editor = profile_to_editor_payload(prof, manifest)
        raw_states = manifest.get("states") if isinstance(manifest.get("states"), dict) else {}
        bindings: dict[str, list[str]] = {str(sid): [] for sid in raw_states}
        for row in editor.get("rows") or []:
            if row.get("enabled") is False:
                continue
            tok = str(row.get("token") or "").strip()
            if not tok:
                continue
            for var in row.get("variants") or []:
                sid = str(var.get("state_id") or "").strip()
                if not sid:
                    continue
                bindings.setdefault(sid, [])
                if tok not in bindings[sid]:
                    bindings[sid].append(tok)
        return bindings

    @admin_router.post("/avatars/{avatar_id}/clips")
    async def admin_upload_avatar_clip(
        request: Request,
        avatar_id: str,
        file: UploadFile = File(...),
        state_id: str = Form(...),
        label: str = Form(""),
        replace: bool = Form(False),
        bake_now: bool = Form(False),
    ) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        av = state.store.get_avatar(avatar_id)
        if av is None:
            return api_error(404, "NOT_FOUND", "形象不存在")
        if av.get("source_type") == "builtin":
            return api_error(
                409,
                "BUILTIN_READONLY",
                "内置模板为只读，请先导入/复制自定义形象后再添加底片",
            )

        try:
            clean_state_id = validate_clip_state_id(state_id)
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

        ext = Path(file.filename or "").suffix.lower()
        if ext not in ALLOWED_VIDEO_EXTS:
            return api_error(422, "INVALID_CLIP_FORMAT", f"仅支持 .mp4 或 .mov 视频文件（当前：{ext or '(none)'}）")

        existing_manifest = dict(av.get("manifest") or {})
        existing_states = dict(existing_manifest.get("states") or {})
        already_exists = clean_state_id in existing_states
        if already_exists and not replace:
            return api_error(
                409,
                "STATE_ALREADY_EXISTS",
                f"动作 ID「{clean_state_id}」已存在，如需覆盖请勾选允许替换或传入 replace=true",
            )

        try:
            tmp_path, _size = await save_upload_stream_to_temp(file, suffix=ext)
        except ValueError as exc:
            msg = str(exc)
            code = "PAYLOAD_TOO_LARGE" if "200 MiB" in msg else "IMPORT_INVALID"
            status_code = 413 if "200 MiB" in msg else 422
            return api_error(status_code, code, msg)

        try:
            clip_res = add_avatar_clip_from_path(
                filename=file.filename or f"{clean_state_id}{ext}",
                payload_path=tmp_path,
                avatar_key=av["avatar_key"],
                state_id=clean_state_id,
                data_root=state.data_root,
            )
        except ValueError as exc:
            return api_error(422, "IMPORT_INVALID", str(exc))
        finally:
            shutil.rmtree(tmp_path.parent, ignore_errors=True)

        # Preserve prior implicit bindings before adding a brand-new state so new clips start unbound ([])
        if (
            not already_exists
            and not av.get("default_emotion_profile")
            and not existing_manifest.get("emotion_slots")
            and not existing_manifest.get("emotion_routing")
            and existing_states
        ):
            prior_routing: dict[str, list[str]] = {}
            for old_sid in existing_states:
                tok = "neutral" if old_sid == "idle" else old_sid
                prior_routing[tok] = [old_sid]
            existing_manifest["emotion_routing"] = prior_routing

        meta = clip_res.get("meta") or {}
        prev_entry = existing_states.get(clean_state_id) if isinstance(existing_states.get(clean_state_id), dict) else {}
        clean_label = (label or "").strip()[:60]
        label_zh = clean_label or str(prev_entry.get("label_zh") or clean_state_id)
        label_en = clean_label or str(prev_entry.get("label_en") or clean_state_id)
        new_state_entry: dict[str, Any] = {
            **prev_entry,
            "avatar_id": f"{av['avatar_key']}_{clean_state_id}",
            "video": clip_res["video"],
            "label_zh": label_zh,
            "label_en": label_en,
            "fps": 25,
            "bake_status": "uploaded",
        }
        if meta.get("frame_count"):
            new_state_entry["frame_count"] = int(meta["frame_count"])
        if meta.get("duration_s"):
            new_state_entry["duration_ms"] = int(round(float(meta["duration_s"]) * 1000))

        existing_states[clean_state_id] = new_state_entry
        existing_manifest["states"] = existing_states
        existing_manifest.setdefault("asset_base_url", f"/data/avatars/{av['avatar_key']}")

        avatar_dir = (state.data_root / "avatars" / av["avatar_key"]).resolve()
        if avatar_dir.is_dir():
            (avatar_dir / "manifest.json").write_text(
                json.dumps(existing_manifest, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        updated_av = state.store.update_avatar(
            av["id"],
            manifest=existing_manifest,
            state_count=len(existing_states),
        )
        _invalidate_emotion_cache()

        bake_job: dict[str, Any] | None = None
        bake_skipped_reason: str | None = None
        if bake_now:
            gpu_ok, worker_url = _worker_available_for_bake()
            if not gpu_ok:
                bake_skipped_reason = "MOCK_MODE"
            else:
                states_payload = _build_worker_states_payload(updated_av, [clean_state_id], state.data_root)
                if states_payload:
                    try:
                        bake_job = state.store.create_bake_job(
                            updated_av["id"],
                            engine=DEFAULT_BAKE_ENGINE,
                            states=states_payload,
                            worker_url=worker_url,
                            max_queue=DEFAULT_MAX_BAKE_QUEUE,
                        )
                        _launch_bake_monitor(bake_job["id"], updated_av, states_payload, worker_url)
                        updated_av = state.store.get_avatar(updated_av["id"]) or updated_av
                    except BakeInProgressError:
                        bake_skipped_reason = "BAKE_IN_PROGRESS"
                    except BakeQueueFullError:
                        bake_skipped_reason = "BAKE_QUEUE_FULL"

        payload: dict[str, Any] = {
            "avatar": updated_av,
            "state_id": clean_state_id,
            "state": new_state_entry,
            "replaced": already_exists,
            "state_bindings": _compute_avatar_state_bindings(updated_av),
        }
        if clip_res.get("warnings"):
            payload["warnings"] = clip_res["warnings"]
        if bake_job is not None:
            payload["bake_job"] = bake_job
        if bake_skipped_reason is not None:
            payload["bake_skipped_reason"] = bake_skipped_reason
        return JSONResponse(status_code=200 if already_exists else 201, content=payload)

    @admin_router.get("/avatars/{avatar_id}/bake-jobs")
    async def admin_list_avatar_bake_jobs(request: Request, avatar_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        av = state.store.get_avatar(avatar_id)
        if av is None:
            return api_error(404, "NOT_FOUND", "形象不存在")
        worker_online, worker_baked_known, all_worker_ids = await _query_worker_baked_snapshot()
        info = classify_avatar_worker_bake(
            av,
            _resolve_avatar_manifest(av),
            worker_online=worker_online,
            worker_baked_known=worker_baked_known,
            all_worker_ids=all_worker_ids,
        )
        return JSONResponse(
            {
                "active_job": state.store.get_active_bake_job(av["id"]),
                "jobs": state.store.list_bake_jobs(av["id"]),
                "state_bindings": _compute_avatar_state_bindings(av),
                "worker_baked_ids": info["worker_baked_ids"],
                "worker_baked_known": info["worker_baked_known"],
                "worker_online": info["worker_online"],
                "worker_baked_state": info["worker_baked_state"],
                "needs_bake": info["needs_bake"],
                "effective_enabled": info["effective_enabled"],
            }
        )

    @admin_router.post("/bake-jobs/{job_id}/cancel")
    async def admin_cancel_bake_job(request: Request, job_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        job = state.store.get_bake_job(job_id)
        if job is None:
            return api_error(404, "NOT_FOUND", "烘焙任务不存在")
        if job["status"] in {"ready", "failed", "cancelled"}:
            return api_error(409, "BAKE_NOT_CANCELLABLE", f"任务当前状态 ({job['status']}) 不可取消")
        if job["worker_url"] and job["worker_job_id"]:
            try:
                await cancel_worker_bake_job(
                    worker_url=job["worker_url"],
                    worker_job_id=job["worker_job_id"],
                )
            except Exception as exc:
                logger.debug("cancel_worker_bake_job ignored for %s: %s", job_id, exc)
        updated = state.store.update_bake_job(
            job_id,
            status="cancelled",
            error_code="CANCELLED",
            error_message="用户已取消烘焙任务",
        )
        task_map = getattr(state, "_bake_tasks", {})
        task = task_map.pop(job_id, None)
        if task is not None and not task.done():
            task.cancel()
        return JSONResponse({"job": updated})

    @admin_router.post("/bake-jobs/{job_id}/retry")
    async def admin_retry_bake_job(request: Request, job_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        old = state.store.get_bake_job(job_id)
        if old is None:
            return api_error(404, "NOT_FOUND", "烘焙任务不存在")
        if old["status"] not in {"failed", "cancelled"}:
            return api_error(409, "BAKE_NOT_RETRYABLE", f"仅 failed / cancelled 任务支持重试（当前：{old['status']}）")
        av = state.store.get_avatar(old["avatar_id"])
        if av is None:
            return api_error(404, "NOT_FOUND", "关联形象不存在")
        gpu_ok, worker_url = _worker_available_for_bake()
        if not gpu_ok:
            return api_error(409, "GPU_WORKER_UNAVAILABLE", "当前为无 GPU 演练模式或 GPU Worker 未连接，无法重试烘焙")
        failed_states = [
            str(s.get("state_id"))
            for s in (old.get("states") or [])
            if isinstance(s, dict) and s.get("state_id") and s.get("status") != "ready"
        ]
        av_with_manifest = {**av, "manifest": _resolve_avatar_manifest(av)}
        states_payload = _build_worker_states_payload(av_with_manifest, failed_states or None, state.data_root)
        try:
            new_job = state.store.create_bake_job(
                av["id"],
                engine="musetalk",
                states=states_payload,
                worker_url=worker_url,
                max_queue=DEFAULT_MAX_BAKE_QUEUE,
                attempt_count=int(old.get("attempt_count") or 1) + 1,
            )
        except BakeInProgressError as exc:
            return api_error(409, "BAKE_IN_PROGRESS", str(exc))
        except BakeQueueFullError as exc:
            return api_error(429, "BAKE_QUEUE_FULL", str(exc))
        _launch_bake_monitor(new_job["id"], av, states_payload, worker_url)
        return JSONResponse(status_code=202, content={"job": new_job})

    @admin_router.patch("/avatars/{avatar_id}")
    async def admin_patch_avatar(request: Request, avatar_id: str, body: AvatarPatchRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        if body.is_enabled is True:
            existing = state.store.get_avatar(avatar_id)
            if existing is None:
                return api_error(404, "NOT_FOUND", "形象不存在")
            worker_online, worker_baked_known, all_worker_ids = await _query_worker_baked_snapshot()
            info = classify_avatar_worker_bake(
                existing,
                _resolve_avatar_manifest(existing),
                worker_online=worker_online,
                worker_baked_known=worker_baked_known,
                all_worker_ids=all_worker_ids,
            )
            if info["needs_bake"]:
                return api_error(
                    409,
                    "AVATAR_NEEDS_BAKE",
                    "需先在烘焙页完成全部底片烘焙后再启用该形象",
                )
        try:
            av = state.store.update_avatar(
                avatar_id, display_name=body.display_name, is_enabled=body.is_enabled
            )
            return JSONResponse({"avatar": av})
        except KeyError:
            return api_error(404, "NOT_FOUND", "形象不存在")
        except AssetInUseError as exc:
            return api_error(409, exc.code, str(exc), extra={"roles": exc.roles})
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.delete("/avatars/{avatar_id}")
    def admin_delete_avatar(request: Request, avatar_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            removed = state.store.delete_avatar(avatar_id)
            if removed["source_type"] == "local_import":
                target = (state.store.base_dir / removed["storage_dir"]).resolve()
                avatars_root = (state.data_root / "avatars").resolve()
                if avatars_root in target.parents and target.exists():
                    shutil.rmtree(target, ignore_errors=True)
            return JSONResponse({"ok": True})
        except KeyError:
            return api_error(404, "NOT_FOUND", "形象不存在")
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))
