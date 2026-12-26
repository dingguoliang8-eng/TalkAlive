"""Tests for avatar-pack green_screen preset, scene.json directives, manifest tags, and corner QC."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
AVATAR_PACK_ROOT = REPO_ROOT / "skills" / "avatar-pack"
if str(AVATAR_PACK_ROOT) not in sys.path:
    sys.path.insert(0, str(AVATAR_PACK_ROOT))

from avatar_pack.anchor import check_green_screen_corners  # noqa: E402
from avatar_pack.manifest import build_manifest  # noqa: E402
from avatar_pack.scene_pack import BACKGROUNDS  # noqa: E402
from avatar_pack.scenes import load_scene_preset, render_scene_anchor_prompt  # noqa: E402
from avatar_pack.spec import ProjectSpec  # noqa: E402


def test_background_enum_bidirectional_alignment() -> None:
    assert "custom_background" in BACKGROUNDS
    assert "green_screen" in BACKGROUNDS
    s1 = ProjectSpec(background_preset="custom_background")
    s2 = ProjectSpec(background_preset="green_screen")
    assert s1.background_preset == "custom_background"
    assert s2.background_preset == "green_screen"


def test_three_builtin_scenes_define_green_screen_directives() -> None:
    for scene_id in ("showroom_presenter", "livestream_host", "stylized_3d"):
        preset = load_scene_preset(scene_id)
        assert "green_screen" in preset["supported_backgrounds"]
        gs = preset["background_directives"]["green_screen"]
        assert "#00FF00" in gs["2ref"]
        assert "半身" in gs["2ref"]
        assert "无脚底" in gs["2ref"]
        assert "避绿" in gs["2ref"]
        assert "#00FF00" in gs["3ref"]

        rendered = render_scene_anchor_prompt(scene_id, background="green_screen")
        assert "#00FF00" in rendered["positive_prompt"]
        assert "绿幕褶皱" in rendered["negative_prompt"]
        assert "绿边溢色" in rendered["negative_prompt"]

    # Ensure hologram_pure_black prompt stays untouched
    black = render_scene_anchor_prompt("showroom_presenter", background="hologram_pure_black")
    assert "#000000" in black["positive_prompt"]
    assert "绿幕褶皱" not in black["negative_prompt"]


def test_build_manifest_emits_green_screen_metadata(tmp_path: Path) -> None:
    # Minimal mock clip & anchor for manifest builder
    (tmp_path / "anchors").mkdir()
    (tmp_path / "anchors" / "common_anchor.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (tmp_path / "clips").mkdir()
    clip = tmp_path / "clips" / "demo_idle.mp4"
    clip.write_bytes(b"fake")

    from avatar_pack import manifest as manifest_mod

    orig_vi = manifest_mod.video_info

    class _FakeInfo:
        nb_frames = 100
        fps_num = 25
        fps_den = 1
        duration = 4.0
        width = 1080
        height = 1920

    manifest_mod.video_info = lambda _p: _FakeInfo()
    try:
        m = build_manifest(
            tmp_path,
            character_id="demo",
            qa_report={"status": "PASS", "summary": {}, "states": {}},
            states_order=["idle"],
            background_preset="green_screen",
        )
    finally:
        manifest_mod.video_info = orig_vi

    assert m["background_preset"] == "green_screen"
    assert m["chroma_key_recommended"] is True
    assert m["default_key_color"] == "#00FF00"
    disk = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert disk["chroma_key_recommended"] is True
    assert disk["default_key_color"] == "#00FF00"


def test_check_green_screen_corners_non_blocking_qc() -> None:
    # Uniform pure green BGR=(0, 255, 0) -> PASS
    good = np.zeros((200, 200, 3), dtype=np.uint8)
    good[:, :, 1] = 255
    res_ok = check_green_screen_corners(good)
    assert res_ok["status"] == "PASS"
    assert res_ok["ok"] is True
    assert res_ok["warnings"] == []

    # Low green excess (gray) -> non-blocking WARN
    gray = np.full((200, 200, 3), 120, dtype=np.uint8)
    res_gray = check_green_screen_corners(gray)
    assert res_gray["status"] == "WARN"
    assert res_gray["ok"] is False
    assert len(res_gray["warnings"]) == 1

    # Uneven corners (spread > 25) -> non-blocking WARN
    uneven = np.zeros((200, 200, 3), dtype=np.uint8)
    uneven[:, :, 1] = 220
    uneven[:50, :50, 1] = 170  # spread = 50 > 25
    res_uneven = check_green_screen_corners(uneven)
    assert res_uneven["status"] == "WARN"
    assert res_uneven["ok"] is False
    assert res_uneven["spread"] >= 40


def test_three_quarter_and_green_screen_project_spec_and_cli() -> None:
    from click.testing import CliRunner

    from avatar_pack.cli import main as cli_main
    from avatar_pack.scene_pack import FRAMINGS
    from avatar_pack.spec import BACKGROUND_PRESETS

    assert "green_screen" in BACKGROUND_PRESETS
    assert "three_quarter" in FRAMINGS

    spec = ProjectSpec(
        character_id="demo_tq_gs",
        framing="three_quarter",
        background_preset="green_screen",
    )
    assert spec.framing == "three_quarter"
    assert spec.background_preset == "green_screen"
    assert spec.effective_background_preset == "green_screen"
    assert spec.uses_standard_template_anchor is True

    runner = CliRunner()
    res_standalone = runner.invoke(
        cli_main,
        [
            "anchor-prompt",
            "--source-photo",
            "./raw.jpg",
            "--framing",
            "three_quarter",
            "--background-preset",
            "green_screen",
            "--json",
        ],
    )
    assert res_standalone.exit_code == 0, res_standalone.output
    standalone_plan = json.loads(res_standalone.output)
    assert standalone_plan["framing"] == "three_quarter"
    assert standalone_plan["background_preset"] == "green_screen"
    assert "#00FF00" in standalone_plan["positive_prompt"]
    assert "three-quarter" in standalone_plan["positive_prompt"].lower()
    assert "mid-thigh" in standalone_plan["positive_prompt"].lower()

    res_scene = runner.invoke(
        cli_main,
        [
            "anchor-prompt",
            "--source-photo",
            "./raw.jpg",
            "--framing",
            "three_quarter",
            "--background-preset",
            "green_screen",
            "--scene-preset",
            "showroom_presenter",
            "--json",
        ],
    )
    assert res_scene.exit_code == 0, res_scene.output
    scene_plan = json.loads(res_scene.output)
    assert scene_plan["framing"] == "three_quarter"
    assert scene_plan["background_preset"] == "green_screen"
    assert scene_plan["use_standard_template"] is True
    assert scene_plan["standard_template_path"].endswith("standard_template_half_body.jpg")
    assert "#00FF00" in scene_plan["positive_prompt"]
    assert "七分身" in scene_plan["positive_prompt"]
    assert "绿幕褶皱" in " ".join(scene_plan["negative_constraints"])


def test_three_quarter_and_green_screen_prompt_builders_and_dashscope_recipe() -> None:
    from avatar_pack.dashscope_anchor import portrait_recipe
    from avatar_pack.prompts import (
        anchor_prompt,
        build_anchor_prompt_plan,
        demo_casting_prompt,
        load_prompts,
    )

    prompts = load_prompts()

    ap = anchor_prompt(prompts, framing="three_quarter", background_preset="green_screen")
    assert "#00FF00" in ap
    assert "three-quarter" in ap.lower() and "mid-thigh" in ap.lower()

    recipe = portrait_recipe("three_quarter", "green_screen", "showroom")
    assert "七分身" in recipe["positive_prompt"]
    assert "#00FF00" in recipe["positive_prompt"]
    assert "绿幕褶皱" in " ".join(recipe["negative_constraints"])
    assert recipe["uses_builtin_relight_backdrop"] is False

    plan_scene = build_anchor_prompt_plan(
        prompts,
        anchor_mode="generate",
        source_photo="/tmp/raw.jpg",
        framing="three_quarter",
        background_preset="green_screen",
        scene_preset="showroom_presenter",
        use_standard_template=True,
    )
    assert plan_scene["framing"] == "three_quarter"
    assert plan_scene["background_preset"] == "green_screen"
    assert plan_scene["use_standard_template"] is True
    assert "#00FF00" in plan_scene["positive_prompt"]
    assert "七分身" in plan_scene["positive_prompt"]

    plan_3d = build_anchor_prompt_plan(
        prompts,
        anchor_mode="generate",
        source_photo="/tmp/ip.png",
        framing="three_quarter",
        background_preset="green_screen",
        avatar_style="stylized_3d",
        provider_kind="aliyun_dashscope",
    )
    assert plan_3d["framing"] == "three_quarter"
    assert plan_3d["background_preset"] == "green_screen"
    assert "#00FF00" in plan_3d["positive_prompt"]
    assert "七分身" in plan_3d["positive_prompt"]
    assert "绿幕褶皱" in " ".join(plan_3d["negative_constraints"])

    cast = demo_casting_prompt(
        prompts,
        "showroom_female",
        pose_preset="three_quarter_natural",
        background_preset="green_screen",
    )
    assert "three-quarter" in cast.lower()
    assert "#00FF00" in cast


def test_green_screen_video_prompt_locks_across_providers() -> None:
    import re

    from avatar_pack.prompts import compile_video_prompt, load_prompts

    prompts = load_prompts()

    pos_zh, neg_zh = compile_video_prompt(
        prompts,
        "welcome",
        provider_kind="aliyun_dashscope",
        background_preset="green_screen",
    )
    assert "#00FF00" in pos_zh
    assert "不点头不鞠躬" in pos_zh
    assert "画面左侧手臂" in pos_zh
    assert "双眼清醒睁开" in pos_zh
    assert "闭眼" in neg_zh and "绿边溢色" in neg_zh
    assert neg_zh.lower().count("open mouth") == 1
    assert len(pos_zh) <= 800

    pos_gflow, neg_gflow = compile_video_prompt(
        prompts,
        "nod",
        provider_kind="google_gflow",
        background_preset="green_screen",
    )
    assert "#00FF00" in pos_gflow
    assert "1 centimeter" in pos_gflow.lower()
    assert "zero smile" in pos_gflow.lower()
    assert "The subject" not in pos_gflow
    assert not re.search(r"[\u4e00-\u9fff]", neg_gflow)
    assert "green spill" in neg_gflow.lower()
    assert len(pos_gflow) <= 800

    pos_3d, neg_3d = compile_video_prompt(
        prompts,
        "explain",
        provider_kind="aliyun_dashscope",
        background_preset="green_screen",
        avatar_style="stylized_3d",
    )
    assert "#00FF00" in pos_3d
    assert "绿边溢色" in neg_3d
    assert len(pos_3d) <= 800
