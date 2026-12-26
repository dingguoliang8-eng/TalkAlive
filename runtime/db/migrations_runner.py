"""Zero-dependency SQLite schema_migrations runner with SHA-256 verification and auto-backup."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from runtime.admin.security import utc_iso_now as _now_iso

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

_MIGRATION_FILE_RE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")
_ALTER_ADD_COL_RE = re.compile(
    r"^\s*ALTER\s+TABLE\s+([A-Za-z_][A-Za-z0-9_]*)\s+ADD\s+COLUMN\s+([A-Za-z_][A-Za-z0-9_]*)\b",
    re.IGNORECASE,
)

_BOOTSTRAP_MIGRATIONS_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    filename    TEXT NOT NULL UNIQUE,
    sha256      TEXT NOT NULL,
    applied_at  TEXT NOT NULL
);
"""


def _split_sql_statements(sql_text: str) -> list[str]:
    statements: list[str] = []
    buf: list[str] = []
    for line in sql_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        buf.append(line)
        if stripped.endswith(";"):
            stmt = "\n".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf = []
    tail = "\n".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def _existing_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f'PRAGMA table_info("{table_name}")').fetchall()
    return {str(row[1]).lower() for row in rows}


def _backup_database_online(conn: sqlite3.Connection, db_path: Path) -> Path | None:
    """Safely snapshot an existing SQLite file before applying pending migrations."""
    if str(db_path) == ":memory:" or not db_path.exists():
        return None
    try:
        if db_path.stat().st_size == 0:
            return None
    except OSError:
        return None
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = db_path.with_name(f"{db_path.name}.bak-{ts}")
    counter = 1
    while backup_path.exists():
        backup_path = db_path.with_name(f"{db_path.name}.bak-{ts}-{counter}")
        counter += 1
    dst = sqlite3.connect(str(backup_path))
    try:
        conn.backup(dst)
    finally:
        dst.close()
    return backup_path


def discover_migrations(migrations_dir: Path | None = None) -> list[tuple[int, str, Path, str]]:
    root = migrations_dir or MIGRATIONS_DIR
    if not root.is_dir():
        return []
    found: list[tuple[int, str, Path, str]] = []
    for path in sorted(root.iterdir(), key=lambda p: p.name):
        if not path.is_file():
            continue
        match = _MIGRATION_FILE_RE.match(path.name)
        if not match:
            continue
        version = int(match.group(1))
        sql_bytes = path.read_bytes()
        digest = hashlib.sha256(sql_bytes).hexdigest()
        found.append((version, path.name, path, digest))
    found.sort(key=lambda item: item[0])
    return found


def apply_migrations(
    conn: sqlite3.Connection,
    db_path: Path,
    *,
    migrations_dir: Path | None = None,
) -> tuple[int, list[int], Path | None]:
    """Apply pending SQL migrations in order, backing up existing DBs first.

    Returns ``(latest_version, newly_applied_versions, backup_path)``.
    """
    conn.execute(_BOOTSTRAP_MIGRATIONS_TABLE)
    applied_rows = conn.execute(
        "SELECT version, filename, sha256 FROM schema_migrations ORDER BY version ASC"
    ).fetchall()
    applied: dict[int, tuple[str, str]] = {
        int(row[0]): (str(row[1]), str(row[2])) for row in applied_rows
    }

    migrations = discover_migrations(migrations_dir)
    for version, filename, _path, digest in migrations:
        if version in applied:
            recorded_name, recorded_sha = applied[version]
            if recorded_sha != digest:
                raise RuntimeError(
                    f"Migration checksum mismatch for v{version} ({recorded_name}): "
                    f"expected {recorded_sha[:12]}..., got {digest[:12]}..."
                )

    pending = [m for m in migrations if m[0] not in applied]
    backup_path: Path | None = None
    has_existing_tables = bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != 'schema_migrations' LIMIT 1"
        ).fetchone()
    )
    if pending and has_existing_tables:
        backup_path = _backup_database_online(conn, db_path)

    newly_applied: list[int] = []
    now = _now_iso()
    for version, filename, path, digest in pending:
        sql_text = path.read_text(encoding="utf-8")
        try:
            conn.execute("SAVEPOINT ta_migration")
            for stmt in _split_sql_statements(sql_text):
                alter_match = _ALTER_ADD_COL_RE.match(stmt)
                if alter_match:
                    table_name, col_name = alter_match.group(1), alter_match.group(2)
                    if col_name.lower() in _existing_columns(conn, table_name):
                        continue
                conn.execute(stmt)
            conn.execute(
                "INSERT INTO schema_migrations (version, filename, sha256, applied_at) VALUES (?, ?, ?, ?)",
                (version, filename, digest, now),
            )
            conn.execute("RELEASE SAVEPOINT ta_migration")
            newly_applied.append(version)
        except Exception:
            conn.execute("ROLLBACK TO SAVEPOINT ta_migration")
            conn.execute("RELEASE SAVEPOINT ta_migration")
            raise

    conn.commit()
    latest = max((m[0] for m in migrations), default=max(applied.keys(), default=0))
    return latest, newly_applied, backup_path
