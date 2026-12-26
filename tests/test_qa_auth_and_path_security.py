"""Security boundary tests for non-loopback auth guard, token precedence, origin checks, and path traversal."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from runtime.admin.security import (
    ADMIN_TOKEN_COOKIE_NAME,
    extract_admin_token,
    is_loopback_host,
    is_same_origin,
    validate_listen_host_security,
)
from runtime.config import load_config
from runtime.providers.tts.clone_common import TTSProviderError, safe_ref_audio_file_path
from runtime.server import create_app


def _make_cfg(tmp_path: Path, *, admin_token: str = "", host: str = "127.0.0.1", allow_public: bool = False):
    cfg = load_config()
    cfg.server.host = host
    cfg.admin.admin_token = admin_token
    cfg.admin.allow_unauthenticated_public = allow_public
    cfg.admin.db_path = str(tmp_path / "studio.db")
    cfg.lipsync.backend = "mock"
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    return cfg


@pytest.mark.parametrize(
    "host,expected",
    [
        ("127.0.0.1", True),
        ("127.0.0.2", True),
        ("localhost", True),
        ("LOCALHOST", True),
        ("::1", True),
        ("[::1]", True),
        ("0.0.0.0", False),
        ("::", False),
        ("[::]", False),
        ("192.168.1.20", False),
        ("10.0.0.8", False),
        ("::ffff:127.0.0.1", True),
        ("::ffff:10.0.0.1", False),
        ("::ffff:0.0.0.0", False),
        ("example.com", False),
        ("", False),
    ],
)
def test_is_loopback_host_matrix(host: str, expected: bool) -> None:
    assert is_loopback_host(host) is expected


def test_non_loopback_host_fails_fast_on_whitespace_token_and_in_create_app(tmp_path: Path) -> None:
    # Whitespace-only token must NEVER satisfy non-loopback security guard
    with pytest.raises(ValueError, match="TALKALIVE_ADMIN_TOKEN"):
        validate_listen_host_security("0.0.0.0", admin_token="   ", allow_public=False)

    # create_app() must reject 0.0.0.0 without token BEFORE opening/initializing StudioStore DB
    cfg = _make_cfg(tmp_path, host="0.0.0.0", admin_token="", allow_public=False)
    with pytest.raises(ValueError, match="TALKALIVE_ADMIN_TOKEN"):
        create_app(cfg)
    assert not (tmp_path / "studio.db").exists()


def test_admin_token_precedence_query_cookie_exchange_and_csrf_origin(tmp_path: Path) -> None:
    # Precedence: Authorization Bearer > X-Admin-Token > ?token= > Cookie
    assert extract_admin_token(
        {"Authorization": "Bearer bearer-1", "X-Admin-Token": "hdr-2"},
        {ADMIN_TOKEN_COOKIE_NAME: "ck-4"},
        {"token": "q-3"},
    ) == ("bearer-1", False)
    assert extract_admin_token(
        {"X-Admin-Token": "hdr-2"},
        {ADMIN_TOKEN_COOKIE_NAME: "ck-4"},
        {"token": "q-3"},
    ) == ("hdr-2", False)
    assert extract_admin_token(
        {},
        {ADMIN_TOKEN_COOKIE_NAME: "ck-4"},
        {"token": "q-3"},
    ) == ("q-3", True)

    cfg = _make_cfg(tmp_path, admin_token="qa-admin-token-99")
    app = create_app(cfg)
    with TestClient(app) as client:
        # Unauthenticated admin API & /api/v1/config denied
        assert client.get("/api/v1/admin/roles").status_code == 401
        assert client.post("/api/v1/config", json={"model": "x"}).status_code == 401

        # /admin?token=VALID redirects 302 to /admin and sets HttpOnly SameSite=Lax cookie
        redir = client.get("/admin?token=qa-admin-token-99", follow_redirects=False)
        assert redir.status_code == 302
        assert redir.headers["location"] == "/admin"
        set_cookie = redir.headers.get("set-cookie", "")
        assert ADMIN_TOKEN_COOKIE_NAME in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "samesite=lax" in set_cookie.lower()

        # Cross-origin mutation rejected even with valid token
        bad_origin = client.post(
            "/api/v1/config",
            json={"model": "gpt-4o-mini"},
            headers={"X-Admin-Token": "qa-admin-token-99", "Origin": "https://attacker.example"},
        )
        assert bad_origin.status_code == 403
        assert bad_origin.json()["code"] == "ORIGIN_INVALID"

        # Origin: null (sandboxed iframe CSRF) rejected
        null_origin = client.post(
            "/api/v1/config",
            json={"model": "gpt-4o-mini"},
            headers={"X-Admin-Token": "qa-admin-token-99", "Origin": "null"},
        )
        assert null_origin.status_code == 403


def test_admin_static_kb_doc_and_voice_clone_path_traversal_blocked(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        # 1. /admin/static traversal attempts
        for bad_path in (
            "/admin/static/../../config/talkalive.example.yaml",
            "/admin/static/%2e%2e/%2e%2e/pyproject.toml",
            "/admin/static/..%5c..%5cpyproject.toml",
        ):
            r = client.get(bad_path)
            assert r.status_code in {400, 404, 422}, f"Unexpected {r.status_code} for {bad_path}"

        # 2. KB doc upload traversal, null byte, forbidden extension, non-UTF-8
        kb_id = client.post(
            "/api/v1/admin/knowledge-bases", json={"name": "SecKB"}
        ).json()["knowledge_base"]["id"]

        for bad_name, payload, expected_code in (
            ("../escape.md", b"hello", "INVALID_FILENAME"),
            ("sub/escape.md", b"hello", "INVALID_FILENAME"),
            ("evil.sh", b"echo pwn", "INVALID_FILENAME"),
            ("empty.md", b"", "EMPTY_FILE"),
            ("binary.md", b"\xff\xfe\x00\x01", "INVALID_ENCODING"),
        ):
            resp = client.post(
                f"/api/v1/admin/knowledge-bases/{kb_id}/docs",
                files={"file": (bad_name, payload, "text/plain")},
            )
            assert resp.status_code == 422, f"{bad_name}: {resp.text}"
            assert resp.json()["code"] == expected_code

        # 3. Voice clone upload: unsupported provider, forged magic, path-traversal name
        r_unsup = client.post(
            "/api/v1/admin/voices/clone",
            data={"display_name": "BadClone", "provider": "edge_tts"},
            files={"audio": ("ref.wav", b"RIFF\x24\x00\x00\x00WAVEfmt ", "audio/wav")},
        )
        assert r_unsup.status_code == 400
        assert r_unsup.json()["code"] == "VOICE_CLONE_UNSUPPORTED"

        r_bad_magic = client.post(
            "/api/v1/admin/voices/clone",
            data={"display_name": "FakeWav", "provider": "f5_tts"},
            files={"audio": ("fake.wav", b"NOT_A_WAV_FILE_HEADER", "audio/wav")},
        )
        assert r_bad_magic.status_code == 400
        assert r_bad_magic.json()["code"] == "INVALID_AUDIO_CONTENT"

        r_trav = client.post(
            "/api/v1/admin/voices/clone",
            data={"display_name": "TravWav", "provider": "f5_tts"},
            files={"audio": ("../evil.wav", b"RIFF\x24\x00\x00\x00WAVEfmt ", "audio/wav")},
        )
        assert r_trav.status_code == 400
        assert r_trav.json()["code"] == "INVALID_FILENAME"

    # 4. Symlink escape inside ref_audio_root rejected by safe_ref_audio_file_path
    ref_root = tmp_path / "ref_audio"
    ref_root.mkdir()
    outside = tmp_path / "secret.wav"
    outside.write_bytes(b"RIFF\x24\x00\x00\x00WAVE")
    link = ref_root / "link.wav"
    link.symlink_to(outside)
    with pytest.raises(TTSProviderError) as exc_info:
        safe_ref_audio_file_path(ref_root, "link.wav")
    assert exc_info.value.code == "invalid_ref_audio"


def test_is_same_origin_rejects_non_http_schemes() -> None:
    assert is_same_origin("javascript://127.0.0.1:8000/%0aalert(1)", None, "127.0.0.1:8000") is False
    assert is_same_origin("ftp://127.0.0.1:8000", None, "127.0.0.1:8000") is False
    assert is_same_origin(None, "javascript://127.0.0.1:8000/%0aalert(1)", "127.0.0.1:8000") is False
    assert is_same_origin(None, "ftp://127.0.0.1:8000/admin", "127.0.0.1:8000") is False
    assert is_same_origin("http://127.0.0.1:8000", None, "127.0.0.1:8000") is True
    assert is_same_origin("https://127.0.0.1:8000", None, "127.0.0.1:8000") is True


@pytest.mark.xfail(
    strict=True,
    reason="BUG-P2: runtime/admin/routers/system.py:663 allows URL-encoded avatar_slug='%2e' ('.') to serve files directly under data/avatars/",
)
def test_xfail_serve_imported_avatar_media_rejects_dot_slug(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        avatars_root = tmp_path / "avatars"
        avatars_root.mkdir(parents=True, exist_ok=True)
        (avatars_root / "top_level.json").write_text('{"leak": true}', encoding="utf-8")

        resp = client.get("/data/avatars/%2e/top_level.json")
        assert resp.status_code in {404, 422}
