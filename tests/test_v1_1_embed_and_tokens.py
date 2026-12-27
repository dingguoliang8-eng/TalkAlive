"""TDD tests for TalkAlive v1.1 Sprint A: fail-closed public auth, tast_* short-lived session tokens, Origin & concurrency guards."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from runtime.admin.security import ADMIN_TOKEN_HEADER_NAME
from runtime.config import load_config
from runtime.server import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_cfg(tmp_path: Path, *, admin_token: str = "ta-admin-embed-secret"):
    cfg = load_config(REPO_ROOT / "config" / "talkalive.example.yaml")
    cfg.server.host = "127.0.0.1"
    cfg.admin.admin_token = admin_token
    cfg.admin.db_path = str(tmp_path / "studio.db")
    cfg.lipsync.backend = "mock"
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    return cfg


def test_session_token_minting_requires_admin_only_and_enforces_512_cap(tmp_path: Path) -> None:
    admin_tok = "ta-admin-only-mint"
    app = create_app(_make_cfg(tmp_path, admin_token=admin_tok))
    admin_hdr = {ADMIN_TOKEN_HEADER_NAME: admin_tok}

    with TestClient(app) as client:
        state = app.state.runtime
        default_role = state.store.get_default_role()
        assert default_role is not None

        # Create a device (tad_*) to prove tad_* CANNOT mint tast_*
        dev_tok = client.post(
            "/api/v1/admin/devices",
            headers=admin_hdr,
            json={"device_name": "Lobby-1", "device_type": "web_kiosk", "role_id": default_role["id"]},
        ).json()["device_token"]

        # 1. Anonymous cannot mint -> 401
        r_anon = client.post("/api/v1/session/token", json={"role_id": default_role["id"]})
        assert r_anon.status_code == 401

        # 2. tad_* device token cannot mint -> 403 ADMIN_TOKEN_REQUIRED
        r_dev = client.post(
            "/api/v1/session/token",
            headers={"Authorization": f"Bearer {dev_tok}"},
            json={"role_id": default_role["id"]},
        )
        assert r_dev.status_code == 403
        assert r_dev.json()["code"] == "ADMIN_TOKEN_REQUIRED"

        # 3. Admin mints tast_* successfully (default allow_speak_inject=False)
        r_ok = client.post(
            "/api/v1/session/token",
            headers=admin_hdr,
            json={
                "role_id": default_role["id"],
                "expires_in_s": 300,
                "max_duration_s": 1800,
                "allowed_origins": ["https://partner.example.com"],
            },
        )
        assert r_ok.status_code == 201, r_ok.text
        data = r_ok.json()
        assert data["token"].startswith("tast_")
        assert data["token_prefix"].startswith("tast_")
        assert data["role_id"] == default_role["id"]
        assert data["allowed_origins"] == ["https://partner.example.com"]
        assert data["allow_speak_inject"] is False
        assert data["max_duration_s"] == 1800

        # 4. tast_* itself cannot mint another tast_* -> 403
        r_st = client.post(
            "/api/v1/session/token",
            headers={"Authorization": f"Bearer {data['token']}", "Origin": "https://partner.example.com"},
            json={"role_id": default_role["id"]},
        )
        assert r_st.status_code == 403
        assert r_st.json()["code"] == "ADMIN_TOKEN_REQUIRED"

        # 5. Capacity cap (default 512; shrink in test to verify 429 + lazy pruning)
        assert state.max_session_tokens == 512
        state.max_session_tokens = 2
        r2 = client.post("/api/v1/session/token", headers=admin_hdr, json={"role_id": default_role["id"]})
        assert r2.status_code == 201
        r3 = client.post("/api/v1/session/token", headers=admin_hdr, json={"role_id": default_role["id"]})
        assert r3.status_code == 429
        assert r3.json()["code"] == "SESSION_TOKEN_CAPACITY_EXCEEDED"

        # Expire one token -> lazy pruning frees slot so next mint succeeds
        first_rec = next(iter(state.session_tokens.values()))
        first_rec.expires_ts = time.monotonic() - 1.0
        r4 = client.post("/api/v1/session/token", headers=admin_hdr, json={"role_id": default_role["id"]})
        assert r4.status_code == 201


def test_session_token_origin_allowlist_concurrency_role_lock_and_speak_guard(tmp_path: Path) -> None:
    admin_tok = "ta-admin-embed-guards"
    app = create_app(_make_cfg(tmp_path, admin_token=admin_tok))
    admin_hdr = {ADMIN_TOKEN_HEADER_NAME: admin_tok}

    with TestClient(app) as client:
        state = app.state.runtime
        role_a = state.store.get_default_role()
        assert role_a is not None
        # Set role-level allowed_origins to test inheritance
        client.put(
            f"/api/v1/admin/roles/{role_a['id']}",
            headers=admin_hdr,
            json={"allowed_origins": ["https://site.example.com"]},
        )
        role_b = client.post(
            "/api/v1/admin/roles/from-preset",
            headers=admin_hdr,
            json={"preset_key": "preset_web_concierge", "lang": "zh"},
        ).json()["role"]

        # Public fail-closed: anonymous rejected on /session, /tts/preview, /asr/transcribe
        assert client.post("/api/v1/session", json={"backend": "mock"}).status_code == 401
        assert client.post("/api/v1/tts/preview", json={"text": "hi"}).status_code == 401
        assert (
            client.post(
                "/api/v1/asr/transcribe",
                files={"file": ("a.pcm", b"\x00\x00" * 160, "application/octet-stream")},
            ).status_code
            == 401
        )

        # Mint token inheriting role_a allowed_origins
        mint = client.post(
            "/api/v1/session/token",
            headers=admin_hdr,
            json={"role_id": role_a["id"], "expires_in_s": 300},
        )
        assert mint.status_code == 201
        st_tok = mint.json()["token"]
        assert mint.json()["allowed_origins"] == ["https://site.example.com"]

        # Missing Origin, null Origin, and foreign Origin MUST ALL return 403 ORIGIN_NOT_ALLOWED
        for bad_hdrs in (
            {"Authorization": f"Bearer {st_tok}"},
            {"Authorization": f"Bearer {st_tok}", "Origin": "null"},
            {"Authorization": f"Bearer {st_tok}", "Origin": "https://evil.example.com"},
        ):
            resp = client.post("/api/v1/session", headers=bad_hdrs, json={"backend": "mock"})
            assert resp.status_code == 403, f"headers={bad_hdrs} got {resp.status_code} {resp.text}"
            assert resp.json()["code"] == "ORIGIN_NOT_ALLOWED"

        good_hdr = {"Authorization": f"Bearer {st_tok}", "Origin": "https://site.example.com"}

        # /api/v1/status trims roles to ONLY role_a
        st_resp = client.get("/api/v1/status", headers=good_hdr)
        assert st_resp.status_code == 200
        assert [r["id"] for r in st_resp.json()["roles"]] == [role_a["id"]]

        # Requesting role_b is blocked with 403 ROLE_LOCKED
        wrong_role = client.post(
            "/api/v1/session",
            headers=good_hdr,
            json={"backend": "mock", "role_id": role_b["id"]},
        )
        assert wrong_role.status_code == 403
        assert wrong_role.json()["code"] == "ROLE_LOCKED"

        # Valid session create succeeds
        s1 = client.post("/api/v1/session", headers=good_hdr, json={"backend": "mock"})
        assert s1.status_code == 200, s1.text
        sid1 = s1.json()["session_id"]
        assert s1.json()["role_id"] == role_a["id"]

        # Second concurrent session with same token -> 409 SESSION_CONCURRENCY_LIMIT
        s2 = client.post("/api/v1/session", headers=good_hdr, json={"backend": "mock"})
        assert s2.status_code == 409
        assert s2.json()["code"] == "SESSION_CONCURRENCY_LIMIT"

        # Default allow_speak_inject=False -> /speak returns 403 SPEAK_INJECT_FORBIDDEN
        sp = client.post(
            f"/api/v1/session/{sid1}/speak",
            headers=good_hdr,
            json={"text": "hello", "mode": "echo"},
        )
        assert sp.status_code == 403
        assert sp.json()["code"] == "SPEAK_INJECT_FORBIDDEN"

        # WS with missing/wrong Origin rejected with 4403
        with client.websocket_connect(f"/ws/chat/{sid1}?session_token={st_tok}") as ws_bad:
            with pytest.raises(Exception) as exc_info:
                ws_bad.receive_json()
            assert getattr(exc_info.value, "code", None) == 4403

        # WS with valid Origin connects; set_role & config are BOTH forbidden
        with client.websocket_connect(
            f"/ws/chat/{sid1}?session_token={st_tok}",
            headers={"Origin": "https://site.example.com"},
        ) as ws:
            ws.send_json({"type": "set_role", "role_id": role_b["id"]})
            ev1 = ws.receive_json()
            assert ev1["kind"] == "error"
            assert ev1["metadata"]["code"] == "ROLE_LOCKED"

            ws.send_json({"type": "config", "model": "gpt-4o"})
            ev2 = ws.receive_json()
            assert ev2["kind"] == "error"
            assert ev2["metadata"]["code"] in {"CONFIG_FORBIDDEN", "ADMIN_TOKEN_REQUIRED"}

        # Closing session releases concurrency slot
        assert client.delete(f"/api/v1/session/{sid1}", headers=good_hdr).status_code == 200
        s3 = client.post("/api/v1/session", headers=good_hdr, json={"backend": "mock"})
        assert s3.status_code == 200
