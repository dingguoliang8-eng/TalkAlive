"""Unit tests for TalkAlive Studio SQLite store, host security guard, single-token auth, and origin checks."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from runtime.admin import security
from runtime.admin.security import (
    ADMIN_TOKEN_COOKIE_NAME,
    allow_unauthenticated_public,
    extract_admin_token,
    generate_device_token,
    is_loopback_host,
    is_same_origin,
    resolve_auth_mode_for_token,
    sha256_hex,
    validate_listen_host_security,
)
from runtime.db.schema import SCHEMA_VERSION
from runtime.db.store import StudioStore, validate_rel_storage_dir, validate_safe_filename


EXPECTED_CORE_TABLES = {
    "avatars",
    "voices",
    "knowledge_bases",
    "knowledge_docs",
    "roles",
    "devices",
    "settings",
    "model_configs",
}


def test_account_password_and_csrf_helpers_removed() -> None:
    for removed in (
        "hash_password",
        "verify_password",
        "validate_password",
        "LoginRateLimiter",
        "SESSION_COOKIE_NAME",
        "CSRF_HEADER_NAME",
    ):
        assert not hasattr(security, removed), f"Expected {removed} to be removed from security.py"


def test_loopback_and_non_loopback_token_guard(monkeypatch) -> None:
    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC", raising=False)

    assert is_loopback_host("127.0.0.1") is True
    assert is_loopback_host("localhost") is True
    assert is_loopback_host("::1") is True
    assert is_loopback_host("[::1]") is True
    assert is_loopback_host("0.0.0.0") is False
    assert is_loopback_host("192.168.1.10") is False

    assert resolve_auth_mode_for_token("") == "none"
    assert resolve_auth_mode_for_token("secret-token-123") == "token"
    assert allow_unauthenticated_public("0") is False
    assert allow_unauthenticated_public("1") is True

    # Loopback requires zero config
    validate_listen_host_security("127.0.0.1", admin_token="", allow_public=False)
    validate_listen_host_security("localhost", admin_token="", allow_public=False)
    validate_listen_host_security("::1", admin_token="", allow_public=False)

    # Non-loopback without token is refused unless explicitly allowed
    with pytest.raises(ValueError, match="TALKALIVE_ADMIN_TOKEN"):
        validate_listen_host_security("0.0.0.0", admin_token="", allow_public=False)
    with pytest.raises(ValueError, match="127.0.0.1"):
        validate_listen_host_security("10.0.0.5", admin_token="", allow_public=False)

    # Non-loopback allowed with token or explicit public override
    validate_listen_host_security("0.0.0.0", admin_token="my-admin-token", allow_public=False)
    validate_listen_host_security("0.0.0.0", admin_token="", allow_public=True)


def test_extract_admin_token_sources() -> None:
    assert extract_admin_token({"authorization": "Bearer tok-bearer"}, {}, {}) == ("tok-bearer", False)
    assert extract_admin_token({"x-admin-token": "tok-header"}, {}, {}) == ("tok-header", False)
    assert extract_admin_token({}, {}, {"token": "tok-query"}) == ("tok-query", True)
    assert extract_admin_token({}, {ADMIN_TOKEN_COOKIE_NAME: "tok-cookie"}, {}) == ("tok-cookie", False)
    assert extract_admin_token({}, {}, {}) == ("", False)


def test_device_token_hashing_and_same_origin() -> None:
    raw, token_hash, prefix = generate_device_token()
    assert raw.startswith("tad_")
    assert len(prefix) == 6
    assert token_hash == sha256_hex(raw)
    assert raw not in token_hash

    assert is_same_origin("http://127.0.0.1:8000", None, "127.0.0.1:8000") is True
    assert is_same_origin("https://evil.example.com", None, "127.0.0.1:8000") is False
    assert is_same_origin("null", None, "127.0.0.1:8000") is False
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


def test_store_removes_admin_methods_and_keeps_legacy_db_compatible(tmp_path: Path) -> None:
    db_path = tmp_path / "nested" / "talkalive.db"
    store = StudioStore(db_path)
    store.initialize()

    for removed in (
        "count_admins",
        "create_admin",
        "get_admin_for_login",
        "create_session",
        "get_session_by_token",
        "delete_session_by_token",
    ):
        assert not hasattr(store, removed), f"Expected {removed} to be removed from StudioStore"

    with sqlite3.connect(db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert EXPECTED_CORE_TABLES.issubset(tables)
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"

    assert store.get_setting("schema_version") == SCHEMA_VERSION
    assert [m["version"] for m in store.list_migrations()] == list(range(1, SCHEMA_VERSION + 1))

    # Legacy DB with pre-existing admins/sessions data re-initializes cleanly without checksum failure
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO admins (id, username, password_hash, role, is_active, created_at, updated_at) "
            "VALUES ('adm_old', 'oldadmin', 'scrypt$stub', 'admin', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        conn.commit()
    store.close()

    reopened = StudioStore(db_path)
    reopened.initialize()
    try:
        assert [m["version"] for m in reopened.list_migrations()] == list(range(1, SCHEMA_VERSION + 1))
        assert len(reopened.list_avatars()) >= 1
        assert any(v["provider_voice"] == "zh-CN-XiaoxiaoNeural" for v in reopened.list_voices())
        roles = reopened.list_roles()
        assert len(roles) == 1
        assert roles[0]["is_default"] is True
    finally:
        reopened.close()


def test_role_device_and_secret_guard(tmp_path: Path) -> None:
    db_path = tmp_path / "talkalive.db"
    store = StudioStore(db_path)
    store.initialize()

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
