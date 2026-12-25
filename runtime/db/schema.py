"""Clean-room SQLite schema definitions for TalkAlive Studio (9 core tables)."""

from __future__ import annotations

SCHEMA_VERSION = 1

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS admins (
    id              TEXT PRIMARY KEY,
    username        TEXT NOT NULL UNIQUE,
    password_hash   TEXT NOT NULL,
    role            TEXT NOT NULL DEFAULT 'admin',
    is_active       INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id              TEXT PRIMARY KEY,
    admin_id        TEXT NOT NULL REFERENCES admins(id) ON DELETE CASCADE,
    token_hash      TEXT NOT NULL UNIQUE,
    csrf_token      TEXT NOT NULL,
    expires_at      TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    last_seen_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_admin_id ON sessions(admin_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS avatars (
    id              TEXT PRIMARY KEY,
    avatar_key      TEXT NOT NULL UNIQUE,
    display_name    TEXT NOT NULL,
    source_type     TEXT NOT NULL DEFAULT 'builtin',
    storage_dir     TEXT NOT NULL,
    avatar_style    TEXT NOT NULL DEFAULT 'realistic',
    lip_mode        TEXT NOT NULL DEFAULT 'closed_lips',
    lip_sync_req    INTEGER NOT NULL DEFAULT 1,
    fps             REAL NOT NULL DEFAULT 25.0,
    state_count     INTEGER NOT NULL DEFAULT 0,
    manifest_json   TEXT NOT NULL DEFAULT '{}',
    is_enabled      INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS voices (
    id              TEXT PRIMARY KEY,
    voice_key       TEXT NOT NULL UNIQUE,
    display_name    TEXT NOT NULL,
    provider        TEXT NOT NULL,
    provider_voice  TEXT NOT NULL,
    language        TEXT NOT NULL DEFAULT 'zh',
    rate            TEXT NOT NULL DEFAULT '+0%',
    sample_text     TEXT NOT NULL DEFAULT '',
    config_json     TEXT NOT NULL DEFAULT '{}',
    is_builtin      INTEGER NOT NULL DEFAULT 0,
    is_enabled      INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS knowledge_bases (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    description     TEXT NOT NULL DEFAULT '',
    docs_dir        TEXT NOT NULL,
    top_k           INTEGER NOT NULL DEFAULT 3,
    is_enabled      INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS knowledge_docs (
    id              TEXT PRIMARY KEY,
    kb_id           TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    filename        TEXT NOT NULL,
    ext             TEXT NOT NULL,
    content_sha256  TEXT NOT NULL,
    size_bytes      INTEGER NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    UNIQUE (kb_id, filename)
);
CREATE INDEX IF NOT EXISTS idx_knowledge_docs_kb_id ON knowledge_docs(kb_id);

CREATE TABLE IF NOT EXISTS roles (
    id                TEXT PRIMARY KEY,
    name              TEXT NOT NULL UNIQUE,
    description       TEXT NOT NULL DEFAULT '',
    avatar_id         TEXT NOT NULL REFERENCES avatars(id) ON DELETE RESTRICT,
    voice_id          TEXT NOT NULL REFERENCES voices(id) ON DELETE RESTRICT,
    knowledge_base_id TEXT REFERENCES knowledge_bases(id) ON DELETE SET NULL,
    system_prompt     TEXT NOT NULL,
    opening_line      TEXT NOT NULL DEFAULT '',
    emotion_profile   TEXT NOT NULL DEFAULT 'demo_9state',
    is_default        INTEGER NOT NULL DEFAULT 0,
    is_enabled        INTEGER NOT NULL DEFAULT 1,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_roles_single_default
    ON roles(is_default) WHERE is_default = 1;

CREATE TABLE IF NOT EXISTS devices (
    id                 TEXT PRIMARY KEY,
    device_name        TEXT NOT NULL,
    device_type        TEXT NOT NULL DEFAULT 'web_kiosk',
    token_hash         TEXT UNIQUE,
    token_prefix       TEXT NOT NULL DEFAULT '',
    role_id            TEXT REFERENCES roles(id) ON DELETE SET NULL,
    pending_role_id    TEXT REFERENCES roles(id) ON DELETE SET NULL,
    status             TEXT NOT NULL DEFAULT 'offline',
    client_version     TEXT NOT NULL DEFAULT '',
    last_ip            TEXT NOT NULL DEFAULT '',
    last_heartbeat_at  TEXT,
    notes              TEXT NOT NULL DEFAULT '',
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key             TEXT PRIMARY KEY,
    value_json      TEXT NOT NULL,
    is_secret       INTEGER NOT NULL DEFAULT 0,
    updated_at      TEXT NOT NULL
);
"""
