"""Admin routes for voice assets and reference-audio cloning."""

from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import JSONResponse

from runtime.admin.routers.deps import (
    VoiceCreateRequest,
    VoiceUpdateRequest,
    _ref_audio_dir,
    _tts_supports_voice_clone,
    check_admin_access,
)
from runtime.admin.security import api_error
from runtime.db.store import VoiceInUseError
from runtime.providers.tts.clone_common import (
    ALLOWED_REF_AUDIO_SUFFIXES,
    DEFAULT_MAX_REF_AUDIO_BYTES,
    TTSProviderError,
    detect_ref_audio_magic,
    safe_ref_audio_file_path,
)

logger = logging.getLogger(__name__)


def register_voices_routes(admin_router: APIRouter, state: Any) -> None:
    @admin_router.get("/voices")
    def admin_list_voices(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        return JSONResponse(
            {
                "voices": state.store.list_voices(),
                "openai_tts_configured": bool(state.config.tts.openai_tts.api_key),
            }
        )

    @admin_router.post("/voices")
    def admin_create_voice(request: Request, body: VoiceCreateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            vc = state.store.create_voice(
                voice_key=body.voice_key,
                display_name=body.display_name,
                provider=body.provider,
                provider_voice=body.provider_voice,
                language=body.language,
                rate=body.rate,
                sample_text=body.sample_text,
                is_enabled=body.is_enabled,
                allowed_providers=set(state.registries.tts.names()),
            )
            return JSONResponse(status_code=201, content={"voice": vc})
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.post("/voices/clone")
    async def admin_clone_voice(
        request: Request,
        display_name: str = Form(...),
        provider: str = Form(...),
        audio: UploadFile = File(...),
        ref_text: str = Form(""),
        language: str = Form("zh"),
        sample_text: str = Form(""),
    ) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err

        clean_name = (display_name or "").strip()
        if not clean_name or len(clean_name) > 64:
            return api_error(400, "VALIDATION_ERROR", "音色名称长度须在 1–64 个字符之间")

        clean_provider = (provider or "").strip()
        if not clean_provider or clean_provider not in state.registries.tts.names() or not state.registries.tts.available(clean_provider):
            return api_error(400, "VOICE_CLONE_UNSUPPORTED", f"TTS 引擎 '{clean_provider or '(empty)'}' 不存在或不支持声音克隆")
        if not _tts_supports_voice_clone(state, clean_provider):
            return api_error(400, "VOICE_CLONE_UNSUPPORTED", f"TTS 引擎 '{clean_provider}' 不支持声音克隆")

        clean_ref_text = (ref_text or "").strip()
        if len(clean_ref_text) > 1000:
            return api_error(400, "VALIDATION_ERROR", "参考文本长度不得超过 1000 个字符")

        clean_lang = (language or "zh").strip()[:16] or "zh"
        clean_sample_text = (sample_text or "").strip()[:500] or "你好，欢迎体验 TalkAlive Studio。"

        raw_filename = audio.filename or ""
        if (
            not raw_filename
            or "\x00" in raw_filename
            or "/" in raw_filename
            or "\\" in raw_filename
            or ".." in raw_filename
            or Path(raw_filename).name != raw_filename
        ):
            return api_error(400, "INVALID_FILENAME", "参考音频文件名非法或包含路径字符")

        ext = Path(raw_filename).suffix.lower()
        if ext not in ALLOWED_REF_AUDIO_SUFFIXES:
            allowed_list = ", ".join(sorted(ALLOWED_REF_AUDIO_SUFFIXES))
            return api_error(400, "INVALID_AUDIO_FORMAT", f"不支持的音频格式 '{ext or '(none)'}'，仅支持：{allowed_list}")

        raw_bytes = await audio.read(DEFAULT_MAX_REF_AUDIO_BYTES + 1)
        if not raw_bytes:
            return api_error(400, "EMPTY_FILE", "参考音频内容不能为空")
        if len(raw_bytes) > DEFAULT_MAX_REF_AUDIO_BYTES:
            return api_error(413, "PAYLOAD_TOO_LARGE", "参考音频大小不得超过 10 MiB")
        if not detect_ref_audio_magic(raw_bytes, ext):
            return api_error(400, "INVALID_AUDIO_CONTENT", "参考音频文件头校验未通过，请上传有效的音频文件")

        ref_dir = _ref_audio_dir(state)
        ref_dir.mkdir(parents=True, exist_ok=True)
        safe_id = uuid.uuid4().hex
        safe_filename = f"{safe_id}{ext}"
        try:
            dest_path = safe_ref_audio_file_path(ref_dir, safe_filename, provider=clean_provider)
        except TTSProviderError as exc:
            return api_error(400, "INVALID_FILENAME", exc.message)

        tmp_path = ref_dir / f".{safe_filename}.tmp"
        try:
            tmp_path.write_bytes(raw_bytes)
            os.replace(tmp_path, dest_path)
        except OSError as exc:
            tmp_path.unlink(missing_ok=True)
            return api_error(500, "STORAGE_ERROR", f"保存参考音频失败：{exc}")

        try:
            vc = state.store.create_voice(
                voice_key=f"clone_{clean_provider}_{safe_id[:12]}",
                display_name=clean_name,
                provider=clean_provider,
                provider_voice=f"clone_{safe_id[:16]}",
                language=clean_lang,
                rate="+0%",
                sample_text=clean_sample_text,
                config={
                    "ref_audio_path": safe_filename,
                    "ref_text": clean_ref_text,
                    "cloned": True,
                },
                is_enabled=True,
            )
        except ValueError as exc:
            dest_path.unlink(missing_ok=True)
            return api_error(400, "VALIDATION_ERROR", str(exc))
        except Exception:
            dest_path.unlink(missing_ok=True)
            raise

        return JSONResponse(status_code=201, content={"voice": vc})

    @admin_router.put("/voices/{voice_id}")
    def admin_update_voice(request: Request, voice_id: str, body: VoiceUpdateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            vc = state.store.update_voice(
                voice_id,
                display_name=body.display_name,
                provider_voice=body.provider_voice,
                language=body.language,
                rate=body.rate,
                sample_text=body.sample_text,
                is_enabled=body.is_enabled,
            )
            return JSONResponse({"voice": vc})
        except KeyError:
            return api_error(404, "NOT_FOUND", "音色不存在")
        except VoiceInUseError as exc:
            return api_error(409, exc.code, str(exc), extra={"roles": exc.roles})
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.delete("/voices/{voice_id}")
    def admin_delete_voice(request: Request, voice_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        existing = state.store.get_voice(voice_id)
        if existing is None:
            return api_error(404, "NOT_FOUND", "音色不存在")
        try:
            state.store.delete_voice(voice_id)
        except KeyError:
            return api_error(404, "NOT_FOUND", "音色不存在")
        except VoiceInUseError as exc:
            return api_error(409, "VOICE_IN_USE", str(exc))
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

        if not existing.get("is_builtin"):
            ref_name = str((existing.get("config") or {}).get("ref_audio_path") or "").strip()
            if ref_name:
                try:
                    target = safe_ref_audio_file_path(_ref_audio_dir(state), ref_name, provider=existing.get("provider") or "tts_clone")
                    if target.is_file():
                        target.unlink(missing_ok=True)
                except (TTSProviderError, OSError):
                    pass
        return JSONResponse({"ok": True})
