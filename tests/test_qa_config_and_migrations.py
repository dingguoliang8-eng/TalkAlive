"""Boundary tests for runtime/config.py, env-vs-SQLite precedence, and runtime/db/migrations_runner.py."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from runtime.config import load_config
from runtime.db.migrations_runner import apply_migrations
from runtime.db.store import StudioStore
from runtime.server import create_app


def _write_minimal_yaml(tmp_path: Path) -> Path:
    cfg_file = tmp_path / "talkalive.yaml"
    cfg_file.write_text(
        """
server:
  host: 127.0.0.1
  port: 8000
asr:
  enabled: false
  provider: "off"
llm:
  provider: openai_compat
  openai_compat:
    base_url: https://api.openai.com/v1
    model: gpt-4o-mini
tts:
  enabled: true
  provider: edge_tts
lipsync:
  backend: mock
""",
        encoding="utf-8",
    )
    return cfg_file


def test_empty_env_does_not_override_sqlite_default_model_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Empty env vars must NOT block persisted SQLite default model_configs on restart."""
    db_path = tmp_path / "studio.db"
    store = StudioStore(db_path)
    store.initialize()
    store.create_model_config(
        slot="llm",
        provider_id="openai_compat",
        name="Persisted DeepSeek",
        params={"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"},
        is_enabled=True,
        is_default=True,
    )
    store.close()

    for var in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL", "ASR_PROVIDER", "LIPSYNC_BACKEND"):
        monkeypatch.setenv(var, "   ")

    cfg = load_config(_write_minimal_yaml(tmp_path))
    cfg.admin.db_path = str(db_path)
    cfg.lipsync.backend = "mock"
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"

    app = create_app(cfg)
    with TestClient(app) as client:
        st = client.get("/api/v1/status").json()
        assert st["llm"]["base_url"] == "https://api.deepseek.com/v1"
        assert st["llm"]["model"] == "deepseek-chat"


def test_database_url_schemes_and_invalid_numeric_env_fallbacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg_file = _write_minimal_yaml(tmp_path)
    monkeypatch.setenv("TALKALIVE_PORT", "not-a-number")
    monkeypatch.setenv("KNOWLEDGE_TIMEOUT_S", "0.01")
    monkeypatch.setenv("TALKALIVE_DEVICE_OFFLINE_S", "5")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.delenv("TALKALIVE_DB_PATH", raising=False)

    cfg = load_config(cfg_file)
    assert cfg.server.port == 8000
    assert cfg.knowledge.timeout_s == pytest.approx(0.1)
    assert cfg.admin.device_offline_seconds == 15
    assert cfg.admin.db_path == ":memory:"

    # Non-sqlite DATABASE_URL must fail fast with NotImplementedError
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@db.internal:5432/talkalive")
    with pytest.raises(NotImplementedError, match="postgresql"):
        load_config(cfg_file)


def test_migrations_runner_tamper_detection_backup_idempotent_alter_and_rollback(tmp_path: Path) -> None:
    mig_dir = tmp_path / "migrations"
    mig_dir.mkdir()
    m1 = mig_dir / "0001_init.sql"
    m1.write_text(
        """
-- initial table
CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL
);
""",
        encoding="utf-8",
    )
    db_path = tmp_path / "app.db"
    conn = sqlite3.connect(str(db_path))
    try:
        latest, applied, backup = apply_migrations(conn, db_path, migrations_dir=mig_dir)
        assert latest == 1
        assert applied == [1]
        assert backup is None  # fresh DB needs no backup

        # Add v2 with ALTER ADD COLUMN on a column that ALREADY exists -> idempotent skip + online backup!
        conn.execute("ALTER TABLE items ADD COLUMN note TEXT DEFAULT ''")
        conn.commit()
        m2 = mig_dir / "0002_add_note.sql"
        m2.write_text(
            """
ALTER TABLE items ADD COLUMN note TEXT DEFAULT '';
ALTER TABLE items ADD COLUMN tag TEXT DEFAULT '';
""",
            encoding="utf-8",
        )
        latest2, applied2, backup2 = apply_migrations(conn, db_path, migrations_dir=mig_dir)
        assert latest2 == 2
        assert applied2 == [2]
        assert backup2 is not None and backup2.is_file()
        cols = {row[1] for row in conn.execute("PRAGMA table_info(items)").fetchall()}
        assert {"id", "name", "note", "tag"} <= cols

        # Add v3 that fails mid-migration -> SAVEPOINT must roll back earlier statement cleanly
        m3 = mig_dir / "0003_broken.sql"
        m3.write_text(
            """
CREATE TABLE should_rollback (id INTEGER PRIMARY KEY);
THIS IS INVALID SQL;
""",
            encoding="utf-8",
        )
        with pytest.raises(sqlite3.OperationalError):
            apply_migrations(conn, db_path, migrations_dir=mig_dir)
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert "should_rollback" not in tables
        versions = [r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()]
        assert versions == [1, 2]

        # Remove broken v3, tamper with already-applied v1 -> SHA-256 mismatch raises RuntimeError
        m3.unlink()
        m1.write_text(m1.read_text(encoding="utf-8") + "\n-- tampered\n", encoding="utf-8")
        with pytest.raises(RuntimeError, match="checksum mismatch"):
            apply_migrations(conn, db_path, migrations_dir=mig_dir)
    finally:
        conn.close()


def test_empty_env_vars_do_not_clobber_yaml_defaults_or_enable_empty_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg_file = _write_minimal_yaml(tmp_path)
    monkeypatch.setenv("ASR_PROVIDER", "")
    monkeypatch.setenv("TTS_PROVIDER", "   ")
    monkeypatch.setenv("TTS_ENABLED", "   ")
    monkeypatch.setenv("LIPSYNC_BACKEND", "")
    monkeypatch.setenv("LIVETALKING_URL", "  ")
    monkeypatch.setenv("OPENAI_BASE_URL", "")
    monkeypatch.setenv("OPENAI_MODEL", "   ")
    monkeypatch.setenv("F5_TTS_ALLOW_PRIVATE_HOSTS", "")
    monkeypatch.setenv("QWEN3_TTS_ALLOW_PRIVATE_HOSTS", "  ")

    cfg = load_config(cfg_file)
    assert cfg.asr.provider == "off"
    assert cfg.asr.enabled is False
    assert cfg.tts.provider == "edge_tts"
    assert cfg.tts.enabled is True
    assert cfg.lipsync.backend == "mock"
    assert cfg.lipsync.livetalking.base_url == "http://127.0.0.1:8010"
    assert cfg.llm.openai_compat.base_url == "https://api.openai.com/v1"
    assert cfg.llm.openai_compat.model == "gpt-4o-mini"

    # Also verify real example YAML with ${VAR:-default} expansion does not clobber defaults
    monkeypatch.delenv("TALKALIVE_CONFIG", raising=False)
    monkeypatch.delenv("TALKALIVE_START_MODE", raising=False)
    cfg_example = load_config()
    assert cfg_example.asr.provider == "off"
    assert cfg_example.asr.enabled is False
    assert cfg_example.tts.provider == "edge_tts"
    assert cfg_example.tts.enabled is True
    assert cfg_example.lipsync.backend == "mock"
    assert cfg_example.lipsync.livetalking.base_url == "http://127.0.0.1:8010"
    assert cfg_example.llm.openai_compat.base_url == "https://api.openai.com/v1"
    assert cfg_example.llm.openai_compat.model == "gpt-4o-mini"


@pytest.mark.xfail(
    strict=True,
    reason="BUG-P2: runtime/server.py:258 checks 'TTS_PROVIDER not in os.environ' so empty TTS_PROVIDER='' blocks saved runtime.tts_provider",
)
def test_xfail_empty_tts_provider_env_does_not_block_persisted_setting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "studio.db"
    store = StudioStore(db_path)
    store.initialize()
    store.set_setting("runtime.tts_provider", "off", is_secret=False)
    store.close()

    monkeypatch.setenv("TTS_PROVIDER", "")
    cfg = load_config(_write_minimal_yaml(tmp_path))
    cfg.admin.db_path = str(db_path)
    cfg.tts.provider = "edge_tts"
    cfg.tts.enabled = True
    cfg.lipsync.backend = "mock"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"

    app = create_app(cfg)
    with TestClient(app):
        assert app.state.runtime.config.tts.provider == "off"
        assert app.state.runtime.config.tts.enabled is False
