"""Pluggable VideoGenProvider adapters for TalkAlive avatar-pack."""

from .aliyun_dashscope import AliyunDashScopeProvider
from .base import VideoGenProvider
from .google_gemini import GoogleGeminiProvider
from .google_gflow import GoogleGFlowProvider
from .http_template import HttpTemplateProvider
from .local_import import LocalImportProvider
from .minimax_h3 import MiniMaxH3Provider
from .registry import create_provider

__all__ = [
    "VideoGenProvider",
    "LocalImportProvider",
    "HttpTemplateProvider",
    "MiniMaxH3Provider",
    "AliyunDashScopeProvider",
    "GoogleGeminiProvider",
    "GoogleGFlowProvider",
    "create_provider",
]
