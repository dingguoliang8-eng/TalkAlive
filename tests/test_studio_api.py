"""End-to-end API tests for TalkAlive Studio Phase 1 (Auth/CSRF, 6 modules, Device Bearer, Secret guard)."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from runtime.admin.security import CSRF_HEADER_NAME
from runtime.config import load_config
from runtime.server import create_app


def _make_app_client(tmp_path: Path, *, auth_mode: str = "on", monkeypatch=None) -> TestClient:
    if monkeypatch is not None:
        monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "talkalive.db"))
        monkeypatch.setenv("TALKALIVE_ADMIN_AUTH", auth_mode)
    cfg = load_config()
    cfg.admin.db_path = str(tmp_path / "talkalive.db")
    cfg.admin.auth_mode = auth_mode
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    cfg.lipsync.backend = "mock"
    app = create_app(cfg)
    app.state.runtime.store.base_dir = Path(__file__).resolve().parent.parent
    return TestClient(app, base_url="http://127.0.0.1:8000")


def _setup_and_login(client: TestClient, username: str = "admin", password: str = "StudioPass#2026") -> str:
    st = client.get("/api/v1/auth/state").json()
    assert st["setup_required"] is True
    r = client.post("/api/v1/auth/setup", json={"username": username, "password": password})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["authenticated"] is True
    assert body["csrf_token"]
    return body["csrf_token"]


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_auth_setup_login_csrf_logout_and_config_protection(tmp_path: Path, monkeypatch) -> None:
    with _make_app_client(tmp_path, auth_mode="on", monkeypatch=monkeypatch) as client:
        # Fresh DB redirects /admin -> /setup
        redir = client.get("/admin", follow_redirects=False)
        assert redir.status_code == 302
        assert redir.headers["location"] == "/setup"

        # Setup required before admin API works
        assert client.get("/api/v1/admin/roles").status_code == 403
        assert client.get("/api/v1/admin/roles").json()["code"] == "SETUP_REQUIRED"

        # Before setup, /api/v1/config also blocks anonymous caller (403 SETUP_REQUIRED)
        assert client.post("/api/v1/config", json={"model": "x"}).status_code in {401, 403}

        # Weak password rejected
        bad_setup = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "123"})
        assert bad_setup.status_code == 422

        # Create first admin
        csrf = _setup_and_login(client)

        # Second setup permanently closed (409)
        dup_setup = client.post("/api/v1/auth/setup", json={"username": "other", "password": "AnotherPassword9"})
        assert dup_setup.status_code == 409

        # Authenticated GET works
        roles_resp = client.get("/api/v1/admin/roles")
        assert roles_resp.status_code == 200
        assert len(roles_resp.json()["roles"]) == 1

        # Mutation without CSRF rejected (403)
        no_csrf = client.post(
            "/api/v1/admin/knowledge-bases",
            json={"name": "测试库"},
        )
        assert no_csrf.status_code == 403
        assert no_csrf.json()["code"] == "CSRF_INVALID"

        # Cross-origin mutation rejected even with valid CSRF (403)
        bad_origin = client.post(
            "/api/v1/admin/knowledge-bases",
            json={"name": "测试库"},
            headers={CSRF_HEADER_NAME: csrf, "Origin": "https://evil.example.com"},
        )
        assert bad_origin.status_code == 403

        # Valid CSRF on /api/v1/config works and keeps key memory-only
        cfg_ok = client.post(
            "/api/v1/config",
            json={"model": "gpt-4o-mini", "api_key": "sk-test-memory-only-999999"},
            headers={CSRF_HEADER_NAME: csrf},
        )
        assert cfg_ok.status_code == 200
        assert cfg_ok.json()["has_llm_key"] is True

        # Ensure /api/v1/status is sanitized (never leaks API key/devices/admins)
        pub_status = client.get("/api/v1/status").json()
        assert "sk-test-memory-only-999999" not in str(pub_status)
        assert "devices" not in pub_status
        assert "admins" not in pub_status
        assert pub_status["runtime_mode"]["mode"] == "mock"
        assert len(pub_status["roles"]) == 1

        # Ensure SQLite contains zero plaintext API key
        db_bytes = (tmp_path / "talkalive.db").read_bytes()
        assert b"sk-test-memory-only-999999" not in db_bytes

        # Logout revokes session
        out = client.post("/api/v1/auth/logout", headers={CSRF_HEADER_NAME: csrf})
        assert out.status_code == 200
        assert client.get("/api/v1/admin/roles").status_code == 401
        assert client.post("/api/v1/config", json={"model": "anon"}).status_code == 401
        assert client.get("/admin", follow_redirects=False).headers["location"] == "/admin/login"

        # Wrong password login fails; repeated failures hit rate limit (429)
        for _ in range(8):
            r_fail = client.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong-password"})
            assert r_fail.status_code == 401
        r_blocked = client.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong-password"})
        assert r_blocked.status_code == 429


def test_six_modules_end_to_end_and_security_guards(tmp_path: Path, monkeypatch) -> None:
    with _make_app_client(tmp_path, auth_mode="on", monkeypatch=monkeypatch) as client:
        csrf = _setup_and_login(client)
        headers = {CSRF_HEADER_NAME: csrf}

        # 1. Knowledge Base CRUD + upload security + BM25 search
        kb = client.post(
            "/api/v1/admin/knowledge-bases",
            json={"name": "产品FAQ", "description": "演示问答库", "top_k": 3},
            headers=headers,
        ).json()["knowledge_base"]
        kb_id = kb["id"]

        # Reject bad extensions and path traversal
        for bad_name in ("../escape.md", "malware.exe", "script.sh"):
            bad_up = client.post(
                f"/api/v1/admin/knowledge-bases/{kb_id}/docs",
                files={"file": (bad_name, b"hello", "text/plain")},
                headers=headers,
            )
            assert bad_up.status_code == 422, f"{bad_name} should return 422, got {bad_up.status_code}"

        # Reject non-UTF-8
        bad_utf8 = client.post(
            f"/api/v1/admin/knowledge-bases/{kb_id}/docs",
            files={"file": ("bad.txt", b"\xff\xfe\x00\x80", "text/plain")},
            headers=headers,
        )
        assert bad_utf8.status_code == 422

        # Reject oversized (>2 MiB)
        big_up = client.post(
            f"/api/v1/admin/knowledge-bases/{kb_id}/docs",
            files={"file": ("big.md", b"a" * (2 * 1024 * 1024 + 10), "text/markdown")},
            headers=headers,
        )
        assert big_up.status_code == 422

        # Valid upload + BM25 hit test
        md_content = "# 退款政策\n支持 7 天无理由退款，请联系客服邮箱处理。\n".encode("utf-8")
        doc_resp = client.post(
            f"/api/v1/admin/knowledge-bases/{kb_id}/docs",
            files={"file": ("refund.md", md_content, "text/markdown")},
            headers=headers,
        )
        assert doc_resp.status_code == 201, doc_resp.text
        doc_id = doc_resp.json()["doc"]["id"]

        hits_resp = client.post(
            f"/api/v1/admin/knowledge-bases/{kb_id}/search",
            json={"query": "退款政策", "top_k": 3},
            headers=headers,
        )
        assert hits_resp.status_code == 200
        hits = hits_resp.json()["hits"]
        assert len(hits) >= 1
        assert hits[0]["source"] == "refund.md"
        assert hits[0]["score"] > 0

        # Online edit doc reloads index immediately
        upd_doc = client.put(
            f"/api/v1/admin/knowledge-bases/{kb_id}/docs/{doc_id}",
            json={"content": "# 保修说明\n设备享有一年整机质保服务。\n"},
            headers=headers,
        )
        assert upd_doc.status_code == 200
        hits2 = client.post(
            f"/api/v1/admin/knowledge-bases/{kb_id}/search",
            json={"query": "保修"},
            headers=headers,
        ).json()["hits"]
        assert any("保修" in h["title"] for h in hits2)

        # 2. Avatars: list + zip-slip blocked + valid import + cannot delete builtin
        avs = client.get("/api/v1/admin/avatars").json()["avatars"]
        builtin_av = next(a for a in avs if a["source_type"] == "builtin")
        assert client.delete(f"/api/v1/admin/avatars/{builtin_av['id']}", headers=headers).status_code == 422

        evil_zip = _make_zip_bytes({"../../evil.mp4": b"fake"})
        assert (
            client.post(
                "/api/v1/admin/avatars/import",
                data={"display_name": "恶意包", "avatar_key": "evil_pack"},
                files={"file": ("evil.zip", evil_zip, "application/zip")},
                headers=headers,
            ).status_code
            == 422
        )

        bad_ext_zip = _make_zip_bytes({"payload.sh": b"#!/bin/sh\necho hi"})
        assert (
            client.post(
                "/api/v1/admin/avatars/import",
                data={"display_name": "脚本包", "avatar_key": "sh_pack"},
                files={"file": ("sh.zip", bad_ext_zip, "application/zip")},
                headers=headers,
            ).status_code
            == 422
        )

        valid_zip = _make_zip_bytes({"demo_idle.mp4": b"\x00\x00\x00\x18ftypmp42fake"})
        imp_resp = client.post(
            "/api/v1/admin/avatars/import",
            data={"display_name": "测试导入形象", "avatar_key": "test_imported_01"},
            files={"file": ("avatar_pack.zip", valid_zip, "application/zip")},
            headers=headers,
        )
        assert imp_resp.status_code == 201, imp_resp.text
        imported_av = imp_resp.json()["avatar"]
        assert imported_av["source_type"] == "local_import"
        assert imported_av["state_count"] == 1

        # 3. Voices: create custom edge_tts; reject f5_tts/qwen3_tts in P1
        bad_vc = client.post(
            "/api/v1/admin/voices",
            json={
                "voice_key": "my_clone",
                "display_name": "Clone",
                "provider": "f5_tts",
                "provider_voice": "custom",
            },
            headers=headers,
        )
        assert bad_vc.status_code == 422

        vc_resp = client.post(
            "/api/v1/admin/voices",
            json={
                "voice_key": "custom_zh_fast",
                "display_name": "晓晓加速版",
                "provider": "edge_tts",
                "provider_voice": "zh-CN-XiaoxiaoNeural",
                "language": "zh",
                "rate": "+10%",
            },
            headers=headers,
        )
        assert vc_resp.status_code == 201
        custom_voice = vc_resp.json()["voice"]

        # 4. Roles: create role binding imported avatar + custom voice + KB, set default
        role_resp = client.post(
            "/api/v1/admin/roles",
            json={
                "name": "客服专员",
                "avatar_id": imported_av["id"],
                "voice_id": custom_voice["id"],
                "knowledge_base_id": kb_id,
                "system_prompt": "你是耐心友好的客服专员。",
                "opening_line": "你好，有什么可以帮您？",
            },
            headers=headers,
        )
        assert role_resp.status_code == 201, role_resp.text
        role = role_resp.json()["role"]

        def_resp = client.post(f"/api/v1/admin/roles/{role['id']}/set-default", headers=headers)
        assert def_resp.status_code == 200
        assert def_resp.json()["role"]["is_default"] is True

        # Session accepts role_id
        sess = client.post("/api/v1/session", json={"backend": "mock", "role_id": role["id"]})
        assert sess.status_code == 200
        assert sess.json()["role_id"] == role["id"]

        # 5. Devices: create, heartbeat, device token isolated from admin, remote role switch, rotate, revoke
        dev_resp = client.post(
            "/api/v1/admin/devices",
            json={"device_name": "展厅屏 A1", "device_type": "display_screen", "role_id": role["id"]},
            headers=headers,
        )
        assert dev_resp.status_code == 201
        dev_id = dev_resp.json()["device"]["id"]
        dev_token = dev_resp.json()["device_token"]
        assert dev_token.startswith("tad_")

        # Listing devices must NOT return plaintext token
        dev_list = client.get("/api/v1/admin/devices").json()["devices"]
        assert dev_token not in str(dev_list)

        # Device token cannot access admin API (test without admin session cookie)
        saved_cookies = dict(client.cookies)
        client.cookies.clear()
        try:
            assert (
                client.get("/api/v1/admin/roles", headers={"Authorization": f"Bearer {dev_token}"}).status_code
                == 401
            )
        finally:
            for k, v in saved_cookies.items():
                client.cookies.set(k, v)

        # Heartbeat switches status -> online
        hb = client.post(
            "/api/v1/device/heartbeat",
            json={"client_version": "1.0.0", "role_id": role["id"]},
            headers={"Authorization": f"Bearer {dev_token}"},
        )
        assert hb.status_code == 200
        assert hb.json()["ok"] is True
        assert hb.json()["assigned_role"]["id"] == role["id"]

        dev_after_hb = client.get("/api/v1/admin/devices").json()["devices"][0]
        assert dev_after_hb["status"] == "online"

        # Remote role switch via pending_role_id
        old_default_id = "role_default"
        switch = client.post(
            f"/api/v1/admin/devices/{dev_id}/role",
            json={"role_id": old_default_id},
            headers=headers,
        )
        assert switch.status_code == 200
        hb2 = client.post(
            "/api/v1/device/heartbeat",
            json={"client_version": "1.0.0", "role_id": role["id"]},
            headers={"Authorization": f"Bearer {dev_token}"},
        )
        assert hb2.json()["pending_role_id"] == old_default_id

        # Device confirms switch -> /api/v1/device/role returns new role without API keys
        client.post(
            "/api/v1/device/heartbeat",
            json={"client_version": "1.0.0", "role_id": old_default_id},
            headers={"Authorization": f"Bearer {dev_token}"},
        )
        dev_role = client.get(
            "/api/v1/device/role",
            headers={"Authorization": f"Bearer {dev_token}"},
        )
        assert dev_role.status_code == 200
        assert dev_role.json()["role"]["id"] == old_default_id
        assert "api_key" not in str(dev_role.json()).lower()

        # Rotate token invalidates old token
        rot = client.post(f"/api/v1/admin/devices/{dev_id}/rotate-token", headers=headers)
        assert rot.status_code == 200
        new_token = rot.json()["device_token"]
        assert client.get("/api/v1/device/role", headers={"Authorization": f"Bearer {dev_token}"}).status_code == 401
        assert client.get("/api/v1/device/role", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200

        # Revoke returns 401
        assert client.post(f"/api/v1/admin/devices/{dev_id}/revoke", headers=headers).status_code == 200
        assert client.get("/api/v1/device/role", headers={"Authorization": f"Bearer {new_token}"}).status_code == 401

        # 6. Worker health & Settings (non-sensitive persisted, API key memory-only)
        wh = client.get("/api/v1/admin/workers/health")
        assert wh.status_code == 200
        assert "local_gpu" in wh.json()
        assert "worker" in wh.json()

        put_s = client.put(
            "/api/v1/admin/settings",
            json={
                "runtime.llm_model": "deepseek-chat",
                "ui.lang": "zh",
                "api_key": "sk-volatile-test-key-123456",
            },
            headers=headers,
        )
        assert put_s.status_code == 200
        assert put_s.json()["api_key_persisted"] is False

        with sqlite3.connect(tmp_path / "talkalive.db") as conn:
            dump = str(conn.execute("SELECT * FROM settings").fetchall())
            assert "sk-volatile-test-key-123456" not in dump
            assert "deepseek-chat" in dump


def test_no_auth_loopback_allows_config_and_ws_config_guard(tmp_path: Path, monkeypatch) -> None:
    with _make_app_client(tmp_path, auth_mode="off", monkeypatch=monkeypatch) as client:
        r = client.post("/api/v1/config", json={"model": "local-ollama"})
        assert r.status_code == 200
        assert r.json()["model"] == "local-ollama"
        assert client.get("/api/v1/admin/roles").status_code == 200

    with _make_app_client(tmp_path / "auth_on", auth_mode="on", monkeypatch=monkeypatch) as client:
        _setup_and_login(client)
        client.cookies.clear()
        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            ws.send_json({"type": "config", "api_key": "sk-unauthorized-ws"})
            ack = ws.receive_json()
            assert ack["kind"] == "error"
            assert ack["metadata"]["code"] == "AUTH_REQUIRED"
