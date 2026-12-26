"""TDD tests for TalkAlive v1.0.0 10-avatar catalog, no-duplicate seeding, official backgrounds, and showcase route."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from runtime.config import load_config
from runtime.db.store import StudioStore
from runtime.demo_avatars import discover_demo_avatars, merge_db_demo_avatars
from runtime.server import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent

EXPECTED_10_KEYS = {
    "female",
    "male",
    "stylized_3d",
    "gflow-livestream",
    "qwen-showroom",
    "qwen-livestream",
    "showroom-female",
    "showroom-male",
    "greenscreen-female",
    "greenscreen-male",
}


def test_discover_10_builtin_avatars_and_fresh_db_init(tmp_path: Path) -> None:
    catalog = discover_demo_avatars()
    assert set(catalog.keys()) == EXPECTED_10_KEYS
    assert len(catalog) == 10

    assert catalog["greenscreen-female"]["background_preset"] == "green_screen"
    assert catalog["greenscreen-male"]["background_preset"] == "green_screen"
    assert catalog["showroom-female"]["background_preset"] == "real_scene"
    assert catalog["showroom-male"]["background_preset"] == "real_scene"

    for key in ("showroom-female", "showroom-male", "greenscreen-female", "greenscreen-male"):
        m = catalog[key]
        assert len(m["states"]) == 9
        assert len(m.get("showcase_clips") or []) == 5

    db_path = tmp_path / "fresh.db"
    store = StudioStore(db_path)
    store.initialize(builtin_avatars=catalog)
    try:
        avatars = store.list_avatars()
        assert len(avatars) == 10
        assert {a["avatar_key"] for a in avatars} == EXPECTED_10_KEYS
        gs = [a for a in avatars if a["is_green_screen"]]
        assert {a["avatar_key"] for a in gs} == {"greenscreen-female", "greenscreen-male"}

        # Fresh start seeds the 5 official 9:16 backgrounds automatically
        bgs = store.list_backgrounds()
        assert len(bgs) == 5
        assert all(b["height"] > b["width"] for b in bgs)
        assert all(b["url"].startswith("/assets/backgrounds/") for b in bgs)
    finally:
        store.close()


def test_existing_db_with_local_import_flagships_no_duplicate_cards(tmp_path: Path) -> None:
    """Existing :8000 DB with 6 legacy builtins + 4 imported av_* flagships must remain exactly 10 avatars."""
    db_path = tmp_path / "existing.db"
    full_catalog = discover_demo_avatars()
    legacy_6 = {
        k: v
        for k, v in full_catalog.items()
        if k not in {"showroom-female", "showroom-male", "greenscreen-female", "greenscreen-male"}
    }

    # Simulate legacy DB state before v1.0.0 builtin additions: 6 builtins + 4 local_import av_* + 5 existing bgs
    store = StudioStore(db_path)
    store.initialize(builtin_avatars=legacy_6)
    try:
        imported_specs = [
            ("av_99843f24", "展厅女顾问（实景）", "showroom_female_v4_v1", "showroom_female_v4", "real_scene"),
            ("av_e30a8d24", "展厅男顾问（实景）", "showroom_male_v4_v1", "showroom_male_v4", "real_scene"),
            ("av_cac683e0", "展厅女顾问（纯绿幕）", "greenscreen_female_v4_v1", "greenscreen_female_v4", "green_screen"),
            ("av_62d027be", "展厅男顾问（纯绿幕）", "greenscreen_male_v4_v1", "greenscreen_male_v4", "green_screen"),
        ]
        for slug, name, pack, prefix, bg_preset in imported_specs:
            store.create_avatar(
                avatar_key=slug,
                display_name=name,
                source_type="local_import",
                storage_dir=f"data/avatars/{slug}",
                background_preset=bg_preset,
                state_count=9,
                manifest={
                    "avatar_pack": pack,
                    "avatar_key": slug,
                    "display_name": name,
                    "background_preset": bg_preset,
                    "asset_base_url": f"/data/avatars/{slug}",
                    "states": {"idle": {"avatar_id": f"{prefix}_idle", "video": f"{prefix}_idle.mp4"}},
                },
            )
    finally:
        store.close()

    # Re-open with full 10-avatar catalog (simulating :8000 upgrade/restart)
    upgraded = StudioStore(db_path)
    upgraded.initialize(builtin_avatars=full_catalog)
    try:
        rows = upgraded.list_avatars()
        assert len(rows) == 10, f"Expected 10 unique avatars, got {len(rows)}: {[r['avatar_key'] for r in rows]}"
        keys = {r["avatar_key"] for r in rows}
        assert {"av_99843f24", "av_e30a8d24", "av_cac683e0", "av_62d027be"}.issubset(keys)
        assert "showroom-female" not in keys
        assert "greenscreen-female" not in keys

        merged = merge_db_demo_avatars(upgraded)
        assert len(merged) == 10, f"Expected 10 merged avatars, got {len(merged)}: {list(merged.keys())}"
        assert {"av_99843f24", "av_e30a8d24", "av_cac683e0", "av_62d027be"}.issubset(set(merged.keys()))
        assert "showroom-female" not in merged
        assert "greenscreen-male" not in merged

        # Official backgrounds should NOT duplicate on repeated initialize()
        assert len(upgraded.list_backgrounds()) == 5
    finally:
        upgraded.close()


def test_imported_avatar_showcase_route_and_official_backgrounds(tmp_path: Path, monkeypatch) -> None:
    cfg_path = tmp_path / "cfg.yaml"
    cfg_path.write_text(
        f"""
server:
  host: 127.0.0.1
  port: 8000
admin:
  enabled: true
  db_path: {(tmp_path / "data" / "talkalive.db").as_posix()}
lipsync:
  backend: mock
tts:
  provider: "off"
  enabled: false
asr:
  provider: "off"
  enabled: false
""",
        encoding="utf-8",
    )
    showcase_file = tmp_path / "data" / "avatars" / "av_99843f24" / "showcase" / "zh_rehearsal_1_welcome.mp4"
    showcase_file.parent.mkdir(parents=True, exist_ok=True)
    showcase_file.write_bytes(b"\x00\x00\x00\x18ftypmp42testpayload")

    # Clear ambient DB env overrides (e.g. CI's TALKALIVE_DB_PATH) so cfg.yaml's tmp_path db_path controls state.data_root.
    monkeypatch.delenv("TALKALIVE_DB_PATH", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("TALKALIVE_START_MODE", "cpu")
    app = create_app(load_config(cfg_path))
    with TestClient(app) as client:
        # 1. Showcase clip route serves valid mp4 and blocks traversal / invalid extensions
        ok = client.get("/data/avatars/av_99843f24/showcase/zh_rehearsal_1_welcome.mp4")
        assert ok.status_code == 200
        assert ok.content.startswith(b"\x00\x00\x00\x18ftyp")

        bad_ext = client.get("/data/avatars/av_99843f24/showcase/secret.txt")
        assert bad_ext.status_code in (404, 422)

        trav = client.get("/data/avatars/av_99843f24/showcase/..%2Fmanifest.json")
        assert trav.status_code in (404, 422)

        # 2. Fresh start serves 5 official 9:16 backgrounds cleanly
        bg_resp = client.get("/api/v1/backgrounds")
        assert bg_resp.status_code == 200
        bgs = bg_resp.json()["backgrounds"]
        assert len(bgs) == 5
        for bg in bgs:
            img_resp = client.get(bg["url"])
            assert img_resp.status_code == 200, f"Failed to fetch {bg['url']}"
            assert img_resp.content[:3] == b"\xff\xd8\xff"
