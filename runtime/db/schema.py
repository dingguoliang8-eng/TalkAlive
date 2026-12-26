"""Clean-room SQLite schema definitions for TalkAlive Studio.

Primary schema DDL lives under ``runtime/db/migrations/``. This module exposes
``SCHEMA_VERSION`` and ``SCHEMA_SQL`` for backward compatibility.
"""

from __future__ import annotations

from pathlib import Path

from runtime.db.migrations_runner import discover_migrations

_MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_DISCOVERED = discover_migrations(_MIGRATIONS_DIR)
SCHEMA_VERSION = max((m[0] for m in _DISCOVERED), default=0)
SCHEMA_SQL = "\n".join(
    p.read_text(encoding="utf-8")
    for p in sorted(_MIGRATIONS_DIR.glob("*.sql"))
)
