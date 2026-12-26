CREATE TABLE IF NOT EXISTS model_configs (
    id              TEXT PRIMARY KEY,
    slot            TEXT NOT NULL,
    provider_id     TEXT NOT NULL,
    name            TEXT NOT NULL,
    mode            TEXT NOT NULL DEFAULT 'hybrid',
    params_json     TEXT NOT NULL DEFAULT '{}',
    api_key_env     TEXT NOT NULL DEFAULT '',
    is_enabled      INTEGER NOT NULL DEFAULT 1,
    is_default      INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_model_configs_single_default
    ON model_configs(slot) WHERE is_default = 1;
CREATE INDEX IF NOT EXISTS idx_model_configs_slot ON model_configs(slot);

ALTER TABLE roles ADD COLUMN asr_config_id TEXT;
ALTER TABLE roles ADD COLUMN llm_config_id TEXT;
ALTER TABLE roles ADD COLUMN tts_config_id TEXT;
ALTER TABLE roles ADD COLUMN lipsync_config_id TEXT;
ALTER TABLE roles ADD COLUMN knowledge_bindings_json TEXT NOT NULL DEFAULT '[]';
