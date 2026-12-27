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


def test_p0_cross_site_iframe_origin_synergy_and_csp_frame_ancestors(tmp_path: Path) -> None:
    admin_tok = "ta-admin-p0-csp-iframe"
    app = create_app(_make_cfg(tmp_path, admin_token=admin_tok))
    admin_hdr = {ADMIN_TOKEN_HEADER_NAME: admin_tok}

    with TestClient(app) as client:
        role_a = app.state.runtime.store.get_default_role()
        assert role_a is not None
        client.put(
            f"/api/v1/admin/roles/{role_a['id']}",
            headers=admin_hdr,
            json={"allowed_origins": ["https://customer.example.com"]},
        )

        # 1. GET /?embed=1&role=<id> emits CSP frame-ancestors restricting framing to allowed_origins
        page = client.get(f"/?embed=1&role={role_a['id']}")
        assert page.status_code == 200
        csp = page.headers.get("content-security-policy", "")
        assert "frame-ancestors" in csp
        assert "https://customer.example.com" in csp

        # 2. Mint tast_* token inheriting allowed_origins
        st_tok = client.post(
            "/api/v1/session/token",
            headers=admin_hdr,
            json={"role_id": role_a["id"], "expires_in_s": 300},
        ).json()["token"]

        # 3. Same-origin iframe (Origin = TalkAlive's own http://testserver) WITH X-TalkAlive-Embed-Origin in allowlist succeeds!
        iframe_hdr = {
            "Authorization": f"Bearer {st_tok}",
            "Origin": "http://testserver",
            "Referer": f"http://testserver/?embed=1&role={role_a['id']}&parent_origin=https%3A%2F%2Fcustomer.example.com",
            "X-TalkAlive-Embed-Origin": "https://customer.example.com",
            "X-TalkAlive-Surface": "embed",
        }
        st_ok = client.get("/api/v1/status", headers=iframe_hdr)
        assert st_ok.status_code == 200, st_ok.text
        assert [r["id"] for r in st_ok.json()["roles"]] == [role_a["id"]]

        # Same-origin GET /status without Origin (browser omits Origin on same-origin GET) but with same-origin Referer + valid X-TalkAlive-Embed-Origin succeeds
        iframe_get_hdr = {k: v for k, v in iframe_hdr.items() if k != "Origin"}
        assert client.get("/api/v1/status", headers=iframe_get_hdr).status_code == 200

        sess_ok = client.post("/api/v1/session", headers=iframe_hdr, json={"backend": "mock"})
        assert sess_ok.status_code == 200, sess_ok.text
        sid = sess_ok.json()["session_id"]

        # WS from same-origin iframe carrying parent_origin in allowlist connects cleanly
        with client.websocket_connect(
            f"/ws/chat/{sid}?session_token={st_tok}&parent_origin=https%3A%2F%2Fcustomer.example.com",
            headers={"Origin": "http://testserver"},
        ) as ws:
            ws.send_json({"type": "ping", "ts": 7})
            assert ws.receive_json() == {"kind": "pong", "metadata": {"ts": 7}}

        # 4. Same-origin Origin WITHOUT X-TalkAlive-Embed-Origin or with evil embed origin is STILL 403
        assert (
            client.post(
                "/api/v1/session",
                headers={"Authorization": f"Bearer {st_tok}", "Origin": "http://testserver"},
                json={"backend": "mock"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/session",
                headers={
                    "Authorization": f"Bearer {st_tok}",
                    "Origin": "http://testserver",
                    "X-TalkAlive-Embed-Origin": "https://evil.example.com",
                },
                json={"backend": "mock"},
            ).status_code
            == 403
        )


def test_p1_session_token_role_lock_on_tts_asr_and_rehearsal_concurrency(tmp_path: Path) -> None:
    admin_tok = "ta-admin-p1-role-lock"
    app = create_app(_make_cfg(tmp_path, admin_token=admin_tok))
    admin_hdr = {ADMIN_TOKEN_HEADER_NAME: admin_tok}

    with TestClient(app) as client:
        state = app.state.runtime
        role_a = state.store.get_default_role()
        assert role_a is not None
        role_b = client.post(
            "/api/v1/admin/roles/from-preset",
            headers=admin_hdr,
            json={"preset_key": "preset_web_concierge", "lang": "zh"},
        ).json()["role"]

        st_tok = client.post(
            "/api/v1/session/token",
            headers=admin_hdr,
            json={
                "role_id": role_a["id"],
                "expires_in_s": 300,
                "allowed_origins": ["https://partner.example.com"],
            },
        ).json()["token"]
        st_hdr = {"Authorization": f"Bearer {st_tok}", "Origin": "https://partner.example.com"}

        # 1. /tts/preview: cross-role OR explicit provider/voice/config override MUST return 403 ROLE_LOCKED
        assert (
            client.post("/api/v1/tts/preview", headers=st_hdr, json={"text": "hi", "role_id": role_b["id"]}).status_code
            == 403
        )
        assert (
            client.post("/api/v1/tts/preview", headers=st_hdr, json={"text": "hi", "provider": "edge_tts"}).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/tts/preview", headers=st_hdr, json={"text": "hi", "voice_id": "voice_edge_en_aria"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/tts/preview", headers=st_hdr, json={"text": "hi", "tts_config_id": "mc_seed_tts_edge"}
            ).status_code
            == 403
        )
        # Omitted role_id is forced to locked role_a (no error -> 204 when tts=off or 200/502 if edge_tts)
        r_tts_ok = client.post("/api/v1/tts/preview", headers=st_hdr, json={"text": "hi"})
        assert r_tts_ok.status_code != 403

        # 2. /asr/transcribe: cross-role MUST return 403 ROLE_LOCKED
        r_asr_bad = client.post(
            f"/api/v1/asr/transcribe?role_id={role_b['id']}",
            headers=st_hdr,
            files={"file": ("a.pcm", b"\x00\x00" * 160, "application/octet-stream")},
        )
        assert r_asr_bad.status_code == 403
        assert r_asr_bad.json()["code"] == "ROLE_LOCKED"

        # 3. /demo/rehearsal MUST NOT bypass tast_* concurrency=1, role lock, or expires_at
        r_reh1 = client.post("/api/v1/demo/rehearsal", headers=st_hdr)
        assert r_reh1.status_code == 200, r_reh1.text
        sid1 = r_reh1.json()["session_id"]
        rec1 = state.sessions[sid1]
        assert rec1.locked_role_id == role_a["id"]
        assert rec1.expires_at is not None
        assert rec1.allowed_origins == ["https://partner.example.com"]

        # Second call without session_id MUST hit 409 SESSION_CONCURRENCY_LIMIT
        r_reh2 = client.post("/api/v1/demo/rehearsal", headers=st_hdr)
        assert r_reh2.status_code == 409, r_reh2.text
        assert r_reh2.json()["code"] == "SESSION_CONCURRENCY_LIMIT"

        # Reusing its own session_id is allowed
        r_reh_same = client.post(f"/api/v1/demo/rehearsal?session_id={sid1}", headers=st_hdr)
        assert r_reh_same.status_code == 200


def test_p1_kiosk_cookie_does_not_hijack_non_kiosk_embed_or_standard_surfaces(tmp_path: Path) -> None:
    # 1. Loopback none mode: lingering Kiosk cookie must NOT hijack embed or standard /status
    app_none = create_app(_make_cfg(tmp_path / "none", admin_token=""))
    with TestClient(app_none) as client:
        showroom = client.post(
            "/api/v1/admin/roles/from-preset",
            json={"preset_key": "preset_showroom_guide", "lang": "zh"},
        ).json()["role"]
        dev_tok = client.post(
            "/api/v1/admin/devices",
            json={"device_name": "K1", "device_type": "web_kiosk", "role_id": showroom["id"]},
        ).json()["device_token"]
        assert client.post("/api/v1/device/auth", json={"device_token": dev_tok}).status_code == 200

        # Kiosk surface sees ONLY showroom role
        st_kiosk = client.get("/api/v1/status", headers={"X-TalkAlive-Surface": "kiosk"}).json()
        assert [r["id"] for r in st_kiosk["roles"]] == [showroom["id"]]

        # Embed & standard surfaces are NOT hijacked by lingering Kiosk cookie
        st_embed = client.get("/api/v1/status", headers={"X-TalkAlive-Surface": "embed"}).json()
        assert len(st_embed["roles"]) >= 2
        st_std = client.get("/api/v1/status", headers={"X-TalkAlive-Surface": "standard"}).json()
        assert len(st_std["roles"]) >= 2

    # 2. Public token mode: embed surface without tast_* must NOT silently inherit Kiosk cookie
    admin_tok = "ta-admin-cookie-iso"
    admin_hdr = {ADMIN_TOKEN_HEADER_NAME: admin_tok}
    app_tok = create_app(_make_cfg(tmp_path / "tok", admin_token=admin_tok))
    with TestClient(app_tok) as client:
        showroom = client.post(
            "/api/v1/admin/roles/from-preset",
            headers=admin_hdr,
            json={"preset_key": "preset_showroom_guide", "lang": "zh"},
        ).json()["role"]
        dev_tok = client.post(
            "/api/v1/admin/devices",
            headers=admin_hdr,
            json={"device_name": "K2", "device_type": "web_kiosk", "role_id": showroom["id"]},
        ).json()["device_token"]
        assert client.post("/api/v1/device/auth", json={"device_token": dev_tok}).status_code == 200

        # Embed surface session creation without tast_* MUST return 401 (not silently use Kiosk cookie)
        sess_emb = client.post(
            "/api/v1/session",
            headers={"X-TalkAlive-Surface": "embed"},
            json={"backend": "mock"},
        )
        assert sess_emb.status_code == 401
        # Kiosk surface still works cleanly with its HttpOnly cookie
        sess_kiosk = client.post(
            "/api/v1/session",
            headers={"X-TalkAlive-Surface": "kiosk"},
            json={"backend": "mock"},
        )
        assert sess_kiosk.status_code == 200
        assert sess_kiosk.json()["role_id"] == showroom["id"]


def test_p0_embed_origin_bypass_paths_a_b_c_and_missing_referer_blocked(tmp_path: Path) -> None:
    admin_tok = "ta-admin-p0-bypass-hardening"
    app = create_app(_make_cfg(tmp_path, admin_token=admin_tok))
    admin_hdr = {ADMIN_TOKEN_HEADER_NAME: admin_tok}

    with TestClient(app) as client:
        state = app.state.runtime
        role_a = state.store.get_default_role()
        assert role_a is not None
        client.put(
            f"/api/v1/admin/roles/{role_a['id']}",
            headers=admin_hdr,
            json={"allowed_origins": ["https://customer.example.com"]},
        )
        # role_b has NO allowed_origins in DB
        role_b = client.post(
            "/api/v1/admin/roles/from-preset",
            headers=admin_hdr,
            json={"preset_key": "preset_web_concierge", "lang": "zh"},
        ).json()["role"]
        assert not role_b.get("allowed_origins")

        # Mint tast_a locked to role_a (inherits DB allowed_origins)
        tast_a = client.post(
            "/api/v1/session/token",
            headers=admin_hdr,
            json={"role_id": role_a["id"], "expires_in_s": 300},
        ).json()["token"]

        # Mint tast_c locked to role_b (DB allowed_origins=[], token-level allowed_origins ONLY)
        tast_c = client.post(
            "/api/v1/session/token",
            headers=admin_hdr,
            json={
                "role_id": role_b["id"],
                "expires_in_s": 300,
                "allowed_origins": ["https://customer.example.com"],
            },
        ).json()["token"]

        # --- Path A: unknown role or role with empty DB allowed_origins MUST emit frame-ancestors 'self' + XFO ---
        for url in (
            "/?embed=1&role=nonexistent_role&parent_origin=https%3A%2F%2Fcustomer.example.com",
            f"/?embed=1&role={role_b['id']}&parent_origin=https%3A%2F%2Fcustomer.example.com",
        ):
            r_page = client.get(url)
            assert r_page.status_code == 200
            assert r_page.headers.get("content-security-policy") == "frame-ancestors 'self'"
            assert r_page.headers.get("x-frame-options") == "SAMEORIGIN"
            assert r_page.headers.get("referrer-policy") == "strict-origin-when-cross-origin"

        # Path A API bypass attempt: Referer role != tast_a locked role_a -> MUST 403
        for bad_ref in (
            "http://testserver/?embed=1&role=nonexistent_role&parent_origin=https%3A%2F%2Fcustomer.example.com",
            f"http://testserver/?embed=1&role={role_b['id']}&parent_origin=https%3A%2F%2Fcustomer.example.com",
            "http://testserver/?embed=1&parent_origin=https%3A%2F%2Fcustomer.example.com",
            f"http://testserver/?embed=1&embed=0&role={role_a['id']}&parent_origin=https%3A%2F%2Fcustomer.example.com",
            f"http://testserver/?embed=0&embed=1&role={role_a['id']}&parent_origin=https%3A%2F%2Fcustomer.example.com",
        ):
            hdr = {
                "Authorization": f"Bearer {tast_a}",
                "Origin": "http://testserver",
                "Referer": bad_ref,
                "X-TalkAlive-Embed-Origin": "https://customer.example.com",
                "X-TalkAlive-Surface": "embed",
            }
            assert client.get("/api/v1/status", headers=hdr).status_code == 403
            r_sess = client.post("/api/v1/session", headers=hdr, json={"backend": "mock"})
            assert r_sess.status_code == 403
            assert r_sess.json()["code"] == "ORIGIN_NOT_ALLOWED"

        # --- Path B: omitting embed=1 MUST emit frame-ancestors 'self' + XFO, and Referer without embed=1 MUST 403 ---
        for url in (
            "/",
            f"/?role={role_a['id']}&parent_origin=https%3A%2F%2Fcustomer.example.com",
            f"/?kiosk=1&embed=1&role={role_a['id']}",
        ):
            r_page = client.get(url)
            assert r_page.status_code == 200
            assert r_page.headers.get("content-security-policy") == "frame-ancestors 'self'"
            assert r_page.headers.get("x-frame-options") == "SAMEORIGIN"

        no_embed_hdr = {
            "Authorization": f"Bearer {tast_a}",
            "Origin": "http://testserver",
            "Referer": f"http://testserver/?role={role_a['id']}&parent_origin=https%3A%2F%2Fcustomer.example.com",
            "X-TalkAlive-Embed-Origin": "https://customer.example.com",
            "X-TalkAlive-Surface": "standard",
        }
        assert client.get("/api/v1/status", headers=no_embed_hdr).status_code == 403
        assert client.post("/api/v1/session", headers=no_embed_hdr, json={"backend": "mock"}).status_code == 403

        # --- Missing Referer relying solely on Sec-Fetch-Site: same-origin MUST 403 ---
        sec_fetch_get_hdr = {
            "Authorization": f"Bearer {tast_a}",
            "Sec-Fetch-Site": "same-origin",
            "X-TalkAlive-Embed-Origin": "https://customer.example.com",
            "X-TalkAlive-Surface": "embed",
        }
        assert client.get("/api/v1/status", headers=sec_fetch_get_hdr).status_code == 403
        sec_fetch_post_hdr = {
            "Authorization": f"Bearer {tast_a}",
            "Origin": "http://testserver",
            "Sec-Fetch-Site": "same-origin",
            "X-TalkAlive-Embed-Origin": "https://customer.example.com",
            "X-TalkAlive-Surface": "embed",
        }
        assert client.post("/api/v1/session", headers=sec_fetch_post_hdr, json={"backend": "mock"}).status_code == 403

        # --- Path C: token-only allowlist (DB role allowed_origins=[]) MUST 403 on same-origin synergy ---
        path_c_hdr = {
            "Authorization": f"Bearer {tast_c}",
            "Origin": "http://testserver",
            "Referer": f"http://testserver/?embed=1&role={role_b['id']}&parent_origin=https%3A%2F%2Fcustomer.example.com",
            "X-TalkAlive-Embed-Origin": "https://customer.example.com",
            "X-TalkAlive-Surface": "embed",
        }
        assert client.get("/api/v1/status", headers=path_c_hdr).status_code == 403
        assert client.post("/api/v1/session", headers=path_c_hdr, json={"backend": "mock"}).status_code == 403
        # Direct cross-origin API call with Origin matching token allowlist still succeeds
        direct_c_hdr = {
            "Authorization": f"Bearer {tast_c}",
            "Origin": "https://customer.example.com",
        }
        assert client.get("/api/v1/status", headers=direct_c_hdr).status_code == 200

        # --- Legitimate cross-site iframe end-to-end: CSP has no XFO, HTTP with valid Referer succeeds, WS without Referer succeeds ---
        r_good_page = client.get(f"/?embed=1&role={role_a['id']}&parent_origin=https%3A%2F%2Fcustomer.example.com")
        assert r_good_page.status_code == 200
        assert r_good_page.headers.get("content-security-policy") == "frame-ancestors 'self' https://customer.example.com"
        assert "x-frame-options" not in {k.lower() for k in r_good_page.headers.keys()}
        assert r_good_page.headers.get("referrer-policy") == "strict-origin-when-cross-origin"

        good_iframe_hdr = {
            "Authorization": f"Bearer {tast_a}",
            "Origin": "http://testserver",
            "Referer": f"http://testserver/?embed=1&role={role_a['id']}&parent_origin=https%3A%2F%2Fcustomer.example.com",
            "X-TalkAlive-Embed-Origin": "https://customer.example.com",
            "X-TalkAlive-Surface": "embed",
        }
        assert client.get("/api/v1/status", headers=good_iframe_hdr).status_code == 200
        good_get_no_origin = {k: v for k, v in good_iframe_hdr.items() if k != "Origin"}
        assert client.get("/api/v1/status", headers=good_get_no_origin).status_code == 200
        s_ok = client.post("/api/v1/session", headers=good_iframe_hdr, json={"backend": "mock"})
        assert s_ok.status_code == 200, s_ok.text
        sid = s_ok.json()["session_id"]

        # Browser WS upgrade omits Referer; with established session + matching Origin/Host + allowlisted parent_origin -> succeeds
        with client.websocket_connect(
            f"/ws/chat/{sid}?surface=embed&session_token={tast_a}&parent_origin=https%3A%2F%2Fcustomer.example.com",
            headers={"Origin": "http://testserver"},
        ) as ws:
            ws.send_json({"type": "ping", "ts": 99})
            assert ws.receive_json() == {"kind": "pong", "metadata": {"ts": 99}}

        # WS to nonexistent session with same-origin synergy (no established session) -> rejected
        with client.websocket_connect(
            f"/ws/chat/nonexistent-sid?surface=embed&session_token={tast_a}&parent_origin=https%3A%2F%2Fcustomer.example.com",
            headers={"Origin": "http://testserver"},
        ) as ws_ghost:
            with pytest.raises(Exception) as exc_info:
                ws_ghost.receive_json()
            assert getattr(exc_info.value, "code", None) in {4403, 4404}


def test_p1_ws_surface_param_prevents_kiosk_cookie_hijack(tmp_path: Path) -> None:
    # 1. auth_mode == "none": lingering Kiosk cookie must NOT lock role on WS when ?surface=standard or ?surface=embed
    app_none = create_app(_make_cfg(tmp_path / "ws_none", admin_token=""))
    with TestClient(app_none) as client:
        default_role = app_none.state.runtime.store.get_default_role()
        assert default_role is not None
        showroom = client.post(
            "/api/v1/admin/roles/from-preset",
            json={"preset_key": "preset_showroom_guide", "lang": "zh"},
        ).json()["role"]
        dev_tok = client.post(
            "/api/v1/admin/devices",
            json={"device_name": "Kiosk-WS-1", "device_type": "web_kiosk", "role_id": showroom["id"]},
        ).json()["device_token"]
        assert client.post("/api/v1/device/auth", json={"device_token": dev_tok}).status_code == 200

        # Standard session + WS with ?surface=standard can switch roles freely despite lingering Kiosk cookie
        sid_std = client.post(
            "/api/v1/session",
            headers={"X-TalkAlive-Surface": "standard"},
            json={"backend": "mock", "role_id": default_role["id"]},
        ).json()["session_id"]
        # Control check: omitting ?surface= allows lingering Kiosk cookie to lock WS role
        with client.websocket_connect(f"/ws/chat/{sid_std}") as ws_no_surface:
            ws_no_surface.send_json({"type": "set_role", "role_id": default_role["id"]})
            ev_hijack = ws_no_surface.receive_json()
            assert ev_hijack["kind"] == "error"
            assert ev_hijack["metadata"]["code"] == "ROLE_LOCKED"

        with client.websocket_connect(f"/ws/chat/{sid_std}?surface=standard") as ws_std:
            ws_std.send_json({"type": "set_role", "role_id": showroom["id"]})
            ev = ws_std.receive_json()
            assert ev["kind"] == "role.applied", ev
            ws_std.send_json({"type": "set_role", "role_id": default_role["id"]})
            ev2 = ws_std.receive_json()
            assert ev2["kind"] == "role.applied", ev2

        # Embed WS with ?surface=embed in none mode is also not hijacked by Kiosk cookie
        sid_emb = client.post(
            "/api/v1/session",
            headers={"X-TalkAlive-Surface": "embed"},
            json={"backend": "mock", "role_id": default_role["id"]},
        ).json()["session_id"]
        with client.websocket_connect(f"/ws/chat/{sid_emb}?surface=embed") as ws_emb:
            ws_emb.send_json({"type": "set_role", "role_id": default_role["id"]})
            ev_emb = ws_emb.receive_json()
            assert ev_emb["kind"] == "role.applied", ev_emb

        # Kiosk WS with ?surface=kiosk IS locked to showroom
        sid_kiosk = client.post(
            "/api/v1/session",
            headers={"X-TalkAlive-Surface": "kiosk"},
            json={"backend": "mock"},
        ).json()["session_id"]
        with client.websocket_connect(f"/ws/chat/{sid_kiosk}?surface=kiosk") as ws_k:
            ws_k.send_json({"type": "set_role", "role_id": default_role["id"]})
            ev_k = ws_k.receive_json()
            assert ev_k["kind"] == "error"
            assert ev_k["metadata"]["code"] == "ROLE_LOCKED"

    # 2. auth_mode == "token": lingering Kiosk cookie must NOT authenticate ?surface=embed WS -> 4401
    admin_tok = "ta-admin-ws-surface-tok"
    admin_hdr = {ADMIN_TOKEN_HEADER_NAME: admin_tok}
    app_tok = create_app(_make_cfg(tmp_path / "ws_tok", admin_token=admin_tok))
    with TestClient(app_tok) as client:
        showroom = client.post(
            "/api/v1/admin/roles/from-preset",
            headers=admin_hdr,
            json={"preset_key": "preset_showroom_guide", "lang": "zh"},
        ).json()["role"]
        dev_tok = client.post(
            "/api/v1/admin/devices",
            headers=admin_hdr,
            json={"device_name": "Kiosk-WS-2", "device_type": "web_kiosk", "role_id": showroom["id"]},
        ).json()["device_token"]
        assert client.post("/api/v1/device/auth", json={"device_token": dev_tok}).status_code == 200

        sid_kiosk = client.post(
            "/api/v1/session",
            headers={"X-TalkAlive-Surface": "kiosk"},
            json={"backend": "mock"},
        ).json()["session_id"]

        # Embed WS without tast_* token MUST close 4401 even though Kiosk cookie is present
        with client.websocket_connect(f"/ws/chat/{sid_kiosk}?surface=embed") as ws_unauth:
            with pytest.raises(Exception) as exc_info:
                ws_unauth.receive_json()
            assert getattr(exc_info.value, "code", None) == 4401

        # Kiosk WS with ?surface=kiosk still works via HttpOnly cookie
        with client.websocket_connect(f"/ws/chat/{sid_kiosk}?surface=kiosk") as ws_ok:
            ws_ok.send_json({"type": "ping", "ts": 12})
            assert ws_ok.receive_json() == {"kind": "pong", "metadata": {"ts": 12}}


