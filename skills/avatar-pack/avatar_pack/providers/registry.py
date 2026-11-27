from __future__ import annotations

from ..errors import InputError
from ..spec import ProjectSpec
from .base import VideoGenProvider
from .http_template import HttpTemplateProvider
from .local_import import LocalImportProvider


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
            api_key_env=cfg.api_key_env,
            image_path=cfg.image_path,
            video_path=cfg.video_path,
            image_model=cfg.image_model,
            video_model=cfg.video_model,
            aspect=cfg.aspect,
            duration=cfg.duration,
            headers=cfg.headers,
            extra_payload=cfg.extra_payload,
            timeout_seconds=cfg.timeout_seconds,
        )
    raise InputError(f"Unsupported provider.kind: {cfg.kind!r}")
