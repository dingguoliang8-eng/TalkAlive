"""Bootstrap explicit provider registries for all 6 TalkAlive slots."""

from __future__ import annotations

from runtime.config import TalkAliveConfig, resolve_repo_path
from runtime.providers.asr.dashscope_paraformer_ws import DashScopeParaformerWSProvider
from runtime.providers.asr.doubao_stream_asr import DoubaoStreamASRProvider
from runtime.providers.asr.funasr_server import FunASRServerProvider
from runtime.providers.asr.off import OffASRProvider
from runtime.providers.asr.openai_whisper import OpenAIWhisperASR
from runtime.providers.asr.sensevoice_local import SenseVoiceLocalASR
from runtime.providers.knowledge.local_docs import LocalDocsKnowledge
from runtime.providers.knowledge.off import OffKnowledgeProvider
from runtime.providers.knowledge.ragflow import RAGFlowKnowledgeProvider
from runtime.providers.lipsync.livetalking import LiveTalkingLipSyncProvider
from runtime.providers.lipsync.mock import MockLipSyncProvider
from runtime.providers.llm.anthropic_messages import AnthropicMessagesLLM
from runtime.providers.llm.dify import DifyLLMProvider
from runtime.providers.llm.openai_compat import OpenAICompatLLM
from runtime.providers.tools.base import BuiltinToolProvider, OffToolProvider, ToolRegistry
from runtime.providers.tools.builtins import register_builtin_tools
from runtime.providers.tts.dashscope_cosyvoice_ws import DashScopeCosyVoiceWSProvider
from runtime.providers.tts.doubao_stream_tts import DoubaoStreamTTSProvider
from runtime.providers.tts.edge_tts import EdgeTTSProvider
from runtime.providers.tts.f5_tts import F5TTSProvider
from runtime.providers.tts.kokoro_local import KokoroLocalTTSProvider
from runtime.providers.tts.minimax_http_tts import MiniMaxHTTPTTSProvider
from runtime.providers.tts.off import OffTTSProvider
from runtime.providers.tts.openai_tts import OpenAITTSProvider
from runtime.providers.tts.qwen3_tts import Qwen3TTSProvider
from runtime.registry import RuntimeRegistries


def build_registries(config: TalkAliveConfig) -> RuntimeRegistries:
    """Register all built-in providers using explicit allowlists."""
    regs = RuntimeRegistries()

    # 1. ASR (per-turn create)
    regs.asr.register(
        "off",
        lambda: OffASRProvider(),
        description="Disabled (text-only chat)",
        provider_cls=OffASRProvider,
    )
    regs.asr.register(
        "openai_whisper",
        lambda: OpenAIWhisperASR(
            base_url=config.asr.openai_whisper.base_url,
            api_key=config.asr.openai_whisper.api_key,
            model=config.asr.openai_whisper.model,
            language=config.asr.openai_whisper.language,
        ),
        description="OpenAI-compatible HTTP Whisper transcription",
        provider_cls=OpenAIWhisperASR,
    )
    regs.asr.register(
        "sensevoice_local",
        lambda: SenseVoiceLocalASR(
            url=config.asr.sensevoice_local.url,
            lang=config.asr.sensevoice_local.lang,
        ),
        description="Local SenseVoice HTTP ASR endpoint (auto zh/en)",
        provider_cls=SenseVoiceLocalASR,
    )
    regs.asr.register(
        "doubao_stream_asr",
        lambda: DoubaoStreamASRProvider(),
        description="Volcengine Doubao streaming ASR V3 over WebSocket",
        provider_cls=DoubaoStreamASRProvider,
    )
    regs.asr.register(
        "dashscope_paraformer_ws",
        lambda: DashScopeParaformerWSProvider(),
        description="Alibaba DashScope Paraformer real-time WebSocket ASR",
        provider_cls=DashScopeParaformerWSProvider,
    )
    regs.asr.register(
        "funasr_server",
        lambda: FunASRServerProvider(),
        description="Self-hosted FunASR WebSocket Server (verify_ssl=True default)",
        provider_cls=FunASRServerProvider,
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
            max_tokens=config.llm.openai_compat.max_tokens,
            thinking_mode=config.llm.openai_compat.thinking_mode,
            thinking_dialect=config.llm.openai_compat.thinking_dialect,
            thinking_effort=config.llm.openai_compat.thinking_effort,
        ),
        description="OpenAI-compatible streaming chat (OpenAI / DeepSeek / Qwen / Ollama / vLLM)",
        provider_cls=OpenAICompatLLM,
    )
    regs.llm.register(
        "anthropic_messages",
        lambda: AnthropicMessagesLLM(),
        description="Native Anthropic Messages SSE API with thinking_budget_tokens",
        provider_cls=AnthropicMessagesLLM,
    )
    regs.llm.register(
        "dify",
        lambda: DifyLLMProvider(),
        description="Dify chat-messages / workflows/run / completion-messages SSE",
        provider_cls=DifyLLMProvider,
    )

    # 3. TTS (per-turn create)
    regs.tts.register(
        "off",
        lambda: OffTTSProvider(),
        description="Silent subtitle-only mode",
        provider_cls=OffTTSProvider,
    )
    regs.tts.register(
        "edge_tts",
        lambda: EdgeTTSProvider(
            default_voice=config.tts.edge_tts.voice,
            rate=config.tts.edge_tts.rate,
        ),
        description="Zero-key Edge-TTS default voice",
        provider_cls=EdgeTTSProvider,
    )
    regs.tts.register(
        "kokoro_local",
        lambda: KokoroLocalTTSProvider(
            model_dir=config.tts.kokoro_local.model_dir,
            default_voice=config.tts.kokoro_local.voice,
            speed=config.tts.kokoro_local.speed,
            num_threads=config.tts.kokoro_local.num_threads,
        ),
        description="Local CPU Kokoro-82M via sherpa-onnx (0 VRAM, offline)",
        provider_cls=KokoroLocalTTSProvider,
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
        provider_cls=OpenAITTSProvider,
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
        provider_cls=F5TTSProvider,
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
            pcm_sample_rate=config.tts.qwen3_tts.pcm_sample_rate,
        ),
        description="Qwen3-TTS remote/local HTTP voice-cloning plugin (zero weights in repo)",
        provider_cls=Qwen3TTSProvider,
    )
    regs.tts.register(
        "doubao_stream_tts",
        lambda: DoubaoStreamTTSProvider(),
        description="Volcengine Doubao bidirectional streaming TTS V3 WebSocket",
        provider_cls=DoubaoStreamTTSProvider,
    )
    regs.tts.register(
        "dashscope_cosyvoice_ws",
        lambda: DashScopeCosyVoiceWSProvider(),
        description="Alibaba DashScope CosyVoice duplex WebSocket TTS",
        provider_cls=DashScopeCosyVoiceWSProvider,
    )
    regs.tts.register(
        "minimax_http_tts",
        lambda: MiniMaxHTTPTTSProvider(),
        description="MiniMax HTTP SSE hex-PCM streaming TTS v2",
        provider_cls=MiniMaxHTTPTTSProvider,
    )

    # 4. LipSync
    regs.lipsync.register(
        "mock",
        lambda: MockLipSyncProvider(),
        description="CPU-only 9-state mock mode",
        provider_cls=MockLipSyncProvider,
    )
    regs.lipsync.register(
        "livetalking",
        lambda: LiveTalkingLipSyncProvider(
            base_url=config.lipsync.livetalking.base_url,
            backend=config.lipsync.backend,
            pcm_v1_enabled=config.lipsync.livetalking.pcm_v1_enabled,
        ),
        description="LiveTalking GPU worker adapter (musetalk-1.5 / quicktalk / wav2lip-256 / wav2lip-384)",
        provider_cls=LiveTalkingLipSyncProvider,
    )

    # 5. Knowledge (app singleton)
    regs.knowledge.register(
        "off",
        lambda: OffKnowledgeProvider(),
        description="Disabled knowledge slot",
        provider_cls=OffKnowledgeProvider,
    )
    regs.knowledge.register(
        "local_docs",
        lambda: LocalDocsKnowledge(
            resolve_repo_path(config.knowledge.local_docs.docs_dir),
            top_k=config.knowledge.local_docs.top_k,
        ),
        description="Lightweight local Markdown/JSON retriever",
        provider_cls=LocalDocsKnowledge,
    )
    regs.knowledge.register(
        "ragflow",
        lambda: RAGFlowKnowledgeProvider(
            base_url=config.knowledge.ragflow.base_url,
            api_key=config.knowledge.ragflow.api_key,
            dataset_ids=config.knowledge.ragflow.dataset_ids,
            similarity_threshold=config.knowledge.ragflow.similarity_threshold,
            top_k=config.knowledge.ragflow.top_k,
            timeout_s=config.knowledge.ragflow.timeout_s,
        ),
        description="RAGFlow HTTP API retriever (local Docker or self-hosted)",
        provider_cls=RAGFlowKnowledgeProvider,
    )

    # 6. Tools (app singleton)
    regs.tools.register(
        "off",
        lambda: OffToolProvider(),
        description="Disabled tool calling",
        provider_cls=OffToolProvider,
    )
    regs.tools.register(
        "default",
        lambda: BuiltinToolProvider(
            register_builtin_tools(
                ToolRegistry(enabled=config.tools.enabled),
                time_enabled=config.tools.builtins.get_current_time.enabled,
                default_timezone=config.tools.builtins.get_current_time.timezone,
                webhook_enabled=config.tools.builtins.http_webhook.enabled,
                allowed_hosts=config.tools.builtins.http_webhook.allowed_hosts,
                webhook_timeout_s=config.tools.builtins.http_webhook.timeout_s,
                web_search_enabled=config.tools.builtins.web_search.enabled,
                web_search_provider=config.tools.builtins.web_search.provider,
                searxng_url=config.tools.builtins.web_search.searxng_url,
                web_search_timeout_s=config.tools.builtins.web_search.timeout_s,
                weather_enabled=config.tools.builtins.get_weather.enabled,
                weather_provider=config.tools.builtins.get_weather.provider,
                weather_api_host=config.tools.builtins.get_weather.api_host,
                weather_timeout_s=config.tools.builtins.get_weather.timeout_s,
                news_enabled=config.tools.builtins.get_news.enabled,
                news_rss_url=config.tools.builtins.get_news.rss_url,
                news_timeout_s=config.tools.builtins.get_news.timeout_s,
            )
        ),
        description="Built-in time, web_search, get_weather, get_news, and optional http_webhook tools",
        provider_cls=BuiltinToolProvider,
    )

    return regs
