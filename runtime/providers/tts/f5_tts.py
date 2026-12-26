"""F5-TTS zero-weight remote/local HTTP voice-cloning TTS provider."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from runtime.contracts import AudioChunk, PCMFormat
from runtime.providers.base import (
    ConfigField,
    coerce_bool,
    coerce_float,
    parse_csv_or_list,
)
from runtime.providers.tts.base import BaseTTSProvider
from runtime.providers.tts.clone_common import (
    DEFAULT_MAX_REF_AUDIO_BYTES,
    iter_pcm_chunks,
    load_ref_audio_payload,
    normalize_audio_to_pcm16le,
    pcm16le_to_mp3,
    post_tts_request,
    resolve_api_key,
    validate_endpoint_url,
    validate_speed,
)


class F5TTSProvider(BaseTTSProvider):
    """Calls a configurable remote/local F5-TTS HTTP endpoint (zero weights in repo).

    Emits 16 kHz mono PCM16LE 20 ms AudioChunks via `synthesize()` and optional MP3 bytes
    via `synthesize_mp3()`.
    """

    provider_name = "f5_tts"
    provider_id = "f5_tts"
    display_name = "F5-TTS (声音克隆 HTTP)"
    display_name_en = "F5-TTS (Voice Clone HTTP)"
    protocol = "f5-tts-http"
    mode = "hybrid"
    badge = "零权重克隆"
    badge_en = "Zero-weight Clone"
    description = "接入本地或远程 F5-TTS 推理服务，支持参考音频克隆音色。"
    description_en = "Connect local or remote F5-TTS HTTP endpoint for zero-shot voice cloning."
    supports_voice_clone = True
    config_schema = (
        ConfigField(key="base_url", label="服务 Base URL", label_en="Base URL", field_type="url", default="", required=True, placeholder="http://127.0.0.1:9880"),
        ConfigField(key="model", label="模型名称", label_en="Model", field_type="text", default="F5-TTS"),
        ConfigField(key="speaker", label="默认说话人", label_en="Speaker", field_type="text", default=""),
        ConfigField(key="endpoint_path", label="接口路径", label_en="Endpoint Path", field_type="text", default="/v1/tts"),
        ConfigField(key="allow_private_hosts", label="允许私网/本地地址", label_en="Allow Private/Loopback", field_type="boolean", default=False),
    )

    def __init__(
        self,
        *,
        base_url: str = "",
        api_key: str = "",
        api_key_env: str = "",
        model: str = "F5-TTS",
        ref_audio_path: str = "",
        ref_audio_root: str = "",
        ref_text: str = "",
        speaker: str = "",
        speed: float = 1.0,
        timeout_s: float = 30.0,
        allowed_hosts: list[str] | None = None,
        allow_private_hosts: bool = False,
        max_ref_audio_bytes: int = DEFAULT_MAX_REF_AUDIO_BYTES,
        endpoint_path: str = "/v1/tts",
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
        self.timeout_s = timeout_s
        self.allowed_hosts = list(allowed_hosts or [])
        self.allow_private_hosts = allow_private_hosts
        self.max_ref_audio_bytes = max_ref_audio_bytes
        self.endpoint_path = endpoint_path if endpoint_path.startswith("/") else f"/{endpoint_path}"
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
    ) -> F5TTSProvider:
        p = params or {}
        return cls(
            base_url=str(p.get("base_url") or ""),
            api_key=api_key,
            api_key_env=api_key_env,
            model=str(p.get("model") or "F5-TTS"),
            ref_audio_path=str(p.get("ref_audio_path") or ""),
            ref_audio_root=str(p.get("ref_audio_root") or ""),
            ref_text=str(p.get("ref_text") or ""),
            speaker=str(p.get("speaker") or ""),
            speed=coerce_float(p.get("speed"), 1.0),
            endpoint_path=str(p.get("endpoint_path") or "/v1/tts"),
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
        payload: dict[str, object] = {
            "model": self.model,
            "text": clean,
            "speed": speed,
            "response_format": "pcm",
            "sample_rate": self.format.sample_rate,
            **ref_payload,
        }
        if selected_voice:
            payload["speaker"] = selected_voice
        if ref_text:
            payload["ref_text"] = ref_text
        raw_audio, content_type = await post_tts_request(
            url=f"{validated_url}{self.endpoint_path}",
            headers=headers,
            payload=payload,
            timeout_s=self.timeout_s,
            api_key=secret,
            provider=self.provider_name,
            transport=self.transport,
        )
        return await normalize_audio_to_pcm16le(
            raw_audio,
            content_type=content_type,
            target_format=self.format,
            provider=self.provider_name,
        )

    async def synthesize_mp3(self, text: str, voice: str | None = None) -> bytes:
        pcm_bytes = await self._fetch_pcm(text, voice or "")
        return await pcm16le_to_mp3(pcm_bytes, fmt=self.format, provider=self.provider_name)

    async def synthesize(self, text: str, voice: str = "") -> AsyncIterator[AudioChunk]:
        pcm_bytes = await self._fetch_pcm(text, voice)
        for chunk in iter_pcm_chunks(pcm_bytes, self.format, frame_ms=20):
            yield chunk
