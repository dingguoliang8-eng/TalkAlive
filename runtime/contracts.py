"""Domain contracts for the TalkAlive runtime."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass(frozen=True)
class PCMFormat:
    """Raw uncompressed PCM16LE audio format (no WAV header)."""

    sample_rate: int = 16000
    channels: int = 1
    sample_width: int = 2

    def __post_init__(self) -> None:
        if self.sample_rate <= 0:
            raise ValueError(f"Invalid sample_rate: {self.sample_rate}")
        if self.channels <= 0:
            raise ValueError(f"Invalid channels: {self.channels}")
        if self.sample_width <= 0:
            raise ValueError(f"Invalid sample_width: {self.sample_width}")

    @property
    def frame_size(self) -> int:
        """Bytes per single multi-channel sample frame."""
        return self.channels * self.sample_width

    @property
    def bytes_per_second(self) -> int:
        return self.sample_rate * self.frame_size

    def samples_for_ms(self, duration_ms: int) -> int:
        return (self.sample_rate * duration_ms) // 1000

    def frame_bytes(self, duration_ms: int = 20) -> int:
        return self.samples_for_ms(duration_ms) * self.frame_size


@dataclass(frozen=True)
class AudioChunk:
    """Validated chunk of raw PCM audio frames."""

    data: bytes
    format: PCMFormat = field(default_factory=PCMFormat)
    seq: int = 0
    final: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.data, (bytes, bytearray)):
            raise TypeError("AudioChunk.data must be bytes")
        if len(self.data) % self.format.frame_size != 0:
            raise ValueError(
                f"AudioChunk byte length {len(self.data)} is not aligned to "
                f"whole sample frame size {self.format.frame_size}"
            )

    @property
    def sample_count(self) -> int:
        return len(self.data) // self.format.frame_size

    @property
    def duration_ms(self) -> float:
        return (self.sample_count * 1000.0) / self.format.sample_rate


@dataclass(frozen=True)
class Transcript:
    """Speech recognition output."""

    text: str
    is_final: bool = True
    language: str | None = None
    confidence: float | None = None


@dataclass(frozen=True)
class KnowledgeHit:
    """Retrieved document chunk from a KnowledgeProvider."""

    source: str
    title: str
    content: str
    score: float


@dataclass(frozen=True)
class ToolSchema:
    """JSON-schema definition of an executable tool."""

    name: str
    description: str
    parameters: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}, "required": []}
    )

    def to_openai_tool(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass(frozen=True)
class ToolCall:
    """Model-requested invocation of a registered tool."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolResult:
    """Structured result returned by ToolRegistry.execute()."""

    tool_call_id: str
    name: str
    content: str
    ok: bool = True
    duration_ms: float = 0.0


LLMEventKind = Literal["delta", "reasoning", "tool_call", "completed", "error"]


@dataclass(frozen=True)
class LLMEvent:
    """Single streaming event emitted by an LLMProvider."""

    kind: LLMEventKind
    text: str = ""
    tool_call: ToolCall | None = None
    error: str | None = None
    usage: dict[str, int] | None = None


AgentEventKind = Literal[
    "delta",
    "avatar.emotion",
    "tool.start",
    "tool.end",
    "completed",
    "error",
]


@dataclass(frozen=True)
class AgentRequest:
    """Normalized turn input for the conversation pipeline."""

    session_id: str
    turn_id: str
    text: str
    input_mode: Literal["text", "audio"] = "text"
    deadline: float | None = None
    emotion_profile: Any | None = None
    history: list[dict[str, Any]] = field(default_factory=list)
    lang: str | None = None


@dataclass(frozen=True)
class AgentEvent:
    """Unified outbound event emitted by the TalkAlive pipeline."""

    kind: AgentEventKind
    text: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
