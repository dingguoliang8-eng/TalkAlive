from __future__ import annotations

from ..errors import InputError
from ..spec import ProjectSpec, ProviderConfig
from .aliyun_dashscope import AliyunDashScopeProvider
from .base import VideoGenProvider
from .google_gemini import GoogleGeminiProvider
from .google_gflow import GoogleGFlowProvider
from .http_template import HttpTemplateProvider
from .local_import import LocalImportProvider
from .minimax_h3 import MiniMaxH3Provider
from .muse2api import Muse2ApiProvider


def create_provider(
    spec: ProjectSpec,
    *,
    config_override: ProviderConfig | None = None,
) -> VideoGenProvider:
    """Explicit allowlist factory for VideoGenProvider implementations."""
    cfg = config_override if config_override is not None else spec.provider
    if cfg.kind == "local_import":
        return LocalImportProvider(
            character_id=spec.character_id,
            import_dir=cfg.import_dir,
            anchor_image=cfg.anchor_image,
            video_map=cfg.video_map,
            image_map=cfg.image_map,
            states=spec.states,
        )
    if cfg.kind == "http_template":
        return HttpTemplateProvider(
            endpoint_url=cfg.endpoint_url,
            api_key_env=cfg.api_key_env or "AVATAR_PACK_API_KEY",
            image_path=cfg.image_path,
            video_path=cfg.video_path,
            image_model=cfg.image_model,
            video_model=cfg.video_model or "default-video",
            aspect=cfg.aspect,
            duration=cfg.duration,
            headers=cfg.headers,
            extra_payload=cfg.extra_payload,
            timeout_seconds=cfg.timeout_seconds,
        )
    if cfg.kind == "minimax_h3":
        return MiniMaxH3Provider(
            region=cfg.region,
            endpoint_url=cfg.endpoint_url,
            api_key_env=cfg.api_key_env or "MINIMAX_API_KEY",
            video_model=cfg.video_model or "MiniMax-H3",
            resolution=cfg.resolution,
            duration=cfg.duration,
            aspect=cfg.aspect,
            reference_mode=cfg.reference_mode,
            reference_images=cfg.reference_images,
            reference_video=cfg.reference_video,
            reference_audio=cfg.reference_audio,
            prompt_optimizer=cfg.prompt_optimizer,
            headers=cfg.headers,
            extra_payload=cfg.extra_payload,
            poll_interval_seconds=cfg.poll_interval_seconds,
            timeout_seconds=cfg.timeout_seconds,
            anchor_image=cfg.anchor_image or spec.source_photo,
        )
    if cfg.kind == "aliyun_dashscope":
        return AliyunDashScopeProvider(
            region=cfg.region,
            base_url=cfg.base_url,
            workspace_id=cfg.workspace_id,
            api_key_env=cfg.api_key_env or "DASHSCOPE_API_KEY",
            image_model=cfg.image_model or "wan2.7-image-pro",
            video_model=cfg.video_model or "wan2.7-i2v",
            resolution=cfg.resolution,
            duration=cfg.duration,
            width=spec.width,
            height=spec.height,
            prompt_extend=cfg.prompt_extend,
            generate_audio=cfg.generate_audio,
            negative_prompt=cfg.negative_prompt,
            headers=cfg.headers,
            extra_payload=cfg.extra_payload,
            poll_interval_seconds=cfg.poll_interval_seconds,
            timeout_seconds=cfg.timeout_seconds,
        )
    if cfg.kind == "google_gemini":
        return GoogleGeminiProvider(
            backend=cfg.backend,
            base_url=cfg.base_url,
            api_key_env=cfg.api_key_env or "GEMINI_API_KEY",
            vertex_project=cfg.vertex_project,
            vertex_location=cfg.vertex_location,
            image_model=cfg.image_model or "gemini-nano-banana-3",
            video_model=cfg.video_model or "gemini-omni-1.2-flash",
            image_size=cfg.image_size,
            aspect=cfg.aspect,
            resolution=cfg.resolution,
            duration=cfg.duration,
            width=spec.width,
            height=spec.height,
            headers=cfg.headers,
            poll_interval_seconds=cfg.poll_interval_seconds,
            timeout_seconds=cfg.timeout_seconds,
        )
    if cfg.kind == "google_gflow":
        return GoogleGFlowProvider(
            gflow_bin=cfg.gflow_bin,
            gflow_profile=cfg.gflow_profile,
            gflow_project=cfg.gflow_project,
            max_credits=cfg.max_credits,
            image_model=cfg.image_model or "nano2",
            video_model=cfg.video_model or "omni-1.2-flash",
            aspect=cfg.aspect,
            resolution=cfg.resolution,
            duration=cfg.duration,
            width=spec.width,
            height=spec.height,
            timeout_seconds=cfg.timeout_seconds,
        )
    if cfg.kind == "muse2api":
        return Muse2ApiProvider(
            base_url=cfg.base_url,
            api_key_env=cfg.api_key_env or "MUSE2API_API_KEY",
            image_model=cfg.image_model or "muse-image",
            allow_local=cfg.allow_local,
            poll_interval_seconds=cfg.poll_interval_seconds,
            timeout_seconds=cfg.timeout_seconds,
        )
    raise InputError(f"Unsupported provider.kind: {cfg.kind!r}")
