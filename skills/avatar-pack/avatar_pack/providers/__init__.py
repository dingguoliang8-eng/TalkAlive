"""Pluggable VideoGenProvider adapters for TalkAlive avatar-pack."""

from .base import VideoGenProvider
from .http_template import HttpTemplateProvider
from .local_import import LocalImportProvider
from .registry import create_provider

__all__ = [
    "VideoGenProvider",
    "LocalImportProvider",
    "HttpTemplateProvider",
    "create_provider",
]
