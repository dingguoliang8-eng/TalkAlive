"""Unit tests for TalkAlive Studio SQLite 9-table store, scrypt auth, sessions, CSRF, and host guards."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from runtime.admin.security import (
    LoginRateLimiter,
    generate_device_token,
    hash_password,
    is_loopback_host,
    is_same_origin,
    resolve_auth_mode,
    sha256_hex,
    validate_listen_host_for_auth,
    validate_password,
    verify_password,
)
from runtime.db.store import StudioStore, validate_rel_storage_dir, validate_safe_filename


EXPECTED_TABLES = {
    "admins",
    "sessions",
    "avatars",
    "voices",
    "knowledge_bases",
    "knowledge_docs",
    "roles",
    "devices",
    "settings",
}


def test_scrypt_password_hashing_and_validation() -> None:
    validate_password("StrongPass123!")
    with pytest.raises(ValueError):
        validate_password("short")

    h1 = hash_password("StrongPass123!")
    h2 = hash_password("StrongPass123!")
    assert h1.startswith("scrypt$16384$8$1$")
    assert h1 != h2  # unique random salt
    assert verify_password("StrongPass123!", h1) is True
    assert verify_password("WrongPassword!", h1) is False
    assert verify_password("StrongPass123!", "invalid-format") is False
    assert verify_password("StrongPass123!", "scrypt$16384$8$1$bad$bad") is False


def test_auth_mode_and_loopback_host_guard() -> None:
    # Default D1 is auth=on
    assert resolve_auth_mode(None, False) == "on"
    assert resolve_auth_mode("", False) == "on"
    assert resolve_auth_mode("on", False) == "on"
    assert resolve_auth_mode("off", False) == "off"
    assert resolve_auth_mode("on", True) == "off"  # explicit --no-auth overrides

    assert is_loopback_host("127.0.0.1") is True
    assert is_loopback_host("localhost") is True
    assert is_loopback_host("::1") is True
    assert is_loopback_host("0.0.0.0") is False
    assert is_loopback_host("192.168.1.10") is False

    # auth=on allows 0.0.0.0 or 127.0.0.1
    validate_listen_host_for_auth("on", "0.0.0.0")
    validate_listen_host_for_auth("on", "127.0.0.1")

    # auth=off allows loopback only
    validate_listen_host_for_auth("off", "127.0.0.1")
    validate_listen_host_for_auth("off", "localhost")
    with pytest.raises(ValueError, match="loopback"):
        validate_listen_host_for_auth("off", "0.0.0.0")
    with pytest.raises(ValueError, match="loopback"):
        validate_listen_host_for_auth("off", "10.0.0.5")


def test_device_token_hashing_rate_limiter_and_same_origin() -> None:
    raw, token_hash, prefix = generate_device_token()
    assert raw.startswith("tad_")
    assert len(prefix) == 6
    assert token_hash == sha256_hex(raw)
    assert raw not in token_hash

    limiter = LoginRateLimiter(max_attempts=3, window_seconds=60)
    assert limiter.is_blocked("1.2.3.4", "admin") is False
    limiter.record_failure("1.2.3.4", "admin")
    limiter.record_failure("1.2.3.4", "admin")
    assert limiter.is_blocked("1.2.3.4", "admin") is False
    limiter.record_failure("1.2.3.4", "admin")
    assert limiter.is_blocked("1.2.3.4", "admin") is True
    assert limiter.is_blocked("5.6.7.8", "admin") is False
    limiter.reset("1.2.3.4", "admin")
    assert limiter.is_blocked("1.2.3.4", "admin") is False

    assert is_same_origin("http://127.0.0.1:8000", None, "127.0.0.1:8000") is True
    assert is_same_origin("https://evil.example.com", None, "127.0.0.1:8000") is False
    assert is_same_origin(None, "http://127.0.0.1:8000/admin", "127.0.0.1:8000") is True
    assert is_same_origin(None, "http://evil.example.com/x", "127.0.0.1:8000") is False
    assert is_same_origin(None, None, "127.0.0.1:8000") is True


def test_path_validators_block_traversal_and_absolute_paths() -> None:
    assert validate_safe_filename("guide.md") == "guide.md"
    assert validate_safe_filename("faq_v1.json") == "faq_v1.json"
    for bad in ("../evil.md", "a/b.md", "a\\b.md", "/etc/passwd", "", ".", "..", "run.sh", "x.exe"):
        with pytest.raises(ValueError):
            validate_safe_filename(bad)

    assert validate_rel_storage_dir("assets/demo-avatar") == "assets/demo-avatar"
    assert validate_rel_storage_dir("data/avatars/custom_01") == "data/avatars/custom_01"
    for bad_dir in ("/abs/path", "../outside", "data/../etc", ""):
        with pytest.raises(ValueError):
            validate_rel_storage_dir(bad_dir)


def test_store_creates_9_tables_wal_fk_and_seeds_idempotently(tmp_path: Path) -> None:
    db_path = tmp_path / "nested" / "talkalive.db"
    store = StudioStore(db_path)
    store.initialize()

    with sqlite3.connect(db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert EXPECTED_TABLES.issubset(tables)
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"

    # Version recorded in settings
    assert store.get_setting("schema_version") == 1

    # Default seeds exist
    avatars = store.list_avatars()
    voices = store.list_voices()
    roles = store.list_roles()
    assert len(avatars) >= 1
    assert any(v["provider_voice"] == "zh-CN-XiaoxiaoNeural" for v in voices)
    assert len(roles) == 1
    assert roles[0]["is_default"] is True

    # Running initialize again is idempotent (no duplicate seeds)
    av_count = len(avatars)
    v_count = len(voices)
    r_count = len(roles)
    store.initialize()
    assert len(store.list_avatars()) == av_count
    assert len(store.list_voices()) == v_count
    assert len(store.list_roles()) == r_count


def test_admin_session_role_device_and_secret_guard(tmp_path: Path) -> None:
    db_path = tmp_path / "talkalive.db"
    store = StudioStore(db_path)
    store.initialize()

    assert store.count_admins() == 0
    admin = store.create_admin("admin", hash_password("SecurePass99!"))
    assert store.count_admins() == 1
    assert admin["username"] == "admin"
    assert "password_hash" not in admin

    # Duplicate admin username rejected
    with pytest.raises(ValueError, match="exists"):
        store.create_admin("admin", hash_password("AnotherPass99!"))

    # Session stores SHA-256 hash only
    raw_session, sess = store.create_session(admin["id"], ttl_days=7)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute("SELECT token_hash, csrf_token FROM sessions WHERE id=?", (sess["id"],)).fetchone()
        assert row is not None
        assert row[0] == sha256_hex(raw_session)
        assert row[0] != raw_session
        assert row[1] == sess["csrf_token"]

    loaded_sess = store.get_session_by_token(raw_session)
    assert loaded_sess is not None
    assert loaded_sess["username"] == "admin"
    assert store.delete_session_by_token(raw_session) is True
    assert store.get_session_by_token(raw_session) is None

    # Default role uniqueness & protection
    default_role = store.list_roles()[0]
    new_role = store.create_role(
        name="展厅讲解员",
        avatar_id=default_role["avatar_id"],
        voice_id=default_role["voice_id"],
        system_prompt="你是展厅讲解员。",
    )
    with pytest.raises(ValueError, match="default"):
        store.delete_role(default_role["id"])

    store.set_default_role(new_role["id"])
    defaults = [r for r in store.list_roles() if r["is_default"]]
    assert len(defaults) == 1
    assert defaults[0]["id"] == new_role["id"]

    # Devices store SHA-256 hash only; revoke clears hash
    dev, dev_token = store.create_device("前台大屏", "display_screen", role_id=new_role["id"])
    assert dev_token.startswith("tad_")
    assert "token_hash" not in dev
    with sqlite3.connect(db_path) as conn:
        drow = conn.execute("SELECT token_hash FROM devices WHERE id=?", (dev["id"],)).fetchone()
        assert drow[0] == sha256_hex(dev_token)
        assert drow[0] != dev_token

    found = store.get_device_by_token(dev_token)
    assert found is not None and found["id"] == dev["id"]

    dev_rotated, new_dev_token = store.rotate_device_token(dev["id"])
    assert new_dev_token != dev_token
    assert dev_rotated["status"] == "offline"
    assert store.get_device_by_token(dev_token) is None
    assert store.get_device_by_token(new_dev_token) is not None

    revoked = store.revoke_device(dev["id"])
    assert revoked["status"] == "revoked"
    assert store.get_device_by_token(new_dev_token) is None

    # Secret API keys MUST never be persisted to SQLite settings
    with pytest.raises(ValueError, match="secret|API key"):
        store.set_setting("runtime.openai_api_key", "sk-should-never-store", is_secret=False)
    with pytest.raises(ValueError, match="Phase 1"):
        store.set_setting("runtime.custom", "sk-should-never-store", is_secret=True)
    with pytest.raises(ValueError, match="secret|API key"):
        fake_key = "sk-" + "1234567890abcdef123456"
        store.set_setting("runtime.note", fake_key, is_secret=False)

    store.set_setting("runtime.llm_model", "gpt-4o-mini")
    assert store.get_setting("runtime.llm_model") == "gpt-4o-mini"
