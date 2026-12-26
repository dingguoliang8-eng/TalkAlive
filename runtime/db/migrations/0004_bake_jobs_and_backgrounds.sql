CREATE TABLE IF NOT EXISTS avatar_bake_jobs (
    id               TEXT PRIMARY KEY,
    avatar_id        TEXT NOT NULL REFERENCES avatars(id) ON DELETE CASCADE,
    engine           TEXT NOT NULL DEFAULT 'musetalk',
    status           TEXT NOT NULL DEFAULT 'queued',
    progress_pct     INTEGER NOT NULL DEFAULT 0,
    current_state    TEXT NOT NULL DEFAULT '',
    stage            TEXT NOT NULL DEFAULT '',
    states_json      TEXT NOT NULL DEFAULT '[]',
    worker_url       TEXT NOT NULL DEFAULT '',
    worker_job_id    TEXT NOT NULL DEFAULT '',
    error_code       TEXT NOT NULL DEFAULT '',
    error_message    TEXT NOT NULL DEFAULT '',
    attempt_count    INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT NOT NULL,
    started_at       TEXT,
    finished_at      TEXT,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bake_jobs_avatar_id ON avatar_bake_jobs(avatar_id);
CREATE INDEX IF NOT EXISTS idx_bake_jobs_status ON avatar_bake_jobs(status);

CREATE TABLE IF NOT EXISTS backgrounds (
    id               TEXT PRIMARY KEY,
    display_name     TEXT NOT NULL,
    filename         TEXT NOT NULL UNIQUE,
    mime_type        TEXT NOT NULL,
    width            INTEGER NOT NULL DEFAULT 0,
    height           INTEGER NOT NULL DEFAULT 0,
    size_bytes       INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

ALTER TABLE avatars ADD COLUMN bake_status TEXT NOT NULL DEFAULT 'ready';
ALTER TABLE avatars ADD COLUMN bake_engine TEXT NOT NULL DEFAULT '';
ALTER TABLE avatars ADD COLUMN background_preset TEXT NOT NULL DEFAULT 'unknown';
ALTER TABLE roles ADD COLUMN background_config_json TEXT DEFAULT NULL;
