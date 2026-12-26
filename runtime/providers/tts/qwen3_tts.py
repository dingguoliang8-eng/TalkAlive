"""Qwen3-TTS zero-weight remote/local HTTP voice-cloning TTS provider."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from runtime.contracts import AudioChunk, PCMFormat
from runtime.providers.base import (
    ConfigField,
    coerce_bool,
    coerce_float,
    coerce_int,
    parse_csv_or_list,
)
from runtime.providers.tts.base import BaseTTSProvider
from runtime.providers.tts.clone_common import (
    DEFAULT_MAX_REF_AUDIO_BYTES,
    iter_pcm_chunks,
    load_ref_audio_payload,
    normalize_audio_to_pcm16le,
    pcm16le_to_mp3,
    post_tts_request_with_headers,
    resolve_api_key,
    validate_endpoint_url,
    validate_speed,
)


class Qwen3TTSProvider(BaseTTSProvider):
    """Calls a configurable remote/local Qwen3-TTS HTTP endpoint (zero weights in repo).

    Emits 16 kHz mono PCM16LE 20 ms AudioChunks via `synthesize()` and optional MP3 bytes
    via `synthesize_mp3()`.
    """

    provider_name = "qwen3_tts"
    provider_id = "qwen3_tts"
    display_name = "Qwen3-TTS (声音克隆 HTTP)"
    display_name_en = "Qwen3-TTS (Voice Clone HTTP)"
    protocol = "qwen3-tts-http"
    mode = "hybrid"
    badge = "零权重克隆"
    badge_en = "Zero-weight Clone"
    description = "接入本地或远程 Qwen3-TTS 推理服务，支持指令控韵与参考音色克隆。"
    description_en = "Connect local or remote Qwen3-TTS HTTP endpoint with instruct control and cloning."
    supports_voice_clone = True
    config_schema = (
        ConfigField(key="base_url", label="服务 Base URL", label_en="Base URL", field_type="url", default="", required=True, placeholder="http://127.0.0.1:9881"),
        ConfigField(key="model", label="模型名称", label_en="Model", field_type="text", default="qwen3-tts"),
        ConfigField(key="speaker", label="默认说话人", label_en="Speaker", field_type="text", default=""),
        ConfigField(key="language", label="语言", label_en="Language", field_type="text", default="auto"),
        ConfigField(key="endpoint_path", label="接口路径", label_en="Endpoint Path", field_type="text", default="/v1/audio/speech"),
        ConfigField(key="pcm_sample_rate", label="裸 PCM 采样率", label_en="Raw PCM Sample Rate", field_type="integer", default=24000, min_value=8000, max_value=192000),
        ConfigField(key="allow_private_hosts", label="允许私网/本地地址", label_en="Allow Private/Loopback", field_type="boolean", default=False),
    )

    def __init__(
        self,
        *,
        base_url: str = "",
        api_key: str = "",
        api_key_env: str = "",
        model: str = "qwen3-tts",
        ref_audio_path: str = "",
        ref_audio_root: str = "",
        ref_text: str = "",
        speaker: str = "",
        speed: float = 1.0,
        language: str = "auto",
        instruct: str = "",
        timeout_s: float = 30.0,
        allowed_hosts: list[str] | None = None,
        allow_private_hosts: bool = False,
        max_ref_audio_bytes: int = DEFAULT_MAX_REF_AUDIO_BYTES,
        endpoint_path: str = "/v1/audio/speech",
        pcm_sample_rate: int = 24000,
        transport: httpx.AsyncBaseTransport | None = None,
        resolve_host: Callable[[str], list[str]] | None = None,
    ) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.api_key_env = api_key_env
        self.model = model
        self.ref_audio_path = ref_audio_path
        self.ref_audio_root = ref_audio_root
        self.ref_text = ref_text
        self.speaker = speaker
        self.speed = speed
        self.language = language
        self.instruct = instruct
        self.timeout_s = timeout_s
        self.allowed_hosts = list(allowed_hosts or [])
        self.allow_private_hosts = allow_private_hosts
        self.max_ref_audio_bytes = max_ref_audio_bytes
        self.endpoint_path = endpoint_path if endpoint_path.startswith("/") else f"/{endpoint_path}"
        self.pcm_sample_rate = int(pcm_sample_rate) if 8000 <= int(pcm_sample_rate) <= 192000 else 24000
        self.transport = transport
        self.resolve_host = resolve_host
        self.format = PCMFormat(sample_rate=16000, channels=1, sample_width=2)

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> Qwen3TTSProvider:
        p = params or {}
        return cls(
            base_url=str(p.get("base_url") or ""),
            api_key=api_key,
            api_key_env=api_key_env,
            model=str(p.get("model") or "qwen3-tts"),
            ref_audio_path=str(p.get("ref_audio_path") or ""),
            ref_audio_root=str(p.get("ref_audio_root") or ""),
            ref_text=str(p.get("ref_text") or ""),
            speaker=str(p.get("speaker") or ""),
            speed=coerce_float(p.get("speed"), 1.0),
            language=str(p.get("language") or "auto"),
            instruct=str(p.get("instruct") or ""),
            endpoint_path=str(p.get("endpoint_path") or "/v1/audio/speech"),
            pcm_sample_rate=coerce_int(p.get("pcm_sample_rate"), 24000),
            allow_private_hosts=coerce_bool(p.get("allow_private_hosts"), False),
            allowed_hosts=parse_csv_or_list(p.get("allowed_hosts")),
            timeout_s=coerce_float(p.get("timeout_s"), 30.0),
        )

    async def _fetch_pcm(self, text: str, voice: str = "") -> bytes:
        clean = text.strip()
        if not clean:
            return b""
        validated_url = validate_endpoint_url(
            self.base_url,
            provider=self.provider_name,
            allowed_hosts=self.allowed_hosts,
            allow_private_hosts=self.allow_private_hosts,
            resolve_host=self.resolve_host,
        )
        speed = validate_speed(self.speed, provider=self.provider_name)
        ref_payload = load_ref_audio_payload(
            ref_audio_path=self.ref_audio_path,
            ref_audio_root=self.ref_audio_root,
            max_ref_audio_bytes=self.max_ref_audio_bytes,
            provider=self.provider_name,
        )
        secret = resolve_api_key(api_key=self.api_key, api_key_env=self.api_key_env)
        headers = {"Content-Type": "application/json"}
        if secret:
            headers["Authorization"] = f"Bearer {secret}"

        selected_voice = (voice or self.speaker or "").strip()
        ref_text = str(self.ref_text or "").strip()
        language = str(self.language or "").strip()
        instruct = str(self.instruct or "").strip()
        payload: dict[str, object] = {
            "model": self.model,
            "input": clean,
            "speed": speed,
            "response_format": "wav",
            **ref_payload,
        }
        if selected_voice:
            payload["voice"] = selected_voice
            payload["speaker"] = selected_voice
        if language:
            payload["language"] = language
        if ref_text:
            payload["ref_text"] = ref_text
        if instruct:
            payload["instruct"] = instruct
        raw_audio, content_type, resp_headers = await post_tts_request_with_headers(
            url=f"{validated_url}{self.endpoint_path}",
            headers=headers,
            payload=payload,
            timeout_s=self.timeout_s,
            api_key=secret,
            provider=self.provider_name,
            max_retries=1,
            transport=self.transport,
        )
        return await normalize_audio_to_pcm16le(
            raw_audio,
            content_type=content_type,
            target_format=self.format,
            provider=self.provider_name,
            headers=resp_headers,
            pcm_sample_rate=self.pcm_sample_rate,
        )

    async def synthesize_mp3(self, text: str, voice: str | None = None) -> bytes:
        pcm_bytes = await self._fetch_pcm(text, voice or "")
        return await pcm16le_to_mp3(pcm_bytes, fmt=self.format, provider=self.provider_name)

    async def synthesize(self, text: str, voice: str = "") -> AsyncIterator[AudioChunk]:
        pcm_bytes = await self._fetch_pcm(text, voice)
        for chunk in iter_pcm_chunks(pcm_bytes, self.format, frame_ms=20):
            yield chunk
