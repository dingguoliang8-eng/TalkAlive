"""Boundary tests for avatar clip upload guards, ZIP import safety, and green-screen background gates."""

from __future__ import annotations

import io
import json
import stat
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import runtime.admin.avatar_import as avatar_import_mod
from runtime.admin.avatar_import import MAX_ZIP_ENTRIES, import_avatar_from_path
from runtime.admin.backgrounds import BackgroundValidationError, validate_and_inspect_background
from runtime.config import load_config
from runtime.server import create_app


def _make_cfg(tmp_path: Path):
    cfg = load_config()
    cfg.admin.db_path = str(tmp_path / "studio.db")
    cfg.lipsync.backend = "mock"
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    return cfg


def _make_png_bytes(w: int = 32, h: int = 32, color: tuple[int, int, int] = (20, 40, 80)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(w: int = 32, h: int = 32) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (100, 120, 140)).save(buf, format="JPEG")
    return buf.getvalue()


def _create_custom_avatar(store, data_root: Path, *, key: str, preset: str = "real_scene") -> dict:
    av_dir = data_root / "avatars" / key
    av_dir.mkdir(parents=True, exist_ok=True)
    (av_dir / f"{key}_idle.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32)
    manifest = {
        "avatar_key": key,
        "display_name": key,
        "background_preset": preset,
        "chroma_key_recommended": preset == "green_screen",
        "fps": 25,
        "asset_base_url": f"/data/avatars/{key}",
        "states": {
            "idle": {"avatar_id": f"{key}_idle", "video": f"{key}_idle.mp4", "label_zh": "待机"},
        },
    }
    (av_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return store.create_avatar(
        avatar_key=key,
        display_name=key,
        source_type="local_import",
        storage_dir=f"data/avatars/{key}",
        background_preset=preset,
        state_count=1,
        manifest=manifest,
    )


def test_upload_clip_enforces_builtin_readonly_state_id_ext_replace_and_safe_filename(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Stub FFmpeg normalization to lossless copy so test is deterministic & instantaneous
    def _fake_norm(src_path: Path, dst_path: Path, **_kwargs):
        dst_path.write_bytes(src_path.read_bytes())
        return {
            "normalized": False,
            "passthrough": True,
            "warnings": [],
            "meta": {"available": True, "width": 720, "height": 1280, "fps": 25.0, "duration_s": 4.0, "frame_count": 100},
        }

    monkeypatch.setattr(avatar_import_mod, "normalize_video_25fps_cfr", _fake_norm)

    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        builtin = next(a for a in state.store.list_avatars() if a["source_type"] == "builtin")

        # 1. Built-in avatar is strictly read-only -> 409 BUILTIN_READONLY
        r_ro = client.post(
            f"/api/v1/admin/avatars/{builtin['id']}/clips",
            data={"state_id": "wave_bye"},
            files={"file": ("clip.mp4", b"fake-mp4-data", "video/mp4")},
        )
        assert r_ro.status_code == 409
        assert r_ro.json()["code"] == "BUILTIN_READONLY"

        custom = _create_custom_avatar(state.store, state.data_root, key="custom_clip_av")

        # 2. Malicious / malformed state_id rejected -> 422 VALIDATION_ERROR
        for bad_sid in ("../pwn", "WaveBye", "a", "x" * 33, "a-b", "9start", "a/b"):
            r_sid = client.post(
                f"/api/v1/admin/avatars/{custom['id']}/clips",
                data={"state_id": bad_sid},
                files={"file": ("clip.mp4", b"fake-mp4-data", "video/mp4")},
            )
            assert r_sid.status_code == 422, f"state_id={bad_sid}: {r_sid.text}"
            assert r_sid.json()["code"] == "VALIDATION_ERROR"

        # 3. Non-video extension rejected -> 422 INVALID_CLIP_FORMAT
        for bad_file in ("shell.sh", "img.png", "xss.svg", "noext"):
            r_ext = client.post(
                f"/api/v1/admin/avatars/{custom['id']}/clips",
                data={"state_id": "wave_bye"},
                files={"file": (bad_file, b"data", "application/octet-stream")},
            )
            assert r_ext.status_code == 422
            assert r_ext.json()["code"] == "INVALID_CLIP_FORMAT"

        # 4. Path-traversal upload filename is normalized strictly inside data/avatars/<key>/
        r_ok = client.post(
            f"/api/v1/admin/avatars/{custom['id']}/clips",
            data={"state_id": "wave_bye", "label": "挥手告别"},
            files={"file": ("../../evil_name.mp4", b"valid-bytes", "video/mp4")},
        )
        assert r_ok.status_code == 201, r_ok.text
        body = r_ok.json()
        assert body["state"]["video"] == "custom_clip_av_wave_bye.mp4"
        expected_clip = state.data_root / "avatars" / "custom_clip_av" / "custom_clip_av_wave_bye.mp4"
        assert expected_clip.is_file()
        assert not (state.data_root / "evil_name.mp4").exists()

        # 5. Duplicate state_id without replace=true -> 409 STATE_ALREADY_EXISTS; with replace=true -> 200
        r_dup = client.post(
            f"/api/v1/admin/avatars/{custom['id']}/clips",
            data={"state_id": "wave_bye"},
            files={"file": ("clip2.mp4", b"v2", "video/mp4")},
        )
        assert r_dup.status_code == 409
        assert r_dup.json()["code"] == "STATE_ALREADY_EXISTS"

        r_rep = client.post(
            f"/api/v1/admin/avatars/{custom['id']}/clips",
            data={"state_id": "wave_bye", "replace": "true"},
            files={"file": ("clip2.mp4", b"v2-bytes", "video/mp4")},
        )
        assert r_rep.status_code == 200
        assert r_rep.json()["replaced"] is True
        assert expected_clip.read_bytes() == b"v2-bytes"


def test_avatar_zip_import_blocks_traversal_symlink_forbidden_ext_and_entry_cap(tmp_path: Path) -> None:
    data_root = tmp_path / "data"

    def _make_zip(name: str, builder) -> Path:
        zp = tmp_path / name
        with zipfile.ZipFile(zp, "w") as zf:
            builder(zf)
        return zp

    # 1. Path traversal entry
    z_trav = _make_zip("trav.zip", lambda zf: zf.writestr("../escape.mp4", b"x"))
    with pytest.raises(ValueError, match="traversal"):
        import_avatar_from_path(filename="trav.zip", payload_path=z_trav, avatar_key="k_trav", data_root=data_root)
    assert not (data_root / "avatars" / "k_trav").exists()

    # 2. Symlink entry (Unix external_attr S_IFLNK)
    def _add_symlink(zf: zipfile.ZipFile):
        zi = zipfile.ZipInfo("demo_idle.mp4")
        zi.create_system = 3
        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(zi, "/etc/passwd")

    z_sym = _make_zip("sym.zip", _add_symlink)
    with pytest.raises(ValueError, match="Symlink"):
        import_avatar_from_path(filename="sym.zip", payload_path=z_sym, avatar_key="k_sym", data_root=data_root)
    assert not (data_root / "avatars" / "k_sym").exists()

    # 3. Forbidden file extension (.py)
    z_ext = _make_zip("badext.zip", lambda zf: zf.writestr("run.py", b"print(1)"))
    with pytest.raises(ValueError, match="Forbidden file extension"):
        import_avatar_from_path(filename="badext.zip", payload_path=z_ext, avatar_key="k_ext", data_root=data_root)

    # 4. Entry count cap (> MAX_ZIP_ENTRIES)
    def _add_many(zf: zipfile.ZipFile):
        for i in range(MAX_ZIP_ENTRIES + 1):
            zf.writestr(f"clip_{i}.mp4", b"0")

    z_many = _make_zip("many.zip", _add_many)
    with pytest.raises(ValueError, match="too many entries"):
        import_avatar_from_path(filename="many.zip", payload_path=z_many, avatar_key="k_many", data_root=data_root)


def test_background_upload_validation_blocks_svg_magic_mismatch_and_traversal() -> None:
    png_bytes = _make_png_bytes()
    jpg_bytes = _make_jpeg_bytes()

    with pytest.raises(BackgroundValidationError) as exc_svg:
        validate_and_inspect_background(filename="bg.svg", content_type="image/svg+xml", raw_bytes=b"<svg/>")
    assert exc_svg.value.code == "FORBIDDEN_FORMAT"

    with pytest.raises(BackgroundValidationError) as exc_mismatch:
        validate_and_inspect_background(filename="spoof.png", content_type="image/png", raw_bytes=jpg_bytes)
    assert exc_mismatch.value.code == "INVALID_IMAGE_CONTENT"

    with pytest.raises(BackgroundValidationError) as exc_trav:
        validate_and_inspect_background(filename="../bg.png", content_type="image/png", raw_bytes=png_bytes)
    assert exc_trav.value.code == "INVALID_FILENAME"

    ext, mime, w, h = validate_and_inspect_background(
        filename="studio.png", content_type="image/png", raw_bytes=png_bytes
    )
    assert (ext, mime, w, h) == (".png", "image/png", 32, 32)


def test_green_screen_gate_blocks_real_scene_and_role_cannot_override_chroma(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        bg = client.post(
            "/api/v1/admin/backgrounds",
            files={"file": ("office.png", _make_png_bytes(), "image/png")},
            data={"display_name": "Office"},
        ).json()["background"]

        av_real = _create_custom_avatar(state.store, state.data_root, key="real_av", preset="real_scene")
        av_green = _create_custom_avatar(state.store, state.data_root, key="green_av", preset="green_screen")
        default_role = state.store.get_default_role()
        assert default_role is not None
        voice_id = default_role["voice_id"]

        role_real = state.store.create_role(
            name="RealRole", avatar_id=av_real["id"], voice_id=voice_id, system_prompt="测试角色"
        )
        role_green = state.store.create_role(
            name="GreenRole", avatar_id=av_green["id"], voice_id=voice_id, system_prompt="绿幕角色"
        )

        # 1. Real-scene avatar & role strictly reject background/chroma binding -> 409 NOT_GREEN_SCREEN
        r1 = client.put(
            f"/api/v1/admin/avatars/{av_real['id']}/background",
            json={"background_id": bg["id"], "chroma_key": {"enabled": True, "key_color": "#00FF00"}},
        )
        assert r1.status_code == 409 and r1.json()["code"] == "NOT_GREEN_SCREEN"

        r2 = client.put(
            f"/api/v1/admin/roles/{role_real['id']}/background",
            json={"background_id": bg["id"]},
        )
        assert r2.status_code == 409 and r2.json()["code"] == "NOT_GREEN_SCREEN"

        # 2. Invalid chroma_key bounds rejected (bool similarity / out-of-range / invalid hex)
        for bad_ck in (
            {"enabled": True, "similarity": True},
            {"enabled": True, "similarity": 1.5},
            {"enabled": True, "key_color": "green"},
        ):
            r_bad = client.put(
                f"/api/v1/admin/avatars/{av_green['id']}/background",
                json={"background_id": bg["id"], "chroma_key": bad_ck},
            )
            assert r_bad.status_code == 422

        # 3. Green-screen role PUT ignores client-supplied chroma_key (avatar owns chroma params)
        r_role = client.put(
            f"/api/v1/admin/roles/{role_green['id']}/background",
            json={"background_id": bg["id"], "chroma_key": {"enabled": True, "key_color": "#0000FF"}},
        )
        assert r_role.status_code == 200
        role_bg = r_role.json()["role"]["background_config"]
        assert role_bg["background_id"] == bg["id"]
        assert role_bg["background_url"] == bg["url"]
        assert role_bg["chroma_key"]["enabled"] is False
        assert role_bg["chroma_key"]["key_color"] == "#00FF00"

        # 4. Flipping green-screen avatar to real_scene forces public /api/v1/status chroma disabled
        r_flip = client.patch(
            f"/api/v1/admin/avatars/{av_green['id']}/background-preset",
            json={"background_preset": "real_scene"},
        )
        assert r_flip.status_code == 200
        roles_pub = client.get("/api/v1/status").json()["roles"]
        pub_green = next(r for r in roles_pub if r["id"] == role_green["id"])
        assert pub_green["is_green_screen"] is False
        assert pub_green["background_config"]["background_id"] is None
        assert pub_green["background_config"]["chroma_key"]["enabled"] is False


def test_device_role_and_heartbeat_include_background_url(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        bg = client.post(
            "/api/v1/admin/backgrounds",
            files={"file": ("lobby.png", _make_png_bytes(), "image/png")},
            data={"display_name": "Lobby"},
        ).json()["background"]
        av_green = _create_custom_avatar(state.store, state.data_root, key="dev_green_av", preset="green_screen")
        voice_id = state.store.get_default_role()["voice_id"]  # type: ignore[index]
        role = state.store.create_role(
            name="KioskGreen", avatar_id=av_green["id"], voice_id=voice_id, system_prompt="大屏角色"
        )
        assert client.put(f"/api/v1/admin/roles/{role['id']}/background", json={"background_id": bg["id"]}).status_code == 200

        dev_resp = client.post(
            "/api/v1/admin/devices",
            json={"device_name": "Kiosk-1", "device_type": "web_kiosk", "role_id": role["id"]},
        ).json()
        token = dev_resp["device_token"]

        role_resp = client.get("/api/v1/device/role", headers={"Authorization": f"Bearer {token}"}).json()
        assert role_resp["role"]["background_config"]["background_url"] == bg["url"]

        hb_resp = client.post(
            "/api/v1/device/heartbeat",
            headers={"Authorization": f"Bearer {token}"},
            json={"client_version": "1.0.0"},
        ).json()
        assert hb_resp["assigned_role"]["background_config"]["background_url"] == bg["url"]


@pytest.mark.xfail(
    strict=True,
    reason="BUG-P2: runtime/db/repos/avatars.py:242 set_avatar_background_preset('real_scene') leaves stale roles.background_config_json blocking background deletion",
)
def test_xfail_switching_avatar_to_real_scene_unblocks_background_deletion(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        bg = client.post(
            "/api/v1/admin/backgrounds",
            files={"file": ("stage.png", _make_png_bytes(), "image/png")},
            data={"display_name": "Stage"},
        ).json()["background"]
        av_green = _create_custom_avatar(state.store, state.data_root, key="flip_av", preset="green_screen")
        voice_id = state.store.get_default_role()["voice_id"]  # type: ignore[index]
        role = state.store.create_role(
            name="FlipRole", avatar_id=av_green["id"], voice_id=voice_id, system_prompt="切换测试角色"
        )
        assert client.put(f"/api/v1/admin/roles/{role['id']}/background", json={"background_id": bg["id"]}).status_code == 200

        # Switch avatar to real_scene -> background is no longer usable by this role and should be deletable
        assert (
            client.patch(
                f"/api/v1/admin/avatars/{av_green['id']}/background-preset",
                json={"background_preset": "real_scene"},
            ).status_code
            == 200
        )
        del_resp = client.delete(f"/api/v1/admin/backgrounds/{bg['id']}")
        assert del_resp.status_code == 200


@pytest.mark.xfail(
    strict=True,
    reason="BUG-P2: runtime/admin/avatar_import.py:414 checks __MACOSX on flattened basename instead of archive path components",
)
def test_xfail_avatar_zip_import_ignores_nested_macosx_metadata_entries(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    zp = tmp_path / "macos_pack.zip"
    real_manifest = json.dumps({"display_name": "Real Avatar", "background_preset": "green_screen"})
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("pack/demo_idle.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32)
        zf.writestr("pack/manifest.json", real_manifest)
        # macOS Archive Utility metadata folder entry with same basename
        zf.writestr("__MACOSX/pack/manifest.json", '{"display_name": "CORRUPTED_BY_MACOSX"}')

    imported = import_avatar_from_path(
        filename="macos_pack.zip",
        payload_path=zp,
        avatar_key="macos_av",
        data_root=data_root,
    )
    assert imported["display_name"] == "Real Avatar"
    assert imported["background_preset"] == "green_screen"
