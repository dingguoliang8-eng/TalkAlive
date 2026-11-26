"""Explicit allowlist Registry[T] with per-turn vs singleton lifecycle management."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class Registration(Generic[T]):
    """Registered provider factory and implementation availability."""

    factory: Callable[[], T]
    implemented: bool = True
    description: str = ""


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
    ) -> None:
        if name in self._entries:
            raise ValueError(f"Provider already registered: {name}")
        self._entries[name] = Registration(
            factory=factory,
            implemented=implemented,
            description=description,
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

    def list_providers(self) -> dict[str, bool]:
        return {name: reg.implemented for name, reg in self._entries.items()}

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

    def summary(self) -> dict[str, dict[str, bool]]:
        return {
            "asr": self.asr.list_providers(),
            "llm": self.llm.list_providers(),
            "tts": self.tts.list_providers(),
            "lipsync": self.lipsync.list_providers(),
            "knowledge": self.knowledge.list_providers(),
            "tools": self.tools.list_providers(),
        }
