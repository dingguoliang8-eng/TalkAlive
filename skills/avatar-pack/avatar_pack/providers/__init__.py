"""Pluggable VideoGenProvider adapters for TalkAlive avatar-pack."""

from .base import VideoGenProvider
from .http_template import HttpTemplateProvider
from .local_import import LocalImportProvider
from .minimax_h3 import MiniMaxH3Provider
from .registry import create_provider

__all__ = [
    "VideoGenProvider",
    "LocalImportProvider",
    "HttpTemplateProvider",
    "MiniMaxH3Provider",
    "create_provider",
]
