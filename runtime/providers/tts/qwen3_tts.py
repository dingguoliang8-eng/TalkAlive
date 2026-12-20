"""Qwen3-TTS zero-weight remote/local HTTP voice-cloning TTS provider."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable

import httpx

from runtime.contracts import AudioChunk, PCMFormat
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


class Qwen3TTSProvider:
    """Calls a configurable remote/local Qwen3-TTS HTTP endpoint (zero weights in repo).

    Emits 16 kHz mono PCM16LE 20 ms AudioChunks via `synthesize()` and optional MP3 bytes
    via `synthesize_mp3()`.
    """

    provider_name = "qwen3_tts"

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
        self.transport = transport
        self.resolve_host = resolve_host
        self.format = PCMFormat(sample_rate=16000, channels=1, sample_width=2)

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

        selected_voice = voice or self.speaker
        payload: dict[str, object] = {
            "model": self.model,
            "input": clean,
            "voice": selected_voice,
            "speaker": selected_voice,
            "speed": speed,
            "language": self.language,
            "ref_text": self.ref_text,
            "response_format": "pcm",
            **ref_payload,
        }
        if self.instruct:
            payload["instruct"] = self.instruct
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
