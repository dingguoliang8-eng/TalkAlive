"""Explicit allowlist Registry[T] with per-turn vs singleton lifecycle management."""

from __future__ import annotations

import logging

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar


logger = logging.getLogger(__name__)
T = TypeVar("T")


@dataclass(frozen=True)
class Registration(Generic[T]):
    """Registered provider factory and implementation availability."""

    factory: Callable[[], T]
    implemented: bool = True
    description: str = ""
    provider_cls: type[Any] | None = None


class Registry(Generic[T]):
    """Explicit allowlist of provider factories; no implicit plugin discovery."""

    def __init__(self) -> None:
        self._entries: dict[str, Registration[T]] = {}

    def register(
        self,
        name: str,
        factory: Callable[[], T],
        *,
        implemented: bool = True,
        description: str = "",
        provider_cls: type[Any] | None = None,
    ) -> None:
        if name in self._entries:
            raise ValueError(f"Provider already registered: {name}")
        self._entries[name] = Registration(
            factory=factory,
            implemented=implemented,
            description=description,
            provider_cls=provider_cls,
        )

    def _get(self, name: str) -> Registration[T]:
        try:
            return self._entries[name]
        except KeyError:
            raise ValueError(f"Unknown provider: {name}") from None

    def available(self, name: str) -> bool:
        return self._get(name).implemented

    def names(self) -> list[str]:
        return list(self._entries.keys())

    def get_provider_cls(self, name: str) -> type[Any] | None:
        return self._get(name).provider_cls

    def list_providers(self) -> dict[str, bool]:
        return {name: reg.implemented for name, reg in self._entries.items()}

    def describe_providers(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for name, reg in self._entries.items():
            cls = reg.provider_cls
            if cls is not None and hasattr(cls, "describe"):
                meta = dict(cls.describe())
                meta["provider_id"] = meta.get("provider_id") or name
                meta["implemented"] = reg.implemented
                if reg.description and not meta.get("description"):
                    meta["description"] = reg.description
                out.append(meta)
            else:
                out.append(
                    {
                        "provider_id": name,
                        "display_name": name,
                        "display_name_en": name,
                        "protocol": "",
                        "mode": "hybrid",
                        "badge": "",
                        "badge_en": "",
                        "description": reg.description,
                        "description_en": reg.description,
                        "implemented": reg.implemented,
                        "non_commercial": False,
                        "requires_api_key": False,
                        "config_schema": [],
                        "presets": [],
                    }
                )
        return out

    def create(self, name: str) -> T:
        reg = self._get(name)
        if not reg.implemented:
            raise NotImplementedError(f"Provider '{name}' is registered as a placeholder and not yet implemented")
        return reg.factory()


@dataclass
class RuntimeRegistries:
    """Holds all 6 module registries and enforces lifecycle conventions.

    - ASR and TTS create fresh per-turn instances to avoid cross-turn stream leakage.
    - LLM, Knowledge, and Tools are cached as app-level singletons.
    - LipSync creates session-scoped backend providers via create().
    """

    asr: Registry[Any] = field(default_factory=Registry)
    llm: Registry[Any] = field(default_factory=Registry)
    tts: Registry[Any] = field(default_factory=Registry)
    lipsync: Registry[Any] = field(default_factory=Registry)
    knowledge: Registry[Any] = field(default_factory=Registry)
    tools: Registry[Any] = field(default_factory=Registry)

    _llm_singletons: dict[str, Any] = field(default_factory=dict, init=False, repr=False)
    _knowledge_singletons: dict[str, Any] = field(default_factory=dict, init=False, repr=False)
    _tools_singletons: dict[str, Any] = field(default_factory=dict, init=False, repr=False)
    _cleanup_tasks: set[asyncio.Task[None]] = field(default_factory=set, init=False, repr=False)

    def create_asr(self, name: str) -> Any:
        return self.asr.create(name)

    def create_tts(self, name: str) -> Any:
        return self.tts.create(name)

    def create_lipsync(self, name: str) -> Any:
        return self.lipsync.create(name)

    def get_llm(self, name: str) -> Any:
        if name not in self._llm_singletons:
            self._llm_singletons[name] = self.llm.create(name)
        return self._llm_singletons[name]

    def get_knowledge(self, name: str) -> Any:
        if name not in self._knowledge_singletons:
            self._knowledge_singletons[name] = self.knowledge.create(name)
        return self._knowledge_singletons[name]

    def get_tools(self, name: str) -> Any:
        if name not in self._tools_singletons:
            self._tools_singletons[name] = self.tools.create(name)
        return self._tools_singletons[name]

    def _schedule_aclose(self, instances: list[Any]) -> None:
        closers = [inst for inst in instances if inst is not None and hasattr(inst, "aclose")]
        if not closers:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _close_all() -> None:
            for inst in closers:
                try:
                    await inst.aclose()
                except Exception as exc:
                    logger.debug("Ignored error during cleanup/optional op: %s", exc)

        task = loop.create_task(_close_all())
        self._cleanup_tasks.add(task)
        task.add_done_callback(self._cleanup_tasks.discard)

    def _pop_singletons(self, pool: dict[str, Any], name: str | None) -> list[Any]:
        if name is None:
            removed = list(pool.values())
            pool.clear()
            return removed
        inst = pool.pop(name, None)
        return [inst] if inst is not None else []

    def invalidate_llm(self, name: str | None = None) -> None:
        self._schedule_aclose(self._pop_singletons(self._llm_singletons, name))

    def invalidate_knowledge(self, name: str | None = None) -> None:
        self._schedule_aclose(self._pop_singletons(self._knowledge_singletons, name))

    def invalidate_tools(self, name: str | None = None) -> None:
        self._schedule_aclose(self._pop_singletons(self._tools_singletons, name))

    async def ainvalidate_llm(self, name: str | None = None) -> None:
        for inst in self._pop_singletons(self._llm_singletons, name):
            if hasattr(inst, "aclose"):
                try:
                    await inst.aclose()
                except Exception as exc:
                    logger.debug("Ignored error during cleanup/optional op: %s", exc)

    async def ainvalidate_knowledge(self, name: str | None = None) -> None:
        for inst in self._pop_singletons(self._knowledge_singletons, name):
            if hasattr(inst, "aclose"):
                try:
                    await inst.aclose()
                except Exception as exc:
                    logger.debug("Ignored error during cleanup/optional op: %s", exc)

    async def ainvalidate_tools(self, name: str | None = None) -> None:
        for inst in self._pop_singletons(self._tools_singletons, name):
            if hasattr(inst, "aclose"):
                try:
                    await inst.aclose()
                except Exception as exc:
                    logger.debug("Ignored error during cleanup/optional op: %s", exc)

    def summary(self) -> dict[str, dict[str, bool]]:
        return {
            "asr": self.asr.list_providers(),
            "llm": self.llm.list_providers(),
            "tts": self.tts.list_providers(),
            "lipsync": self.lipsync.list_providers(),
            "knowledge": self.knowledge.list_providers(),
            "tools": self.tools.list_providers(),
        }

    def schemas(self) -> dict[str, list[dict[str, Any]]]:
        return {
            "asr": self.asr.describe_providers(),
            "llm": self.llm.describe_providers(),
            "tts": self.tts.describe_providers(),
            "lipsync": self.lipsync.describe_providers(),
            "knowledge": self.knowledge.describe_providers(),
            "tools": self.tools.describe_providers(),
        }
