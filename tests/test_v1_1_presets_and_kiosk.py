"""TDD tests for TalkAlive v1.1 Sprint A: presets, full role clone, and Kiosk HttpOnly cookie auth."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from runtime.admin.security import ADMIN_TOKEN_HEADER_NAME
from runtime.config import load_config
from runtime.server import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_cfg(tmp_path: Path, *, admin_token: str = ""):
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


def test_migration_0006_schema_and_role_embed_fields(tmp_path: Path) -> None:
    app = create_app(_make_cfg(tmp_path))
    with TestClient(app) as client:
        store = app.state.runtime.store
        conn = store._connect()
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(roles)").fetchall()}
        assert {"allowed_origins_json", "quick_prompts_json", "embed_config_json", "preset_key"} <= cols
        tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "session_logs" in tables

        default_role = store.get_default_role()
        assert default_role is not None
        assert default_role["allowed_origins"] == []
        assert default_role["quick_prompts"] == []
        assert default_role["embed_config"] is None
        assert default_role["preset_key"] == ""

        # Reject invalid origin with wildcard or path
        bad = client.put(
            f"/api/v1/admin/roles/{default_role['id']}",
            json={"allowed_origins": ["https://*.example.com"]},
        )
        assert bad.status_code == 422
        bad_path = client.put(
            f"/api/v1/admin/roles/{default_role['id']}",
            json={"allowed_origins": ["https://example.com/path"]},
        )
        assert bad_path.status_code == 422

        # Accept valid origins, quick_prompts, embed_config
        ok = client.put(
            f"/api/v1/admin/roles/{default_role['id']}",
            json={
                "allowed_origins": ["https://Example.com/", "http://localhost:3000"],
                "quick_prompts": ["核心优势是什么？", "怎么部署？"],
                "embed_config": {"default_mode": "fab", "theme": "dark", "mic": "off"},
            },
        )
        assert ok.status_code == 200
        updated = ok.json()["role"]
        assert updated["allowed_origins"] == ["https://example.com", "http://localhost:3000"]
        assert updated["quick_prompts"] == ["核心优势是什么？", "怎么部署？"]
        assert updated["embed_config"]["default_mode"] == "fab"

        # /api/v1/status includes quick_prompts & embed_config, never system_prompt
        st = client.get("/api/v1/status").json()
        pub_role = next(r for r in st["roles"] if r["id"] == default_role["id"])
        assert "system_prompt" not in pub_role
        assert pub_role["quick_prompts"] == ["核心优势是什么？", "怎么部署？"]
        assert pub_role["embed_config"]["theme"] == "dark"


def test_role_presets_list_and_deduplicated_creation(tmp_path: Path) -> None:
    app = create_app(_make_cfg(tmp_path))
    with TestClient(app) as client:
        default_before = app.state.runtime.store.get_default_role()
        assert default_before is not None

        res = client.get("/api/v1/admin/role-presets")
        assert res.status_code == 200
        presets = res.json()["presets"]
        keys = [p["preset_key"] for p in presets]
        assert keys == ["preset_web_concierge", "preset_showroom_guide"]
        for p in presets:
            assert p["name_zh"] and p["name_en"]
            assert len(p["quick_prompts_zh"]) == 3
            assert len(p["quick_prompts_en"]) == 3

        # 3 consecutive calls with same preset auto-dedupe without 422
        names: list[str] = []
        for _ in range(3):
            r = client.post(
                "/api/v1/admin/roles/from-preset",
                json={"preset_key": "preset_web_concierge", "lang": "zh"},
            )
            assert r.status_code == 201, r.text
            role = r.json()["role"]
            names.append(role["name"])
            assert role["preset_key"] == "preset_web_concierge"
            assert role["is_default"] is False
            assert len(role["quick_prompts"]) == 3
            assert role["embed_config"]["default_mode"] == "fab"
            assert role["embed_config"]["mic"] == "off"
        assert names == ["官网导购客服", "官网导购客服 (2)", "官网导购客服 (3)"]

        # English showroom preset
        r_en = client.post(
            "/api/v1/admin/roles/from-preset",
            json={"preset_key": "preset_showroom_guide", "lang": "en"},
        )
        assert r_en.status_code == 201, r_en.text
        en_role = r_en.json()["role"]
        assert en_role["name"] == "Showroom Guide"
        assert en_role["embed_config"]["default_mode"] == "kiosk"
        assert en_role["embed_config"]["kiosk_idle_reset_s"] == 60
        assert en_role["embed_config"]["idle_icebreaker_s"] == 30
        assert len(en_role["quick_prompts"]) == 3

        # Default role remains untouched
        default_after = app.state.runtime.store.get_default_role()
        assert default_after is not None and default_after["id"] == default_before["id"]


def test_role_clone_deep_copies_all_fields_and_dedupes(tmp_path: Path) -> None:
    app = create_app(_make_cfg(tmp_path))
    with TestClient(app) as client:
        store = app.state.runtime.store
        src = store.get_default_role()
        assert src is not None

        # Populate emotion override, background config, model configs, embed config, origins, quick_prompts
        kb_res = client.post("/api/v1/admin/knowledge-bases", json={"name": "Clone KB"})
        assert kb_res.status_code == 201
        kb_id = kb_res.json()["knowledge_base"]["id"]

        upd = client.put(
            f"/api/v1/admin/roles/{src['id']}",
            json={
                "description": "VIP source role",
                "opening_line": "Welcome VIP",
                "system_prompt": "Custom VIP system prompt",
                "knowledge_base_id": kb_id,
                "tts_config_id": "mc_seed_tts_edge",
                "lipsync_config_id": "mc_seed_lipsync_mock",
                "allowed_origins": ["https://vip.example.com"],
                "quick_prompts": ["Q1", "Q2", "Q3"],
                "embed_config": {"default_mode": "compact", "theme": "dark", "idle_icebreaker_s": 25},
            },
        )
        assert upd.status_code == 200
        store.set_role_emotion_override(src["id"], {"version": 1, "profile": "custom_vip"})
        store.set_role_background_config(src["id"], {"background_id": "bg_test", "chroma_key": {"enabled": True}})

        c1 = client.post(f"/api/v1/admin/roles/{src['id']}/clone", json={})
        assert c1.status_code == 201, c1.text
        r1 = c1.json()["role"]
        assert r1["id"] != src["id"]
        assert r1["is_default"] is False
        assert r1["name"] == f"{src['name']} (2)"
        assert r1["description"] == "VIP source role"
        assert r1["opening_line"] == "Welcome VIP"
        assert r1["system_prompt"] == "Custom VIP system prompt"
        assert r1["knowledge_base_id"] == kb_id
        assert r1["tts_config_id"] == "mc_seed_tts_edge"
        assert r1["lipsync_config_id"] == "mc_seed_lipsync_mock"
        assert r1["emotion_override"] == {"version": 1, "profile": "custom_vip"}
        assert r1["background_config"] == {"background_id": "bg_test", "chroma_key": {"enabled": True}}
        assert r1["allowed_origins"] == ["https://vip.example.com"]
        assert r1["quick_prompts"] == ["Q1", "Q2", "Q3"]
        assert r1["embed_config"] == {"default_mode": "compact", "theme": "dark", "idle_icebreaker_s": 25}

        # Second clone auto-dedupes to (3)
        c2 = client.post(f"/api/v1/admin/roles/{src['id']}/clone", json={})
        assert c2.status_code == 201
        assert c2.json()["role"]["name"] == f"{src['name']} (3)"


def test_kiosk_device_auth_httponly_cookie_heartbeat_revoke_and_status_trim(tmp_path: Path) -> None:
    admin_tok = "ta-admin-kiosk-cookie-test"
    app = create_app(_make_cfg(tmp_path, admin_token=admin_tok))
    admin_hdr = {ADMIN_TOKEN_HEADER_NAME: admin_tok}

    with TestClient(app) as client:
        # Create second role so we can verify /status trimming
        r_preset = client.post(
            "/api/v1/admin/roles/from-preset",
            headers=admin_hdr,
            json={"preset_key": "preset_showroom_guide", "lang": "zh"},
        )
        assert r_preset.status_code == 201
        showroom_role = r_preset.json()["role"]

        dev_res = client.post(
            "/api/v1/admin/devices",
            headers=admin_hdr,
            json={"device_name": "Hall-Screen-1", "device_type": "web_kiosk", "role_id": showroom_role["id"]},
        )
        assert dev_res.status_code == 201
        dev_tok = dev_res.json()["device_token"]
        dev_id = dev_res.json()["device"]["id"]

        # Query ?device_token= MUST be rejected (never allow query token leakage)
        q_bad = client.post(f"/api/v1/device/auth?device_token={dev_tok}", json={})
        assert q_bad.status_code == 400
        assert q_bad.json()["code"] == "QUERY_TOKEN_FORBIDDEN"

        # Valid POST /api/v1/device/auth sets HttpOnly; SameSite=Strict cookie
        auth_res = client.post("/api/v1/device/auth", json={"device_token": dev_tok})
        assert auth_res.status_code == 200, auth_res.text
        set_cookie = auth_res.headers.get("set-cookie", "")
        assert "talkalive_device_token=" in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "samesite=strict" in set_cookie.lower()
        assert auth_res.json()["role_id"] == showroom_role["id"]

        # Heartbeat works via HttpOnly cookie without Authorization header
        hb = client.post("/api/v1/device/heartbeat", json={"client_version": "1.1.0"})
        assert hb.status_code == 200
        assert hb.json()["device_id"] == dev_id
        assert hb.json()["assigned_role"]["id"] == showroom_role["id"]

        # /api/v1/status trims roles to ONLY the device's bound role
        st = client.get("/api/v1/status")
        assert st.status_code == 200
        st_roles = st.json()["roles"]
        assert len(st_roles) == 1
        assert st_roles[0]["id"] == showroom_role["id"]
        assert st.json()["default_role_id"] == showroom_role["id"]

        # Device can create session via HttpOnly cookie alone
        sess = client.post("/api/v1/session", json={"backend": "mock"})
        assert sess.status_code == 200
        assert sess.json()["role_id"] == showroom_role["id"]

        # Revoking device causes next heartbeat to return 401 and clear cookie
        rev = client.post(f"/api/v1/admin/devices/{dev_id}/revoke", headers=admin_hdr)
        assert rev.status_code == 200
        hb_after = client.post("/api/v1/device/heartbeat", json={"client_version": "1.1.0"})
        assert hb_after.status_code == 401
        assert "max-age=0" in hb_after.headers.get("set-cookie", "").lower() or '=""' in hb_after.headers.get("set-cookie", "")
