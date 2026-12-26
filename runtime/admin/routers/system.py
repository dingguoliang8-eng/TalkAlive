"""System status, worker health, settings, providers catalog, session governance, and static admin UI routes."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from fastapi import (
    APIRouter,
    Request,
    Response,
)
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from runtime.admin.avatar_import import ALLOWED_AVATAR_MEDIA_EXTS
from runtime.admin.backgrounds import resolve_safe_background_path
from runtime.admin.routers.deps import (
    _set_admin_token_cookie,
    _tts_supports_voice_clone,
    check_admin_access,
)
from runtime.admin.security import (
    api_error,
    constant_time_equals,
    extract_admin_token,
)
from runtime.db.store import validate_safe_filename
from runtime.gpu_detect import (
    detect_local_accelerator,
    detect_nvidia_gpu,
    license_notice_for_backend,
    probe_worker_health,
)

logger = logging.getLogger(__name__)


def register_system_routes(admin_router: APIRouter, state: Any) -> None:
    @admin_router.get("/status")
    def admin_status(request: Request) -> Response:
        if state.auth_mode == "none":
            return JSONResponse({"auth_mode": "none", "authorized": True})
        supplied, from_query = extract_admin_token(request.headers, request.cookies, request.query_params)
        authorized = constant_time_equals(supplied, state.admin_token)
        resp = JSONResponse({"auth_mode": "token", "authorized": authorized})
        if authorized and from_query:
            _set_admin_token_cookie(
                resp,
                request,
                supplied,
                cookie_secure=state.config.admin.cookie_secure,
            )
        return resp

    @admin_router.get("/workers/health")
    async def admin_workers_health(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        await state.reap_idle_sessions()
        local_gpu = detect_nvidia_gpu(timeout_s=2.0)
        accelerator = detect_local_accelerator(timeout_s=2.0, nvidia_info=local_gpu)
        worker_url = state.config.lipsync.livetalking.base_url
        worker_info = (
            probe_worker_health(worker_url, timeout_s=1.5)
            if state.config.lipsync.backend != "mock"
            else {
                "reachable": False,
                "url": worker_url,
                "status_code": 0,
                "model": "",
                "active_sessions": 0,
                "license_notice": None,
                "error": "running in mock mode",
            }
        )
        return JSONResponse(
            {
                "backend": state.config.lipsync.backend,
                "runtime_mode": state.runtime_mode,
                "active_sessions": len(state.sessions),
                "license_notice": license_notice_for_backend(state.config.lipsync.backend),
                "local_gpu": accelerator,
                "accelerator": accelerator,
                "worker": worker_info,
            }
        )

    # ── Settings (non-sensitive persisted; API key memory-only) ──────

    @admin_router.get("/settings")
    def admin_get_settings(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        saved = state.store.list_settings()
        return JSONResponse(
            {
                "settings": saved,
                "runtime": {
                    "llm_base_url": state.llm.base_url,
                    "llm_model": state.llm.model,
                    "has_llm_key": state.llm.is_configured,
                    "tts_provider": state.config.active_tts_provider,
                    "lipsync_backend": state.config.lipsync.backend,
                    "default_avatar": state.config.server.default_avatar,
                    "auth_mode": state.auth_mode,
                    "api_key_persistence": "memory_only",
                },
            }
        )

    @admin_router.put("/settings")
    async def admin_put_settings(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            body = await request.json()
        except ValueError:
            return api_error(422, "INVALID_JSON", "请求体必须是有效的 JSON")
        if not isinstance(body, dict):
            return api_error(422, "INVALID_JSON", "请求体必须是对象")

        # Update in-memory LLM API key only (D2 red line: NEVER persisted to SQLite/disk; do not overwrite other slots)
        api_key_updated = False
        if "api_key" in body and body["api_key"] is not None:
            key_val = str(body["api_key"]).strip()
            state.llm.configure(api_key=key_val)
            api_key_updated = True

        allowed_persistent_keys = {
            "runtime.llm_base_url",
            "runtime.llm_model",
            "runtime.tts_provider",
            "runtime.default_avatar",
            "ui.lang",
        }
        persisted_keys: list[str] = []
        for k, v in body.items():
            if k == "api_key":
                continue
            if k not in allowed_persistent_keys:
                continue
            try:
                state.store.set_setting(k, v, is_secret=False)
                persisted_keys.append(k)
            except ValueError as exc:
                return api_error(422, "SECRET_FORBIDDEN", str(exc))

            if k == "runtime.llm_base_url" and v:
                state.llm.configure(base_url=str(v).strip())
            elif k == "runtime.llm_model" and v:
                state.llm.configure(model=str(v).strip())
            elif k == "runtime.tts_provider" and v:
                prov = str(v).strip()
                if not state.registries.tts.available(prov):
                    return api_error(422, "VALIDATION_ERROR", f"TTS provider '{prov}' is not available")
                state.config.tts.provider = prov
                state.config.tts.enabled = prov != "off"
            elif k == "runtime.default_avatar" and v:
                state.config.server.default_avatar = str(v).strip()

        return JSONResponse(
            {
                "ok": True,
                "persisted_keys": persisted_keys,
                "api_key_updated": api_key_updated,
                "api_key_persisted": False,
                "has_llm_key": state.llm.is_configured,
            }
        )

    # ── Plugin Providers (ASR / TTS / LLM / LipSync) ─────────────────

    _tts_voice_presets: dict[str, list[dict[str, str]]] = {
        "edge_tts": [
            {"id": "zh-CN-XiaoxiaoNeural", "label": "晓晓（女声·温柔自然·默认）"},
            {"id": "zh-CN-XiaoyiNeural", "label": "晓伊（女声·活泼亲切）"},
            {"id": "zh-CN-YunxiNeural", "label": "云希（男声·阳光叙述）"},
            {"id": "zh-CN-YunjianNeural", "label": "云健（男声·沉稳解说）"},
            {"id": "en-US-AriaNeural", "label": "Aria (Female · Natural EN)"},
            {"id": "en-US-GuyNeural", "label": "Guy (Male · Warm EN)"},
        ],
        "kokoro_local": [
            {"id": "zf_001", "label": "zf_001（中文女声·默认）"},
            {"id": "zf_002", "label": "zf_002（中文女声·柔和）"},
            {"id": "zf_003", "label": "zf_003（中文女声·清晰）"},
            {"id": "zm_009", "label": "zm_009（中文男声·稳重）"},
            {"id": "zm_010", "label": "zm_010（中文男声·自然）"},
            {"id": "af_maple", "label": "af_maple (EN Female)"},
            {"id": "af_sol", "label": "af_sol (EN Female)"},
            {"id": "bf_vale", "label": "bf_vale (EN UK Female)"},
        ],
        "openai_tts": [
            {"id": "alloy", "label": "alloy（中性均衡）"},
            {"id": "nova", "label": "nova（清亮女声）"},
            {"id": "shimmer", "label": "shimmer（柔和女声）"},
            {"id": "echo", "label": "echo（沉稳男声）"},
            {"id": "onyx", "label": "onyx（低沉男声）"},
        ],
    }
    _llm_presets: list[dict[str, str]] = [
        {"id": "openai", "label": "OpenAI", "mode": "cloud", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
        {"id": "deepseek", "label": "DeepSeek", "mode": "cloud", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"},
        {"id": "dashscope", "label": "通义千问 (DashScope)", "mode": "cloud", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
        {"id": "openrouter", "label": "OpenRouter", "mode": "cloud", "base_url": "https://openrouter.ai/api/v1", "model": "openai/gpt-4o-mini"},
        {"id": "ollama", "label": "Ollama (本地)", "mode": "local", "base_url": "http://127.0.0.1:11434/v1", "model": "qwen3.5:4b"},
        {"id": "vllm", "label": "vLLM (本地/内网)", "mode": "local", "base_url": "http://127.0.0.1:8000/v1", "model": "Qwen/Qwen2.5-7B-Instruct"},
    ]

    def _build_providers_catalog() -> dict[str, Any]:
        cfg = state.config
        reg = state.registries.summary()
        active_asr = cfg.active_asr_provider
        active_tts = cfg.active_tts_provider
        active_lipsync = cfg.lipsync.backend
        enable_quicktalk = os.environ.get("ENABLE_QUICKTALK", "").strip() == "1"
        return {
            "asr": {
                "active": active_asr,
                "items": [
                    {
                        "id": "off",
                        "name": "关闭语音识别",
                        "mode": "off",
                        "badge": "纯文字",
                        "implemented": bool(reg["asr"].get("off", True)),
                        "active": active_asr == "off",
                        "description": "默认零依赖模式，仅使用文字对话或本地演练。",
                        "config": {},
                    },
                    {
                        "id": "sensevoice_local",
                        "name": "SenseVoice Local",
                        "mode": "local",
                        "badge": "本地推理",
                        "implemented": bool(reg["asr"].get("sensevoice_local", False)),
                        "active": active_asr == "sensevoice_local",
                        "description": "接入本地 SenseVoice HTTP 服务，支持中英文低延迟识别。",
                        "config": {"url": cfg.asr.sensevoice_local.url, "lang": cfg.asr.sensevoice_local.lang},
                    },
                    {
                        "id": "openai_whisper",
                        "name": "OpenAI Whisper 兼容",
                        "mode": "cloud",
                        "badge": "云端/兼容 API",
                        "implemented": bool(reg["asr"].get("openai_whisper", False)),
                        "active": active_asr == "openai_whisper",
                        "description": "兼容 OpenAI /audio/transcriptions 的语音识别服务。",
                        "config": {
                            "base_url": cfg.asr.openai_whisper.base_url,
                            "model": cfg.asr.openai_whisper.model,
                            "language": cfg.asr.openai_whisper.language,
                            "has_api_key": bool(cfg.asr.openai_whisper.api_key),
                        },
                    },
                ],
            },
            "tts": {
                "active": active_tts,
                "items": [
                    {
                        "id": "edge_tts",
                        "name": "Edge TTS",
                        "mode": "cloud",
                        "badge": "免费免 Key",
                        "implemented": bool(reg["tts"].get("edge_tts", False)),
                        "active": active_tts == "edge_tts",
                        "supports_voice_clone": _tts_supports_voice_clone(state, "edge_tts"),
                        "description": "零成本微软神经语音，默认中文晓晓，支持英文切换。",
                        "voices": _tts_voice_presets["edge_tts"],
                        "config": {"voice": cfg.tts.edge_tts.voice, "rate": cfg.tts.edge_tts.rate},
                    },
                    {
                        "id": "kokoro_local",
                        "name": "Kokoro-82M (本地 CPU)",
                        "mode": "local",
                        "badge": "轻量离线",
                        "implemented": bool(reg["tts"].get("kokoro_local", False)),
                        "active": active_tts == "kokoro_local",
                        "supports_voice_clone": _tts_supports_voice_clone(state, "kokoro_local"),
                        "description": "基于 sherpa-onnx 纯 CPU 本地合成中英文，约 140 MB 权重、0 显存、零联网。",
                        "voices": _tts_voice_presets["kokoro_local"],
                        "config": {
                            "model_dir": cfg.tts.kokoro_local.model_dir,
                            "voice": cfg.tts.kokoro_local.voice,
                            "speed": cfg.tts.kokoro_local.speed,
                            "num_threads": cfg.tts.kokoro_local.num_threads,
                        },
                    },
                    {
                        "id": "openai_tts",
                        "name": "OpenAI TTS 兼容",
                        "mode": "cloud",
                        "badge": "云端/兼容 API",
                        "implemented": bool(reg["tts"].get("openai_tts", False)),
                        "active": active_tts == "openai_tts",
                        "supports_voice_clone": _tts_supports_voice_clone(state, "openai_tts"),
                        "description": "兼容 OpenAI /audio/speech 接口的云端或自建 TTS 服务。",
                        "voices": _tts_voice_presets["openai_tts"],
                        "config": {
                            "base_url": cfg.tts.openai_tts.base_url,
                            "model": cfg.tts.openai_tts.model,
                            "voice": cfg.tts.openai_tts.voice,
                            "has_api_key": bool(cfg.tts.openai_tts.api_key),
                        },
                    },
                    {
                        "id": "f5_tts",
                        "name": "F5-TTS 语音克隆",
                        "mode": "local",
                        "badge": "本地/自建 HTTP",
                        "implemented": bool(reg["tts"].get("f5_tts", False)),
                        "active": active_tts == "f5_tts",
                        "supports_voice_clone": _tts_supports_voice_clone(state, "f5_tts"),
                        "description": "通过受控 HTTP 白名单接入本地/私有 F5-TTS 声音克隆服务。",
                        "voices": [],
                        "config": {
                            "base_url": cfg.tts.f5_tts.base_url,
                            "model": cfg.tts.f5_tts.model,
                            "speaker": cfg.tts.f5_tts.speaker,
                            "endpoint_path": cfg.tts.f5_tts.endpoint_path,
                        },
                    },
                    {
                        "id": "qwen3_tts",
                        "name": "Qwen3-TTS 语音克隆",
                        "mode": "local",
                        "badge": "本地/自建 HTTP",
                        "implemented": bool(reg["tts"].get("qwen3_tts", False)),
                        "active": active_tts == "qwen3_tts",
                        "supports_voice_clone": _tts_supports_voice_clone(state, "qwen3_tts"),
                        "description": "通过受控 HTTP 白名单接入本地/私有 Qwen3-TTS 多语种合成服务。",
                        "voices": [],
                        "config": {
                            "base_url": cfg.tts.qwen3_tts.base_url,
                            "model": cfg.tts.qwen3_tts.model,
                            "speaker": cfg.tts.qwen3_tts.speaker,
                            "endpoint_path": cfg.tts.qwen3_tts.endpoint_path,
                        },
                    },
                    {
                        "id": "off",
                        "name": "静音字幕模式",
                        "mode": "off",
                        "badge": "静音",
                        "implemented": bool(reg["tts"].get("off", True)),
                        "active": active_tts == "off",
                        "supports_voice_clone": _tts_supports_voice_clone(state, "off"),
                        "description": "关闭语音合成，仅流式输出净化字幕与动作状态。",
                        "voices": [],
                        "config": {},
                    },
                ],
            },
            "llm": {
                "active": cfg.llm.provider,
                "presets": _llm_presets,
                "items": [
                    {
                        "id": "openai_compat",
                        "name": "OpenAI 兼容协议 (通用)",
                        "mode": "hybrid",
                        "badge": "本地 + 云端通用",
                        "implemented": bool(reg["llm"].get("openai_compat", False)),
                        "active": cfg.llm.provider == "openai_compat",
                        "description": "兼容 OpenAI、DeepSeek、通义千问、OpenRouter、本地 Ollama 与 vLLM。",
                        "config": {
                            "base_url": state.llm.base_url,
                            "model": state.llm.model,
                            "temperature": cfg.llm.openai_compat.temperature,
                            "system_prompt": cfg.llm.openai_compat.system_prompt,
                            "has_api_key": state.llm.is_configured,
                        },
                    }
                ],
            },
            "lipsync": {
                "active": active_lipsync,
                "worker_url": cfg.lipsync.livetalking.base_url,
                "enable_quicktalk": enable_quicktalk,
                "items": [
                    {"id": "mock", "name": "CPU Mock 渲染器", "mode": "cpu", "badge": "零显卡推荐", "implemented": True, "active": active_lipsync == "mock", "description": "无需 GPU，播放 9 态无缝动作视频并实时同步情绪状态机。", "non_commercial": False, "gated": False},
                    {"id": "musetalk-1.5", "name": "MuseTalk 1.5", "mode": "local", "badge": "GPU 推荐 · 可商用", "implemented": bool(reg["lipsync"].get("livetalking", False)), "active": active_lipsync == "musetalk-1.5", "description": "通过 LiveTalking Worker 提供高质量实时口型推流。", "non_commercial": False, "gated": False},
                    {"id": "quicktalk", "name": "QuickTalk", "mode": "local", "badge": "非商用研究", "implemented": bool(reg["lipsync"].get("livetalking", False)), "active": active_lipsync == "quicktalk", "description": "极低显存快速口型驱动，须设置 ENABLE_QUICKTALK=1。", "non_commercial": True, "gated": not enable_quicktalk},
                    {"id": "wav2lip-256", "name": "Wav2Lip 256", "mode": "local", "badge": "非商用研究 (LRS2)", "implemented": bool(reg["lipsync"].get("livetalking", False)), "active": active_lipsync == "wav2lip-256", "description": "经典轻量口型模型，受 LRS2 许可限制仅限非商用。", "non_commercial": True, "gated": False},
                    {"id": "wav2lip-384", "name": "Wav2Lip 384", "mode": "local", "badge": "非商用研究 (LRS2)", "implemented": bool(reg["lipsync"].get("livetalking", False)), "active": active_lipsync == "wav2lip-384", "description": "高清版 Wav2Lip，受 LRS2 许可限制仅限非商用。", "non_commercial": True, "gated": False},
                ],
            },
            "knowledge": {
                "active": cfg.active_knowledge_provider,
                "items": [
                    {
                        "id": "local_docs",
                        "name": "内置本地知识库 (BM25)",
                        "mode": "local",
                        "badge": "零依赖",
                        "implemented": bool(reg["knowledge"].get("local_docs", True)),
                        "active": cfg.active_knowledge_provider == "local_docs",
                        "description": "直接使用 TalkAlive 内置 Markdown / JSON 文档检索，零外部依赖。",
                        "config": {"docs_dir": cfg.knowledge.local_docs.docs_dir, "top_k": cfg.knowledge.local_docs.top_k},
                    },
                    {
                        "id": "ragflow",
                        "name": "RAGFlow (Docker / 自建)",
                        "mode": "local",
                        "badge": "企业级 RAG",
                        "implemented": bool(reg["knowledge"].get("ragflow", False)),
                        "active": cfg.active_knowledge_provider == "ragflow",
                        "description": "接入本地 Docker 或自建 RAGFlow，支持文档深度解析与向量+关键词混合召回。",
                        "config": {
                            "base_url": cfg.knowledge.ragflow.base_url,
                            "dataset_ids": cfg.knowledge.ragflow.dataset_ids,
                            "similarity_threshold": cfg.knowledge.ragflow.similarity_threshold,
                            "top_k": cfg.knowledge.ragflow.top_k,
                            "has_api_key": bool(cfg.knowledge.ragflow.api_key),
                        },
                    },
                    {
                        "id": "off",
                        "name": "关闭知识库",
                        "mode": "off",
                        "badge": "已关闭",
                        "implemented": bool(reg["knowledge"].get("off", True)),
                        "active": cfg.active_knowledge_provider == "off",
                        "description": "不进行外部知识库召回。",
                        "config": {},
                    },
                ],
            },
        }

    @admin_router.get("/providers")
    def admin_get_providers(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        return JSONResponse(_build_providers_catalog())

    @admin_router.post("/providers/{slot}/activate", deprecated=True)
    async def admin_activate_provider(slot: str, request: Request) -> Response:
        """Deprecated legacy endpoint; prefer /api/v1/admin/model-configs."""
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            body = await request.json()
        except ValueError:
            return api_error(422, "INVALID_JSON", "请求体必须是有效的 JSON")
        if not isinstance(body, dict):
            return api_error(422, "INVALID_JSON", "请求体必须是对象")

        from runtime.providers.base import validate_http_url

        for url_key in ("base_url", "url"):
            raw_u = body.get(url_key)
            if raw_u is not None and str(raw_u).strip():
                try:
                    validate_http_url(str(raw_u).strip())
                except ValueError as exc:
                    return api_error(422, "VALIDATION_ERROR", str(exc))

        slot_key = slot.strip().lower()
        provider = str(body.get("provider") or "").strip()
        if not provider:
            return api_error(422, "VALIDATION_ERROR", "provider 不能为空")
        cfg = state.config

        if slot_key == "asr":
            if provider not in state.registries.asr.names() or not state.registries.asr.available(provider):
                return api_error(422, "VALIDATION_ERROR", f"Unknown or unavailable ASR provider: {provider}")
            cfg.asr.provider = provider
            cfg.asr.enabled = provider != "off"
            if provider == "sensevoice_local":
                if body.get("url") is not None:
                    cfg.asr.sensevoice_local.url = str(body["url"]).strip()
                if body.get("language") is not None:
                    cfg.asr.sensevoice_local.lang = str(body["language"]).strip()
            elif provider == "openai_whisper":
                if body.get("base_url") is not None:
                    cfg.asr.openai_whisper.base_url = str(body["base_url"]).strip()
                if body.get("model") is not None:
                    cfg.asr.openai_whisper.model = str(body["model"]).strip()
                if body.get("language") is not None:
                    cfg.asr.openai_whisper.language = str(body["language"]).strip()
                if body.get("api_key"):
                    cfg.asr.openai_whisper.api_key = str(body["api_key"]).strip()

        elif slot_key == "tts":
            if provider not in state.registries.tts.names() or not state.registries.tts.available(provider):
                return api_error(422, "VALIDATION_ERROR", f"Unknown or unavailable TTS provider: {provider}")
            cfg.tts.provider = provider
            cfg.tts.enabled = provider != "off"
            if provider == "edge_tts" and body.get("voice"):
                cfg.tts.edge_tts.voice = str(body["voice"]).strip()
            elif provider == "openai_tts":
                if body.get("base_url") is not None:
                    cfg.tts.openai_tts.base_url = str(body["base_url"]).strip()
                if body.get("voice"):
                    cfg.tts.openai_tts.voice = str(body["voice"]).strip()
                if body.get("api_key"):
                    cfg.tts.openai_tts.api_key = str(body["api_key"]).strip()
            elif provider == "f5_tts":
                if body.get("base_url") is not None:
                    cfg.tts.f5_tts.base_url = str(body["base_url"]).strip()
                if body.get("speaker") is not None:
                    cfg.tts.f5_tts.speaker = str(body["speaker"]).strip()
                if body.get("endpoint_path"):
                    cfg.tts.f5_tts.endpoint_path = str(body["endpoint_path"]).strip()
            elif provider == "qwen3_tts":
                if body.get("base_url") is not None:
                    cfg.tts.qwen3_tts.base_url = str(body["base_url"]).strip()
                if body.get("speaker") is not None:
                    cfg.tts.qwen3_tts.speaker = str(body["speaker"]).strip()
                if body.get("endpoint_path"):
                    cfg.tts.qwen3_tts.endpoint_path = str(body["endpoint_path"]).strip()

        elif slot_key == "llm":
            if provider not in state.registries.llm.names() or not state.registries.llm.available(provider):
                return api_error(422, "VALIDATION_ERROR", f"Unknown or unavailable LLM provider: {provider}")
            cfg.llm.provider = provider
            state.llm.configure(
                base_url=str(body["base_url"]).strip() if body.get("base_url") is not None else None,
                api_key=str(body["api_key"]) if body.get("api_key") else None,
                model=str(body["model"]).strip() if body.get("model") is not None else None,
            )
            if body.get("temperature") is not None:
                try:
                    cfg.llm.openai_compat.temperature = max(0.0, min(2.0, float(body["temperature"])))
                except (TypeError, ValueError):
                    pass
            if body.get("system_prompt") is not None and str(body["system_prompt"]).strip():
                cfg.llm.openai_compat.system_prompt = str(body["system_prompt"]).strip()

        elif slot_key == "lipsync":
            if provider not in {"mock", "musetalk-1.5", "quicktalk", "wav2lip-256", "wav2lip-384"}:
                return api_error(422, "VALIDATION_ERROR", f"Unknown lipsync backend: {provider}")
            if provider == "quicktalk" and os.environ.get("ENABLE_QUICKTALK", "").strip() != "1":
                return api_error(403, "FORBIDDEN", "quicktalk 已锁定（仅限非商用研究），请设置 ENABLE_QUICKTALK=1。")
            cfg.lipsync.backend = provider
            if body.get("base_url") and str(body["base_url"]).strip():
                cfg.lipsync.livetalking.base_url = str(body["base_url"]).strip()
        elif slot_key == "knowledge":
            if provider not in state.registries.knowledge.names() or not state.registries.knowledge.available(provider):
                return api_error(422, "VALIDATION_ERROR", f"Unknown or unavailable knowledge provider: {provider}")
            if provider in {"local_docs", "ragflow"}:
                other_pid = "ragflow" if provider == "local_docs" else "local_docs"
                conflict = next(
                    (
                        r
                        for r in state.store.list_model_configs(slot="knowledge")
                        if r.get("is_enabled") and r.get("provider_id") == other_pid
                    ),
                    None,
                )
                if conflict is not None:
                    active_label = "本地知识库" if other_pid == "local_docs" else "RAGFlow"
                    target_label = "RAGFlow" if other_pid == "local_docs" else "本地知识库"
                    return api_error(
                        409,
                        "KNOWLEDGE_MUTEX",
                        f"已开启{active_label}（{conflict['name']}），不允许同时开启{target_label}，请先关闭已开启的知识库配置。",
                    )
            cfg.knowledge.provider = provider
            cfg.knowledge.enabled = provider != "off"
            if provider == "ragflow":
                if body.get("base_url") is not None:
                    cfg.knowledge.ragflow.base_url = str(body["base_url"]).strip().rstrip("/")
                if body.get("api_key"):
                    cfg.knowledge.ragflow.api_key = str(body["api_key"]).strip()
                if "dataset_ids" in body and body["dataset_ids"] is not None:
                    raw_ds = body["dataset_ids"]
                    if isinstance(raw_ds, str):
                        cfg.knowledge.ragflow.dataset_ids = [x.strip() for x in raw_ds.split(",") if x.strip()]
                    elif isinstance(raw_ds, list):
                        cfg.knowledge.ragflow.dataset_ids = [str(x).strip() for x in raw_ds if str(x).strip()]
                if body.get("similarity_threshold") is not None:
                    try:
                        cfg.knowledge.ragflow.similarity_threshold = max(0.0, min(1.0, float(body["similarity_threshold"])))
                    except (TypeError, ValueError):
                        pass
                if body.get("top_k") is not None:
                    try:
                        cfg.knowledge.ragflow.top_k = max(1, min(20, int(body["top_k"])))
                    except (TypeError, ValueError):
                        pass
            # Refresh live singleton using public registry API
            state.registries.invalidate_knowledge(provider)
            state.knowledge = state.registries.get_knowledge(provider)
        else:
            return api_error(422, "VALIDATION_ERROR", f"Unsupported slot: {slot}")

        return JSONResponse(
            {"ok": True, "slot": slot_key, "provider": provider, "catalog": _build_providers_catalog()},
            headers={"Deprecation": "true"},
        )

    @admin_router.post("/knowledge/ragflow/test")
    async def admin_test_ragflow(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            body = await request.json()
        except ValueError:
            body = {}
        from runtime.providers.base import validate_http_url
        from runtime.providers.knowledge.ragflow import RAGFlowKnowledgeProvider

        raw_url = str(body.get("base_url") or state.config.knowledge.ragflow.base_url or "http://127.0.0.1:9380").strip()
        try:
            base_url = validate_http_url(raw_url)
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))
        api_key = str(body.get("api_key") or state.config.knowledge.ragflow.api_key or "").strip()
        probe = RAGFlowKnowledgeProvider(base_url=base_url, api_key=api_key, timeout_s=6.0)
        try:
            datasets = await probe.alist_datasets(page_size=50)
            return JSONResponse({"ok": True, "base_url": base_url, "datasets": datasets})
        except Exception as exc:
            return api_error(502, "RAGFLOW_UNREACHABLE", f"无法连接 RAGFlow ({base_url})：{exc}")


    # ── Online Sessions Governance (used by #devices) ────────────────

    @admin_router.get("/sessions")
    async def admin_list_sessions(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        payload = await state.list_sessions_summary()
        return JSONResponse(payload)

    @admin_router.delete("/sessions/{session_id}")
    async def admin_close_session(request: Request, session_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        closed = await state.close_session(session_id)
        if not closed:
            return api_error(404, "NOT_FOUND", "会话不存在或已关闭")
        return JSONResponse({"ok": True, "session_id": session_id})

    @admin_router.post("/sessions/cleanup")
    async def admin_cleanup_sessions(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        payload = await state.cleanup_sessions()
        return JSONResponse(payload)


def register_admin_static_routes(app: Any, state: Any, admin_web_dir: Path) -> None:
    @app.get("/data/avatars/{avatar_slug}/{filename}")
    def serve_imported_avatar_media(avatar_slug: str, filename: str) -> Response:
        if "/" in avatar_slug or "\\" in avatar_slug or ".." in avatar_slug:
            return api_error(422, "INVALID_PATH", "非法路径")
        try:
            safe_name = validate_safe_filename(filename, allowed_exts=ALLOWED_AVATAR_MEDIA_EXTS)
        except ValueError:
            return api_error(422, "INVALID_PATH", "非法文件名")
        avatars_root = (state.data_root / "avatars").resolve()
        file_path = (avatars_root / avatar_slug / safe_name).resolve()
        if avatars_root not in file_path.parents or not file_path.is_file():
            return api_error(404, "NOT_FOUND", "文件不存在")
        return FileResponse(file_path)

    @app.get("/data/avatars/{avatar_slug}/showcase/{filename}")
    def serve_imported_avatar_showcase_media(avatar_slug: str, filename: str) -> Response:
        if "/" in avatar_slug or "\\" in avatar_slug or ".." in avatar_slug or "\x00" in avatar_slug:
            return api_error(422, "INVALID_PATH", "非法路径")
        try:
            safe_name = validate_safe_filename(filename, allowed_exts={".mp4"})
        except ValueError:
            return api_error(422, "INVALID_PATH", "非法文件名")
        avatars_root = (state.data_root / "avatars").resolve()
        showcase_root = (avatars_root / avatar_slug / "showcase").resolve()
        file_path = (showcase_root / safe_name).resolve()
        if avatars_root not in file_path.parents or file_path.parent != showcase_root or not file_path.is_file():
            return api_error(404, "NOT_FOUND", "文件不存在")
        return FileResponse(file_path)

    @app.get("/data/backgrounds/{filename}")
    def serve_background_media(filename: str) -> Response:
        target = resolve_safe_background_path((state.data_root / "backgrounds").resolve(), filename)
        if target is None:
            return api_error(404, "NOT_FOUND", "背景图不存在")
        return FileResponse(
            target,
            headers={"X-Content-Type-Options": "nosniff"},
        )

    # ── Zero-build Admin HTML Routes (mounted BEFORE catch-all `/`) ──

    @app.get("/admin")
    @app.get("/admin/")
    def admin_index(request: Request) -> Response:
        if state.auth_mode == "token":
            supplied, from_query = extract_admin_token(request.headers, request.cookies, request.query_params)
            if from_query and constant_time_equals(supplied, state.admin_token):
                resp = RedirectResponse(url="/admin", status_code=302)
                _set_admin_token_cookie(
                    resp,
                    request,
                    supplied,
                    cookie_secure=state.config.admin.cookie_secure,
                )
                return resp
        return FileResponse(admin_web_dir / "index.html")

    @app.get("/admin/static/{asset_name:path}")
    def admin_static(asset_name: str) -> Response:
        if not asset_name or "\\" in asset_name or "\x00" in asset_name or asset_name.startswith("/"):
            return api_error(404, "NOT_FOUND", "资源不存在")
        rel_parts = Path(asset_name).parts
        if not rel_parts or any(part in ("", ".", "..") or part.startswith("/") for part in rel_parts):
            return api_error(404, "NOT_FOUND", "资源不存在")
        admin_root = admin_web_dir.resolve()
        try:
            target = (admin_root / asset_name).resolve()
            target.relative_to(admin_root)
        except (ValueError, OSError):
            return api_error(404, "NOT_FOUND", "资源不存在")
        if target == admin_root or not target.is_file():
            return api_error(404, "NOT_FOUND", "资源不存在")
        return FileResponse(target)

