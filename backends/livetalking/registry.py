###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Minimal plugin registry for GPU avatar and streamout plugins
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
###############################################################################

from typing import Any, Dict, Type

from utils.logger import logger

_REGISTRY: Dict[str, Dict[str, Type]] = {
    "tts": {},
    "avatar": {},
    "streamout": {},
}


def register(category: str, name: str):
    """Register a plugin class into the worker registry."""

    def decorator(cls):
        if category not in _REGISTRY:
            _REGISTRY[category] = {}
        _REGISTRY[category][name] = cls
        logger.info("Registered %s/%s: %s", category, name, cls.__name__)
        return cls

    return decorator


def create(category: str, name: str, **kwargs) -> Any:
    """Create a registered plugin instance by category and name."""
    if category not in _REGISTRY or name not in _REGISTRY[category]:
        available = list(_REGISTRY.get(category, {}).keys())
        raise ValueError(
            f"Plugin '{name}' not found in category '{category}'. Available: {available}"
        )
    cls = _REGISTRY[category][name]
    return cls(**kwargs)


def list_plugins(category: str | None = None) -> Dict[str, list]:
    """List registered plugins."""
    if category:
        return {category: list(_REGISTRY.get(category, {}).keys())}
    return {cat: list(plugins.keys()) for cat, plugins in _REGISTRY.items()}
