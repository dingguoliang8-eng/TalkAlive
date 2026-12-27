"""End-to-end API tests for TalkAlive Studio (zero-login local, single-token guard, 6 modules, Device Bearer)."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from runtime.admin.security import ADMIN_TOKEN_COOKIE_NAME, ADMIN_TOKEN_HEADER_NAME
from runtime.config import load_config
from runtime.server import create_app


def _make_app_client(tmp_path: Path, *, admin_token: str = "", monkeypatch=None) -> TestClient:
    if monkeypatch is not None:
        monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "talkalive.db"))
        if admin_token:
            monkeypatch.setenv("TALKALIVE_ADMIN_TOKEN", admin_token)
        else:
            monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    cfg = load_config()
    cfg.admin.db_path = str(tmp_path / "talkalive.db")
    cfg.admin.admin_token = admin_token
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    cfg.lipsync.backend = "mock"
    app = create_app(cfg)
    app.state.runtime.store.base_dir = Path(__file__).resolve().parent.parent
    return TestClient(app, base_url="http://127.0.0.1:8000")


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_local_zero_login_removed_auth_routes_and_same_origin(tmp_path: Path, monkeypatch) -> None:
    with _make_app_client(tmp_path, admin_token="", monkeypatch=monkeypatch) as client:
        # /admin opens directly with zero login / zero redirect
        admin_page = client.get("/admin", follow_redirects=False)
        assert admin_page.status_code == 200
        assert "logoutBtn" not in admin_page.text

        # Status reports auth_mode=none with no username/password/csrf/setup fields
        st = client.get("/api/v1/admin/status")
        assert st.status_code == 200
        body = st.json()
        assert body["auth_mode"] == "none"
        assert body["authorized"] is True
        for forbidden in ("username", "password", "setup_required", "csrf_token"):
            assert forbidden not in body

        # Old login/setup pages and auth endpoints are removed
        for path in ("/setup", "/admin/login", "/api/v1/auth/state", "/api/v1/auth/me"):
            assert client.get(path, follow_redirects=False).status_code == 404
        for path in ("/api/v1/auth/setup", "/api/v1/auth/login", "/api/v1/auth/logout"):
            assert client.post(path, json={}).status_code in {404, 405}

        # Direct admin GET works with zero auth
        roles_resp = client.get("/api/v1/admin/roles")
        assert roles_resp.status_code == 200
        assert len(roles_resp.json()["roles"]) == 1

        # Cross-origin mutations are blocked even in local zero-login mode
        bad_origin = client.post(
            "/api/v1/admin/knowledge-bases",
            json={"name": "跨站测试库"},
            headers={"Origin": "https://evil.example.com"},
        )
        assert bad_origin.status_code == 403
        assert bad_origin.json()["code"] == "ORIGIN_INVALID"

        bad_cfg_origin = client.post(
            "/api/v1/config",
            json={"model": "evil"},
            headers={"Origin": "https://evil.example.com"},
        )
        assert bad_cfg_origin.status_code == 403

        # Same-origin /api/v1/config works and keeps API key memory-only
        cfg_ok = client.post(
            "/api/v1/config",
            json={"model": "gpt-4o-mini", "api_key": "sk-test-memory-only-999999"},
        )
        assert cfg_ok.status_code == 200
        assert cfg_ok.json()["has_llm_key"] is True

        # Public status is sanitized
        pub_status = client.get("/api/v1/status").json()
        assert "sk-test-memory-only-999999" not in str(pub_status)
        assert "devices" not in pub_status
        assert "admins" not in pub_status
        assert pub_status["auth_mode"] == "none"
        assert pub_status["runtime_mode"]["mode"] == "mock"
        assert len(pub_status["roles"]) == 1

        # SQLite contains zero plaintext API key
        db_bytes = (tmp_path / "talkalive.db").read_bytes()
        assert b"sk-test-memory-only-999999" not in db_bytes


def test_six_modules_end_to_end_and_security_guards(tmp_path: Path, monkeypatch) -> None:
    with _make_app_client(tmp_path, admin_token="", monkeypatch=monkeypatch) as client:
        # 1. Knowledge Base CRUD + upload security + BM25 search
        kb = client.post(
            "/api/v1/admin/knowledge-bases",
            json={"name": "产品FAQ", "description": "演示问答库", "top_k": 3},
        ).json()["knowledge_base"]
        kb_id = kb["id"]

        for bad_name in ("../escape.md", "malware.exe", "script.sh"):
            bad_up = client.post(
                f"/api/v1/admin/knowledge-bases/{kb_id}/docs",
                files={"file": (bad_name, b"hello", "text/plain")},
            )
            assert bad_up.status_code == 422, f"{bad_name} should return 422, got {bad_up.status_code}"

        bad_utf8 = client.post(
            f"/api/v1/admin/knowledge-bases/{kb_id}/docs",
            files={"file": ("bad.txt", b"\xff\xfe\x00\x80", "text/plain")},
        )
        assert bad_utf8.status_code == 422

        big_up = client.post(
            f"/api/v1/admin/knowledge-bases/{kb_id}/docs",
            files={"file": ("big.md", b"a" * (2 * 1024 * 1024 + 10), "text/markdown")},
        )
        assert big_up.status_code == 422

        md_content = "# 退款政策\n支持 7 天无理由退款，请联系客服邮箱处理。\n".encode("utf-8")
        doc_resp = client.post(
            f"/api/v1/admin/knowledge-bases/{kb_id}/docs",
            files={"file": ("refund.md", md_content, "text/markdown")},
        )
        assert doc_resp.status_code == 201, doc_resp.text
        doc_id = doc_resp.json()["doc"]["id"]

        hits_resp = client.post(
            f"/api/v1/admin/knowledge-bases/{kb_id}/search",
            json={"query": "退款政策", "top_k": 3},
        )
        assert hits_resp.status_code == 200
        hits = hits_resp.json()["hits"]
        assert len(hits) >= 1
        assert hits[0]["source"] == "refund.md"
        assert hits[0]["score"] > 0

        upd_doc = client.put(
            f"/api/v1/admin/knowledge-bases/{kb_id}/docs/{doc_id}",
            json={"content": "# 保修说明\n设备享有一年整机质保服务。\n"},
        )
        assert upd_doc.status_code == 200
        hits2 = client.post(
            f"/api/v1/admin/knowledge-bases/{kb_id}/search",
            json={"query": "保修"},
        ).json()["hits"]
        assert any("保修" in h["title"] for h in hits2)

        # 2. Avatars: list + zip-slip blocked + valid import + cannot delete builtin
        avs = client.get("/api/v1/admin/avatars").json()["avatars"]
        builtin_av = next(a for a in avs if a["source_type"] == "builtin")
        assert client.delete(f"/api/v1/admin/avatars/{builtin_av['id']}").status_code == 422

        evil_zip = _make_zip_bytes({"../../evil.mp4": b"fake"})
        assert (
            client.post(
                "/api/v1/admin/avatars/import",
                data={"display_name": "恶意包", "avatar_key": "evil_pack"},
                files={"file": ("evil.zip", evil_zip, "application/zip")},
            ).status_code
            == 422
        )

        bad_ext_zip = _make_zip_bytes({"payload.sh": b"#!/bin/sh\necho hi"})
        assert (
            client.post(
                "/api/v1/admin/avatars/import",
                data={"display_name": "脚本包", "avatar_key": "sh_pack"},
                files={"file": ("sh.zip", bad_ext_zip, "application/zip")},
            ).status_code
            == 422
        )

        valid_zip = _make_zip_bytes({"demo_idle.mp4": b"\x00\x00\x00\x18ftypmp42fake"})
        imp_resp = client.post(
            "/api/v1/admin/avatars/import",
            data={"display_name": "测试导入形象", "avatar_key": "test_imported_01"},
            files={"file": ("avatar_pack.zip", valid_zip, "application/zip")},
        )
        assert imp_resp.status_code == 201, imp_resp.text
        imported_av = imp_resp.json()["avatar"]
        assert imported_av["source_type"] == "local_import"
        assert imported_av["state_count"] == 1

        # 3. Voices
        bad_vc = client.post(
            "/api/v1/admin/voices",
            json={
                "voice_key": "my_unknown",
                "display_name": "Unknown",
                "provider": "nonexistent_tts",
                "provider_voice": "custom",
            },
        )
        assert bad_vc.status_code == 422

        clone_vc = client.post(
            "/api/v1/admin/voices",
            json={
                "voice_key": "my_clone_f5",
                "display_name": "F5 Clone",
                "provider": "f5_tts",
                "provider_voice": "host_a",
            },
        )
        assert clone_vc.status_code == 201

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
        )
        assert vc_resp.status_code == 201
        custom_voice = vc_resp.json()["voice"]

        # 4. Roles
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
        )
        assert role_resp.status_code == 201, role_resp.text
        role = role_resp.json()["role"]

        def_resp = client.post(f"/api/v1/admin/roles/{role['id']}/set-default")
        assert def_resp.status_code == 200
        assert def_resp.json()["role"]["is_default"] is True

        sess = client.post("/api/v1/session", json={"backend": "mock", "role_id": role["id"]})
        assert sess.status_code == 200
        assert sess.json()["role_id"] == role["id"]

        # 5. Devices
        dev_resp = client.post(
            "/api/v1/admin/devices",
            json={"device_name": "展厅屏 A1", "device_type": "display_screen", "role_id": role["id"]},
        )
        assert dev_resp.status_code == 201
        dev_id = dev_resp.json()["device"]["id"]
        dev_token = dev_resp.json()["device_token"]
        assert dev_token.startswith("tad_")

        dev_list = client.get("/api/v1/admin/devices").json()["devices"]
        assert dev_token not in str(dev_list)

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

        old_default_id = "role_default"
        switch = client.post(
            f"/api/v1/admin/devices/{dev_id}/role",
            json={"role_id": old_default_id},
        )
        assert switch.status_code == 200
        hb2 = client.post(
            "/api/v1/device/heartbeat",
            json={"client_version": "1.0.0", "role_id": role["id"]},
            headers={"Authorization": f"Bearer {dev_token}"},
        )
        assert hb2.json()["pending_role_id"] == old_default_id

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

        rot = client.post(f"/api/v1/admin/devices/{dev_id}/rotate-token")
        assert rot.status_code == 200
        new_token = rot.json()["device_token"]
        assert client.get("/api/v1/device/role", headers={"Authorization": f"Bearer {dev_token}"}).status_code == 401
        assert client.get("/api/v1/device/role", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200

        assert client.post(f"/api/v1/admin/devices/{dev_id}/revoke").status_code == 200
        assert client.get("/api/v1/device/role", headers={"Authorization": f"Bearer {new_token}"}).status_code == 401

        # 6. Worker health & Settings (secret guard)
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
        )
        assert put_s.status_code == 200
        assert put_s.json()["api_key_persisted"] is False

        with sqlite3.connect(tmp_path / "talkalive.db") as conn:
            dump = str(conn.execute("SELECT * FROM settings").fetchall())
            assert "sk-volatile-test-key-123456" not in dump
            assert "deepseek-chat" in dump


def test_single_admin_token_guard_http_cookie_origin_and_ws(tmp_path: Path, monkeypatch) -> None:
    token = "ta-admin-secret-token-2026"
    with _make_app_client(tmp_path / "tok", admin_token=token, monkeypatch=monkeypatch) as client:
        # /admin serves SPA directly (in-page token prompt, never redirects to /admin/login)
        page = client.get("/admin", follow_redirects=False)
        assert page.status_code == 200

        # Status reports token mode & unauthorized
        st0 = client.get("/api/v1/admin/status").json()
        assert st0 == {"auth_mode": "token", "authorized": False}

        # Missing / wrong token rejected with 401
        assert client.get("/api/v1/admin/roles").status_code == 401
        assert client.post("/api/v1/config", json={"model": "x"}).status_code == 401
        assert (
            client.get(
                "/api/v1/admin/roles",
                headers={ADMIN_TOKEN_HEADER_NAME: "wrong-token"},
            ).status_code
            == 401
        )

        # Device token cannot access admin API
        dev_res = client.post(
            "/api/v1/admin/devices",
            json={"device_name": "Kiosk", "device_type": "web_kiosk"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert dev_res.status_code == 201
        dev_token = dev_res.json()["device_token"]
        assert (
            client.get(
                "/api/v1/admin/roles",
                headers={"Authorization": f"Bearer {dev_token}"},
            ).status_code
            == 401
        )

        # Both Bearer and X-Admin-Token work
        assert (
            client.get(
                "/api/v1/admin/roles",
                headers={"Authorization": f"Bearer {token}"},
            ).status_code
            == 200
        )
        assert (
            client.get(
                "/api/v1/admin/roles",
                headers={ADMIN_TOKEN_HEADER_NAME: token},
            ).status_code
            == 200
        )

        # Cross-origin mutation rejected even with valid token
        assert (
            client.post(
                "/api/v1/admin/knowledge-bases",
                json={"name": "EvilKB"},
                headers={
                    ADMIN_TOKEN_HEADER_NAME: token,
                    "Origin": "https://evil.example.com",
                },
            ).status_code
            == 403
        )

        # ?token= on /admin writes HttpOnly cookie and strips token via 302 redirect
        redir = client.get(f"/admin?token={token}", follow_redirects=False)
        assert redir.status_code == 302
        assert redir.headers["location"] == "/admin"
        assert ADMIN_TOKEN_COOKIE_NAME in redir.headers.get("set-cookie", "")
        assert "httponly" in redir.headers.get("set-cookie", "").lower()

        # Subsequent cookie-authenticated requests succeed
        assert client.get("/api/v1/admin/status").json() == {"auth_mode": "token", "authorized": True}
        assert client.get("/api/v1/admin/roles").status_code == 200

        # WebSocket fail-closed: anonymous rejected with 4401, device token rejected on config, admin cookie accepted
        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        saved_cookie = client.cookies.get(ADMIN_TOKEN_COOKIE_NAME)
        client.cookies.clear()
        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            with pytest.raises(Exception) as exc_info:
                ws.receive_json()
            assert getattr(exc_info.value, "code", None) == 4401

        dev_sid = client.post(
            "/api/v1/session",
            json={"backend": "mock"},
            headers={"Authorization": f"Bearer {dev_token}"},
        ).json()["session_id"]
        with client.websocket_connect(
            f"/ws/chat/{dev_sid}",
            headers={"Authorization": f"Bearer {dev_token}"},
        ) as ws:
            ws.send_json({"type": "config", "api_key": "sk-unauthorized-ws"})
            ack = ws.receive_json()
            assert ack["kind"] == "error"
            assert ack["metadata"]["code"] == "ADMIN_TOKEN_REQUIRED"

        assert saved_cookie
        client.cookies.set(ADMIN_TOKEN_COOKIE_NAME, saved_cookie)
        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            ws.send_json({"type": "config", "model": "local-vllm"})
            ack = ws.receive_json()
            assert ack["kind"] == "config.updated"
            assert ack["metadata"]["model"] == "local-vllm"


def test_avatar_import_auto_key_scene_and_backcompat(tmp_path: Path, monkeypatch) -> None:
    import json
    import re

    with _make_app_client(tmp_path, admin_token="", monkeypatch=monkeypatch) as client:
        valid_zip = _make_zip_bytes({"demo_idle.mp4": b"\x00\x00\x00\x18ftypmp42fake"})

        # 1. Omit avatar_key + specify scene="livestream_host"
        resp1 = client.post(
            "/api/v1/admin/avatars/import",
            data={"display_name": "直播女主播", "scene": "livestream_host"},
            files={"file": ("host.zip", valid_zip, "application/zip")},
        )
        assert resp1.status_code == 201, resp1.text
        av1 = resp1.json()["avatar"]
        assert re.fullmatch(r"av_[0-9a-f]{8}", av1["avatar_key"]), av1["avatar_key"]
        assert av1["manifest"]["scene"] == "livestream_host"
        assert av1["manifest"]["scene_preset"] == "livestream_host"

        # Persisted on disk in manifest.json
        manifest_path = client.app.state.runtime.data_root / "avatars" / av1["avatar_key"] / "manifest.json"
        assert manifest_path.is_file(), f"Missing manifest at {manifest_path}"
        disk_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert disk_manifest["scene"] == "livestream_host"
        assert disk_manifest["scene_preset"] == "livestream_host"

        # 2. Second import with empty avatar_key + invalid scene -> unique key & normalized to "custom"
        resp2 = client.post(
            "/api/v1/admin/avatars/import",
            data={"display_name": "自定义测试", "avatar_key": "   ", "scene": "invalid_scene_xyz"},
            files={"file": ("custom.zip", valid_zip, "application/zip")},
        )
        assert resp2.status_code == 201, resp2.text
        av2 = resp2.json()["avatar"]
        assert re.fullmatch(r"av_[0-9a-f]{8}", av2["avatar_key"]), av2["avatar_key"]
        assert av2["avatar_key"] != av1["avatar_key"]
        assert av2["manifest"]["scene"] == "custom"
        assert av2["manifest"]["scene_preset"] == "custom"

        # 3. Verify list endpoint returns both with resolved scene values
        listed = {a["id"]: a for a in client.get("/api/v1/admin/avatars").json()["avatars"]}
        assert listed[av1["id"]]["manifest"]["scene"] == "livestream_host"
        assert listed[av1["id"]]["manifest"]["scene_preset"] == "livestream_host"
        assert listed[av2["id"]]["manifest"]["scene"] == "custom"
        assert listed[av2["id"]]["manifest"]["scene_preset"] == "custom"

        # 4. Backward compatibility: explicit avatar_key + default scene
        resp3 = client.post(
            "/api/v1/admin/avatars/import",
            data={"display_name": "旧调用兼容形象", "avatar_key": "legacy_explicit_01"},
            files={"file": ("legacy.zip", valid_zip, "application/zip")},
        )
        assert resp3.status_code == 201, resp3.text
        av3 = resp3.json()["avatar"]
        assert av3["avatar_key"] == "legacy_explicit_01"
        assert av3["manifest"]["scene"] == "custom"
        assert av3["manifest"]["scene_preset"] == "custom"
