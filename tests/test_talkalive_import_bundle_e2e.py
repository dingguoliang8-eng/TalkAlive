"""End-to-end tests for merged avatar-pack (cast + green_screen + showroom_explain),
export-talkalive bundle generation, and TalkAlive Studio zero-config one-click import."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
AVATAR_PACK_ROOT = REPO_ROOT / "skills" / "avatar-pack"
if str(AVATAR_PACK_ROOT) not in sys.path:
    sys.path.insert(0, str(AVATAR_PACK_ROOT))

from avatar_pack.cli import main as cli_main  # noqa: E402
from avatar_pack.dashscope_anchor import generation_parameters  # noqa: E402
from avatar_pack.manifest import verify_sha256sums  # noqa: E402
from avatar_pack.media import sha256_file  # noqa: E402
from avatar_pack.pipeline import Pipeline  # noqa: E402
from avatar_pack.prompts import build_anchor_prompt_plan, load_prompts  # noqa: E402
from avatar_pack.providers.google_gflow import GoogleGFlowProvider  # noqa: E402
from avatar_pack.scenes import load_scene_preset, scene_state_order  # noqa: E402
from avatar_pack.spec import ProjectSpec  # noqa: E402
from avatar_pack.talkalive_bundle import export_talkalive_bundle  # noqa: E402
from runtime.admin.avatar_import import import_avatar_from_path  # noqa: E402
from runtime.config import load_config  # noqa: E402
from runtime.emotions import EmotionProfile, derive_emotion_profile_from_manifest  # noqa: E402
from runtime.server import create_app  # noqa: E402


def _make_canvas(width: int = 480, height: int = 854, *, green: bool = False) -> np.ndarray:
    img = np.zeros((height, width, 3), dtype=np.uint8)
    if green:
        img[:, :, 1] = 255
    else:
        img[:, :, 0] = 60
        img[:, :, 1] = 90
        img[:, :, 2] = 140
    # Draw subtle center patch so frames are non-trivial and distinct
    cv2.rectangle(img, (width // 3, height // 4), (width * 2 // 3, height * 3 // 4), (210, 190, 170), -1)
    return img


def _synth_clip(path: Path, base: np.ndarray, seed: int, *, frames: int = 24, fps: int = 24) -> None:
    h, w = base.shape[:2]
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
        "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-bf", "0", "-g", str(max(1, frames - 1)),
        str(path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    for i in range(frames):
        frame = base.copy()
        if 1 <= i < frames - 1:
            dx = int(12 * np.sin(np.pi * i / max(1, frames - 1)))
            cx = (w // 2) + dx
            cy = (h // 2) + (seed % 5) * 4
            cv2.circle(frame, (cx, cy), 18, (240, 220, 80), -1)
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    err = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
    assert proc.wait() == 0, f"ffmpeg failed: {err}"


def _make_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    data_root = tmp_path / "data"
    data_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("TALKALIVE_DATA_DIR", str(data_root))
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(data_root / "talkalive.db"))
    monkeypatch.setenv("LIPSYNC_BACKEND", "mock")
    cfg = load_config(REPO_ROOT / "config" / "talkalive.example.yaml")
    cfg.lipsync.backend = "mock"
    cfg.tts.provider = "off"
    cfg.tts.enabled = False
    cfg.asr.provider = "off"
    cfg.asr.enabled = False
    app = create_app(cfg)
    return TestClient(app)


def test_merged_cast_green_screen_showroom_explain_and_providers(tmp_path: Path) -> None:
    # 1. showroom_explain supports green_screen and defines explain_base_a/b/c without thinking
    sr_explain = load_scene_preset("showroom_explain")
    assert "green_screen" in sr_explain["supported_backgrounds"]
    gs_dir = sr_explain["background_directives"]["green_screen"]
    assert "#00FF00" in gs_dir["2ref"] and "#00FF00" in gs_dir["3ref"]
    order = scene_state_order("showroom_explain")
    assert "thinking" not in order
    assert {"explain_base_a", "explain_base_b", "explain_base_c"}.issubset(set(order))

    # 2. prompts.py keeps both green_screen and studio_white in demo_casting_backgrounds
    prompts = load_prompts()
    cast_bgs = prompts["anchor"]["demo_casting_backgrounds"]
    assert "green_screen" in cast_bgs and "studio_white" in cast_bgs
    plan_gs = build_anchor_prompt_plan(
        prompts,
        anchor_mode="cast",
        framing="three_quarter",
        background_preset="green_screen",
        casting_archetype="showroom_female",
        provider_kind="aliyun_dashscope",
        image_model="wan2.7-image-pro",
        width=1080,
        height=1920,
    )
    assert plan_gs["anchor_mode"] == "cast"
    assert plan_gs["casting_background"] == "green_screen"
    assert "#00FF00" in plan_gs["positive_prompt"]
    assert any("green spill" in item.lower() for item in plan_gs["negative_constraints"])
    assert plan_gs["generation_parameters"]["size"] == "1152*2048"

    # 3. generation_parameters zero_ref=True -> 1152*2048 for 9:16
    assert generation_parameters("wan2.7-image-pro", width=1080, height=1920, zero_ref=True)["size"] == "1152*2048"
    assert generation_parameters("wan2.7-image-pro", width=1080, height=1920, zero_ref=False)["size"] == "2K"

    # 4. google_gflow defaults to 720p, t2i when zero refs, passes --resolution
    g_spec = ProjectSpec(character_id="gf_cast", preset="google_gflow", anchor_mode="cast", background_preset="green_screen")
    assert g_spec.provider.resolution == "720p"
    gf = GoogleGFlowProvider()
    t2i_cmd = gf.build_image_command("cast prompt", [], tmp_path / "out.png")
    assert t2i_cmd[:3] == ["gflow", "image", "t2i"]
    i2v_cmd = gf.build_video_command("idle prompt", tmp_path / "a.png", tmp_path / "a.png", tmp_path / "v.mp4")
    assert "--resolution" in i2v_cmd and "720p" in i2v_cmd
    assert gf.doctor()["resolution"] == "720p"

    # 5. Pipeline cast mode with candidates=2 + green_screen runs non-blocking corner QC & emits grid.jpg
    class _FakeCastProvider:
        name = "fake_cast"

        def generate_image(self, prompt, refs, out_file, **kwargs):
            out = Path(out_file)
            out.parent.mkdir(parents=True, exist_ok=True)
            img = _make_canvas(540, 960, green=True)
            if out.name == "cand_2.png":
                # Make top-left corner uneven to verify non-blocking WARN
                img[:60, :60, 1] = 170
            cv2.imwrite(str(out), img)
            return {"ok": True, "path": str(out)}

        def doctor(self):
            return {"ok": True, "image_ready": True, "video_ready": True}

    c_spec = ProjectSpec(
        character_id="cast_gs_demo",
        anchor_mode="cast",
        casting_archetype="showroom_male",
        framing="half_body",
        background_preset="green_screen",
        output_root=tmp_path / "dist",
        review=True,
    )
    pipe = Pipeline(c_spec)
    pipe._image_provider = _FakeCastProvider()
    res = pipe.stage_anchor(candidates=2, skip_cv=True)
    assert res["status"] == "AWAITING_ANCHOR_REVIEW"
    assert res["candidate_grid"] and Path(res["candidate_grid"]).is_file()
    assert len(res["green_screen_qc"]["candidates"]) == 2
    assert res["green_screen_qc"]["candidates"][0]["status"] == "PASS"
    assert res["green_screen_qc"]["candidates"][1]["status"] == "WARN"
    assert res.get("warnings")


@pytest.mark.parametrize(
    "case_id,scene_preset,bg_preset,expected_scene,expected_bg,display_name",
    [
        ("real_sr", "showroom_presenter", "studio_light", "showroom_presenter", "real_scene", "实景女顾问"),
        ("gs_sr", "showroom_presenter", "green_screen", "showroom_presenter", "green_screen", "绿幕男顾问"),
        ("sr_explain", "showroom_explain", "green_screen", "showroom_presenter", "green_screen", "展厅主讲绿幕"),
    ],
)
def test_build_export_talkalive_and_one_click_import_e2e(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case_id: str,
    scene_preset: str,
    bg_preset: str,
    expected_scene: str,
    expected_bg: str,
    display_name: str,
) -> None:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg/ffprobe required")

    states = scene_state_order(scene_preset)
    base = _make_canvas(480, 854, green=(bg_preset == "green_screen"))
    inputs = tmp_path / f"in_{case_id}"
    inputs.mkdir()
    anchor_png = inputs / "anchor.png"
    cv2.imwrite(str(anchor_png), base)
    for idx, st in enumerate(states, start=1):
        _synth_clip(inputs / f"{case_id}_{st}.mp4", base, idx, frames=24, fps=24)

    spec = ProjectSpec(
        character_id=case_id,
        display_name=display_name,
        scene_preset=scene_preset,
        background_preset=bg_preset,
        framing="half_body",
        width=480,
        height=854,
        frames=24,
        fps=24,
        output_root=tmp_path / f"dist_{case_id}",
        provider={"kind": "local_import", "import_dir": inputs, "anchor_image": anchor_png},
        bake={"engine": "musetalk"},
    )
    pipe = Pipeline(spec)
    build_res = pipe.stage_build(make_demo=False, adapter_frames=25, preset="veryfast")
    assert build_res["status"] == "PASS"
    pack_dir = Path(build_res["pack_dir"])
    zip_meta = build_res["talkalive_import_zip"]
    assert zip_meta is not None
    zip_path = pack_dir / zip_meta["path"]
    assert zip_path.is_file()
    assert verify_sha256sums(pack_dir)["ok"] is True

    # Validate flat zip spec: manifest.json ZIP_STORED first, poster.jpg, no forbidden files
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        assert infos[0].filename == "manifest.json"
        assert infos[0].compress_type == zipfile.ZIP_STORED
        names = [i.filename for i in infos]
        assert "poster.jpg" in names
        assert all("/" not in n for n in names)
        assert not any(n in {"SHA256SUMS"} or n.endswith(".yaml") for n in names)
        bundle_manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert bundle_manifest["schema_version"] == "1.2"
        assert bundle_manifest["talkalive_import_bundle"] is True
        assert bundle_manifest["prebuilt_25fps_cfr"] is True
        assert bundle_manifest["display_name"] == display_name
        assert bundle_manifest["scene"] == expected_scene
        assert bundle_manifest["raw_scene_preset"] == scene_preset
        assert bundle_manifest["background_preset"] == expected_bg
        assert isinstance(bundle_manifest["states"], dict)
        assert set(bundle_manifest["states"].keys()) == set(states)
        assert bundle_manifest["emotion_slots"]
        idle_clip_bytes = zf.read(f"{case_id}_idle.mp4")
        expected_idle_sha = hashlib.sha256(idle_clip_bytes).hexdigest()
        assert bundle_manifest["states"]["idle"]["sha256"] == expected_idle_sha
        if expected_bg == "green_screen":
            assert bundle_manifest["chroma_key_recommended"] is True
            assert bundle_manifest["default_key_color"] == "#00FF00"

    # Also test CLI export-talkalive overriding output path
    runner = CliRunner()
    cli_out = tmp_path / f"{case_id}_cli.zip"
    r_cli = runner.invoke(
        cli_main,
        ["export-talkalive", str(pack_dir), "--out", str(cli_out), "--display-name", display_name],
    )
    assert r_cli.exit_code == 0, r_cli.output
    cli_payload = json.loads(r_cli.output)
    assert cli_payload["status"] == "PASS" and cli_out.is_file()

    # Verify generated emotion_slots validate cleanly through TalkAlive EmotionProfile
    prof, src = derive_emotion_profile_from_manifest(bundle_manifest)
    assert isinstance(prof, EmotionProfile)
    assert src == "manifest_auto"

    # Upload directly to POST /api/v1/admin/avatars/import with NO form overrides (empty defaults)
    with _make_client(tmp_path / f"srv_{case_id}", monkeypatch) as client:
        resp = client.post(
            "/api/v1/admin/avatars/import",
            data={"normalize_videos": "true"},
            files={"file": (zip_path.name, zip_path.read_bytes(), "application/zip")},
        )
        assert resp.status_code == 201, resp.text
        av = resp.json()["avatar"]
        assert av["display_name"] == display_name
        assert av["manifest"]["scene"] == expected_scene
        assert av["manifest"]["scene_preset"] == expected_scene
        assert av["background_preset"] == expected_bg
        assert av["manifest"]["poster"] == "poster.jpg"
        assert av["manifest"]["passthrough_25fps_count"] == len(states)
        assert av["manifest"]["emotion_slots"]

        # Lossless 25fps CFR passthrough preserves exact bytes & SHA-256
        imported_dir = client.app.state.runtime.data_root / "avatars" / av["avatar_key"]
        assert sha256_file(imported_dir / f"{case_id}_idle.mp4") == expected_idle_sha

        # poster.jpg served over HTTP 200
        poster_resp = client.get(f"/data/avatars/{av['avatar_key']}/poster.jpg")
        assert poster_resp.status_code == 200 and len(poster_resp.content) > 100

        # emotion-profile endpoint works out of the box
        emo_resp = client.get(f"/api/v1/admin/avatars/{av['id']}/emotion-profile")
        assert emo_resp.status_code == 200, emo_resp.text
        assert len(emo_resp.json()["profile"]["rows"]) >= 4

        # background endpoint reflects green_screen flag
        bg_resp = client.get(f"/api/v1/admin/avatars/{av['id']}/background")
        assert bg_resp.status_code == 200
        assert bg_resp.json()["is_green_screen"] is (expected_bg == "green_screen")


def test_no_talkalive_zip_flag_and_list_states_backcompat(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg required")
    base = _make_canvas(480, 854)
    inputs = tmp_path / "in_nozip"
    inputs.mkdir()
    anchor_png = inputs / "anchor.png"
    cv2.imwrite(str(anchor_png), base)
    for idx, st in enumerate(scene_state_order("showroom_presenter"), start=1):
        _synth_clip(inputs / f"nozip_{st}.mp4", base, idx, frames=24, fps=24)

    spec = ProjectSpec(
        character_id="nozip",
        scene_preset="showroom_presenter",
        width=480,
        height=854,
        frames=24,
        fps=24,
        output_root=tmp_path / "dist_nozip",
        provider={"kind": "local_import", "import_dir": inputs, "anchor_image": anchor_png},
    )
    res = Pipeline(spec).stage_build(make_demo=False, adapter_frames=25, preset="veryfast", export_talkalive_zip=False)
    assert res["status"] == "PASS"
    assert res["talkalive_import_zip"] is None
    assert not (Path(res["pack_dir"]) / "nozip_talkalive_import.zip").exists()

    # Legacy list-format manifest.json states compatibility in import_avatar_from_path
    legacy_zip = tmp_path / "legacy_list.zip"
    idle_mp4 = Path(res["pack_dir"]) / "adapters" / "livetalking" / "clips_25fps" / "nozip_idle.mp4"
    poster_jpg = tmp_path / "poster.jpg"
    cv2.imwrite(str(poster_jpg), base)
    legacy_manifest = {
        "display_name": "旧清单列表形象",
        "scene_preset": "showroom_explain",
        "background_preset": "green_screen",
        "states": [
            {
                "state_id": "idle",
                "path": "nozip_idle.mp4",
                "label_zh": "待机",
                "fps": 25,
                "frame_count": 25,
            }
        ],
    }
    with zipfile.ZipFile(legacy_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("manifest.json", json.dumps(legacy_manifest, ensure_ascii=False))
        zf.write(idle_mp4, arcname="nozip_idle.mp4")
        zf.write(poster_jpg, arcname="poster.jpg")

    imported = import_avatar_from_path(
        filename=legacy_zip.name,
        payload_path=legacy_zip,
        data_root=tmp_path / "legacy_data",
        normalize_videos=True,
    )
    assert imported["display_name"] == "旧清单列表形象"
    assert imported["manifest"]["scene"] == "showroom_presenter"
    assert imported["background_preset"] == "green_screen"
    assert imported["manifest"]["poster"] == "poster.jpg"
    assert imported["manifest"]["passthrough_25fps_count"] == 1
    assert "idle" in imported["manifest"]["states"]
