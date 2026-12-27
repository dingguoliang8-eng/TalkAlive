-- TalkAlive v1.1 (Sprint A): embed/OBS/Kiosk role config, bilingual scene presets, session_logs table.
-- The only schema migration for the v1.1 release line (Sprint B reuses it; no 0007).

ALTER TABLE roles ADD COLUMN allowed_origins_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE roles ADD COLUMN quick_prompts_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE roles ADD COLUMN embed_config_json TEXT DEFAULT NULL;
ALTER TABLE roles ADD COLUMN preset_key TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS session_logs (
    id                 TEXT PRIMARY KEY,
    session_id         TEXT NOT NULL,
    role_id            TEXT REFERENCES roles(id) ON DELETE SET NULL,
    channel            TEXT NOT NULL DEFAULT 'stage',       -- stage | embed | obs | kiosk | api | mcp
    backend            TEXT NOT NULL DEFAULT 'mock',        -- mock | gpu
    started_at         TEXT NOT NULL,
    ended_at           TEXT NOT NULL,
    duration_s         REAL NOT NULL DEFAULT 0.0,
    turn_count         INTEGER NOT NULL DEFAULT 0,
    avg_e2e_ms         REAL DEFAULT NULL,
    p95_e2e_ms         REAL DEFAULT NULL,
    barge_in_count     INTEGER NOT NULL DEFAULT 0,
    termination_reason TEXT NOT NULL DEFAULT 'client_closed',
    meta_json          TEXT NOT NULL DEFAULT '{}',          -- whitelisted aggregate keys only; never body text / stack traces / client_ip / secrets
    created_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_session_logs_started_at ON session_logs(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_session_logs_role_id ON session_logs(role_id);
CREATE INDEX IF NOT EXISTS idx_session_logs_channel ON session_logs(channel);
CREATE INDEX IF NOT EXISTS idx_session_logs_reason ON session_logs(termination_reason);
