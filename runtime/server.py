"""FastAPI HTTP + WebSocket gateway for TalkAlive runtime and zero-build web frontend."""

from __future__ import annotations

import argparse
import asyncio
import inspect
import io
import logging
import os
import secrets
import threading
import time
import wave
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from runtime import __version__
from runtime.admin.bake_scheduler import classify_avatar_worker_bake, fetch_worker_baked_avatar_ids
from runtime.admin.routers.deps import authenticate_client_credentials, check_client_access
from runtime.admin.routes import _sanitize_role_for_client, check_admin_access, register_studio_routes
from runtime.admin.security import (
    allow_unauthenticated_public,
    api_error,
    constant_time_equals,
    resolve_admin_token,
    resolve_auth_mode_for_token,
    validate_listen_host_security,
)
from runtime.config import TalkAliveConfig, load_config, public_ice_servers, resolve_repo_path
from runtime.contracts import AudioChunk, PCMFormat
from runtime.db.store import StudioStore
from runtime.demo_avatars import (
    AVATAR_KEY_ALIASES,
    KNOWN_AVATAR_DIRS,
    discover_demo_avatars,
    merge_db_demo_avatars,
    normalize_avatar_key as _normalize_avatar_key,
    normalize_demo_manifest as _normalize_demo_manifest,
    parse_fps as _parse_fps,
)
from runtime.emotions import EmotionProfile, load_emotion_profile
from runtime.gpu_detect import (
    detect_local_accelerator,
    detect_nvidia_gpu,
    probe_worker_health,
    resolve_effective_lipsync,
)
from runtime.pipeline import TurnPipeline
from runtime.providers.bootstrap import build_registries
from runtime.providers.factory import (
    InMemorySecretStore,
    build_provider_instance,
    resolve_secret,
    tts_supports_voice_clone,
)
from runtime.providers.knowledge.local_docs import LocalDocsKnowledge
from runtime.providers.llm.openai_compat import OpenAICompatLLM
from runtime.providers.tts.clone_common import TTSProviderError, pcm16le_to_mp3
from runtime.providers.tts.edge_tts import EdgeTTSProvider, select_edge_voice
from runtime.registry import RuntimeRegistries
from runtime.session_service import (
    SessionRecord,
    base_tts_params_from_config,
    cancel_session_speak_queue,
    cleanup_sessions,
    close_session as _close_session_impl,
    get_session_or_404,
    list_sessions_summary,
    negotiate_offer_impl,
    reap_idle_sessions as _reap_idle_sessions_impl,
    reset_session_context,
    resolve_disconnect_grace_s,
    resolve_emotion_profile_with_source,
    resolve_knowledge_for_role,
    resolve_tts_factory_for_role,
    resolve_voice_clone_overrides,
    set_avatar_with_recovery,
)
from runtime.ws_handler import (
    handle_ws_chat,
    match_fixed_fallback_reply as _match_fixed_fallback_reply,
    normalize_lang as _normalize_lang,
    run_local_rehearsal as _run_local_rehearsal,
    serialize_event as _serialize_event,
)

logger = logging.getLogger(__name__)


class SessionCreateRequest(BaseModel):
    backend: str | None = None
    avatar_id: str | None = None
    role_id: str | None = None
    session_token: str | None = None
    channel: str | None = None


class AvatarSwitchRequest(BaseModel):
    avatar_id: str = Field(min_length=1, max_length=100)
    immediate: bool = False
    seq: int | None = Field(default=None, ge=1)


class OfferRequest(BaseModel):
    type: str = "offer"
    sdp: str = Field(min_length=1)
    avatar_id: str | None = None


class RuntimeConfigUpdate(BaseModel):
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None
    tts_provider: str | None = None
    lipsync_backend: str | None = None


class TTSPreviewRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    role_id: str | None = None
    voice: str | None = None
    voice_id: str | None = None
    provider: str | None = None
    tts_config_id: str | None = None
    rate: str | None = None


class FallbackChatRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    lang: str | None = None


class RuntimeState:
    def __init__(self, config: TalkAliveConfig) -> None:
        self.config = config
        self.admin_token: str = str(config.admin.admin_token or "").strip()
        self.auth_mode: str = resolve_auth_mode_for_token(self.admin_token)
        validate_listen_host_security(
            config.server.host,
            admin_token=self.admin_token,
            allow_public=config.admin.allow_unauthenticated_public,
        )
        db_path = resolve_repo_path(config.admin.db_path)
        self.data_root: Path = db_path.parent
        self.store: StudioStore = StudioStore(db_path)
        self.secret_store: InMemorySecretStore = InMemorySecretStore()
        self._model_instances: dict[str, Any] = {}
        self._pooled_instance_ids: set[int] = set()
        self._model_refcounts: dict[int, int] = {}
        self._retired_instances: dict[int, Any] = {}
        self.kb_retrievers: dict[str, LocalDocsKnowledge] = {}
        self.registries: RuntimeRegistries = build_registries(config)
        self.profile: EmotionProfile = load_emotion_profile(
            resolve_repo_path(config.emotions.profile_path),
            profile_name=config.emotions.profile_name,
        )
        self.sessions: dict[str, SessionRecord] = {}
        self.session_tokens: dict[str, Any] = {}
        try:
            self.max_session_tokens: int = max(1, int(os.environ.get("TALKALIVE_MAX_SESSION_TOKENS", "512")))
        except ValueError:
            self.max_session_tokens = 512
        try:
            self.speak_max_queue: int = max(1, int(os.environ.get("TALKALIVE_SPEAK_MAX_QUEUE", "8")))
        except ValueError:
            self.speak_max_queue = 8
        try:
            self.max_sessions: int = max(1, int(os.environ.get("TALKALIVE_MAX_SESSIONS", "16")))
        except ValueError:
            self.max_sessions = 16
        try:
            self.session_idle_ttl_s: float = max(30.0, float(os.environ.get("TALKALIVE_SESSION_IDLE_TTL_S", "600")))
        except ValueError:
            self.session_idle_ttl_s = 600.0
        self.session_disconnect_grace_s: float = resolve_disconnect_grace_s()
        self._profile_cache: dict[str, EmotionProfile] = {config.emotions.profile_name: self.profile}
        self._role_profile_cache: dict[tuple[str, str, str], tuple[EmotionProfile, str]] = {}
        self._bake_tasks: dict[str, asyncio.Task[Any]] = {}
        self.llm: OpenAICompatLLM = self.registries.get_llm(config.llm.provider)
        self.knowledge = self.registries.get_knowledge(config.active_knowledge_provider)
        self.tools = self.registries.get_tools("default" if config.tools.enabled else "off")

        self.store.initialize(
            builtin_avatars=discover_demo_avatars(resolve_path_fn=resolve_repo_path),
            default_avatar_key=_normalize_avatar_key(config.server.default_avatar) or "female",
        )
        self._apply_persisted_non_secret_settings()
        self._apply_default_model_configs()

        self.gpu_info: dict[str, Any] = detect_nvidia_gpu(timeout_s=2.0)
        self.accelerator_info: dict[str, Any] = detect_local_accelerator(
            timeout_s=2.0,
            nvidia_info=self.gpu_info,
        )
        self._configured_lipsync_backend: str = config.lipsync.backend
        self._explicit_lipsync_env: bool = (
            "LIPSYNC_BACKEND" in os.environ and os.environ["LIPSYNC_BACKEND"].strip() != ""
        )
        self._worker_probe_lock = threading.Lock()
        self._worker_probe_cooldown_s: float = 5.0
        worker_info = (
            probe_worker_health(config.lipsync.livetalking.base_url, timeout_s=1.0)
            if config.lipsync.backend != "mock"
            else {"reachable": False, "model": "", "error": "worker not probed in mock/CPU mode"}
        )
        self._last_worker_probe_ts: float = time.monotonic()
        self.runtime_mode: dict[str, Any] = resolve_effective_lipsync(
            config.lipsync.backend,
            explicit_env=self._explicit_lipsync_env,
            gpu_info=self.gpu_info,
            worker_info=worker_info,
        )
        if not self._explicit_lipsync_env and self.runtime_mode["mode"] == "mock":
            self.config.lipsync.backend = "mock"

    def maybe_refresh_worker_health(self, *, force: bool = False) -> dict[str, Any]:
        """Re-probe Worker `/health` after short cooldown when Runtime started in mock fallback."""
        if self._configured_lipsync_backend == "mock":
            return self.runtime_mode
        if self.runtime_mode.get("mode") == "gpu" and not force:
            return self.runtime_mode
        now = time.monotonic()
        with self._worker_probe_lock:
            if not force and (now - self._last_worker_probe_ts) < self._worker_probe_cooldown_s:
                return self.runtime_mode
            self._last_worker_probe_ts = now
        worker_info = probe_worker_health(self.config.lipsync.livetalking.base_url, timeout_s=1.0)
        next_mode = resolve_effective_lipsync(
            self._configured_lipsync_backend,
            explicit_env=self._explicit_lipsync_env,
            gpu_info=self.gpu_info,
            worker_info=worker_info,
        )
        self.runtime_mode = next_mode
        if next_mode.get("mode") == "gpu":
            self.config.lipsync.backend = str(next_mode.get("effective_backend") or self._configured_lipsync_backend)
        return next_mode

    def _apply_persisted_non_secret_settings(self) -> None:
        saved = self.store.list_settings()
        if saved.get("runtime.llm_base_url"):
            self.llm.configure(base_url=str(saved["runtime.llm_base_url"]))
        if saved.get("runtime.llm_model"):
            self.llm.configure(model=str(saved["runtime.llm_model"]))
        if saved.get("runtime.default_avatar"):
            self.config.server.default_avatar = str(saved["runtime.default_avatar"])
        if saved.get("runtime.tts_provider") and "TTS_PROVIDER" not in os.environ:
            prov = str(saved["runtime.tts_provider"]).strip()
            if self.registries.tts.available(prov):
                self.config.tts.provider = prov
                self.config.tts.enabled = prov != "off"

    @staticmethod
    def _slot_has_explicit_env(slot: str) -> bool:
        def _has(*names: str) -> bool:
            return any(os.environ.get(n, "").strip() != "" for n in names)

        env_map = {
            "asr": ("ASR_PROVIDER", "ASR_ENABLED"),
            "llm": ("OPENAI_BASE_URL", "OPENAI_MODEL", "OPENAI_API_KEY"),
            "tts": ("TTS_PROVIDER", "TTS_ENABLED"),
            "lipsync": ("LIPSYNC_BACKEND",),
            "knowledge": ("KNOWLEDGE_ENABLED",),
            "tools": ("TOOLS_ENABLED",),
        }
        names = env_map.get(slot)
        return _has(*names) if names else False

    def _apply_default_model_configs(self) -> None:
        """Apply persisted SQLite defaults (precedence: env > DB > YAML)."""
        from runtime.admin.model_configs_routes import _sync_default_to_runtime_config

        for slot in ("asr", "llm", "tts", "lipsync", "knowledge", "tools"):
            mc = self.store.get_default_model_config(slot)
            if mc is None or self._slot_has_explicit_env(slot):
                continue
            if (
                slot == "lipsync"
                and mc.get("provider_id") == "livetalking"
                and str((mc.get("params") or {}).get("backend") or "").strip().lower() == "quicktalk"
                and os.environ.get("ENABLE_QUICKTALK", "").strip() != "1"
            ):
                continue
            _sync_default_to_runtime_config(self, mc)

    def resolve_slot_config(self, slot: str, role_config_id: str | None = None) -> dict[str, Any] | None:
        if role_config_id:
            mc = self.store.get_model_config(role_config_id)
            if mc and mc.get("slot") == slot and mc.get("is_enabled"):
                return mc
        return self.store.get_default_model_config(slot)

    @staticmethod
    async def _safe_aclose(inst: Any) -> None:
        if inst is not None and hasattr(inst, "aclose"):
            try:
                await inst.aclose()
            except Exception as exc:
                logger.debug("safe_aclose ignored error: %s", exc)

    def acquire_model_instance(self, inst: Any) -> Any:
        if inst is None:
            return None
        iid = id(inst)
        if iid in self._pooled_instance_ids:
            self._model_refcounts[iid] = self._model_refcounts.get(iid, 0) + 1
            return inst
        return None

    async def release_model_instance(self, inst: Any) -> None:
        if inst is None:
            return
        iid = id(inst)
        if iid not in self._model_refcounts:
            return
        remaining = self._model_refcounts[iid] - 1
        if remaining > 0:
            self._model_refcounts[iid] = remaining
            return
        self._model_refcounts.pop(iid, None)
        retired = self._retired_instances.pop(iid, None)
        if retired is not None:
            self._pooled_instance_ids.discard(iid)
            await self._safe_aclose(retired)

    async def invalidate_model_instance(self, config_id: str) -> None:
        inst = self._model_instances.pop(config_id, None)
        if inst is None:
            return
        iid = id(inst)
        if self._model_refcounts.get(iid, 0) > 0:
            self._retired_instances[iid] = inst
            return
        self._pooled_instance_ids.discard(iid)
        await self._safe_aclose(inst)

    def _params_with_secrets(self, mc: dict[str, Any]) -> dict[str, Any]:
        from runtime.admin.model_configs_routes import _merge_field_secrets_for_build

        return _merge_field_secrets_for_build(
            mc,
            mc.get("params") or {},
            self.secret_store,
            self.registries,
            mc["slot"],
            mc["provider_id"],
        )

    def _get_or_create_singleton_instance(self, mc: dict[str, Any]) -> Any:
        cid = mc["id"]
        if cid not in self._model_instances:
            api_key, _ = resolve_secret(mc, self.secret_store)
            inst = build_provider_instance(
                mc["slot"],
                mc["provider_id"],
                self._params_with_secrets(mc),
                api_key=api_key,
                api_key_env=mc.get("api_key_env") or "",
                config=self.config,
                registries=self.registries,
            )
            self._model_instances[cid] = inst
            self._pooled_instance_ids.add(id(inst))
        return self._model_instances[cid]

    def _resolve_llm_for_role(self, role: dict[str, Any] | None):
        mc = self.resolve_slot_config("llm", role.get("llm_config_id") if role else None)
        if mc is not None:
            try:
                return self._get_or_create_singleton_instance(mc)
            except Exception as exc:
                logger.warning(
                    "LLM binding failed (code=llm_resolve_failed, config_id=%s, provider=%s): %s; falling back to global LLM",
                    mc.get("id"),
                    mc.get("provider_id"),
                    exc,
                )
        return self.llm

    def has_configured_llm(self, role: dict[str, Any] | None = None) -> bool:
        try:
            target_role = role if role is not None else self.store.get_default_role()
            effective_llm = self._resolve_llm_for_role(target_role)
            return bool(getattr(effective_llm, "is_configured", True))
        except Exception as exc:
            logger.debug("has_configured_llm fallback to global llm: %s", exc)
            return bool(getattr(self.llm, "is_configured", False))

    def _resolve_tools_for_role(self, role: dict[str, Any] | None):
        mc = self.resolve_slot_config("tools", role.get("tools_config_id") if role else None)
        if mc is not None:
            try:
                return self._get_or_create_singleton_instance(mc)
            except Exception as exc:
                logger.warning(
                    "Tools binding failed (code=tools_resolve_failed, config_id=%s, provider=%s): %s; falling back to global tools",
                    mc.get("id"),
                    mc.get("provider_id"),
                    exc,
                )
        return self.tools

    def invalidate_emotion_profile_cache(self) -> None:
        self._role_profile_cache.clear()
        self._profile_cache = {self.config.emotions.profile_name: self.profile}

    def _resolve_emotion_profile_with_source(
        self, role: dict[str, Any] | None
    ) -> tuple[EmotionProfile, str]:
        return resolve_emotion_profile_with_source(self, role)

    def _resolve_emotion_profile(self, role: dict[str, Any] | None) -> EmotionProfile:
        prof, _src = self._resolve_emotion_profile_with_source(role)
        return prof

    def _resolve_asr_for_role(self, role: dict[str, Any] | None):
        mc = self.resolve_slot_config("asr", role.get("asr_config_id") if role else None)
        if mc is not None:
            api_key, _ = resolve_secret(mc, self.secret_store)
            return mc["provider_id"], build_provider_instance(
                "asr",
                mc["provider_id"],
                self._params_with_secrets(mc),
                api_key=api_key,
                api_key_env=mc.get("api_key_env") or "",
                config=self.config,
                registries=self.registries,
            )
        asr_name = self.config.active_asr_provider
        return asr_name, (self.registries.create_asr(asr_name) if asr_name != "off" else None)

    def _resolve_lipsync_for_role(self, role: dict[str, Any] | None) -> tuple[str, Any]:
        mc = self.resolve_slot_config("lipsync", role.get("lipsync_config_id") if role else None)
        if mc is not None:
            api_key, _ = resolve_secret(mc, self.secret_store)
            inst = build_provider_instance(
                "lipsync",
                mc["provider_id"],
                mc.get("params") or {},
                api_key=api_key,
                api_key_env=mc.get("api_key_env") or "",
                config=self.config,
                registries=self.registries,
            )
            backend = "mock" if mc["provider_id"] == "mock" else str((mc.get("params") or {}).get("backend") or self.config.lipsync.backend)
            return backend, inst
        return self.config.lipsync.backend, self.registries.create_lipsync("livetalking")

    def _knowledge_for_role(self, role: dict[str, Any] | None):
        return resolve_knowledge_for_role(self, role)

    def _tts_supports_voice_clone(self, provider_id: str | None) -> bool:
        return tts_supports_voice_clone(self.registries, provider_id)

    def _base_tts_params_from_config(self, provider_id: str) -> dict[str, Any]:
        return base_tts_params_from_config(self.config, provider_id)

    def _resolve_voice_clone_overrides(self, voice_config: dict[str, Any] | None, provider_id: str) -> dict[str, str]:
        return resolve_voice_clone_overrides(self, voice_config, provider_id)

    def _resolve_tts_factory_for_role(self, role: dict[str, Any] | None) -> tuple[Any, str]:
        return resolve_tts_factory_for_role(self, role)

    def _create_pipeline_for_role(self, *, role_id: str | None = None) -> tuple[TurnPipeline, Any]:
        role = self.store.get_role(role_id) if role_id else self.store.get_default_role()
        llm = self._resolve_llm_for_role(role)
        tts_factory, tts_voice = self._resolve_tts_factory_for_role(role)
        system_prompt = (role.get("system_prompt") if role else None) or self.config.llm.openai_compat.system_prompt
        kb, top_k = self._knowledge_for_role(role)
        tools = self._resolve_tools_for_role(role)
        emotion_profile = self._resolve_emotion_profile(role)
        pipe = TurnPipeline(
            llm=llm,
            tts_factory=tts_factory,
            knowledge=kb,
            tools=tools,
            emotion_profile=emotion_profile,
            system_prompt=system_prompt,
            thinking_trigger_ms=self.config.tools.thinking_trigger_ms,
            knowledge_top_k=top_k,
            knowledge_timeout_s=self.config.knowledge.timeout_s,
            tts_voice=tts_voice,
        )
        return pipe, llm

    def acquire_pipeline(self, *, role_id: str | None = None) -> tuple[TurnPipeline, Any]:
        pipe, llm = self._create_pipeline_for_role(role_id=role_id)
        leased_llm = self.acquire_model_instance(llm)
        return pipe, leased_llm

    def build_pipeline(self, *, role_id: str | None = None) -> TurnPipeline:
        return self._create_pipeline_for_role(role_id=role_id)[0]

    def demo_avatars(self) -> dict[str, dict[str, Any]]:
        return merge_db_demo_avatars(self.store, resolve_path_fn=resolve_repo_path)

    async def demo_avatars_with_bake_truth(self) -> dict[str, dict[str, Any]]:
        """Enrich enabled demo avatars with live Worker bake truth in GPU mode (1 batch call, 0 calls in Mock)."""
        catalog = self.demo_avatars()
        worker_online = False
        worker_baked_known = False
        all_worker_ids: set[str] = set()
        worker_url = str(self.config.lipsync.livetalking.base_url or "").strip()
        if self.runtime_mode.get("mode") == "gpu" and worker_url:
            online, ids = await fetch_worker_baked_avatar_ids(worker_url=worker_url, timeout_s=1.5)
            if online:
                worker_online = True
                worker_baked_known = True
                all_worker_ids = ids

        db_by_key = {
            str(r.get("avatar_key") or ""): r
            for r in self.store.list_avatars(enabled_only=False)
        }
        enriched: dict[str, dict[str, Any]] = {}
        for key, manifest in catalog.items():
            row = db_by_key.get(key) or {"avatar_key": key, "is_enabled": True}
            info = classify_avatar_worker_bake(
                row,
                manifest,
                worker_online=worker_online,
                worker_baked_known=worker_baked_known,
                all_worker_ids=all_worker_ids,
            )
            enriched[key] = {
                **manifest,
                "worker_baked_state": info["worker_baked_state"],
                "worker_baked_known": info["worker_baked_known"],
                "worker_online": info["worker_online"],
                "needs_bake": info["needs_bake"],
                "effective_enabled": info["effective_enabled"],
            }
        return enriched

    def default_avatar_key(self, avatars: dict[str, dict[str, Any]] | None = None) -> str:
        catalog = avatars if avatars is not None else self.demo_avatars()
        preferred = _normalize_avatar_key(self.config.server.default_avatar) or "female"
        if preferred in catalog:
            return preferred
        if "female" in catalog:
            return "female"
        return next(iter(catalog), preferred)

    def demo_manifest(self, avatar: str | None = None) -> dict[str, Any]:
        catalog = self.demo_avatars()
        if avatar is not None and str(avatar).strip():
            return catalog.get(_normalize_avatar_key(avatar), {})
        return catalog.get(self.default_avatar_key(catalog), {})

    def valid_avatar_ids(self) -> set[str]:
        ids = set(self.profile.avatar_ids)
        for manifest in self.demo_avatars().values():
            states = manifest.get("states")
            if isinstance(states, dict):
                for entry in states.values():
                    if isinstance(entry, dict) and entry.get("avatar_id"):
                        ids.add(str(entry["avatar_id"]))
        return ids

    def is_zero_bake_avatar_id(self, avatar_id: str) -> bool:
        target = str(avatar_id or "").strip()
        if not target:
            return False
        for manifest in self.demo_avatars().values():
            is_zero = (
                manifest.get("lip_sync_required") is False
                or str(manifest.get("lip_mode") or "").strip().lower() == "animated_talk"
                or str(manifest.get("avatar_style") or "").strip().lower() == "stylized_3d"
            )
            if not is_zero:
                continue
            states = manifest.get("states")
            if isinstance(states, dict):
                for entry in states.values():
                    if isinstance(entry, dict) and str(entry.get("avatar_id") or "").strip() == target:
                        return True
        return False

    async def close_session(self, session_id: str) -> bool:
        return await _close_session_impl(self, session_id)

    async def reap_idle_sessions(self) -> int:
        return await _reap_idle_sessions_impl(self)

    async def list_sessions_summary(self) -> dict[str, Any]:
        return await list_sessions_summary(self)

    async def cleanup_sessions(self) -> dict[str, Any]:
        return await cleanup_sessions(self)

    async def aclose(self) -> None:
        for t in list(self._bake_tasks.values()):
            if not t.done():
                t.cancel()
        self._bake_tasks.clear()
        for rec in list(self.sessions.values()):
            if rec.active_task is not None and not rec.active_task.done():
                rec.active_task.cancel()
            await rec.lipsync.close()
        self.sessions.clear()
        for cid in list(self._model_instances.keys()):
            inst = self._model_instances.pop(cid, None)
            if inst is not None:
                self._pooled_instance_ids.discard(id(inst))
                await self._safe_aclose(inst)
        for iid in list(self._retired_instances.keys()):
            retired = self._retired_instances.pop(iid, None)
            self._pooled_instance_ids.discard(iid)
            await self._safe_aclose(retired)
        self._model_refcounts.clear()
        await self._safe_aclose(self.knowledge)
        await self._safe_aclose(self.tools)
        await self.llm.aclose()
        self.store.close()


_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64" fill="none">'
    '<rect width="64" height="64" rx="16" fill="#000000"/>'
    '<g transform="translate(11.5 11.5) scale(0.64)" fill="#FFFFFF">'
    '<rect x="6" y="14" width="7.2" height="19" rx="2.4"/>'
    '<rect x="17.2" y="10" width="7.2" height="35" rx="2.4"/>'
    '<rect x="28.4" y="6" width="7.2" height="52" rx="2.4"/>'
    '<rect x="39.6" y="10" width="7.2" height="35" rx="2.4"/>'
    '<rect x="50.8" y="14" width="7.2" height="19" rx="2.4"/>'
    "</g>"
    "</svg>"
)


def create_app(config: TalkAliveConfig | None = None) -> FastAPI:
    cfg = config or load_config()
    state = RuntimeState(cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        grace = float(getattr(state, "session_disconnect_grace_s", 30.0) or 30.0)
        reap_interval_s = max(2.0, min(15.0, grace / 2.0 if grace > 0 else 15.0))

        async def _session_reaper_loop() -> None:
            try:
                while True:
                    await asyncio.sleep(reap_interval_s)
                    try:
                        await state.reap_idle_sessions()
                    except Exception as exc:
                        logger.debug("Periodic session reaper ignored error: %s", exc)
            except asyncio.CancelledError:
                return

        reaper_task = asyncio.create_task(_session_reaper_loop())
        try:
            yield
        finally:
            reaper_task.cancel()
            await asyncio.gather(reaper_task, return_exceptions=True)
            await state.aclose()

    app = FastAPI(title="TalkAlive Runtime", version=__version__, lifespan=lifespan)
    app.state.runtime = state

    static_cache_exts = (".js", ".css", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".mp4")

    @app.middleware("http")
    async def cache_control_headers(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path in ("/", "/admin", "/admin/") or path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-cache")
        elif response.status_code in (200, 206, 304) and (
            path.startswith("/admin/static/")
            or path.startswith("/admin/posters/")
            or path.startswith("/assets/")
            or path.lower().endswith(static_cache_exts)
        ):
            max_age = 86400 if request.query_params.get("v") else 3600
            response.headers.setdefault("Cache-Control", f"public, max-age={max_age}")
        return response

    app.add_middleware(GZipMiddleware, minimum_size=500)

    cors_allow_all = "*" in cfg.server.cors_origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.server.cors_origins,
        allow_credentials=not cors_allow_all,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-TalkAlive-TTS-Provider"],
    )

    @app.get("/api/v1/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "version": __version__,
            "backend": state.config.lipsync.backend,
            "mode": state.runtime_mode.get("mode", "mock"),
            "runtime_mode": state.runtime_mode,
            "gpu_available": bool(state.accelerator_info.get("available")),
            "auth_mode": state.auth_mode,
            "sessions": len(state.sessions),
        }

    def _client_is_authenticated(request: Request) -> bool:
        if state.auth_mode != "token":
            return True
        _principal, auth_err = check_client_access(request, state)
        return auth_err is None

    @app.get("/api/v1/status")
    async def status(request: Request, avatar: str | None = None) -> dict[str, Any]:
        state.maybe_refresh_worker_health()
        active_tts = state.config.active_tts_provider
        tts_voice = (
            state.config.tts.edge_tts.voice
            if active_tts == "edge_tts"
            else (
                state.config.tts.kokoro_local.voice
                if active_tts == "kokoro_local"
                else (state.config.tts.openai_tts.voice if active_tts == "openai_tts" else "")
            )
        )
        avatars = await state.demo_avatars_with_bake_truth()
        is_gpu_truth = (
            state.runtime_mode.get("mode") == "gpu"
            and any(bool(v.get("worker_baked_known")) for v in avatars.values())
        )
        if is_gpu_truth:
            ready_avatars = {
                k: v for k, v in avatars.items()
                if not v.get("needs_bake") and v.get("effective_enabled", True)
            }
            selectable_avatars = ready_avatars if ready_avatars else avatars
        else:
            selectable_avatars = avatars
        default_key = state.default_avatar_key(selectable_avatars)
        selected_manifest = (
            avatars.get(_normalize_avatar_key(avatar), {})
            if avatar is not None and str(avatar).strip()
            else avatars.get(default_key, {})
        )
        principal = authenticate_client_credentials(
            request.headers,
            request.cookies,
            request.query_params,
            state,
            allow_query_device_token=False,
            allow_query_session_token=False,
            request_method=request.method,
        )
        scoped_role_id: str | None = None
        if principal is not None and principal.get("kind") in {"device", "session_token"}:
            if principal.get("kind") == "session_token" and not principal.get("origin_allowed", True):
                return api_error(403, "ORIGIN_NOT_ALLOWED", "请求来源 Origin 不在短效会话令牌白名单中")
            scoped_role_id = str(principal.get("locked_role_id") or "").strip() or None
            if scoped_role_id is None and principal.get("kind") == "device":
                fallback_def = state.store.get_default_role()
                scoped_role_id = fallback_def["id"] if fallback_def else None

        if scoped_role_id:
            scoped_row = state.store.get_role(scoped_role_id)
            public_roles = (
                [_sanitize_role_for_client(scoped_row, store=state.store)]
                if scoped_row is not None and scoped_row.get("is_enabled", True)
                else []
            )
            default_role = public_roles[0] if public_roles else None
            default_role_full = scoped_row
        else:
            public_roles = [
                _sanitize_role_for_client(r, store=state.store) for r in state.store.list_roles(enabled_only=True)
            ]
            default_role = next((r for r in public_roles if r and r.get("is_default")), None)
            default_role_full = state.store.get_default_role()
        effective_llm = state._resolve_llm_for_role(default_role_full)
        effective_llm_provider = str(getattr(effective_llm, "provider_id", "") or state.config.llm.provider)
        effective_llm_base_url = str(getattr(effective_llm, "base_url", "") or state.llm.base_url)
        effective_llm_model = str(getattr(effective_llm, "model", "") or state.llm.model)
        return {
            "version": __version__,
            "has_llm_key": state.has_configured_llm(default_role_full),
            "auth_mode": state.auth_mode,
            "runtime_mode": state.runtime_mode,
            "gpu": {
                "available": bool(state.accelerator_info.get("available")),
                "backend": state.accelerator_info.get("backend", "cpu"),
                "name": state.accelerator_info.get("name", ""),
                "driver_version": state.accelerator_info.get("driver_version", ""),
                "memory_total_mb": state.accelerator_info.get("memory_total_mb", 0),
                "reason": state.accelerator_info.get("reason", ""),
            },
            "accelerator": dict(state.accelerator_info),
            "llm": {
                "provider": effective_llm_provider,
                "base_url": effective_llm_base_url,
                "model": effective_llm_model,
            },
            "tts": {"provider": active_tts, "voice": tts_voice},
            "active": {
                "asr": state.config.active_asr_provider,
                "llm": effective_llm_provider,
                "tts": active_tts,
                "lipsync": state.config.lipsync.backend,
                "knowledge": state.config.active_knowledge_provider,
                "tools": "default" if state.config.tools.enabled else "off",
            },
            "providers": state.registries.summary(),
            "profile": state.profile.to_client_payload(),
            "demo_avatar": selected_manifest,
            "demo_avatars": avatars,
            "available_avatars": list(selectable_avatars.keys()),
            "default_avatar": default_key,
            "roles": [r for r in public_roles if r is not None],
            "default_role_id": default_role["id"] if default_role else None,
            # Public token mode: anonymous callers only learn STUN entries; TURN credentials are
            # delivered in the authenticated POST /api/v1/session response.
            "ice_servers": (
                state.config.lipsync.livetalking.ice_servers
                if _client_is_authenticated(request)
                else public_ice_servers(state.config.lipsync.livetalking.ice_servers)
            ),
        }

    @app.get("/api/v1/avatars")
    async def list_avatars() -> dict[str, Any]:
        avatars = await state.demo_avatars_with_bake_truth()
        is_gpu_truth = (
            state.runtime_mode.get("mode") == "gpu"
            and any(bool(v.get("worker_baked_known")) for v in avatars.values())
        )
        if is_gpu_truth:
            ready_avatars = {
                k: v for k, v in avatars.items()
                if not v.get("needs_bake") and v.get("effective_enabled", True)
            }
            selectable_avatars = ready_avatars if ready_avatars else avatars
        else:
            selectable_avatars = avatars
        return {
            "default": state.default_avatar_key(selectable_avatars),
            "available": list(selectable_avatars.keys()),
            "avatars": avatars,
        }

    @app.get("/api/v1/avatars/{avatar_key}/manifest")
    def get_avatar_manifest(avatar_key: str) -> dict[str, Any]:
        return state.demo_manifest(avatar_key)

    @app.get("/api/v1/backgrounds")
    def list_public_backgrounds() -> dict[str, Any]:
        """Public read-only background gallery for stage green-screen switcher (safe under token auth)."""
        rows = state.store.list_backgrounds()
        return {
            "backgrounds": [
                {
                    "id": b["id"],
                    "display_name": b.get("display_name") or b["id"],
                    "url": b.get("url") or "",
                    "width": b.get("width"),
                    "height": b.get("height"),
                    "mime_type": b.get("mime_type") or "",
                }
                for b in rows
            ]
        }

    @app.get("/api/v1/emotions")
    def emotions(role_id: str | None = None) -> dict[str, Any]:
        if role_id is None or not str(role_id).strip():
            return state.profile.to_client_payload()
        role = state.store.get_role(str(role_id).strip())
        if role is None:
            raise HTTPException(404, f"Unknown role_id: {role_id}")
        prof, _src = state._resolve_emotion_profile_with_source(role)
        return prof.to_client_payload()

    @app.post("/api/v1/config")
    def update_runtime_config(request: Request, body: RuntimeConfigUpdate) -> Any:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        state.llm.configure(base_url=body.base_url, api_key=body.api_key, model=body.model)
        if body.tts_provider is not None:
            if not state.registries.tts.available(body.tts_provider):
                raise HTTPException(422, f"TTS provider '{body.tts_provider}' is not implemented")
            state.config.tts.provider = body.tts_provider
            state.config.tts.enabled = body.tts_provider != "off"
        if body.lipsync_backend is not None:
            if (
                body.lipsync_backend.strip().lower() == "quicktalk"
                and os.environ.get("ENABLE_QUICKTALK", "").strip() != "1"
            ):
                raise HTTPException(403, "quicktalk 已锁定（仅限非商用研究），请设置 ENABLE_QUICKTALK=1。")
            state.config.lipsync.backend = body.lipsync_backend
        return {
            "ok": True,
            "has_llm_key": state.has_configured_llm(),
            "model": state.llm.model,
            "base_url": state.llm.base_url,
            "tts": state.config.active_tts_provider,
            "lipsync": state.config.lipsync.backend,
            "api_key_persisted": False,
        }

    def _check_session_owner(principal: dict[str, Any], rec: SessionRecord) -> Response | None:
        if principal.get("kind") == "admin":
            return None
        if state.auth_mode != "token" and rec.owner_kind != "session_token":
            return None
        if rec.owner_token_hash and not constant_time_equals(principal.get("token_hash"), rec.owner_token_hash):
            return api_error(403, "SESSION_FORBIDDEN", "无权操作其他终端的会话")
        return None

    async def _open_session_for_principal(
        principal: dict[str, Any],
        *,
        requested_backend: str,
        requested_role_id: str | None = None,
        requested_avatar_id: str | None = None,
        requested_channel: str | None = None,
    ) -> tuple[SessionRecord | None, Response | None]:
        await state.reap_idle_sessions()
        if len(state.sessions) >= state.max_sessions:
            raise HTTPException(429, f"Maximum concurrent sessions reached ({state.max_sessions}).")
        role_id = requested_role_id
        locked_role_id: str | None = None
        allowed_origins: list[str] = []
        expires_at: float | None = None
        allow_speak_inject: bool = True
        channel: str = str(requested_channel or principal.get("channel") or "stage").strip().lower()
        session_token_hash: str | None = None
        st_rec = principal.get("session_token_record")

        if principal.get("kind") in {"device", "session_token"} and principal.get("locked_role_id"):
            locked_role_id = str(principal["locked_role_id"])
            if role_id is not None and role_id != locked_role_id:
                return None, api_error(
                    403,
                    "ROLE_LOCKED",
                    "当前令牌已绑定固定角色，禁止切换到其他角色",
                    extra={"locked_role_id": locked_role_id},
                )
            role_id = locked_role_id
        if principal.get("kind") == "session_token" and st_rec is not None:
            if st_rec.active_session_id and st_rec.active_session_id in state.sessions:
                return None, api_error(
                    409,
                    "SESSION_CONCURRENCY_LIMIT",
                    "单短效会话令牌仅允许 1 个并发活跃会话，请先关闭旧会话",
                )
            allowed_origins = list(st_rec.allowed_origins or [])
            expires_at = time.monotonic() + float(st_rec.max_duration_s)
            allow_speak_inject = bool(st_rec.allow_speak_inject)
            channel = str(st_rec.channel or "embed")
            session_token_hash = st_rec.token_hash

        if role_id is not None and state.store.get_role(role_id) is None:
            raise HTTPException(422, f"Unknown role_id: {role_id}")
        avatar_id = requested_avatar_id or state.profile.idle_avatar_id
        if avatar_id not in state.valid_avatar_ids():
            raise HTTPException(422, f"Unknown avatar_id: {avatar_id}")

        provider = state.registries.create_lipsync("mock")
        ls_sess = await provider.open_session(avatar_id, pcm_v1=True)
        if requested_backend != "mock":
            ls_sess.backend = requested_backend
        rec = SessionRecord(
            session_id=ls_sess.session_id,
            lipsync=ls_sess,
            role_id=role_id,
            locked_role_id=locked_role_id,
            owner_kind=str(principal.get("kind") or "anonymous"),
            owner_token_hash=principal.get("token_hash"),
            device_id=principal.get("device_id"),
            allowed_origins=allowed_origins,
            expires_at=expires_at,
            allow_speak_inject=allow_speak_inject,
            channel=channel,
            session_token_hash=session_token_hash,
        )
        state.sessions[ls_sess.session_id] = rec
        if st_rec is not None:
            st_rec.active_session_id = ls_sess.session_id
        return rec, None

    @app.post("/api/v1/session")
    async def create_session(request: Request, body: SessionCreateRequest | None = None) -> Any:
        principal, err = check_client_access(
            request,
            state,
            body_session_token=(body.session_token if body else None),
        )
        if err is not None:
            return err
        assert principal is not None
        requested_backend = (body.backend if body and body.backend else state.config.lipsync.backend).strip()
        rec, open_err = await _open_session_for_principal(
            principal,
            requested_backend=requested_backend,
            requested_role_id=(body.role_id if body and body.role_id else None),
            requested_avatar_id=(body.avatar_id if body and body.avatar_id else None),
            requested_channel=(body.channel if body and body.channel else None),
        )
        if open_err is not None:
            return open_err
        assert rec is not None
        return {
            "session_id": rec.session_id,
            "backend": requested_backend,
            "avatar_id": rec.lipsync.current_avatar_id,
            "role_id": rec.role_id,
            "webrtc_required": requested_backend != "mock",
            "ice_servers": state.config.lipsync.livetalking.ice_servers,
        }

    @app.delete("/api/v1/session/{session_id}")
    @app.post("/api/v1/session/{session_id}/close")
    async def close_session_endpoint(request: Request, session_id: str) -> Any:
        principal, err = check_client_access(request, state)
        if err is not None:
            return err
        assert principal is not None
        rec = state.sessions.get(session_id)
        if rec is not None:
            owner_err = _check_session_owner(principal, rec)
            if owner_err is not None:
                return owner_err
        return {"ok": True, "session_id": session_id, "closed": await state.close_session(session_id)}

    @app.post("/api/v1/session/{session_id}/offer")
    async def negotiate_offer(request: Request, session_id: str, body: OfferRequest) -> Any:
        principal, err = check_client_access(request, state)
        if err is not None:
            return err
        assert principal is not None
        rec = get_session_or_404(state, session_id)
        owner_err = _check_session_owner(principal, rec)
        if owner_err is not None:
            return owner_err
        return await negotiate_offer_impl(state, session_id, body.sdp, avatar_id=body.avatar_id)

    @app.post("/api/v1/session/{session_id}/avatar")
    async def switch_avatar(request: Request, session_id: str, body: AvatarSwitchRequest) -> Any:
        principal, err = check_client_access(request, state)
        if err is not None:
            return err
        assert principal is not None
        rec = get_session_or_404(state, session_id)
        owner_err = _check_session_owner(principal, rec)
        if owner_err is not None:
            return owner_err
        if body.avatar_id not in state.valid_avatar_ids():
            raise HTTPException(422, f"Avatar '{body.avatar_id}' is not part of active emotion profile")
        result = await set_avatar_with_recovery(state, rec, body.avatar_id, immediate=body.immediate, seq=body.seq)
        return {
            "ok": True,
            "session_id": session_id,
            "avatar_id": result["avatar_id"],
            "requested_avatar": result["requested_avatar"],
            "resolved_avatar": result["resolved_avatar"],
            "immediate": body.immediate,
            "degraded": result["degraded"],
            "skipped": result["skipped"],
            "reason": result["reason"],
        }

    @app.post("/api/v1/session/{session_id}/reset")
    async def reset_session_endpoint(request: Request, session_id: str) -> Any:
        principal, err = check_client_access(request, state)
        if err is not None:
            return err
        assert principal is not None
        rec = get_session_or_404(state, session_id)
        owner_err = _check_session_owner(principal, rec)
        if owner_err is not None:
            return owner_err
        await reset_session_context(state, session_id)
        return {"ok": True, "session_id": session_id, "avatar_id": rec.lipsync.current_avatar_id}

    @app.post("/api/v1/session/{session_id}/interrupt")
    async def interrupt_session(request: Request, session_id: str) -> Any:
        principal, err = check_client_access(request, state)
        if err is not None:
            return err
        assert principal is not None
        rec = get_session_or_404(state, session_id)
        owner_err = _check_session_owner(principal, rec)
        if owner_err is not None:
            return owner_err
        await cancel_session_speak_queue(rec)
        leased_llm = None
        if rec.active_pipe is not None:
            target_pipe = rec.active_pipe
        else:
            target_pipe, leased_llm = state.acquire_pipeline(role_id=rec.role_id)
        try:
            await target_pipe.barge_in(session_id, turn_id=rec.active_turn_id, lipsync_session=rec.lipsync)
        finally:
            await state.release_model_instance(leased_llm)
        if rec.active_task is not None and not rec.active_task.done():
            rec.active_task.cancel()
        return {"ok": True, "session_id": session_id, "avatar_id": rec.lipsync.current_avatar_id}

    max_asr_upload_bytes = 16 * 1024 * 1024

    @app.post("/api/v1/asr/transcribe")
    async def transcribe_audio(request: Request, file: UploadFile = File(...), role_id: str | None = None) -> Any:
        principal, err = check_client_access(request, state)
        if err is not None:
            return err
        assert principal is not None
        if principal.get("kind") in {"device", "session_token"} and principal.get("locked_role_id"):
            locked = str(principal["locked_role_id"])
            if role_id is not None and role_id != locked:
                return api_error(403, "ROLE_LOCKED", "当前令牌已绑定固定角色，禁止使用其他角色配置")
            role_id = locked
        role = state.store.get_role(role_id) if role_id else state.store.get_default_role()
        asr_name, asr = state._resolve_asr_for_role(role)
        if asr_name == "off" or asr is None:
            raise HTTPException(409, "ASR is disabled (asr.provider=off); switch to text chat or enable ASR.")
        raw = await file.read(max_asr_upload_bytes + 1)
        if len(raw) > max_asr_upload_bytes:
            raise HTTPException(
                413, f"Audio payload exceeds maximum allowed size ({max_asr_upload_bytes // (1024 * 1024)} MiB)."
            )
        fmt = PCMFormat()
        pcm_bytes = raw
        if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
            try:
                with wave.open(io.BytesIO(raw), "rb") as wf:
                    fmt = PCMFormat(sample_rate=wf.getframerate(), channels=wf.getnchannels(), sample_width=wf.getsampwidth())
                    pcm_bytes = wf.readframes(wf.getnframes())
            except (wave.Error, ValueError, EOFError) as exc:
                raise HTTPException(422, f"Invalid WAV audio payload: {exc}") from exc
        aligned = pcm_bytes[: (len(pcm_bytes) // fmt.frame_size) * fmt.frame_size]
        if not aligned:
            raise HTTPException(422, "Empty audio payload")

        async def _stream() -> AsyncIterator[AudioChunk]:
            yield AudioChunk(data=aligned, format=fmt, seq=0, final=True)

        return {"ok": True, "text": " ".join([t.text async for t in asr.transcribe(_stream()) if t.text])}

    @app.post("/api/v1/tts/preview")
    async def tts_preview(request: Request, body: TTSPreviewRequest) -> Response:
        principal, err = check_client_access(request, state)
        if err is not None:
            return err
        assert principal is not None
        effective_role_id = (body.role_id or "").strip() or None
        if principal.get("kind") in {"device", "session_token"} and principal.get("locked_role_id"):
            locked = str(principal["locked_role_id"])
            if effective_role_id and effective_role_id != locked:
                return api_error(403, "ROLE_LOCKED", "当前令牌已绑定固定角色，禁止预览其他角色")
            if body.provider or body.voice or body.voice_id or body.tts_config_id:
                return api_error(403, "ROLE_LOCKED", "当前令牌已绑定固定角色，禁止越权覆盖音色或 TTS 服务商")
            effective_role_id = locked
        tts_name = (body.provider or "").strip()
        resolved_voice = (body.voice or "").strip()
        resolved_rate = (body.rate or "").strip() or None
        resolved_tts_config_id = (body.tts_config_id or "").strip() or None
        resolved_voice_id = (body.voice_id or "").strip() or None
        voice_config: dict[str, Any] | None = None

        if effective_role_id:
            role = state.store.get_role(effective_role_id)
            if role is not None:
                if not resolved_tts_config_id and role.get("tts_config_id"):
                    resolved_tts_config_id = str(role["tts_config_id"]).strip() or None
                if not resolved_voice_id and role.get("voice_id"):
                    resolved_voice_id = str(role["voice_id"]).strip() or None
                if not tts_name and resolved_tts_config_id:
                    role_mc = state.resolve_slot_config("tts", resolved_tts_config_id)
                    if role_mc is not None:
                        tts_name = str(role_mc.get("provider_id") or "").strip()
                if not tts_name and role.get("tts_provider") and state.config.active_tts_provider != "off":
                    tts_name = str(role["tts_provider"]).strip()
                if not resolved_voice and role.get("provider_voice"):
                    resolved_voice = str(role["provider_voice"]).strip()
                if isinstance(role.get("voice_config"), dict):
                    voice_config = role["voice_config"]

        if resolved_voice_id:
            vc = state.store.get_voice(resolved_voice_id)
            if vc is not None:
                if not body.provider and not tts_name and state.config.active_tts_provider != "off":
                    tts_name = str(vc.get("provider") or "").strip()
                elif body.voice_id and not body.provider:
                    tts_name = str(vc.get("provider") or tts_name).strip()
                if isinstance(vc.get("config"), dict):
                    voice_config = vc.get("config")
                resolved_voice = resolved_voice or str(vc.get("provider_voice") or "").strip()
                resolved_rate = resolved_rate or (str(vc.get("rate") or "").strip() or None)

        if not tts_name:
            if resolved_tts_config_id:
                role_mc = state.resolve_slot_config("tts", resolved_tts_config_id)
                if role_mc is not None:
                    tts_name = str(role_mc.get("provider_id") or "").strip()
            tts_name = tts_name or state.config.active_tts_provider

        if tts_name == "off":
            return Response(status_code=204)
        if tts_name not in state.registries.tts.names() or not state.registries.tts.available(tts_name):
            raise HTTPException(422, f"Unknown or unavailable TTS provider: {tts_name}")
        try:
            clone_overrides = state._resolve_voice_clone_overrides(voice_config, tts_name)
        except TTSProviderError as exc:
            raise HTTPException(400, exc.message) from exc

        mc = state.resolve_slot_config("tts", resolved_tts_config_id) if resolved_tts_config_id else state.store.get_default_model_config("tts")
        if mc is None or mc["provider_id"] != tts_name:
            mc = next((m for m in state.store.list_model_configs(slot="tts", enabled_only=True) if m["provider_id"] == tts_name), None)
        if mc is not None and mc["provider_id"] == tts_name:
            api_key, _ = resolve_secret(mc, state.secret_store)
            params = {**state._params_with_secrets(mc), **clone_overrides}
            tts = build_provider_instance("tts", tts_name, params, api_key=api_key, api_key_env=mc.get("api_key_env") or "", config=state.config, registries=state.registries)
        elif clone_overrides:
            params = {**state._base_tts_params_from_config(tts_name), **clone_overrides}
            api_key_env = state.config.tts.f5_tts.api_key_env if tts_name == "f5_tts" else (state.config.tts.qwen3_tts.api_key_env if tts_name == "qwen3_tts" else "")
            tts = build_provider_instance("tts", tts_name, params, api_key_env=api_key_env, config=state.config, registries=state.registries)
        else:
            tts = state.registries.create_tts(tts_name)

        def _accepts_kwarg(fn: Any, name: str) -> bool:
            try:
                sig = inspect.signature(fn)
            except (TypeError, ValueError):
                return False
            return name in sig.parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())

        try:
            if isinstance(tts, EdgeTTSProvider):
                try:
                    final_voice = resolved_voice or select_edge_voice(body.text, tts.default_voice)
                    if resolved_rate is not None and _accepts_kwarg(tts.synthesize_mp3, "rate"):
                        mp3_bytes = await tts.synthesize_mp3(body.text, voice=final_voice, rate=resolved_rate)
                    else:
                        mp3_bytes = await tts.synthesize_mp3(body.text, voice=final_voice)
                    if mp3_bytes:
                        return Response(content=mp3_bytes, media_type="audio/mpeg", headers={"X-TalkAlive-TTS-Provider": tts_name})
                except Exception as exc:
                    raise HTTPException(502, f"Edge-TTS synthesis failed: {exc}") from exc
            elif hasattr(tts, "synthesize_mp3"):
                try:
                    mp3_bytes = await tts.synthesize_mp3(body.text, voice=resolved_voice)
                    if mp3_bytes:
                        return Response(content=mp3_bytes, media_type="audio/mpeg", headers={"X-TalkAlive-TTS-Provider": tts_name})
                except TTSProviderError as exc:
                    raise HTTPException(400 if exc.code == "invalid_ref_audio" else 502, exc.message) from exc
                except Exception as exc:
                    raise HTTPException(502, f"TTS synthesis failed: {exc}") from exc
            elif hasattr(tts, "synthesize"):
                try:
                    pcm_parts: list[bytes] = []
                    pcm_fmt = PCMFormat()
                    async for chunk in tts.synthesize(body.text, voice=resolved_voice):
                        if chunk.data:
                            pcm_parts.append(chunk.data)
                            pcm_fmt = chunk.format
                    pcm_bytes = b"".join(pcm_parts)
                    if pcm_bytes:
                        try:
                            mp3_bytes = await pcm16le_to_mp3(pcm_bytes, fmt=pcm_fmt, provider=tts_name)
                            if mp3_bytes:
                                return Response(
                                    content=mp3_bytes,
                                    media_type="audio/mpeg",
                                    headers={"X-TalkAlive-TTS-Provider": tts_name},
                                )
                        except Exception as enc_exc:
                            logger.debug("PCM->MP3 fallback to WAV for %s: %s", tts_name, enc_exc)
                            buf = io.BytesIO()
                            with wave.open(buf, "wb") as wf:
                                wf.setnchannels(pcm_fmt.channels)
                                wf.setsampwidth(pcm_fmt.sample_width)
                                wf.setframerate(pcm_fmt.sample_rate)
                                wf.writeframes(pcm_bytes)
                            return Response(
                                content=buf.getvalue(),
                                media_type="audio/wav",
                                headers={"X-TalkAlive-TTS-Provider": tts_name},
                            )
                except TTSProviderError as exc:
                    raise HTTPException(400 if exc.code == "invalid_ref_audio" else 502, exc.message) from exc
                except Exception as exc:
                    raise HTTPException(502, f"TTS synthesis failed: {exc}") from exc
            return Response(status_code=204)
        finally:
            await state._safe_aclose(tts)

    @app.post("/api/v1/chat/fallback")
    async def chat_fallback(body: FallbackChatRequest) -> dict[str, Any]:
        emo, reply = _match_fixed_fallback_reply(body.text, lang=_normalize_lang(body.lang))
        return {
            "ok": True,
            "mode": "fixed_fallback",
            "has_llm_key": state.has_configured_llm(),
            "emo": emo,
            "avatar_id": state.profile.avatar_id_for(emo) or state.profile.idle_avatar_id,
            "text": reply,
            "tagged_text": f"[emo:{emo}] {reply}",
        }

    @app.get("/api/v1/demo/time")
    async def demo_current_time(role_id: str | None = None) -> dict[str, Any]:
        t0 = time.monotonic()
        tool_call_id = f"demo_time_{secrets.token_hex(4)}"
        role = state.store.get_role(role_id) if role_id else state.store.get_default_role()
        tools = state._resolve_tools_for_role(role)
        res = await tools.execute("get_current_time", {}, tool_call_id=tool_call_id)
        if not res.ok and tools is not state.tools:
            res = await state.tools.execute("get_current_time", {}, tool_call_id=tool_call_id)
        return {
            "ok": bool(res.ok),
            "tool_call_id": tool_call_id,
            "name": "get_current_time",
            "result": res.content,
            "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
        }

    @app.post("/api/v1/demo/rehearsal")
    async def demo_rehearsal_http(request: Request, session_id: str | None = None, lang: str = "zh") -> Any:
        principal: dict[str, Any]
        if state.auth_mode == "token":
            checked, err = check_client_access(request, state)
            if err is not None:
                return err
            assert checked is not None
            principal = checked
        else:
            checked = authenticate_client_credentials(
                request.headers,
                request.cookies,
                request.query_params,
                state,
                allow_query_device_token=False,
                allow_query_session_token=False,
                request_method=request.method,
            )
            if checked is None:
                return api_error(401, "AUTH_REQUIRED", "无效的会话令牌")
            if checked.get("kind") == "session_token" and not checked.get("origin_allowed", True):
                return api_error(403, "ORIGIN_NOT_ALLOWED", "请求来源 Origin 不在短效会话令牌白名单中")
            principal = checked

        if session_id and session_id in state.sessions:
            rec = state.sessions[session_id]
            owner_err = _check_session_owner(principal, rec)
            if owner_err is not None:
                return owner_err
        elif session_id and (state.auth_mode == "token" or principal.get("kind") in {"session_token", "device"}):
            # Public/scoped mode: never let a forged session_id mint a fresh session.
            raise HTTPException(404, f"Session '{session_id}' not found")
        else:
            rec, open_err = await _open_session_for_principal(
                principal,
                requested_backend="mock",
            )
            if open_err is not None:
                return open_err
            assert rec is not None
        turn_id = f"rehearsal-{secrets.token_hex(4)}"
        resolved_lang = _normalize_lang(lang)
        events = [
            _serialize_event(ev)
            async for ev in _run_local_rehearsal(state, rec, turn_id, thinking_delay_ms=20, lang=resolved_lang)
        ]
        return {"session_id": rec.session_id, "turn_id": turn_id, "lang": resolved_lang, "events": events}

    @app.websocket("/ws/chat/{session_id}")
    async def ws_chat(websocket: WebSocket, session_id: str) -> None:
        await handle_ws_chat(websocket, session_id, state)

    shared_theme_css = resolve_repo_path("docs") / "live-demo" / "theme.css"

    @app.get("/shared/theme.css")
    def shared_theme() -> Response:
        if shared_theme_css.is_file():
            return FileResponse(shared_theme_css, media_type="text/css")
        return Response(content="", media_type="text/css")

    @app.get("/favicon.ico")
    def favicon() -> Response:
        return Response(content=_FAVICON_SVG, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})

    from runtime.api_v1_ext import register_v1_ext_routes
    from runtime.mcp_server import register_mcp_routes

    register_v1_ext_routes(app, state)
    register_mcp_routes(app, state)
    register_studio_routes(app, state)

    assets_dir = resolve_repo_path("assets")
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    web_dir = resolve_repo_path("web")

    @app.get("/")
    def index_page(request: Request) -> FileResponse:
        resp = FileResponse(web_dir / "index.html")
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        is_kiosk = str(request.query_params.get("kiosk") or "").strip().lower() in {"1", "true"}
        is_embed = (not is_kiosk) and str(request.query_params.get("embed") or "").strip().lower() in {"1", "true"}
        origins: list[str] = []
        if is_embed:
            role_vals = [v.strip() for v in request.query_params.getlist("role") if v.strip()]
            role_id_vals = [v.strip() for v in request.query_params.getlist("role_id") if v.strip()]
            ambiguous = (
                len(set(role_vals)) > 1
                or len(set(role_id_vals)) > 1
                or (bool(role_vals) and bool(role_id_vals) and set(role_vals) != set(role_id_vals))
            )
            if not ambiguous:
                req_role = (role_vals or role_id_vals or [""])[0]
                role = state.store.get_role(req_role) if req_role else state.store.get_default_role()
                origins = list(role.get("allowed_origins") or []) if role else []
        if is_embed and origins:
            ancestors = " ".join(["'self'", *origins])
            resp.headers["Content-Security-Policy"] = f"frame-ancestors {ancestors}"
        else:
            # Fail-closed framing for non-embed pages, unknown roles, or roles without DB allowed_origins.
            # Top-level OBS Browser Source is not inside an iframe, so frame-ancestors 'self' does not affect it.
            resp.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
            resp.headers["X-Frame-Options"] = "SAMEORIGIN"
        return resp

    if web_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(web_dir)), name="web")

    return app


_DEFAULT_APP: FastAPI | None = None


def __getattr__(name: str) -> Any:
    global _DEFAULT_APP
    if name == "app":
        if _DEFAULT_APP is None:
            _DEFAULT_APP = create_app()
        return _DEFAULT_APP
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="TalkAlive runtime & Studio server")
    parser.add_argument("--host", default=os.environ.get("TALKALIVE_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("TALKALIVE_PORT", "8000")))
    args = parser.parse_args()

    validate_listen_host_security(
        args.host,
        admin_token=resolve_admin_token(),
        allow_public=allow_unauthenticated_public(),
    )
    os.environ["TALKALIVE_HOST"] = args.host
    os.environ["TALKALIVE_PORT"] = str(args.port)
    uvicorn.run(create_app(load_config()), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
