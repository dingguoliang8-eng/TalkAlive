"""Tests for emotion token mapping editor backend, 3-level resolution, and migrations 0003->0004."""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from runtime.config import load_config
from runtime.db.schema import SCHEMA_VERSION
from runtime.db.store import StudioStore
from runtime.emotions import (
    compile_emotion_profile,
    derive_emotion_profile_from_manifest,
    load_emotion_profile,
    render_emotion_prompt,
)
from runtime.server import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_client(tmp_path: Path, monkeypatch) -> TestClient:
    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "talkalive.db"))
    monkeypatch.setenv("LIPSYNC_BACKEND", "mock")
    cfg = load_config()
    return TestClient(create_app(cfg))


def _make_zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_migrations_0003_and_0004_upgrade_from_v2_losslessly(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v2.db"
    mig_dir = REPO_ROOT / "runtime" / "db" / "migrations"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY, filename TEXT NOT NULL UNIQUE, sha256 TEXT NOT NULL, applied_at TEXT NOT NULL
        );
        """
    )
    import hashlib
    for ver, fname in ((1, "0001_init.sql"), (2, "0002_model_configs_and_role_bindings.sql")):
        raw = (mig_dir / fname).read_bytes()
        conn.executescript(raw.decode("utf-8"))
        conn.execute(
            "INSERT INTO schema_migrations (version, filename, sha256, applied_at) VALUES (?, ?, ?, '2026-01-01T00:00:00Z')",
            (ver, fname, hashlib.sha256(raw).hexdigest()),
        )
    conn.commit()
    conn.close()

    store = StudioStore(db_path)
    store.initialize()
    try:
        assert [m["version"] for m in store.list_migrations()] == list(range(1, SCHEMA_VERSION + 1))
        assert store.get_setting("schema_version") == SCHEMA_VERSION
        with sqlite3.connect(str(db_path)) as c:
            av_cols = {r[1] for r in c.execute("PRAGMA table_info('avatars')").fetchall()}
            role_cols = {r[1] for r in c.execute("PRAGMA table_info('roles')").fetchall()}
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {
            "default_emotion_profile_json",
            "default_background_config_json",
            "bake_status",
            "bake_engine",
            "background_preset",
        }.issubset(av_cols)
        assert {"emotion_profile", "emotion_override_json", "background_config_json"}.issubset(role_cols)
        assert {"avatar_bake_jobs", "backgrounds"}.issubset(tables)
    finally:
        store.close()


def test_cross_token_avatar_id_reuse_allowed_and_same_token_dup_rejected() -> None:
    manifest = json.loads((REPO_ROOT / "assets" / "demo-avatar-gflow-livestream" / "manifest.json").read_text(encoding="utf-8"))
    prof, source = derive_emotion_profile_from_manifest(manifest)
    assert source == "manifest_auto"
    assert prof.emotions["neutral"].variants[0].avatar_id == "gflow_ls_idle"
    assert prof.emotions["thinking"].variants[0].avatar_id == "gflow_ls_idle"
    # Duplicate inside a single token must fail
    bad_draft = {
        "display_name": "dup_test",
        "rows": [
            {
                "token": "neutral",
                "description": "待机",
                "variants": [{"state_id": "idle"}, {"state_id": "idle"}],
                "is_idle": True,
                "is_default_speaking": True,
            }
        ],
    }
    compiled, errors = compile_emotion_profile(bad_draft, manifest)
    assert compiled is None
    assert any("重复" in e["message"] for e in errors)


def test_emotion_editor_seven_endpoints_override_isolation_and_ws_set_role(tmp_path: Path, monkeypatch) -> None:
    with _make_client(tmp_path, monkeypatch) as client:
        # Backward compatible GET /api/v1/emotions without role_id
        base_em = client.get("/api/v1/emotions")
        assert base_em.status_code == 200
        default_payload = load_emotion_profile().to_client_payload()
        assert base_em.json() == default_payload
        assert client.get("/api/v1/emotions?role_id=nonexistent_role").status_code == 404

        avatars = client.get("/api/v1/admin/avatars").json()["avatars"]
        target_av = next(a for a in avatars if a["avatar_key"] == "female")
        roles = client.get("/api/v1/admin/roles").json()["roles"]
        role_a = roles[0]
        # Create second role sharing the same avatar
        r_b_resp = client.post(
            "/api/v1/admin/roles",
            json={
                "name": "角色B",
                "avatar_id": target_av["id"],
                "voice_id": role_a["voice_id"],
                "system_prompt": "你是角色B。",
            },
        )
        assert r_b_resp.status_code == 201
        role_b = r_b_resp.json()["role"]

        # 1. GET avatar default emotion profile
        av_get = client.get(f"/api/v1/admin/avatars/{target_av['id']}/emotion-profile")
        assert av_get.status_code == 200
        av_data = av_get.json()
        assert av_data["source"] in {"manifest_auto", "builtin_default"}
        assert "states" in av_data and len(av_data["states"]) >= 1
        assert "<avatar_emotion>" in av_data["rendered_prompt"]

        # 2. PUT avatar default emotion profile with custom token
        rows = list(av_data["profile"]["rows"])
        rows.append(
            {
                "token": "point_cart",
                "description": "引导点击左下角小黄车下单",
                "variants": [{"state_id": rows[0]["variants"][0]["state_id"], "weight": 1}],
                "repeat_mode": "once_then_explain",
                "enabled": True,
            }
        )
        av_draft = {**av_data["profile"], "rows": rows}
        av_put = client.put(
            f"/api/v1/admin/avatars/{target_av['id']}/emotion-profile",
            json={"profile": av_draft},
        )
        assert av_put.status_code == 200, av_put.text
        assert av_put.json()["source"] == "avatar_default"
        assert "[emo:point_cart]" in av_put.json()["rendered_prompt"]

        # Both role_a and role_b inherit avatar_default
        ra_get = client.get(f"/api/v1/admin/roles/{role_a['id']}/emotion-profile").json()
        rb_get = client.get(f"/api/v1/admin/roles/{role_b['id']}/emotion-profile").json()
        assert ra_get["source"] == "avatar_default"
        assert rb_get["source"] == "avatar_default"
        assert "point_cart" in ra_get["profile"]["emotions"]

        # 3. Preview endpoint matches render_emotion_prompt() verbatim
        prev = client.post(
            "/api/v1/admin/emotion-profile/preview",
            json={"avatar_id": target_av["id"], "profile": av_draft},
        )
        assert prev.status_code == 200
        assert prev.json()["valid"] is True
        assert prev.json()["rendered_prompt"] == av_put.json()["rendered_prompt"]

        # Invalid token & missing idle rejected
        bad_prev = client.post(
            "/api/v1/admin/emotion-profile/preview",
            json={
                "avatar_id": target_av["id"],
                "profile": {
                    "rows": [
                        {"token": "bad123", "description": "bad", "variants": [{"state_id": "idle"}], "is_idle": True}
                    ]
                },
            },
        )
        assert bad_prev.status_code == 200
        assert bad_prev.json()["valid"] is False
        assert len(bad_prev.json()["errors"]) >= 1

        bad_put = client.put(
            f"/api/v1/admin/roles/{role_a['id']}/emotion-profile",
            json={
                "profile": {
                    "rows": [
                        {"token": "happy", "description": "no idle", "variants": [{"state_id": "idle"}]}
                    ]
                }
            },
        )
        assert bad_put.status_code == 422
        assert bad_put.json()["code"] == "VALIDATION_ERROR"
        assert isinstance(bad_put.json()["errors"], list)

        # 4. Copy-on-Override for role_a does NOT affect role_b
        ra_rows = [dict(r) for r in rows]
        ra_rows[-1] = {**ra_rows[-1], "description": "仅角色A专属引导话术"}
        ra_put = client.put(
            f"/api/v1/admin/roles/{role_a['id']}/emotion-profile",
            json={"profile": {**av_draft, "rows": ra_rows}},
        )
        assert ra_put.status_code == 200
        assert ra_put.json()["source"] == "role_override"
        assert "仅角色A专属引导话术" in ra_put.json()["rendered_prompt"]

        rb_after = client.get(f"/api/v1/admin/roles/{role_b['id']}/emotion-profile").json()
        assert rb_after["source"] == "avatar_default"
        assert "仅角色A专属引导话术" not in rb_after["rendered_prompt"]

        # GET /api/v1/emotions?role_id=... reflects role_a override vs role_b default
        em_a = client.get(f"/api/v1/emotions?role_id={role_a['id']}").json()
        em_b = client.get(f"/api/v1/emotions?role_id={role_b['id']}").json()
        assert em_a["emotions"]["point_cart"]["description"] == "仅角色A专属引导话术"
        assert em_b["emotions"]["point_cart"]["description"] == "引导点击左下角小黄车下单"

        # WS set_role returns resolved emotion_profile and source
        with client.websocket_connect("/ws/chat/ws_emo_test") as ws:
            ws.send_json({"type": "set_role", "role_id": role_a["id"]})
            msg = ws.receive_json()
            assert msg["kind"] == "role.applied"
            assert msg["metadata"]["role_id"] == role_a["id"]
            assert msg["metadata"]["emotion_profile_source"] == "role_override"
            assert "point_cart" in msg["metadata"]["emotion_profile"]["emotions"]

        # 5. DELETE role_a override restores following avatar_default
        ra_del = client.delete(f"/api/v1/admin/roles/{role_a['id']}/emotion-profile")
        assert ra_del.status_code == 200
        assert ra_del.json()["source"] == "avatar_default"

        # 6. DELETE avatar default restores manifest_auto
        av_del = client.delete(f"/api/v1/admin/avatars/{target_av['id']}/emotion-profile")
        assert av_del.status_code == 200
        assert av_del.json()["source"] in {"manifest_auto", "builtin_default"}


def test_import_zip_without_emotion_slots_auto_derives_draft(tmp_path: Path, monkeypatch) -> None:
    with _make_client(tmp_path, monkeypatch) as client:
        zbytes = _make_zip_bytes(
            {
                "custom_idle.mp4": b"\x00\x00\x00\x18ftypmp42fake",
                "custom_happy.mp4": b"\x00\x00\x00\x18ftypmp42fake",
            }
        )
        imp = client.post(
            "/api/v1/admin/avatars/import",
            data={"display_name": "无预设包", "avatar_key": "no_slots_pack"},
            files={"file": ("pack.zip", zbytes, "application/zip")},
        )
        assert imp.status_code == 201
        av = imp.json()["avatar"]
        ep = client.get(f"/api/v1/admin/avatars/{av['id']}/emotion-profile")
        assert ep.status_code == 200
        body = ep.json()
        assert body["source"] == "manifest_auto"
        assert "neutral" in body["profile"]["emotions"]
        assert "happy" in body["profile"]["emotions"]
