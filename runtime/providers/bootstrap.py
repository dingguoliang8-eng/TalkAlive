"""Bootstrap explicit provider registries for all 6 TalkAlive slots."""

from __future__ import annotations

from runtime.config import TalkAliveConfig, resolve_repo_path
from runtime.providers.asr.off import OffASRProvider
from runtime.providers.asr.openai_whisper import OpenAIWhisperASR
from runtime.providers.asr.sensevoice_local import SenseVoiceLocalASR
from runtime.providers.knowledge.local_docs import LocalDocsKnowledge
from runtime.providers.knowledge.off import OffKnowledgeProvider
from runtime.providers.lipsync.livetalking import LiveTalkingLipSyncProvider
from runtime.providers.lipsync.mock import MockLipSyncProvider
from runtime.providers.llm.openai_compat import OpenAICompatLLM
from runtime.providers.tools.base import ToolRegistry
from runtime.providers.tools.builtins import register_builtin_tools
from runtime.providers.tts.edge_tts import EdgeTTSProvider
from runtime.providers.tts.f5_tts import F5TTSProvider
from runtime.providers.tts.off import OffTTSProvider
from runtime.providers.tts.openai_tts import OpenAITTSProvider
from runtime.providers.tts.qwen3_tts import Qwen3TTSProvider
from runtime.registry import RuntimeRegistries


def build_registries(config: TalkAliveConfig) -> RuntimeRegistries:
    """Register all built-in providers using explicit allowlists."""
    regs = RuntimeRegistries()

    # 1. ASR (per-turn create)
    regs.asr.register("off", lambda: OffASRProvider(), description="Disabled (text-only chat)")
    regs.asr.register(
        "openai_whisper",
        lambda: OpenAIWhisperASR(
            base_url=config.asr.openai_whisper.base_url,
            api_key=config.asr.openai_whisper.api_key,
            model=config.asr.openai_whisper.model,
            language=config.asr.openai_whisper.language,
        ),
        description="OpenAI-compatible HTTP Whisper transcription",
    )
    regs.asr.register(
        "sensevoice_local",
        lambda: SenseVoiceLocalASR(
            url=config.asr.sensevoice_local.url,
            lang=config.asr.sensevoice_local.lang,
        ),
        description="Local SenseVoice HTTP ASR endpoint (auto zh/en)",
    )

    # 2. LLM (app singleton)
    regs.llm.register(
        "openai_compat",
        lambda: OpenAICompatLLM(
            base_url=config.llm.openai_compat.base_url,
            api_key=config.llm.openai_compat.api_key,
            model=config.llm.openai_compat.model,
            temperature=config.llm.openai_compat.temperature,
            timeout_s=config.llm.openai_compat.timeout_s,
        ),
        description="OpenAI-compatible streaming chat (OpenAI / DeepSeek / Qwen / Ollama / vLLM)",
    )

    # 3. TTS (per-turn create + explicit unimplemented extension slots)
    regs.tts.register("off", lambda: OffTTSProvider(), description="Silent subtitle-only mode")
    regs.tts.register(
        "edge_tts",
        lambda: EdgeTTSProvider(
            default_voice=config.tts.edge_tts.voice,
            rate=config.tts.edge_tts.rate,
        ),
        description="Zero-key Edge-TTS default voice",
    )
    regs.tts.register(
        "openai_tts",
        lambda: OpenAITTSProvider(
            base_url=config.tts.openai_tts.base_url,
            api_key=config.tts.openai_tts.api_key,
            model=config.tts.openai_tts.model,
            default_voice=config.tts.openai_tts.voice,
        ),
        description="OpenAI-compatible /audio/speech PCM stream",
    )
    regs.tts.register(
        "f5_tts",
        lambda: F5TTSProvider(
            base_url=config.tts.f5_tts.base_url,
            api_key_env=config.tts.f5_tts.api_key_env,
            model=config.tts.f5_tts.model,
            ref_audio_path=config.tts.f5_tts.ref_audio_path,
            ref_audio_root=config.tts.f5_tts.ref_audio_root,
            ref_text=config.tts.f5_tts.ref_text,
            speaker=config.tts.f5_tts.speaker,
            speed=config.tts.f5_tts.speed,
            timeout_s=config.tts.f5_tts.timeout_s,
            allowed_hosts=config.tts.f5_tts.allowed_hosts,
            allow_private_hosts=config.tts.f5_tts.allow_private_hosts,
            max_ref_audio_bytes=config.tts.f5_tts.max_ref_audio_bytes,
            endpoint_path=config.tts.f5_tts.endpoint_path,
        ),
        description="F5-TTS remote/local HTTP voice-cloning plugin (zero weights in repo)",
    )
    regs.tts.register(
        "qwen3_tts",
        lambda: Qwen3TTSProvider(
            base_url=config.tts.qwen3_tts.base_url,
            api_key_env=config.tts.qwen3_tts.api_key_env,
            model=config.tts.qwen3_tts.model,
            ref_audio_path=config.tts.qwen3_tts.ref_audio_path,
            ref_audio_root=config.tts.qwen3_tts.ref_audio_root,
            ref_text=config.tts.qwen3_tts.ref_text,
            speaker=config.tts.qwen3_tts.speaker,
            speed=config.tts.qwen3_tts.speed,
            language=config.tts.qwen3_tts.language,
            instruct=config.tts.qwen3_tts.instruct,
            timeout_s=config.tts.qwen3_tts.timeout_s,
            allowed_hosts=config.tts.qwen3_tts.allowed_hosts,
            allow_private_hosts=config.tts.qwen3_tts.allow_private_hosts,
            max_ref_audio_bytes=config.tts.qwen3_tts.max_ref_audio_bytes,
            endpoint_path=config.tts.qwen3_tts.endpoint_path,
        ),
        description="Qwen3-TTS remote/local HTTP voice-cloning plugin (zero weights in repo)",
    )

    # 4. LipSync
    regs.lipsync.register("mock", lambda: MockLipSyncProvider(), description="CPU-only 9-state mock mode")
    regs.lipsync.register(
        "livetalking",
        lambda: LiveTalkingLipSyncProvider(
            base_url=config.lipsync.livetalking.base_url,
            backend=config.lipsync.backend,
            pcm_v1_enabled=config.lipsync.livetalking.pcm_v1_enabled,
        ),
        description="LiveTalking GPU worker adapter (musetalk-1.5 / quicktalk / wav2lip-256 / wav2lip-384)",
    )

    # 5. Knowledge (app singleton)
    regs.knowledge.register("off", lambda: OffKnowledgeProvider(), description="Disabled knowledge slot")
    regs.knowledge.register(
        "local_docs",
        lambda: LocalDocsKnowledge(resolve_repo_path(config.knowledge.local_docs.docs_dir)),
        description="Lightweight local Markdown/JSON retriever",
    )

    # 6. Tools (app singleton)
    regs.tools.register("off", lambda: ToolRegistry(enabled=False), description="Disabled tool calling")
    regs.tools.register(
        "default",
        lambda: register_builtin_tools(
            ToolRegistry(enabled=config.tools.enabled),
            time_enabled=config.tools.builtins.get_current_time.enabled,
            default_timezone=config.tools.builtins.get_current_time.timezone,
            webhook_enabled=config.tools.builtins.http_webhook.enabled,
            allowed_hosts=config.tools.builtins.http_webhook.allowed_hosts,
            webhook_timeout_s=config.tools.builtins.http_webhook.timeout_s,
        ),
        description="Built-in get_current_time and optional http_webhook tools",
    )

    return regs
