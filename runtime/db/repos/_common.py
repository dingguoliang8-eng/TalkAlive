"""Shared constants, exceptions, and helpers for TalkAlive Studio SQLite repositories."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from runtime.admin.security import utc_iso_now as _now_iso

ALLOWED_KB_EXTENSIONS = {".md", ".txt", ".json"}
ALLOWED_DEVICE_TYPES = {"web_kiosk", "display_screen", "android", "desktop", "custom"}
ALLOWED_VOICE_PROVIDERS_P1 = {
    "edge_tts",
    "openai_tts",
    "f5_tts",
    "qwen3_tts",
    "doubao_stream_tts",
    "dashscope_cosyvoice_ws",
    "minimax_http_tts",
    "off",
}
ALLOWED_MODEL_SLOTS = {"asr", "llm", "tts", "lipsync", "knowledge", "tools"}
ALLOWED_PROVIDER_MODES = {"local", "cloud", "hybrid"}

DEFAULT_SYSTEM_PROMPT = (
    "你是 TalkAlive 实时数字人助手，回答简洁自然、富有口语感。"
    "默认使用中文回复；当用户使用英文提问时，请自然地用英文回复。"
    "遇到时间或日期查询时，必须先调用 get_current_time 工具，禁止凭空猜测日期。"
)


class AssetInUseError(ValueError):
    """Raised when attempting to disable or delete an asset still referenced by roles."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "ASSET_IN_USE",
        roles: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code: str = code
        self.roles: list[dict[str, str]] = list(roles or [])


class AssetDisabledError(ValueError):
    """Raised when attempting to bind a disabled asset to a role or device."""

    def __init__(self, message: str, *, code: str = "ASSET_DISABLED") -> None:
        super().__init__(message)
        self.code: str = code


class VoiceInUseError(AssetInUseError):
    """Raised when attempting to disable or delete a voice still referenced by one or more roles."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "VOICE_IN_USE",
        roles: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message, code=code, roles=roles)


class BackgroundInUseError(ValueError):
    """Raised when attempting to delete a background still referenced by avatars or roles."""

    def __init__(
        self,
        message: str,
        roles: list[dict[str, str]] | None = None,
        avatars: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.roles: list[dict[str, str]] = list(roles or [])
        self.avatars: list[dict[str, str]] = list(avatars or [])


class BakeInProgressError(ValueError):
    """Raised when an avatar already has a queued or baking job."""


class BakeQueueFullError(ValueError):
    """Raised when the bake queue reaches max_queue."""


_KEY_LIKE_NAME_RE = re.compile(r"(api[_-]?key|secret|token|password|private[_-]?key)", re.IGNORECASE)
_NON_SECRET_PARAM_NAMES = frozenset(
    {
        "max_tokens",
        "max_output_tokens",
        "max_completion_tokens",
        "thinking_budget_tokens",
        "context_tokens",
    }
)
_SECRET_VALUE_RE = re.compile(
    r"(?:^|[^A-Za-z0-9])("
    r"sk-[A-Za-z0-9_-]{12,}"
    r"|AIza[A-Za-z0-9_-]{20,}"
    r"|ghp_[A-Za-z0-9]{20,}"
    r"|hf_[A-Za-z0-9]{20,}"
    r"|AKIA[0-9A-Z]{16}"
    r")"
)
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._\-\u4e00-\u9fff ]+$")


def _new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex
    return f"{prefix}_{raw[:16]}" if prefix else str(uuid.uuid4())


def validate_safe_filename(filename: str, *, allowed_exts: set[str] | None = None) -> str:
    name = (filename or "").strip()
    if not name or name in {".", ".."}:
        raise ValueError("Invalid filename")
    if "/" in name or "\\" in name or "\x00" in name or ".." in name:
        raise ValueError("Filename contains forbidden path characters")
    if Path(name).is_absolute() or Path(name).name != name:
        raise ValueError("Filename must not contain directory segments")
    if not _SAFE_FILENAME_RE.match(name):
        raise ValueError("Filename contains unsupported characters")
    ext = Path(name).suffix.lower()
    allowed = allowed_exts if allowed_exts is not None else ALLOWED_KB_EXTENSIONS
    if allowed and ext not in allowed:
        raise ValueError(f"Unsupported file extension: {ext or '(none)'}")
    return name


def validate_rel_storage_dir(storage_dir: str) -> str:
    raw = (storage_dir or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or "\x00" in raw:
        raise ValueError("storage_dir must be a non-empty relative path")
    parts = [p for p in raw.split("/") if p]
    if not parts or any(p in {".", ".."} for p in parts):
        raise ValueError("storage_dir must not contain traversal segments")
    return "/".join(parts)


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _parse_knowledge_bindings(
    raw: Any,
    fallback_kb_id: str | None = None,
    *,
    strict: bool = False,
) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    if isinstance(raw, str):
        try:
            decoded = json.loads(raw) if raw.strip() else []
        except json.JSONDecodeError:
            decoded = []
    elif isinstance(raw, list):
        decoded = raw
    else:
        decoded = []
    seen: set[tuple[str, str, str]] = set()
    for entry in decoded:
        if not isinstance(entry, dict):
            continue
        b_type = str(entry.get("type") or "local").strip().lower()
        if b_type not in {"local", "ragflow"}:
            continue
        b_id = str(entry.get("id") or "").strip()
        if not b_id:
            continue
        cfg_id = str(entry.get("config_id") or "").strip()
        key = (b_type, b_id, cfg_id)
        if key in seen:
            continue
        seen.add(key)
        item = {"type": b_type, "id": b_id}
        if cfg_id:
            item["config_id"] = cfg_id
        items.append(item)
    if not items and fallback_kb_id:
        items.append({"type": "local", "id": str(fallback_kb_id)})
    types_present = {b["type"] for b in items}
    if len(types_present) > 1:
        if strict:
            raise ValueError("不能同时开启本地知识库和 RAGFlow，请只选择其中一种知识库来源。")
        keep_type = items[0]["type"]
        items = [b for b in items if b["type"] == keep_type]
    return items
