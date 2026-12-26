"""Tests for multi-avatar discovery and stylized_3d zero-bake manifest forwarding in runtime/server.py."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from runtime.config import load_config
import runtime.server as server_mod


def _write_minimal_manifest(pack_dir: Path, payload: dict) -> None:
    pack_dir.mkdir(parents=True, exist_ok=True)
    (pack_dir / "manifest.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _make_stateful_manifest(pack_name: str, prefix: str, **extra) -> dict:
    states = {}
    for key in (
        "idle",
        "welcome",
        "thinking",
        "explain_base",
        "explain_left",
        "explain_right",
        "explain",
        "happy",
        "nod",
    ):
        states[key] = {
            "avatar_id": f"{prefix}_{key}",
            "video": f"{prefix}_{key}.mp4",
            "label_zh": key,
            "label_en": key,
        }
    data = {
        "schema_version": "1.2",
        "avatar_pack": pack_name,
        "fps": 25,
        "resolution": [540, 960],
        "states": states,
    }
    data.update(extra)
    return data


def _make_client_with_assets(monkeypatch, assets_root: Path) -> TestClient:
    orig_resolve = server_mod.resolve_repo_path

    def fake_resolve(rel):
        p = Path(rel)
        if not p.is_absolute() and p.parts and p.parts[0] == "assets":
            return assets_root.joinpath(*p.parts[1:])
        return orig_resolve(rel)

    monkeypatch.setattr(server_mod, "resolve_repo_path", fake_resolve)
    cfg = load_config()
    cfg.admin.db_path = str(assets_root.parent / "studio.db")
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    cfg.lipsync.backend = "mock"
    return TestClient(server_mod.create_app(cfg))


def test_missing_stylized_3d_dir_returns_no_error_and_no_404(monkeypatch, tmp_path: Path) -> None:
    assets_root = tmp_path / "assets"
    _write_minimal_manifest(assets_root / "demo-avatar", _make_stateful_manifest("demo_9state", "demo"))
    _write_minimal_manifest(assets_root / "demo-avatar-male", _make_stateful_manifest("demo_male_9state", "demo_male"))

    with _make_client_with_assets(monkeypatch, assets_root) as client:
        st = client.get("/api/v1/status")
        assert st.status_code == 200
        body = st.json()
        assert body["available_avatars"] == ["female", "male"]
        assert "stylized_3d" not in body["demo_avatars"]
        assert body["demo_avatar"]["avatar_style"] == "realistic"
        assert body["demo_avatar"]["lip_mode"] == "closed_lips"
        assert body["demo_avatar"]["lip_sync_required"] is True

        # Querying missing 3D avatar does not 404 or error
        st_3d = client.get("/api/v1/status?avatar=3d")
        assert st_3d.status_code == 200
        assert st_3d.json()["demo_avatar"] == {}

        av_list = client.get("/api/v1/avatars")
        assert av_list.status_code == 200
        assert av_list.json()["available"] == ["female", "male"]

        man_3d = client.get("/api/v1/avatars/stylized_3d/manifest")
        assert man_3d.status_code == 200
        assert man_3d.json() == {}


def test_stylized_3d_manifest_metadata_aliases_and_high_fps(monkeypatch, tmp_path: Path) -> None:
    assets_root = tmp_path / "assets"
    _write_minimal_manifest(assets_root / "demo-avatar", _make_stateful_manifest("demo_9state", "demo"))
    _write_minimal_manifest(
        assets_root / "demo-avatar-3d",
        _make_stateful_manifest(
            "demo_3d_9state",
            "demo_3d",
            avatar_style="stylized_3d",
            lip_mode="animated_talk",
            lip_sync_required=False,
            fps=60,
        ),
    )

    with _make_client_with_assets(monkeypatch, assets_root) as client:
        st = client.get("/api/v1/status").json()
        assert st["available_avatars"] == ["female", "stylized_3d"]
        m3d = st["demo_avatars"]["stylized_3d"]
        assert m3d["avatar_style"] == "stylized_3d"
        assert m3d["lip_mode"] == "animated_talk"
        assert m3d["lip_sync_required"] is False
        assert m3d["fps"] == 60
        assert m3d["asset_base_url"] == "/assets/demo-avatar-3d"
        assert len(m3d["states"]) == 9

        # Aliases resolve to the same 3D manifest
        for alias in ("3d", "stylized3d", "stylized_3d", "stylized-3d"):
            resp = client.get(f"/api/v1/avatars/{alias}/manifest")
            assert resp.status_code == 200
            assert resp.json()["avatar_pack"] == "demo_3d_9state"
            assert resp.json()["fps"] == 60

            st_alias = client.get(f"/api/v1/status?avatar={alias}")
            assert st_alias.status_code == 200
            assert st_alias.json()["demo_avatar"]["avatar_pack"] == "demo_3d_9state"

        # Session avatar switch accepts discovered 3D avatar_id and rejects unknown
        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        ok = client.post(
            f"/api/v1/session/{sid}/avatar",
            json={"avatar_id": "demo_3d_happy", "immediate": True},
        )
        assert ok.status_code == 200
        assert ok.json()["avatar_id"] == "demo_3d_happy"

        bad = client.post(
            f"/api/v1/session/{sid}/avatar",
            json={"avatar_id": "totally_unknown_avatar"},
        )
        assert bad.status_code == 422


def test_avatar_pack_v1_list_states_manifest_normalized(monkeypatch, tmp_path: Path) -> None:
    assets_root = tmp_path / "assets"
    _write_minimal_manifest(
        assets_root / "demo-avatar-3d",
        {
            "schema_version": "1.0",
            "pack_id": "mascot_v1",
            "character_id": "mascot",
            "avatar_style": "stylized_3d",
            "lip_mode": "animated_talk",
            "lip_sync_required": False,
            "states": [
                {"state_id": "idle", "path": "clips/mascot_idle.mp4", "fps": "30/1"},
                {"state_id": "happy", "path": "clips/mascot_happy.mp4", "fps": "30/1"},
            ],
        },
    )

    with _make_client_with_assets(monkeypatch, assets_root) as client:
        man = client.get("/api/v1/avatars/3d/manifest").json()
        assert man["avatar_style"] == "stylized_3d"
        assert man["lip_mode"] == "animated_talk"
        assert man["lip_sync_required"] is False
        assert man["fps"] == 30
        assert man["states"]["idle"]["video"] == "clips/mascot_idle.mp4"
        assert man["states"]["idle"]["avatar_id"] == "mascot_idle"
