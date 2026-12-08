from __future__ import annotations

from ..errors import InputError
from ..spec import ProjectSpec
from .base import VideoGenProvider
from .http_template import HttpTemplateProvider
from .local_import import LocalImportProvider
from .minimax_h3 import MiniMaxH3Provider


def create_provider(spec: ProjectSpec) -> VideoGenProvider:
    """Explicit allowlist factory for VideoGenProvider implementations."""
    cfg = spec.provider
    if cfg.kind == "local_import":
        return LocalImportProvider(
            character_id=spec.character_id,
            import_dir=cfg.import_dir,
            anchor_image=cfg.anchor_image,
            video_map=cfg.video_map,
            image_map=cfg.image_map,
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
    raise InputError(f"Unsupported provider.kind: {cfg.kind!r}")
