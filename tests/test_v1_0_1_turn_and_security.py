"""TDD tests for TalkAlive v1.0.1: dual-end TURN/STUN, coturn compose, and public P0/P1 security."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from runtime.admin.security import ADMIN_TOKEN_HEADER_NAME
from runtime.config import load_config
from runtime.server import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_ROOT = REPO_ROOT / "backends" / "livetalking"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


def _make_cfg(tmp_path: Path, *, admin_token: str = "", host: str = "127.0.0.1"):
    cfg = load_config(REPO_ROOT / "config" / "talkalive.example.yaml")
    cfg.server.host = host
    cfg.admin.admin_token = admin_token
    cfg.admin.db_path = str(tmp_path / "studio.db")
    cfg.lipsync.backend = "mock"
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    return cfg


def _clear_ice_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "TALKALIVE_TURN_URLS",
        "TALKALIVE_TURN_USERNAME",
        "TALKALIVE_TURN_CREDENTIAL",
        "TALKALIVE_ICE_SERVERS_JSON",
        "TURN_URLS",
        "TURN_USERNAME",
        "TURN_CREDENTIAL",
        "ICE_SERVERS_JSON",
        "TALKALIVE_CONFIG",
        "TALKALIVE_START_MODE",
    ):
        monkeypatch.delenv(key, raising=False)


# ── 1. Runtime STUN/TURN configuration & redaction ──────────────────


def test_runtime_default_stun_includes_china_reachable_and_google_servers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_ice_env(monkeypatch)
    for cfg_name in ("talkalive.example.yaml", "talkalive.gpu.yaml"):
        cfg = load_config(REPO_ROOT / "config" / cfg_name)
        urls: list[str] = []
        for entry in cfg.lipsync.livetalking.ice_servers:
            raw = entry.get("urls", [])
            urls.extend([raw] if isinstance(raw, str) else list(raw))
        assert "stun:stun.miwifi.com:3478" in urls, f"{cfg_name} missing domestic miwifi STUN"
        assert "stun:stun.qq.com:3478" in urls, f"{cfg_name} missing domestic qq STUN"
        assert "stun:stun.l.google.com:19302" in urls, f"{cfg_name} missing Google STUN fallback"


def test_runtime_turn_env_vars_merge_and_redact_credentials(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from runtime.config import has_turn_server, redact_ice_servers

    _clear_ice_env(monkeypatch)
    secret_pw = "super-turn-secret-998877"
    monkeypatch.setenv(
        "TALKALIVE_TURN_URLS",
        "turn:turn.example.com:3478?transport=udp, turns:turn.example.com:443?transport=tcp",
    )
    monkeypatch.setenv("TALKALIVE_TURN_USERNAME", "ta-user")
    monkeypatch.setenv("TALKALIVE_TURN_CREDENTIAL", secret_pw)

    with caplog.at_level(logging.DEBUG):
        cfg = load_config(REPO_ROOT / "config" / "talkalive.example.yaml")

    ice = cfg.lipsync.livetalking.ice_servers
    assert has_turn_server(ice) is True
    turn_entries = [
        e for e in ice if any(str(u).startswith(("turn:", "turns:")) for u in (e["urls"] if isinstance(e["urls"], list) else [e["urls"]]))
    ]
    assert len(turn_entries) == 1
    assert turn_entries[0]["urls"] == [
        "turn:turn.example.com:3478?transport=udp",
        "turns:turn.example.com:443?transport=tcp",
    ]
    assert turn_entries[0]["username"] == "ta-user"
    assert turn_entries[0]["credential"] == secret_pw
    # STUN servers remain intact alongside merged TURN server
    assert any("stun:stun.miwifi.com:3478" in (e["urls"] if isinstance(e["urls"], list) else [e["urls"]]) for e in ice)

    # Redaction never mutates original and scrubs credential completely
    redacted = redact_ice_servers(ice)
    assert secret_pw not in json.dumps(redacted)
    assert turn_entries[0]["credential"] == secret_pw
    assert secret_pw not in caplog.text


def test_runtime_ice_servers_json_override_and_invalid_json_never_leaks_secret(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _clear_ice_env(monkeypatch)
    custom_secret = "cf-ephemeral-secret-554433"
    payload = [
        {"urls": ["stun:stun.cloudflare.com:3478"]},
        {
            "urls": ["turns:turn.cloudflare.com:5349?transport=tcp"],
            "username": "cf-user",
            "credential": custom_secret,
        },
    ]
    monkeypatch.setenv("TALKALIVE_ICE_SERVERS_JSON", json.dumps(payload))
    cfg = load_config(REPO_ROOT / "config" / "talkalive.example.yaml")
    assert cfg.lipsync.livetalking.ice_servers == payload

    # Malformed JSON must fall back cleanly and NEVER log raw secret
    leaked_secret = "broken-json-secret-112233"
    monkeypatch.setenv("TALKALIVE_ICE_SERVERS_JSON", f'[{{"credential": "{leaked_secret}"')
    with caplog.at_level(logging.WARNING):
        fallback_cfg = load_config(REPO_ROOT / "config" / "talkalive.example.yaml")
    assert fallback_cfg.lipsync.livetalking.ice_servers
    assert leaked_secret not in caplog.text


# ── 2. LiveTalking Worker symmetric ICE/TURN injection ──────────────


def test_worker_rtc_manager_builds_symmetric_stun_turn_and_ice_json(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from server.rtc_manager import build_worker_ice_servers

    class _FakeIceServer:
        def __init__(self, urls, username=None, credential=None):
            self.urls = urls
            self.username = username
            self.credential = credential

    _clear_ice_env(monkeypatch)
    # 1. Original --stun compatibility
    opt = SimpleNamespace(stun="stun:stun.freeswitch.org:3478")
    servers = build_worker_ice_servers(opt, env={}, ice_server_cls=_FakeIceServer)
    assert len(servers) == 1
    assert servers[0].urls == "stun:stun.freeswitch.org:3478"
    assert servers[0].username is None

    # Empty --stun and no TURN -> empty list
    assert build_worker_ice_servers(SimpleNamespace(stun=""), env={}, ice_server_cls=_FakeIceServer) == []

    # 2. TURN_URLS + TURN_USERNAME + TURN_CREDENTIAL merged with --stun
    env_turn = {
        "TURN_URLS": "turn:relay.example.com:3478?transport=udp, turns:relay.example.com:443?transport=tcp",
        "TURN_USERNAME": "worker-u",
        "TURN_CREDENTIAL": "worker-p-secret",
    }
    servers_turn = build_worker_ice_servers(opt, env=env_turn, ice_server_cls=_FakeIceServer)
    assert len(servers_turn) == 2
    assert servers_turn[0].urls == "stun:stun.freeswitch.org:3478"
    assert servers_turn[1].urls == [
        "turn:relay.example.com:3478?transport=udp",
        "turns:relay.example.com:443?transport=tcp",
    ]
    assert servers_turn[1].username == "worker-u"
    assert servers_turn[1].credential == "worker-p-secret"

    # 3. ICE_SERVERS_JSON override (and TALKALIVE_ICE_SERVERS_JSON fallback)
    ice_json = json.dumps(
        [
            {"urls": "stun:stun.miwifi.com:3478"},
            {"urls": ["turns:cf.example.com:443?transport=tcp"], "username": "u2", "credential": "p2"},
        ]
    )
    servers_json = build_worker_ice_servers(
        opt, env={"ICE_SERVERS_JSON": ice_json}, ice_server_cls=_FakeIceServer
    )
    assert len(servers_json) == 2
    assert servers_json[1].username == "u2"
    assert servers_json[1].credential == "p2"

    servers_ta_json = build_worker_ice_servers(
        opt, env={"TALKALIVE_ICE_SERVERS_JSON": ice_json}, ice_server_cls=_FakeIceServer
    )
    assert len(servers_ta_json) == 2

    # 4. Invalid ICE_SERVERS_JSON falls back to --stun without leaking credentials
    bad_secret = "worker-bad-json-secret-8899"
    with caplog.at_level(logging.WARNING):
        servers_bad = build_worker_ice_servers(
            opt, env={"ICE_SERVERS_JSON": f'[{{"credential":"{bad_secret}"'}, ice_server_cls=_FakeIceServer
        )
    assert len(servers_bad) == 1
    assert servers_bad[0].urls == "stun:stun.freeswitch.org:3478"
    assert bad_secret not in caplog.text


# ── 3. docker-compose.yml coturn profile & docs/turn-setup.md ───────


def test_docker_compose_coturn_profile_ssrf_guards_and_turn_doc() -> None:
    compose_raw = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    compose = yaml.safe_load(compose_raw)
    services = compose["services"]

    # coturn MUST only be in the turn profile, never default mock/gpu
    assert "coturn" in services
    coturn = services["coturn"]
    assert coturn.get("profiles") == ["turn"]
    assert "turn" not in (services["talkalive-mock"].get("profiles") or [])
    assert "turn" not in (services["talkalive-gpu"].get("profiles") or [])

    cmd = coturn.get("command", "")
    cmd_str = " ".join(cmd) if isinstance(cmd, list) else str(cmd)
    # Required-variable check must NOT live in YAML interpolation (breaks every profile); it runs in the container.
    assert "${TURN_CREDENTIAL:?" not in compose_raw
    entry = coturn.get("entrypoint", "")
    entry_str = " ".join(entry) if isinstance(entry, list) else str(entry)
    assert "TURN_CREDENTIAL" in entry_str and "exit 1" in entry_str and "exec turnserver" in entry_str
    cmd_str = entry_str + " " + cmd_str
    # Must enforce SSRF peer IP blocks (loopback, RFC1918, metadata, IPv6 loopback & ULA)
    assert "--no-cli" in cmd_str
    assert "--no-multicast-peers" in cmd_str
    for required_ip_token in (
        "127.0.0.0",
        "10.0.0.0",
        "172.16.0.0",
        "192.168.0.0",
        "169.254.0.0",
        "::1",
        "fc00::",
        "100.64.0.0",
        "::ffff:0:0",
    ):
        assert required_ip_token in cmd_str, f"coturn missing --denied-peer-ip for {required_ip_token}"
    assert cmd_str.count("--denied-peer-ip") >= 9

    # docs/turn-setup.md exists with required guidance and disclaimer
    turn_doc = (REPO_ROOT / "docs" / "turn-setup.md").read_text(encoding="utf-8")
    assert "Cloudflare" in turn_doc
    assert "--profile turn" in turn_doc
    assert "AutoDL" in turn_doc and "6006" in turn_doc
    assert "SSH" in turn_doc
    assert "不运营" in turn_doc or "does not operate" in turn_doc.lower()


# ── 4. Public P0/P1 Security Hardening ──────────────────────────────


def test_public_status_strips_system_prompt_while_admin_roles_keeps_it(tmp_path: Path) -> None:
    secret_prompt = "INTERNAL_CONFIDENTIAL_SYSTEM_PROMPT_DO_NOT_LEAK"
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        default_role = app.state.runtime.store.get_default_role()
        assert default_role is not None
        r_upd = client.put(
            f"/api/v1/admin/roles/{default_role['id']}",
            json={"system_prompt": secret_prompt},
        )
        assert r_upd.status_code == 200

        # Public /api/v1/status must NOT contain system_prompt key or value
        st = client.get("/api/v1/status")
        assert st.status_code == 200
        st_json = st.json()
        assert secret_prompt not in st.text
        assert st_json["roles"]
        for role in st_json["roles"]:
            assert "system_prompt" not in role

        # Admin /api/v1/admin/roles MUST still return full system_prompt
        admin_roles = client.get("/api/v1/admin/roles")
        assert admin_roles.status_code == 200
        matched = next(r for r in admin_roles.json()["roles"] if r["id"] == default_role["id"])
        assert matched["system_prompt"] == secret_prompt


def test_public_token_mode_fail_closed_http_ws_and_device_role_lock(tmp_path: Path) -> None:
    admin_tok = "ta-public-admin-secret-v101"
    cfg = _make_cfg(tmp_path, admin_token=admin_tok)
    app = create_app(cfg)
    admin_hdr = {ADMIN_TOKEN_HEADER_NAME: admin_tok}

    with TestClient(app) as client:
        state = app.state.runtime
        assert state.auth_mode == "token"

        # Prepare two roles: role_a (default) and role_b
        roles = client.get("/api/v1/admin/roles", headers=admin_hdr).json()["roles"]
        role_a = roles[0]
        av = client.get("/api/v1/admin/avatars", headers=admin_hdr).json()["avatars"][0]
        vc = client.get("/api/v1/admin/voices", headers=admin_hdr).json()["voices"][0]
        role_b = client.post(
            "/api/v1/admin/roles",
            headers=admin_hdr,
            json={
                "name": "Internal VIP Role",
                "avatar_id": av["id"],
                "voice_id": vc["id"],
                "system_prompt": "SECRET_VIP_PROMPT",
            },
        ).json()["role"]

        # Create a device bound to role_a and a second device to test cross-device isolation & revocation
        dev_a_res = client.post(
            "/api/v1/admin/devices",
            headers=admin_hdr,
            json={"device_name": "Kiosk-A", "device_type": "web_kiosk", "role_id": role_a["id"]},
        )
        assert dev_a_res.status_code == 201
        dev_a_tok = dev_a_res.json()["device_token"]
        dev_a_id = dev_a_res.json()["device"]["id"]

        dev_b_res = client.post(
            "/api/v1/admin/devices",
            headers=admin_hdr,
            json={"device_name": "Kiosk-B", "device_type": "web_kiosk", "role_id": role_b["id"]},
        )
        assert dev_b_res.status_code == 201
        dev_b_tok = dev_b_res.json()["device_token"]

        # 1. Anonymous HTTP requests to session / tts / asr MUST return 401
        assert client.post("/api/v1/session", json={"backend": "mock"}).status_code == 401
        assert client.post("/api/v1/tts/preview", json={"text": "hello"}).status_code == 401
        assert (
            client.post(
                "/api/v1/asr/transcribe",
                files={"file": ("a.pcm", b"\x00\x00" * 160, "application/octet-stream")},
            ).status_code
            == 401
        )

        # 2. Anonymous WS connection MUST close with 4401 and NOT auto-create a session
        with client.websocket_connect("/ws/chat/anon-unknown-sid") as ws:
            with pytest.raises(Exception) as exc_info:
                ws.receive_json()
            assert getattr(exc_info.value, "code", None) == 4401
        assert "anon-unknown-sid" not in state.sessions

        # 3. Authenticated WS connection to unknown session_id MUST close with 4404 and NOT auto-create
        with client.websocket_connect("/ws/chat/authed-unknown-sid", headers=admin_hdr) as ws:
            with pytest.raises(Exception) as exc_info:
                ws.receive_json()
            assert getattr(exc_info.value, "code", None) == 4404
        assert "authed-unknown-sid" not in state.sessions

        # 4. Admin token succeeds on session, tts/preview (204 when tts=off), asr/transcribe (409 when asr=off)
        admin_sess = client.post("/api/v1/session", json={"backend": "mock"}, headers=admin_hdr)
        assert admin_sess.status_code == 200
        admin_sid = admin_sess.json()["session_id"]
        assert client.post("/api/v1/tts/preview", json={"text": "hi"}, headers=admin_hdr).status_code == 204
        assert (
            client.post(
                "/api/v1/asr/transcribe",
                headers=admin_hdr,
                files={"file": ("a.pcm", b"\x00\x00" * 160, "application/octet-stream")},
            ).status_code
            == 409
        )
        # Anonymous cannot touch existing session endpoints or WS
        assert client.post(f"/api/v1/session/{admin_sid}/interrupt").status_code == 401
        with client.websocket_connect(f"/ws/chat/{admin_sid}") as ws:
            with pytest.raises(Exception) as exc_info:
                ws.receive_json()
            assert getattr(exc_info.value, "code", None) == 4401

        # 5. Valid tad_* device token bound to role_a
        dev_a_hdr = {"Authorization": f"Bearer {dev_a_tok}"}
        # Device requesting role_b explicitly is rejected with 403 ROLE_LOCKED
        bad_role_sess = client.post(
            "/api/v1/session",
            json={"backend": "mock", "role_id": role_b["id"]},
            headers=dev_a_hdr,
        )
        assert bad_role_sess.status_code == 403
        assert bad_role_sess.json()["code"] == "ROLE_LOCKED"

        # Device omitting role_id gets locked automatically to role_a
        dev_sess = client.post("/api/v1/session", json={"backend": "mock"}, headers=dev_a_hdr)
        assert dev_sess.status_code == 200
        dev_sid = dev_sess.json()["session_id"]
        assert dev_sess.json()["role_id"] == role_a["id"]
        assert state.sessions[dev_sid].locked_role_id == role_a["id"]

        # Device A can call tts/preview & asr/transcribe
        assert client.post("/api/v1/tts/preview", json={"text": "hi"}, headers=dev_a_hdr).status_code == 204
        assert (
            client.post(
                "/api/v1/asr/transcribe",
                headers=dev_a_hdr,
                files={"file": ("a.pcm", b"\x00\x00" * 160, "application/octet-stream")},
            ).status_code
            == 409
        )

        # Device B cannot hijack Device A's session via WS
        with client.websocket_connect(
            f"/ws/chat/{dev_sid}", headers={"Authorization": f"Bearer {dev_b_tok}"}
        ) as ws_b:
            with pytest.raises(Exception) as exc_info:
                ws_b.receive_json()
            assert getattr(exc_info.value, "code", None) in {4401, 4403}

        # Device A connects to WS -> set_role to role_b or empty is rejected with ROLE_LOCKED
        with client.websocket_connect(f"/ws/chat/{dev_sid}", headers=dev_a_hdr) as ws_a:
            ws_a.send_json({"type": "set_role", "role_id": role_b["id"]})
            ev_err = ws_a.receive_json()
            assert ev_err["kind"] == "error"
            assert ev_err["metadata"]["code"] == "ROLE_LOCKED"
            assert state.sessions[dev_sid].role_id == role_a["id"]

            ws_a.send_json({"type": "set_role", "role_id": ""})
            ev_err2 = ws_a.receive_json()
            assert ev_err2["kind"] == "error"
            assert ev_err2["metadata"]["code"] == "ROLE_LOCKED"
            assert state.sessions[dev_sid].role_id == role_a["id"]

            # Attempting to bypass via chat message role_id override is also blocked
            ws_a.send_json({"type": "chat", "text": "hello", "role_id": role_b["id"]})
            ev_chat_err = ws_a.receive_json()
            assert ev_chat_err["kind"] == "error"
            assert ev_chat_err["metadata"]["code"] == "ROLE_LOCKED"

            # Same role_a is allowed
            ws_a.send_json({"type": "set_role", "role_id": role_a["id"]})
            ev_ok = ws_a.receive_json()
            assert ev_ok["kind"] == "role.applied"
            assert ev_ok["metadata"]["role_id"] == role_a["id"]

        # 6. Revoking Device A immediately blocks future HTTP & WS connections
        rev = client.post(f"/api/v1/admin/devices/{dev_a_id}/revoke", headers=admin_hdr)
        assert rev.status_code == 200
        assert client.post("/api/v1/session", json={"backend": "mock"}, headers=dev_a_hdr).status_code == 401
        with client.websocket_connect(f"/ws/chat/{dev_sid}", headers=dev_a_hdr) as ws_rev:
            with pytest.raises(Exception) as exc_info:
                ws_rev.receive_json()
            assert getattr(exc_info.value, "code", None) == 4401

        # 7. Unbound device (no explicit role_id) cannot self-assign VIP role via heartbeat or session
        unbound_res = client.post(
            "/api/v1/admin/devices",
            headers=admin_hdr,
            json={"device_name": "Lobby-Kiosk", "device_type": "web_kiosk"},
        )
        assert unbound_res.status_code == 201
        unbound_id = unbound_res.json()["device"]["id"]
        unbound_tok = unbound_res.json()["device_token"]
        unbound_hdr = {"Authorization": f"Bearer {unbound_tok}"}

        hb_try = client.post(
            "/api/v1/device/heartbeat",
            headers=unbound_hdr,
            json={"client_version": "1.0.0", "role_id": role_b["id"]},
        )
        assert hb_try.status_code == 200
        assert hb_try.json()["assigned_role"]["id"] == role_a["id"]
        assert state.store.get_device(unbound_id)["role_id"] is None

        role_check = client.get("/api/v1/device/role", headers=unbound_hdr)
        assert role_check.status_code == 200
        assert role_check.json()["role"]["id"] == role_a["id"]

        sess_try = client.post(
            "/api/v1/session",
            headers=unbound_hdr,
            json={"backend": "mock", "role_id": role_b["id"]},
        )
        assert sess_try.status_code == 403
        assert sess_try.json()["code"] == "ROLE_LOCKED"

        # Unbound device omitting role_id automatically locks to the current default role
        unbound_sess = client.post("/api/v1/session", headers=unbound_hdr, json={"backend": "mock"})
        assert unbound_sess.status_code == 200
        assert unbound_sess.json()["role_id"] == role_a["id"]
        assert state.sessions[unbound_sess.json()["session_id"]].locked_role_id == role_a["id"]

        # Changing the default role updates the effective lock for unbound devices without persisting role_id
        role_c = client.post(
            "/api/v1/admin/roles",
            headers=admin_hdr,
            json={
                "name": "New Default Role",
                "avatar_id": av["id"],
                "voice_id": vc["id"],
                "system_prompt": "DEFAULT_C",
            },
        ).json()["role"]
        assert client.post(f"/api/v1/admin/roles/{role_c['id']}/set-default", headers=admin_hdr).status_code == 200
        unbound_sess_c = client.post("/api/v1/session", headers=unbound_hdr, json={"backend": "mock"})
        assert unbound_sess_c.status_code == 200
        assert unbound_sess_c.json()["role_id"] == role_c["id"]
        assert state.sessions[unbound_sess_c.json()["session_id"]].locked_role_id == role_c["id"]
        assert client.get("/api/v1/device/role", headers=unbound_hdr).json()["role"]["id"] == role_c["id"]
        # Restore role_a as default
        assert client.post(f"/api/v1/admin/roles/{role_a['id']}/set-default", headers=admin_hdr).status_code == 200

        # Pending role disabled before acknowledgment is cleared on heartbeat and never served by /device/role
        role_tmp = client.post(
            "/api/v1/admin/roles",
            headers=admin_hdr,
            json={
                "name": "Temp Pending Role",
                "avatar_id": av["id"],
                "voice_id": vc["id"],
                "system_prompt": "TEMP_ROLE",
            },
        ).json()["role"]
        assert client.post(
            f"/api/v1/admin/devices/{unbound_id}/role",
            headers=admin_hdr,
            json={"role_id": role_tmp["id"]},
        ).status_code == 200
        assert client.put(
            f"/api/v1/admin/roles/{role_tmp['id']}",
            headers=admin_hdr,
            json={"is_enabled": False},
        ).status_code == 200
        disabled_role_check = client.get("/api/v1/device/role", headers=unbound_hdr)
        assert disabled_role_check.status_code == 200
        assert disabled_role_check.json()["role"]["id"] == role_a["id"]
        assert disabled_role_check.json()["pending_role_id"] is None
        hb_disabled = client.post(
            "/api/v1/device/heartbeat",
            headers=unbound_hdr,
            json={"client_version": "1.0.0", "role_id": role_tmp["id"]},
        )
        assert hb_disabled.status_code == 200
        assert hb_disabled.json()["assigned_role"]["id"] == role_a["id"]
        assert hb_disabled.json()["pending_role_id"] is None
        assert state.store.get_device(unbound_id)["role_id"] is None
        assert state.store.get_device(unbound_id)["pending_role_id"] is None

        # Admin-approved pending_role_id assignment still transitions normally on matching heartbeat
        assign_res = client.post(
            f"/api/v1/admin/devices/{unbound_id}/role",
            headers=admin_hdr,
            json={"role_id": role_b["id"]},
        )
        assert assign_res.status_code == 200
        hb_ack = client.post(
            "/api/v1/device/heartbeat",
            headers=unbound_hdr,
            json={"client_version": "1.0.0", "role_id": role_b["id"]},
        )
        assert hb_ack.status_code == 200
        assert hb_ack.json()["assigned_role"]["id"] == role_b["id"]
        assert hb_ack.json()["pending_role_id"] is None
        assert state.store.get_device(unbound_id)["role_id"] == role_b["id"]


def test_loopback_none_mode_keeps_zero_config_ux(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path, admin_token="")
    app = create_app(cfg)
    with TestClient(app) as client:
        assert app.state.runtime.auth_mode == "none"
        r = client.post("/api/v1/session", json={"backend": "mock"})
        assert r.status_code == 200
        # Unknown session auto-create remains compatible in loopback none mode
        with client.websocket_connect("/ws/chat/local-auto-sid") as ws:
            ws.send_json({"type": "ping", "ts": 1})
            assert ws.receive_json() == {"kind": "pong", "metadata": {"ts": 1}}


# ── v1.0.1 rework: P0 compose / P1-1 rehearsal / P1-2 status TURN leak / CI ─────


def _compose_cli() -> list[str] | None:
    import shutil
    import subprocess

    docker = shutil.which("docker")
    if docker:
        probe = subprocess.run([docker, "compose", "version"], capture_output=True, text=True)
        if probe.returncode == 0:
            return [docker, "compose"]
    legacy = shutil.which("docker-compose")
    return [legacy] if legacy else None


def _clean_compose_env() -> dict[str, str]:
    import os

    env = dict(os.environ)
    for key in list(env):
        if "TURN" in key or key.startswith("COMPOSE_"):
            env.pop(key)
    return env


def test_compose_has_no_required_variable_interpolation_and_coturn_checks_inside_container() -> None:
    raw = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "${TURN_CREDENTIAL:?" not in raw
    code_lines = [line for line in raw.splitlines() if not line.lstrip().startswith("#")]
    assert ":?" not in "\n".join(code_lines)
    coturn = yaml.safe_load(raw)["services"]["coturn"]
    entry = coturn["entrypoint"]
    assert isinstance(entry, list) and entry[:2] == ["sh", "-c"]
    # compose-escaped ($$), expanded only by the container shell
    assert "$$TURN_CREDENTIAL" in entry[2]


def test_coturn_entrypoint_script_exits_1_without_credential_and_hands_off_with_it(tmp_path: Path) -> None:
    import subprocess

    coturn = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["coturn"]
    entry = coturn["entrypoint"]
    script = entry[2].replace("$$", "$")
    miss = subprocess.run(["sh", "-c", script, *entry[3:]], env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True)
    assert miss.returncode == 1
    assert "TURN_CREDENTIAL is required" in miss.stderr
    # With a credential it must reach `exec turnserver` (stub on PATH records argv).
    stub = tmp_path / "turnserver"
    stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$STUB_OUT"\n', encoding="utf-8")
    stub.chmod(0o755)
    out = tmp_path / "argv.txt"
    ok = subprocess.run(
        ["sh", "-c", script, *entry[3:], "-n"],
        env={
            "PATH": f"{tmp_path}:/usr/bin:/bin",
            "TURN_CREDENTIAL": "s3cr$t'x",
            "TURN_USERNAME": "talkalive",
            "STUB_OUT": str(out),
        },
        capture_output=True,
        text=True,
    )
    assert ok.returncode == 0, ok.stderr
    argv = out.read_text(encoding="utf-8").splitlines()
    assert "--user=talkalive:s3cr$t'x" in argv and "-n" in argv


@pytest.mark.skipif(_compose_cli() is None, reason="docker compose CLI not installed")
def test_docker_compose_config_exits_0_for_every_profile_without_turn_credential() -> None:
    import subprocess

    cli = _compose_cli()
    assert cli is not None
    env = _clean_compose_env()
    for profile_args in ([], ["--profile", "mock"], ["--profile", "gpu"], ["--profile", "turn"]):
        proc = subprocess.run(
            [*cli, *profile_args, "config"], cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=60
        )
        assert proc.returncode == 0, f"{profile_args}: {proc.stderr}"
        assert "TURN_CREDENTIAL is missing" not in proc.stderr


def test_ci_node_step_lists_every_node_test_file() -> None:
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    node_lines = [ln for ln in ci.splitlines() if "node --test" in ln]
    assert node_lines
    joined = " ".join(node_lines)
    if "tests/*.mjs" in joined:
        return
    for mjs in sorted((REPO_ROOT / "tests").glob("*.mjs")):
        assert f"tests/{mjs.name}" in joined, f"CI node step missing {mjs.name}"


_TURN_SECRET = "TURN-SECRET-CRED-v101"
_TURN_USER = "turn-user-v101"


def _turn_cfg(tmp_path: Path, *, admin_token: str):
    cfg = _make_cfg(tmp_path, admin_token=admin_token)
    cfg.lipsync.livetalking.ice_servers = [
        {"urls": ["stun:stun.example.com:3478"]},
        {
            "urls": ["turn:turn.example.com:3478", "turns:turn.example.com:5349"],
            "username": _TURN_USER,
            "credential": _TURN_SECRET,
        },
        {"urls": ["stun:stun2.example.com:3478", "turn:turn2.example.com:3478"]},
    ]
    return cfg


def test_public_token_mode_anonymous_status_never_leaks_turn_credentials(tmp_path: Path) -> None:
    admin_tok = "ta-public-admin-secret-ice"
    app = create_app(_turn_cfg(tmp_path, admin_token=admin_tok))
    admin_hdr = {ADMIN_TOKEN_HEADER_NAME: admin_tok}
    with TestClient(app) as client:
        assert app.state.runtime.auth_mode == "token"
        anon = client.get("/api/v1/status")
        assert anon.status_code == 200
        raw = anon.text
        assert _TURN_SECRET not in raw and _TURN_USER not in raw
        assert "turn:" not in raw and "turns:" not in raw
        ice_anon = anon.json()["ice_servers"]
        flat = [u for e in ice_anon for u in ([e["urls"]] if isinstance(e["urls"], str) else e["urls"])]
        assert "stun:stun.example.com:3478" in flat and "stun:stun2.example.com:3478" in flat
        assert all("credential" not in e and "username" not in e for e in ice_anon)
        # Authenticated session create returns the full ICE list.
        sess = client.post("/api/v1/session", json={"backend": "mock"}, headers=admin_hdr)
        assert sess.status_code == 200
        ice = sess.json()["ice_servers"]
        assert any(e.get("credential") == _TURN_SECRET and e.get("username") == _TURN_USER for e in ice)
        # Authenticated status keeps full data.
        full = client.get("/api/v1/status", headers=admin_hdr).json()["ice_servers"]
        assert any(e.get("credential") == _TURN_SECRET for e in full)


def test_loopback_none_mode_status_and_session_keep_full_ice_servers(tmp_path: Path) -> None:
    app = create_app(_turn_cfg(tmp_path, admin_token=""))
    with TestClient(app) as client:
        assert app.state.runtime.auth_mode == "none"
        st = client.get("/api/v1/status").json()["ice_servers"]
        assert any(e.get("credential") == _TURN_SECRET for e in st)
        sess = client.post("/api/v1/session", json={"backend": "mock"}).json()
        assert any(e.get("credential") == _TURN_SECRET for e in sess["ice_servers"])


def test_public_token_mode_rehearsal_requires_auth_and_respects_session_cap(tmp_path: Path) -> None:
    admin_tok = "ta-public-admin-secret-rehearsal"
    app = create_app(_make_cfg(tmp_path, admin_token=admin_tok))
    admin_hdr = {ADMIN_TOKEN_HEADER_NAME: admin_tok}
    with TestClient(app) as client:
        state = app.state.runtime
        state.max_sessions = 2
        before = len(state.sessions)
        for _ in range(5):
            assert client.post("/api/v1/demo/rehearsal").status_code == 401
        assert client.post("/api/v1/demo/rehearsal?session_id=forged-sid").status_code == 401
        assert len(state.sessions) == before
        # Authenticated: unknown session_id must not silently create a session.
        assert client.post("/api/v1/demo/rehearsal?session_id=forged-sid", headers=admin_hdr).status_code == 404
        assert len(state.sessions) == before
        # Authenticated rehearsal creates until the cap, then 429.
        room = state.max_sessions - before
        codes = [client.post("/api/v1/demo/rehearsal", headers=admin_hdr).status_code for _ in range(room + 2)]
        assert codes[:room] == [200] * room
        assert codes[room:] == [429, 429]
        assert len(state.sessions) <= state.max_sessions


def test_loopback_none_mode_rehearsal_still_one_click(tmp_path: Path) -> None:
    app = create_app(_make_cfg(tmp_path, admin_token=""))
    with TestClient(app) as client:
        r = client.post("/api/v1/demo/rehearsal")
        assert r.status_code == 200 and r.json()["events"]
        sid = r.json()["session_id"]
        again = client.post(f"/api/v1/demo/rehearsal?session_id={sid}")
        assert again.status_code == 200 and again.json()["session_id"] == sid


def test_frontend_prefers_session_ice_servers_over_anonymous_status() -> None:
    stage = (REPO_ROOT / "web" / "stage-app.js").read_text(encoding="utf-8")
    rtc = (REPO_ROOT / "web" / "webrtc-client.js").read_text(encoding="utf-8")
    assert "setIceServers(iceServers)" in rtc
    assert len(re.findall(r"setIceServers\??\.?\(sess\.ice_servers\)", stage)) >= 2
