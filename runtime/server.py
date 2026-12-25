"""FastAPI HTTP + WebSocket gateway for TalkAlive runtime and zero-build web frontend."""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import secrets
import wave
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from runtime import __version__
from runtime.admin.routes import _sanitize_role_for_client, check_admin_access, register_studio_routes
from runtime.admin.security import (
    SESSION_COOKIE_NAME,
    resolve_auth_mode,
    validate_listen_host_for_auth,
)
from runtime.config import TalkAliveConfig, load_config, resolve_repo_path
from runtime.contracts import AgentEvent, AgentRequest, AudioChunk, PCMFormat
from runtime.db.store import StudioStore
from runtime.emotions import EmotionProfile, load_emotion_profile
from runtime.gpu_detect import detect_nvidia_gpu, probe_worker_health, resolve_effective_lipsync
from runtime.pipeline import TurnPipeline
from runtime.providers.bootstrap import build_registries
from runtime.providers.knowledge.local_docs import LocalDocsKnowledge
from runtime.providers.lipsync.base import LipSyncSession
from runtime.providers.lipsync.livetalking import LiveTalkingOfferTimeout, LiveTalkingSessionGone
from runtime.providers.llm.openai_compat import OpenAICompatLLM
from runtime.providers.tts.edge_tts import EdgeTTSProvider, select_edge_voice
from runtime.registry import RuntimeRegistries


class SessionCreateRequest(BaseModel):
    backend: str | None = None
    avatar_id: str | None = None
    role_id: str | None = None


class AvatarSwitchRequest(BaseModel):
    avatar_id: str = Field(min_length=1, max_length=100)
    immediate: bool = False
    seq: int | None = Field(default=None, ge=1)


class OfferRequest(BaseModel):
    type: str = "offer"
    sdp: str = Field(min_length=1)


class RuntimeConfigUpdate(BaseModel):
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None
    tts_provider: str | None = None
    lipsync_backend: str | None = None


class TTSPreviewRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    voice: str | None = None


class FallbackChatRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    lang: str | None = None


def _match_fixed_fallback_reply(text: str, lang: str = "zh") -> tuple[str, str]:
    """Deterministic bilingual Q&A fallback when no LLM API key is configured."""
    low = text.strip().lower()
    is_en = _normalize_lang(lang) == "en"
    if not is_en and not any("\u4e00" <= ch <= "\u9fff" for ch in text) and any("a" <= ch <= "z" for ch in low):
        is_en = True

    if any(k in low for k in ("部署", "安装", "docker", "cpu", "deploy", "install")):
        return (
            "explain",
            "Run TalkAlive on CPU with zero GPU: docker compose --profile mock up. Enable sensevoice_local for zh/en ASR and edge_tts for TTS."
            if is_en
            else "无需显卡即可在 CPU 上一键启动：docker compose --profile mock up。本地语音支持 sensevoice_local 中英文识别与 edge_tts 语音合成。",
        )
    if any(k in low for k in ("llm", "byok", "key", "配置", "ollama", "deepseek", "openai")):
        return (
            "nod",
            "Configure OpenAI, DeepSeek, OpenRouter, or local Ollama via POST /api/v1/config or the Settings dialog. Fixed replies are used until then."
            if is_en
            else "可通过右上角设置或 POST /api/v1/config 动态配置 OpenAI、DeepSeek、OpenRouter 或本地 Ollama；未配置时自动使用内置固定回答兜底。",
        )
    if any(k in low for k in ("时间", "几点", "time", "clock")):
        return (
            "thinking",
            "I can check the local clock via the built-in get_current_time tool once you connect an LLM, or try the One-Click Rehearsal."
            if is_en
            else "接入 LLM 后可调用内置 get_current_time 工具查询实时时间；也可直接点击「一键演练」体验完整工具调用流程。",
        )
    if any(k in low for k in ("你好", "hi", "hello", "欢迎", "welcome")):
        return (
            "welcome",
            "Hello! Welcome to TalkAlive. No LLM key is configured yet, so I am responding with built-in bilingual scripts."
            if is_en
            else "你好！欢迎体验 TalkAlive。当前未配置 LLM Key，正在使用内置中英文固定剧本兜底。",
        )
    if any(k in low for k in ("谢谢", "棒", "开心", "great", "thanks", "happy", "awesome")):
        return (
            "happy",
            "Glad you like it! You can switch between Record (half-duplex) and Call (continuous barge-in) voice modes anytime."
            if is_en
            else "很开心帮到你！可以随时切换「录音」半双工或「连接」持续通话打断模式体验中英文语音对话。",
        )
    return (
        "explain",
        "TalkAlive decouples 9-state motion choreography from lip-sync. Add an LLM key anytime in Settings to switch from fixed replies to live chat."
        if is_en
        else "TalkAlive 将 9 态动作编排与底层口型推流解耦，支持 CPU 免显卡体验与中英文语音。在右上角配置 LLM 后即可从固定回答切换为自由对话。",
    )


@dataclass
class SessionRecord:
    session_id: str
    lipsync: LipSyncSession
    history: list[dict[str, str]] = field(default_factory=list)
    active_task: asyncio.Task[None] | None = None
    active_turn_id: str | None = None
    role_id: str | None = None


KNOWN_AVATAR_DIRS: tuple[tuple[str, str], ...] = (
    ("female", "demo-avatar"),
    ("male", "demo-avatar-male"),
    ("stylized_3d", "demo-avatar-3d"),
)
AVATAR_KEY_ALIASES: dict[str, str] = {
    "female": "female",
    "default": "female",
    "male": "male",
    "3d": "stylized_3d",
    "stylized3d": "stylized_3d",
    "stylized_3d": "stylized_3d",
    "stylized-3d": "stylized_3d",
}


def _normalize_avatar_key(raw: str | None) -> str:
    key = str(raw or "").strip().lower()
    if not key:
        return ""
    return AVATAR_KEY_ALIASES.get(key, key)


def _parse_fps(raw: Any, default: int | float = 25) -> int | float:
    if isinstance(raw, bool) or raw is None:
        return default
    if isinstance(raw, (int, float)):
        val = float(raw)
        if val <= 0:
            return default
        return int(val) if val.is_integer() else round(val, 4)
    text = str(raw).strip()
    if "/" in text:
        parts = text.split("/", 1)
        try:
            num, den = float(parts[0]), float(parts[1])
            if num > 0 and den > 0:
                val = num / den
                return int(val) if val.is_integer() else round(val, 4)
        except ValueError:
            return default
    try:
        val = float(text)
        if val > 0:
            return int(val) if val.is_integer() else round(val, 4)
    except ValueError:
        pass
    return default


def _normalize_demo_manifest(raw: dict[str, Any], *, avatar_key: str, subdir: str) -> dict[str, Any]:
    data = dict(raw)
    avatar_style = str(data.get("avatar_style") or "realistic").strip().lower()
    if avatar_style not in {"realistic", "stylized_3d"}:
        avatar_style = "realistic"

    raw_lip_mode = str(data.get("lip_mode") or "").strip().lower()
    if raw_lip_mode in {"closed_lips", "animated_talk"}:
        lip_mode = raw_lip_mode
    else:
        lip_mode = "animated_talk" if avatar_style == "stylized_3d" else "closed_lips"

    raw_lip_sync = data.get("lip_sync_required")
    if isinstance(raw_lip_sync, bool):
        lip_sync_required = raw_lip_sync
    else:
        lip_sync_required = not (avatar_style == "stylized_3d" or lip_mode == "animated_talk")

    raw_states = data.get("states")
    first_state_fps: Any = None
    if isinstance(raw_states, list):
        char_id = str(data.get("character_id") or avatar_key).strip()
        norm_states: dict[str, Any] = {}
        for item in raw_states:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("state_id") or item.get("state") or "").strip()
            if not sid:
                continue
            if first_state_fps is None and item.get("fps") is not None:
                first_state_fps = item.get("fps")
            video_rel = str(item.get("video") or item.get("path") or "").strip()
            norm_states[sid] = {
                **item,
                "avatar_id": str(item.get("avatar_id") or f"{char_id}_{sid}"),
                "video": video_rel,
            }
        data["states"] = norm_states
    elif not isinstance(raw_states, dict):
        data["states"] = {}

    if not data.get("avatar_pack") and data.get("pack_id"):
        data["avatar_pack"] = str(data["pack_id"])

    fps_source = data.get("fps")
    if fps_source is None and isinstance(data.get("media_spec"), dict):
        fps_source = data["media_spec"].get("fps")
    if fps_source is None:
        fps_source = first_state_fps
    data["fps"] = _parse_fps(fps_source, default=25)
    data["avatar_style"] = avatar_style
    data["lip_mode"] = lip_mode
    data["lip_sync_required"] = lip_sync_required
    data["avatar_key"] = avatar_key
    data["asset_base_url"] = f"/assets/{subdir}"
    return data


def discover_demo_avatars() -> dict[str, dict[str, Any]]:
    assets_dir = resolve_repo_path("assets")
    if not assets_dir.is_dir():
        return {}
    discovered: dict[str, dict[str, Any]] = {}
    seen_subdirs: set[str] = set()

    for key, subdir in KNOWN_AVATAR_DIRS:
        manifest_path = assets_dir / subdir / "manifest.json"
        if manifest_path.is_file():
            try:
                raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(raw, dict):
                discovered[key] = _normalize_demo_manifest(raw, avatar_key=key, subdir=subdir)
                seen_subdirs.add(subdir)

    for entry in sorted(assets_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_dir() or entry.name in seen_subdirs or not entry.name.startswith("demo-avatar-"):
            continue
        manifest_path = entry / "manifest.json"
        if not manifest_path.is_file():
            continue
        suffix = entry.name[len("demo-avatar-") :].strip().lower()
        key = _normalize_avatar_key(suffix)
        if not key or key in discovered:
            continue
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(raw, dict):
            discovered[key] = _normalize_demo_manifest(raw, avatar_key=key, subdir=entry.name)
            seen_subdirs.add(entry.name)

    return discovered


class RuntimeState:
    def __init__(self, config: TalkAliveConfig) -> None:
        self.config = config
        self.auth_mode: str = resolve_auth_mode(config.admin.auth_mode)
        db_path = resolve_repo_path(config.admin.db_path)
        self.data_root: Path = db_path.parent
        self.store: StudioStore = StudioStore(db_path)
        self.kb_retrievers: dict[str, LocalDocsKnowledge] = {}
        self.registries: RuntimeRegistries = build_registries(config)
        self.profile: EmotionProfile = load_emotion_profile(
            resolve_repo_path(config.emotions.profile_path),
            profile_name=config.emotions.profile_name,
        )
        self.sessions: dict[str, SessionRecord] = {}
        self.llm: OpenAICompatLLM = self.registries.get_llm(config.llm.provider)
        self.knowledge = self.registries.get_knowledge(config.active_knowledge_provider)
        self.tools = self.registries.get_tools("default" if config.tools.enabled else "off")

        # Initialize SQLite schema & idempotent seeds (voices, builtin avatars, default role)
        self.store.initialize(
            builtin_avatars=discover_demo_avatars(),
            default_avatar_key=_normalize_avatar_key(config.server.default_avatar) or "female",
        )
        self._apply_persisted_non_secret_settings()

        # Lightweight startup NVIDIA GPU detection (never blocks or fails startup)
        self.gpu_info: dict[str, Any] = detect_nvidia_gpu(timeout_s=2.0)
        explicit_backend = "LIPSYNC_BACKEND" in os.environ and os.environ["LIPSYNC_BACKEND"].strip() != ""
        worker_info = (
            probe_worker_health(config.lipsync.livetalking.base_url, timeout_s=1.0)
            if (self.gpu_info.get("available") and config.lipsync.backend != "mock")
            else {"reachable": False, "model": "", "error": "worker not probed in mock/CPU mode"}
        )
        self.runtime_mode: dict[str, Any] = resolve_effective_lipsync(
            config.lipsync.backend,
            explicit_env=explicit_backend,
            gpu_info=self.gpu_info,
            worker_info=worker_info,
        )
        if not explicit_backend and self.runtime_mode["mode"] == "mock":
            self.config.lipsync.backend = "mock"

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

    def _knowledge_for_role(self, role: dict[str, Any] | None):
        if role and role.get("knowledge_base_id"):
            kb = self.store.get_knowledge_base(role["knowledge_base_id"])
            if kb and kb.get("is_enabled"):
                kb_id = kb["id"]
                if kb_id not in self.kb_retrievers:
                    docs_dir = (self.data_root / "knowledge" / kb_id).resolve()
                    docs_dir.mkdir(parents=True, exist_ok=True)
                    self.kb_retrievers[kb_id] = LocalDocsKnowledge(docs_dir)
                return self.kb_retrievers[kb_id], int(kb.get("top_k") or self.config.knowledge.local_docs.top_k)
        return self.knowledge, self.config.knowledge.local_docs.top_k

    def build_pipeline(self, *, role_id: str | None = None) -> TurnPipeline:
        role = self.store.get_role(role_id) if role_id else self.store.get_default_role()
        tts_name = self.config.active_tts_provider
        tts_voice = ""
        if role and role.get("tts_provider") and self.registries.tts.available(role["tts_provider"]):
            tts_name = role["tts_provider"]
            tts_voice = role.get("provider_voice") or ""
        if not tts_voice:
            if tts_name == "edge_tts":
                tts_voice = self.config.tts.edge_tts.voice
            elif tts_name == "f5_tts":
                tts_voice = self.config.tts.f5_tts.speaker
            elif tts_name == "qwen3_tts":
                tts_voice = self.config.tts.qwen3_tts.speaker
            else:
                tts_voice = self.config.tts.openai_tts.voice
        system_prompt = (role.get("system_prompt") if role else None) or self.config.llm.openai_compat.system_prompt
        kb, top_k = self._knowledge_for_role(role)
        return TurnPipeline(
            llm=self.llm,
            tts_factory=lambda: self.registries.create_tts(tts_name),
            knowledge=kb,
            tools=self.tools,
            emotion_profile=self.profile,
            system_prompt=system_prompt,
            thinking_trigger_ms=self.config.tools.thinking_trigger_ms,
            knowledge_top_k=top_k,
            tts_voice=tts_voice,
        )

    def demo_avatars(self) -> dict[str, dict[str, Any]]:
        catalog = discover_demo_avatars()
        # Merge enabled local_import avatars managed in Studio DB
        for row in self.store.list_avatars(enabled_only=True):
            if row.get("source_type") == "builtin":
                continue
            key = row["avatar_key"]
            if key not in catalog and isinstance(row.get("manifest"), dict):
                catalog[key] = row["manifest"]
        return catalog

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
            key = _normalize_avatar_key(avatar)
            return catalog.get(key, {})
        default_key = self.default_avatar_key(catalog)
        return catalog.get(default_key, {})

    def valid_avatar_ids(self) -> set[str]:
        ids = set(self.profile.avatar_ids)
        for manifest in self.demo_avatars().values():
            states = manifest.get("states")
            if isinstance(states, dict):
                for entry in states.values():
                    if isinstance(entry, dict) and entry.get("avatar_id"):
                        ids.add(str(entry["avatar_id"]))
        return ids

    async def aclose(self) -> None:
        for rec in list(self.sessions.values()):
            if rec.active_task is not None and not rec.active_task.done():
                rec.active_task.cancel()
            await rec.lipsync.close()
        self.sessions.clear()
        await self.llm.aclose()
        self.store.close()


def _serialize_event(ev: AgentEvent) -> dict[str, Any]:
    return {"kind": ev.kind, "text": ev.text, "metadata": ev.metadata}


def _normalize_lang(lang: str | None) -> str:
    raw = str(lang or "zh").strip().lower()
    return "en" if raw.startswith("en") else "zh"


async def _run_local_rehearsal(
    state: RuntimeState,
    rec: SessionRecord,
    turn_id: str,
    thinking_delay_ms: int = 550,
    lang: str = "zh",
) -> AsyncIterator[AgentEvent]:
    """Deterministic zero-key local rehearsal exercising 5 core emotions / 9-state [emo:*] + tool thinking + clean text."""
    profile = state.profile
    resolved_lang = _normalize_lang(lang)
    if resolved_lang == "en":
        steps: list[tuple[str, str, str]] = [
            ("welcome", "Hello! Welcome to TalkAlive, the open-source real-time digital human runtime. ", "llm"),
            ("explain", "We are running in zero-GPU Mock mode with all 6 core modules pluggable on demand. ", "llm"),
        ]
        followups: list[tuple[str, str]] = [
            (
                "explain",
                "The canvas on the left syncs 5 core emotions, 9-state variant rotation, and the N-1 frame-anchor state machine; ",
            ),
            ("nod", "the right panel streams sanitized spoken subtitles and tool calls in real time. "),
            ("happy", "Rehearsal complete! Click Interrupt anytime to snap back to idle breathing."),
        ]
    else:
        steps = [
            ("welcome", "你好！欢迎来到 TalkAlive 开源实时数字人引擎。", "llm"),
            ("explain", "当前运行在零显卡 Mock 模式，六个核心模块全部支持按需热插拔。", "llm"),
        ]
        followups = [
            ("explain", "左侧画布实时同步 5 核心情绪与 9 态变体轮换、N-1 帧锚点防抖状态机；"),
            ("nod", "右侧实时呈现净化后的口语字幕与工具调用过程。"),
            ("happy", "演练完成！你也可以随时点击下方打断按钮，测试秒级回到呼吸待机态。"),
        ]
    seq = 0
    for emo, text, source in steps:
        seq += 1
        avatar_id = profile.avatar_id_for(emo) or profile.idle_avatar_id
        await rec.lipsync.set_avatar(avatar_id, immediate=(seq == 1))
        yield AgentEvent(
            kind="avatar.emotion",
            metadata={
                "emo": emo,
                "source": source,
                "seq": seq,
                "turn_id": turn_id,
                "avatar_id": avatar_id,
                "lang": resolved_lang,
            },
        )
        yield AgentEvent(kind="delta", text=text, metadata={"turn_id": turn_id, "lang": resolved_lang})
        await asyncio.sleep(0.05)

    # Simulate a tool call exceeding thinking_trigger_ms
    yield AgentEvent(
        kind="tool.start",
        metadata={"turn_id": turn_id, "tool_call_id": "demo_tc_1", "name": "get_current_time", "arguments": {}},
    )
    await asyncio.sleep(max(0.01, thinking_delay_ms / 1000.0))

    seq += 1
    think_avatar = profile.avatar_id_for("thinking") or profile.idle_avatar_id
    await rec.lipsync.set_avatar(think_avatar, immediate=False)
    yield AgentEvent(
        kind="avatar.emotion",
        metadata={
            "emo": "thinking",
            "source": "tool",
            "seq": seq,
            "turn_id": turn_id,
            "tool": "get_current_time",
            "avatar_id": think_avatar,
            "lang": resolved_lang,
        },
    )
    tool_res = await state.tools.execute("get_current_time", {}, tool_call_id="demo_tc_1")
    yield AgentEvent(
        kind="tool.end",
        text=tool_res.content,
        metadata={
            "turn_id": turn_id,
            "tool_call_id": "demo_tc_1",
            "name": "get_current_time",
            "ok": tool_res.ok,
            "duration_ms": float(thinking_delay_ms),
            "thinking_triggered": True,
        },
    )

    full_parts = [s[1] for s in steps]
    for emo, text in followups:
        seq += 1
        avatar_id = profile.avatar_id_for(emo) or profile.idle_avatar_id
        await rec.lipsync.set_avatar(avatar_id, immediate=False)
        yield AgentEvent(
            kind="avatar.emotion",
            metadata={
                "emo": emo,
                "source": "llm",
                "seq": seq,
                "turn_id": turn_id,
                "avatar_id": avatar_id,
                "lang": resolved_lang,
            },
        )
        yield AgentEvent(kind="delta", text=text, metadata={"turn_id": turn_id, "lang": resolved_lang})
        full_parts.append(text)
        await asyncio.sleep(0.05)

    full_text = "".join(full_parts)
    yield AgentEvent(
        kind="completed",
        text=full_text,
        metadata={"turn_id": turn_id, "text_chars": len(full_text), "lang": resolved_lang},
    )


def create_app(config: TalkAliveConfig | None = None) -> FastAPI:
    cfg = config or load_config()
    state = RuntimeState(cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        await state.aclose()

    app = FastAPI(title="TalkAlive Runtime", version=__version__, lifespan=lifespan)
    app.state.runtime = state

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.server.cors_origins,
        allow_credentials=True,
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
            "gpu_available": bool(state.gpu_info.get("available")),
            "auth_mode": state.auth_mode,
            "sessions": len(state.sessions),
        }

    @app.get("/api/v1/status")
    def status(avatar: str | None = None) -> dict[str, Any]:
        active_tts = state.config.active_tts_provider
        tts_voice = (
            state.config.tts.edge_tts.voice
            if active_tts == "edge_tts"
            else (state.config.tts.openai_tts.voice if active_tts == "openai_tts" else "")
        )
        avatars = state.demo_avatars()
        default_key = state.default_avatar_key(avatars)
        selected_manifest = (
            avatars.get(_normalize_avatar_key(avatar), {})
            if avatar is not None and str(avatar).strip()
            else avatars.get(default_key, {})
        )
        public_roles = [
            _sanitize_role_for_client(r) for r in state.store.list_roles(enabled_only=True)
        ]
        default_role = next((r for r in public_roles if r and r.get("is_default")), None)
        return {
            "version": __version__,
            "has_llm_key": state.llm.is_configured,
            "auth_mode": state.auth_mode,
            "runtime_mode": state.runtime_mode,
            "gpu": {
                "available": bool(state.gpu_info.get("available")),
                "name": state.gpu_info.get("name", ""),
                "reason": state.gpu_info.get("reason", ""),
            },
            "llm": {
                "provider": state.config.llm.provider,
                "base_url": state.llm.base_url,
                "model": state.llm.model,
            },
            "tts": {
                "provider": active_tts,
                "voice": tts_voice,
            },
            "active": {
                "asr": state.config.active_asr_provider,
                "llm": state.config.llm.provider,
                "tts": active_tts,
                "lipsync": state.config.lipsync.backend,
                "knowledge": state.config.active_knowledge_provider,
                "tools": "default" if state.config.tools.enabled else "off",
            },
            "providers": state.registries.summary(),
            "profile": state.profile.to_client_payload(),
            "demo_avatar": selected_manifest,
            "demo_avatars": avatars,
            "available_avatars": list(avatars.keys()),
            "default_avatar": default_key,
            "roles": [r for r in public_roles if r is not None],
            "default_role_id": default_role["id"] if default_role else None,
            "ice_servers": state.config.lipsync.livetalking.ice_servers,
        }

    @app.get("/api/v1/avatars")
    def list_avatars() -> dict[str, Any]:
        avatars = state.demo_avatars()
        return {
            "default": state.default_avatar_key(avatars),
            "available": list(avatars.keys()),
            "avatars": avatars,
        }

    @app.get("/api/v1/avatars/{avatar_key}/manifest")
    def get_avatar_manifest(avatar_key: str) -> dict[str, Any]:
        return state.demo_manifest(avatar_key)

    @app.get("/api/v1/emotions")
    def emotions() -> dict[str, Any]:
        return state.profile.to_client_payload()

    @app.post("/api/v1/config")
    def update_runtime_config(request: Request, body: RuntimeConfigUpdate) -> Any:
        _sess, err = check_admin_access(request, state, require_csrf=True)
        if err is not None:
            return err
        state.llm.configure(base_url=body.base_url, api_key=body.api_key, model=body.model)
        if body.tts_provider is not None:
            if not state.registries.tts.available(body.tts_provider):
                raise HTTPException(422, f"TTS provider '{body.tts_provider}' is not implemented")
            state.config.tts.provider = body.tts_provider
            state.config.tts.enabled = body.tts_provider != "off"
        if body.lipsync_backend is not None:
            state.config.lipsync.backend = body.lipsync_backend
        return {
            "ok": True,
            "has_llm_key": state.llm.is_configured,
            "model": state.llm.model,
            "base_url": state.llm.base_url,
            "tts": state.config.active_tts_provider,
            "lipsync": state.config.lipsync.backend,
            "api_key_persisted": False,
        }

    @app.post("/api/v1/session")
    async def create_session(body: SessionCreateRequest | None = None) -> dict[str, Any]:
        requested_backend = (body.backend if body and body.backend else state.config.lipsync.backend).strip()
        role_id = body.role_id if (body and body.role_id) else None
        if role_id is not None and state.store.get_role(role_id) is None:
            raise HTTPException(422, f"Unknown role_id: {role_id}")
        avatar_id = (body.avatar_id if body and body.avatar_id else state.profile.idle_avatar_id)
        if avatar_id not in state.valid_avatar_ids():
            raise HTTPException(422, f"Unknown avatar_id: {avatar_id}")

        # Mock sessions open immediately; LiveTalking sessions wait for SDP /offer negotiation.
        if requested_backend == "mock":
            provider = state.registries.create_lipsync("mock")
            ls_sess = await provider.open_session(avatar_id, pcm_v1=True)
            state.sessions[ls_sess.session_id] = SessionRecord(
                session_id=ls_sess.session_id, lipsync=ls_sess, role_id=role_id
            )
            return {
                "session_id": ls_sess.session_id,
                "backend": "mock",
                "avatar_id": ls_sess.current_avatar_id,
                "role_id": role_id,
                "webrtc_required": False,
            }

        # Pre-allocate a session id backed by mock until /offer upgrades to LiveTalking
        provider = state.registries.create_lipsync("mock")
        ls_sess = await provider.open_session(avatar_id, pcm_v1=True)
        ls_sess.backend = requested_backend
        state.sessions[ls_sess.session_id] = SessionRecord(
            session_id=ls_sess.session_id, lipsync=ls_sess, role_id=role_id
        )
        return {
            "session_id": ls_sess.session_id,
            "backend": requested_backend,
            "avatar_id": ls_sess.current_avatar_id,
            "role_id": role_id,
            "webrtc_required": True,
        }

    def _get_session(session_id: str) -> SessionRecord:
        rec = state.sessions.get(session_id)
        if rec is None:
            raise HTTPException(404, f"Unknown session: {session_id}")
        return rec

    async def _set_avatar_with_recovery(
        rec: SessionRecord,
        avatar_id: str,
        *,
        immediate: bool = False,
        seq: int | None = None,
    ) -> bool:
        """Switch avatar; if the worker session is gone, degrade to mock instead of raising 500."""
        try:
            await rec.lipsync.set_avatar(avatar_id, immediate=immediate, seq=seq)
            return False
        except LiveTalkingSessionGone:
            try:
                await rec.lipsync.close()
            except Exception:
                pass
            fallback = await state.registries.create_lipsync("mock").open_session(
                rec.lipsync.current_avatar_id, pcm_v1=True, session_id=rec.session_id
            )
            rec.lipsync = fallback
            await fallback.set_avatar(avatar_id, immediate=immediate, seq=seq)
            return True

    @app.post("/api/v1/session/{session_id}/offer")
    async def negotiate_offer(session_id: str, body: OfferRequest) -> dict[str, Any]:
        rec = _get_session(session_id)
        provider = state.registries.create_lipsync("livetalking")
        try:
            lt_sess = await provider.open_session(
                state.profile.idle_avatar_id,
                pcm_v1=True,
                session_id=session_id,
                offer_sdp=body.sdp,
                avatar_ids=state.profile.avatar_ids,
                worker_model=state.config.lipsync.backend.split("-")[0],
            )
        except LiveTalkingOfferTimeout as exc:
            raise HTTPException(
                503,
                f"GPU Worker is still preparing the offer: {exc}",
                headers={"Retry-After": "5"},
            ) from exc
        except Exception as exc:
            detail = str(exc).strip() or type(exc).__name__
            raise HTTPException(502, f"GPU Worker /offer failed: {detail}") from exc
        await rec.lipsync.close()
        rec.lipsync = lt_sess
        return {
            "type": "answer",
            "sdp": lt_sess.answer_sdp,
            "pcm_stream_version": lt_sess.pcm_version,
            "avatar_id": lt_sess.current_avatar_id,
        }

    @app.post("/api/v1/session/{session_id}/avatar")
    async def switch_avatar(session_id: str, body: AvatarSwitchRequest) -> dict[str, Any]:
        rec = _get_session(session_id)
        if body.avatar_id not in state.valid_avatar_ids():
            raise HTTPException(422, f"Avatar '{body.avatar_id}' is not part of active emotion profile")
        degraded = await _set_avatar_with_recovery(
            rec, body.avatar_id, immediate=body.immediate, seq=body.seq
        )
        return {
            "ok": True,
            "session_id": session_id,
            "avatar_id": rec.lipsync.current_avatar_id,
            "immediate": body.immediate,
            "degraded": degraded,
        }

    @app.post("/api/v1/session/{session_id}/interrupt")
    async def interrupt_session(session_id: str) -> dict[str, Any]:
        rec = _get_session(session_id)
        target_turn = rec.active_turn_id
        pipeline = state.build_pipeline()
        await pipeline.barge_in(session_id, turn_id=target_turn, lipsync_session=rec.lipsync)
        if rec.active_task is not None and not rec.active_task.done():
            rec.active_task.cancel()
        return {
            "ok": True,
            "session_id": session_id,
            "avatar_id": rec.lipsync.current_avatar_id,
        }

    max_asr_upload_bytes = 16 * 1024 * 1024

    @app.post("/api/v1/asr/transcribe")
    async def transcribe_audio(file: UploadFile = File(...)) -> dict[str, Any]:
        asr_name = state.config.active_asr_provider
        if asr_name == "off":
            raise HTTPException(409, "ASR is disabled (asr.provider=off); switch to text chat or enable ASR.")
        raw = await file.read(max_asr_upload_bytes + 1)
        if len(raw) > max_asr_upload_bytes:
            raise HTTPException(
                413,
                f"Audio payload exceeds maximum allowed size ({max_asr_upload_bytes // (1024 * 1024)} MiB).",
            )
        fmt = PCMFormat()
        pcm_bytes = raw
        if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
            try:
                with wave.open(io.BytesIO(raw), "rb") as wf:
                    fmt = PCMFormat(
                        sample_rate=wf.getframerate(),
                        channels=wf.getnchannels(),
                        sample_width=wf.getsampwidth(),
                    )
                    pcm_bytes = wf.readframes(wf.getnframes())
            except (wave.Error, ValueError, EOFError) as exc:
                raise HTTPException(422, f"Invalid WAV audio payload: {exc}") from exc
        aligned = pcm_bytes[: (len(pcm_bytes) // fmt.frame_size) * fmt.frame_size]
        if not aligned:
            raise HTTPException(422, "Empty audio payload")

        async def _stream() -> AsyncIterator[AudioChunk]:
            yield AudioChunk(data=aligned, format=fmt, seq=0, final=True)

        asr = state.registries.create_asr(asr_name)
        texts = [t.text async for t in asr.transcribe(_stream()) if t.text]
        return {"ok": True, "text": " ".join(texts)}

    @app.post("/api/v1/tts/preview")
    async def tts_preview(body: TTSPreviewRequest) -> Response:
        tts_name = state.config.active_tts_provider
        if tts_name == "off":
            return Response(status_code=204)
        tts = state.registries.create_tts(tts_name)
        if isinstance(tts, EdgeTTSProvider):
            try:
                resolved_voice = body.voice or select_edge_voice(body.text, tts.default_voice)
                mp3_bytes = await tts.synthesize_mp3(body.text, voice=resolved_voice)
                if mp3_bytes:
                    return Response(
                        content=mp3_bytes,
                        media_type="audio/mpeg",
                        headers={"X-TalkAlive-TTS-Provider": tts_name},
                    )
            except Exception as exc:
                raise HTTPException(502, f"Edge-TTS synthesis failed: {exc}") from exc
        elif hasattr(tts, "synthesize_mp3"):
            try:
                mp3_bytes = await tts.synthesize_mp3(body.text, voice=body.voice)
                if mp3_bytes:
                    return Response(
                        content=mp3_bytes,
                        media_type="audio/mpeg",
                        headers={"X-TalkAlive-TTS-Provider": tts_name},
                    )
            except Exception as exc:
                raise HTTPException(502, f"TTS synthesis failed: {exc}") from exc
        return Response(status_code=204)

    @app.post("/api/v1/chat/fallback")
    async def chat_fallback(body: FallbackChatRequest) -> dict[str, Any]:
        lang = _normalize_lang(body.lang)
        emo, reply = _match_fixed_fallback_reply(body.text, lang=lang)
        avatar_id = state.profile.avatar_id_for(emo) or state.profile.idle_avatar_id
        return {
            "ok": True,
            "mode": "fixed_fallback",
            "has_llm_key": state.llm.is_configured,
            "emo": emo,
            "avatar_id": avatar_id,
            "text": reply,
            "tagged_text": f"[emo:{emo}] {reply}",
        }

    @app.post("/api/v1/demo/rehearsal")
    async def demo_rehearsal_http(session_id: str | None = None, lang: str = "zh") -> dict[str, Any]:
        if session_id and session_id in state.sessions:
            rec = state.sessions[session_id]
        else:
            provider = state.registries.create_lipsync("mock")
            ls_sess = await provider.open_session(state.profile.idle_avatar_id, pcm_v1=True)
            rec = SessionRecord(session_id=ls_sess.session_id, lipsync=ls_sess)
            state.sessions[ls_sess.session_id] = rec
        turn_id = f"rehearsal-{secrets.token_hex(4)}"
        resolved_lang = _normalize_lang(lang)
        events = [
            _serialize_event(ev)
            async for ev in _run_local_rehearsal(state, rec, turn_id, thinking_delay_ms=20, lang=resolved_lang)
        ]
        return {"session_id": rec.session_id, "turn_id": turn_id, "lang": resolved_lang, "events": events}

    @app.websocket("/ws/chat/{session_id}")
    async def ws_chat(websocket: WebSocket, session_id: str) -> None:
        await websocket.accept()
        rec = state.sessions.get(session_id)
        if rec is None:
            provider = state.registries.create_lipsync("mock")
            ls_sess = await provider.open_session(state.profile.idle_avatar_id, pcm_v1=True, session_id=session_id)
            rec = SessionRecord(session_id=session_id, lipsync=ls_sess)
            state.sessions[session_id] = rec

        pipeline = state.build_pipeline(role_id=rec.role_id)
        send_lock = asyncio.Lock()

        async def _send(payload: dict[str, Any]) -> None:
            async with send_lock:
                await websocket.send_json(payload)

        async def _run_turn_stream(turn_id: str, text: str, turn_role_id: str | None = None) -> None:
            rec.active_turn_id = turn_id
            active_pipe = state.build_pipeline(role_id=turn_role_id or rec.role_id)
            req = AgentRequest(
                session_id=session_id,
                turn_id=turn_id,
                text=text,
                input_mode="text",
                emotion_profile=state.profile,
                history=list(rec.history),
            )
            full_answer = ""
            try:
                async for ev in active_pipe.run_turn(req, lipsync_session=rec.lipsync):
                    await _send(_serialize_event(ev))
                    if ev.kind == "completed":
                        full_answer = ev.text
                if full_answer:
                    rec.history.append({"role": "user", "content": text})
                    rec.history.append({"role": "assistant", "content": full_answer})
            except asyncio.CancelledError:
                return
            except Exception as exc:
                await _send({"kind": "error", "text": str(exc), "metadata": {"turn_id": turn_id}})
            finally:
                if rec.active_turn_id == turn_id:
                    rec.active_turn_id = None

        async def _run_rehearsal_stream(turn_id: str, thinking_delay_ms: int, lang: str = "zh") -> None:
            rec.active_turn_id = turn_id
            try:
                async for ev in _run_local_rehearsal(
                    state,
                    rec,
                    turn_id,
                    thinking_delay_ms=thinking_delay_ms,
                    lang=lang,
                ):
                    await _send(_serialize_event(ev))
            except asyncio.CancelledError:
                return
            finally:
                if rec.active_turn_id == turn_id:
                    rec.active_turn_id = None

        try:
            while True:
                msg = await websocket.receive_json()
                msg_type = msg.get("type")

                if msg_type == "interrupt":
                    target_turn = msg.get("turn_id") or rec.active_turn_id
                    await pipeline.barge_in(session_id, turn_id=target_turn, lipsync_session=rec.lipsync)
                    if rec.active_task is not None and not rec.active_task.done():
                        rec.active_task.cancel()
                        await asyncio.gather(rec.active_task, return_exceptions=True)
                    await _send(
                        {
                            "kind": "interrupted",
                            "text": "",
                            "metadata": {
                                "turn_id": target_turn,
                                "avatar_id": rec.lipsync.current_avatar_id,
                            },
                        }
                    )
                elif msg_type == "set_avatar":
                    avatar_id = str(msg.get("avatar_id") or "")
                    if avatar_id in state.valid_avatar_ids():
                        immediate = bool(msg.get("immediate", False))
                        degraded = await _set_avatar_with_recovery(
                            rec, avatar_id, immediate=immediate, seq=msg.get("seq")
                        )
                        await _send(
                            {
                                "kind": "avatar.applied",
                                "text": "",
                                "metadata": {
                                    "avatar_id": avatar_id,
                                    "immediate": immediate,
                                    "degraded": degraded,
                                },
                            }
                        )
                elif msg_type == "config":
                    if state.auth_mode == "on":
                        ws_cookie = websocket.cookies.get(SESSION_COOKIE_NAME)
                        if state.store.count_admins() == 0 or state.store.get_session_by_token(ws_cookie) is None:
                            await _send(
                                {
                                    "kind": "error",
                                    "text": "Authentication required to update runtime config.",
                                    "metadata": {"code": "AUTH_REQUIRED"},
                                }
                            )
                            continue
                    state.llm.configure(
                        base_url=msg.get("base_url"),
                        api_key=msg.get("api_key"),
                        model=msg.get("model"),
                    )
                    await _send(
                        {
                            "kind": "config.updated",
                            "text": "",
                            "metadata": {
                                "has_llm_key": state.llm.is_configured,
                                "model": state.llm.model,
                                "base_url": state.llm.base_url,
                                "api_key_persisted": False,
                            },
                        }
                    )
                elif msg_type == "set_role":
                    new_role_id = str(msg.get("role_id") or "").strip() or None
                    if new_role_id is None or state.store.get_role(new_role_id) is not None:
                        rec.role_id = new_role_id
                        await _send(
                            {
                                "kind": "role.applied",
                                "text": "",
                                "metadata": {"role_id": rec.role_id},
                            }
                        )
                elif msg_type == "rehearsal":
                    if rec.active_task is not None and not rec.active_task.done():
                        await pipeline.barge_in(session_id, turn_id=rec.active_turn_id)
                        rec.active_task.cancel()
                    turn_id = str(msg.get("turn_id") or f"rehearsal-{secrets.token_hex(4)}")
                    delay_ms = int(msg.get("thinking_delay_ms", 550))
                    lang = _normalize_lang(msg.get("lang"))
                    rec.active_task = asyncio.create_task(_run_rehearsal_stream(turn_id, delay_ms, lang))
                elif msg_type == "chat":
                    text = str(msg.get("text") or "").strip()
                    if not text:
                        continue
                    if rec.active_task is not None and not rec.active_task.done():
                        await pipeline.barge_in(session_id, turn_id=rec.active_turn_id)
                        rec.active_task.cancel()
                    turn_id = str(msg.get("turn_id") or f"turn-{secrets.token_hex(4)}")
                    lang = _normalize_lang(msg.get("lang"))
                    turn_role_id = str(msg.get("role_id") or "").strip() or rec.role_id
                    if not state.llm.is_configured:
                        no_key_msg = (
                            "No LLM API Key detected. Open LLM Settings in the top-right corner to enter an OpenAI-compatible key (or point to local Ollama), or click Local Rehearsal to try 9-state motions without a key."
                            if lang == "en"
                            else "未检测到 LLM Key。请在右上角填入 OpenAI 兼容 API Key（或指向本地 Ollama），或点击「本地演练」免 Key 体验 9 态动作。"
                        )
                        await _send(
                            {
                                "kind": "error",
                                "text": no_key_msg,
                                "metadata": {"turn_id": turn_id, "code": "NO_LLM_KEY", "lang": lang},
                            }
                        )
                        continue
                    rec.active_task = asyncio.create_task(_run_turn_stream(turn_id, text, turn_role_id))
        except WebSocketDisconnect:
            if rec.active_turn_id:
                await state.llm.interrupt(rec.active_turn_id)
            if rec.active_task is not None and not rec.active_task.done():
                rec.active_task.cancel()

    # Shared ElevenLabs editorial design tokens (single source of truth) & favicon
    shared_theme_css = resolve_repo_path("docs") / "live-demo" / "theme.css"
    favicon_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        '<rect width="32" height="32" rx="8" fill="#0c0a09"/>'
        '<text x="16" y="21" text-anchor="middle" fill="#f5f5f5" '
        'font-family="Georgia,serif" font-size="16" font-weight="400">T</text>'
        '</svg>'
    )

    @app.get("/shared/theme.css")
    def shared_theme() -> Response:
        if shared_theme_css.is_file():
            return FileResponse(shared_theme_css, media_type="text/css")
        return Response(content="", media_type="text/css")

    @app.get("/favicon.ico")
    def favicon() -> Response:
        return Response(
            content=favicon_svg,
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    # TalkAlive Studio auth, 6 admin modules, device Bearer API, and /admin zero-build routes
    register_studio_routes(app, state)

    # Static assets and zero-build web frontend
    assets_dir = resolve_repo_path("assets")
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    web_dir = resolve_repo_path("web")

    @app.get("/")
    def index_page() -> FileResponse:
        return FileResponse(web_dir / "index.html")

    if web_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(web_dir)), name="web")

    return app


app = create_app()


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="TalkAlive runtime & Studio server")
    parser.add_argument("--host", default=os.environ.get("TALKALIVE_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("TALKALIVE_PORT", "8000")))
    parser.add_argument(
        "--no-auth",
        action="store_true",
        help="Disable Studio login (STRICTLY restricted to loopback hosts 127.0.0.1 / localhost)",
    )
    args = parser.parse_args()

    auth_mode = resolve_auth_mode(os.environ.get("TALKALIVE_ADMIN_AUTH"), no_auth_flag=args.no_auth)
    validate_listen_host_for_auth(auth_mode, args.host)

    os.environ["TALKALIVE_ADMIN_AUTH"] = auth_mode
    os.environ["TALKALIVE_HOST"] = args.host
    os.environ["TALKALIVE_PORT"] = str(args.port)

    uvicorn.run(create_app(load_config()), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
