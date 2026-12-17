"""Offline unit tests for pluggable scene presets, royalty-free standard template,
dual-channel 2-Ref/3-Ref anchor routing (Aliyun Qwen + Google Flow/Gemini),
and gflow 0.119.0 .jpg output & nano3 compatibility.
"""

from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image

from avatar_pack.cli import main
from avatar_pack.dashscope_anchor import render_studio_relight_backdrop
from avatar_pack.errors import InputError
from avatar_pack.pipeline import Pipeline
from avatar_pack.providers.aliyun_dashscope import AliyunDashScopeProvider
from avatar_pack.providers.google_gemini import GoogleGeminiProvider
from avatar_pack.providers.google_gflow import GoogleGFlowProvider
from avatar_pack.scenes import (
    DEFAULT_SCENE_PRESET,
    list_scene_presets,
    load_scene_preset,
    render_scene_anchor_prompt,
    resolve_standard_template,
)
from avatar_pack.spec import ProjectSpec, load_spec

REPO_ROOT = Path(__file__).parents[1]
SKILL_ROOT = REPO_ROOT / "skills" / "avatar-pack"

FORBIDDEN_PROMPT_WORDS = (
    "夹克",
    "牛仔裤",
    "西装",
    "衬衫",
    "高管",
    "gpt-image",
    "openai",
    "{{",
)


def _write_rgb_png(path: Path, width: int = 640, height: int = 960) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.effect_noise((width, height), 30).convert("RGB").save(path)
    return path


def _make_hologram_portrait_canvas(width: int = 1530, height: int = 2720) -> np.ndarray:
    """Create a synthetic dark-studio full-body canvas suitable for postprocess_hologram_anchor."""
    canvas = np.zeros((height, width, 3), dtype=np.uint8)
    rng = np.random.default_rng(19)
    y0, y1 = int(height * 0.14), height - 1
    x0, x1 = int(width * 0.34), int(width * 0.66)
    canvas[y0 : y1 + 1, x0 : x1 + 1] = rng.integers(
        110, 175, size=(y1 - y0 + 1, x1 - x0 + 1, 3), dtype=np.uint8
    )
    return canvas


def test_showroom_presenter_scene_pack_integrity_and_packaging():
    # 1. pyproject.toml package-data includes resources/scenes/**
    pyproject_text = (SKILL_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "resources/scenes" in pyproject_text

    # 2. Scene registry discovers showroom_presenter
    presets = list_scene_presets()
    ids = [p["id"] for p in presets]
    assert DEFAULT_SCENE_PRESET in ids

    preset = load_scene_preset("showroom_presenter")
    assert preset["id"] == "showroom_presenter"
    assert preset["default_framing"] == "full_body"
    assert preset["default_background"] == "hologram_pure_black"
    assert preset["default_pose"] == "natural_hands"
    assert set(preset["poses"].keys()) == {"natural_hands", "folded_hands"}

    # 3. Standard template file exists, non-empty, ~129KB (50KB..500KB), 1080x1920 RGB JPEG
    tpl_path = resolve_standard_template("showroom_presenter")
    assert tpl_path.is_file()
    size_bytes = tpl_path.stat().st_size
    assert 50_000 < size_bytes < 500_000, f"unexpected template size: {size_bytes}"
    with Image.open(tpl_path) as im:
        assert im.size == (1080, 1920)
        assert im.mode == "RGB"


def test_pluggable_scene_discovery_zero_code_change_and_path_traversal_guard(tmp_path: Path):
    # Dropping a brand-new scene into a custom scenes_root requires zero code changes.
    custom_scene_dir = tmp_path / "customer_service"
    custom_scene_dir.mkdir(parents=True)
    _write_rgb_png(custom_scene_dir / "standard_template.jpg", 1080, 1920)
    (custom_scene_dir / "scene.json").write_text(
        json.dumps(
            {
                "id": "customer_service",
                "name_zh": "在线客服",
                "name_en": "Customer Service",
                "standard_template": "standard_template.jpg",
                "default_framing": "full_body",
                "default_background": "studio_white",
                "default_pose": "natural_hands",
                "negative_prompt": "换脸，露齿",
                "poses": {
                    "natural_hands": {
                        "label_zh": "自然垂手",
                        "label_en": "Natural Hands",
                        "prompt_2ref": "2ref custom scene prompt 【背景】纯白",
                        "prompt_3ref": "3ref custom scene prompt 【图3】纯白",
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    found = list_scene_presets(scenes_root=tmp_path)
    assert [s["id"] for s in found] == ["customer_service"]
    assert resolve_standard_template("customer_service", scenes_root=tmp_path).is_file()

    # Path traversal and invalid IDs are rejected cleanly.
    with pytest.raises(InputError):
        load_scene_preset("../etc", scenes_root=tmp_path)
    with pytest.raises(InputError):
        load_scene_preset("nonexistent_scene", scenes_root=tmp_path)


@pytest.mark.parametrize("pose", ["natural_hands", "folded_hands"])
@pytest.mark.parametrize("use_3ref", [False, True])
@pytest.mark.parametrize(
    "background",
    ["hologram_pure_black", "hologram_dark", "studio_light", "studio_white", "custom_background"],
)
def test_universal_scene_prompts_hygiene_and_pose_distinction(pose: str, use_3ref: bool, background: str):
    rendered = render_scene_anchor_prompt(
        "showroom_presenter",
        pose=pose,
        use_3ref=use_3ref,
        background=background,
    )
    pos = rendered["positive_prompt"]
    neg = rendered["negative_prompt"]
    assert pos and neg
    assert "图1" in pos and "图2" in pos
    if use_3ref:
        assert "图3" in pos or background in {"studio_light", "studio_white"}
    if pose == "natural_hands":
        assert "双臂自然垂放" in pos
    else:
        assert "腹部前方自然轻叠" in pos
    if background == "hologram_pure_black":
        assert "#000000" in pos
    for bad in FORBIDDEN_PROMPT_WORDS:
        assert bad not in pos.lower(), f"forbidden token {bad!r} found in positive prompt"
        assert bad not in neg.lower(), f"forbidden token {bad!r} found in negative prompt"


def test_aliyun_dashscope_supports_1_to_3_refs_and_routes_2ref_default_or_3ref_optin(tmp_path: Path):
    photo = _write_rgb_png(tmp_path / "photo.png")
    tpl = resolve_standard_template("showroom_presenter")
    relight = render_studio_relight_backdrop("hologram_pure_black", tmp_path / "relight.png")

    provider = AliyunDashScopeProvider()
    for refs in ([photo], [photo, tpl], [photo, tpl, relight]):
        payload = provider.build_image_payload(
            "test prompt", refs, qwen_anchor=True, state="anchor"
        )
        content = payload["input"]["messages"][0]["content"]
        assert len(content) == len(refs) + 1
        assert content[-1] == {"text": "test prompt"}

    with pytest.raises(InputError, match="1 to 3"):
        provider.build_image_payload(
            "test prompt", [photo, tpl, relight, photo], qwen_anchor=True, state="anchor"
        )

    # Default Aliyun full_body + hologram_pure_black -> 2-Ref [source_photo, standard_template] (T1)
    spec_2ref = ProjectSpec(
        preset="aliyun_dashscope",
        agent_goal="anchor",
        review=True,
        anchor_mode="generate",
        framing="full_body",
        background_preset="hologram_pure_black",
        portrait_finish="showroom",
        source_photo=photo,
        output_root=tmp_path,
    )
    plan_2ref = Pipeline(spec_2ref).anchor_plan()
    assert plan_2ref["reference_order"] == ["source_photo", "standard_template"]
    assert plan_2ref["use_3ref"] is False
    assert plan_2ref["uses_builtin_relight_backdrop"] is False

    # Opt-in 3-Ref relight backdrop on Aliyun -> [source_photo, standard_template, studio_relight_backdrop]
    spec_3ref = ProjectSpec(
        preset="aliyun_dashscope",
        agent_goal="anchor",
        review=True,
        anchor_mode="generate",
        framing="full_body",
        background_preset="hologram_pure_black",
        portrait_finish="showroom",
        use_relight_backdrop=True,
        anchor_pose="folded_hands",
        source_photo=photo,
        output_root=tmp_path,
    )
    plan_3ref = Pipeline(spec_3ref).anchor_plan()
    assert plan_3ref["reference_order"] == ["source_photo", "standard_template", "studio_relight_backdrop"]
    assert plan_3ref["use_3ref"] is True
    assert plan_3ref["uses_builtin_relight_backdrop"] is True
    assert "腹部前方自然轻叠" in plan_3ref["positive_prompt"]


@pytest.mark.parametrize("kind", ["google_gflow", "google_gemini"])
@pytest.mark.parametrize("pose", ["natural_hands", "folded_hands"])
def test_google_routes_3ref_for_hologram_and_2ref_for_white(tmp_path: Path, kind: str, pose: str):
    photo = _write_rgb_png(tmp_path / "photo.png")
    spec_holo = ProjectSpec(
        preset=kind,
        anchor_mode="generate",
        framing="full_body",
        background_preset="hologram_pure_black",
        anchor_pose=pose,
        source_photo=photo,
        output_root=tmp_path,
    )
    plan_holo = Pipeline(spec_holo).anchor_plan()
    assert plan_holo["reference_order"] == ["source_photo", "standard_template", "studio_relight_backdrop"]
    assert plan_holo["use_3ref"] is True
    assert plan_holo["uses_builtin_relight_backdrop"] is True
    if pose == "natural_hands":
        assert "双臂自然垂放" in plan_holo["positive_prompt"]
    else:
        assert "腹部前方自然轻叠" in plan_holo["positive_prompt"]

    spec_white = ProjectSpec(
        preset=kind,
        anchor_mode="generate",
        framing="full_body",
        background_preset="studio_white",
        anchor_pose=pose,
        source_photo=photo,
        output_root=tmp_path,
    )
    plan_white = Pipeline(spec_white).anchor_plan()
    assert plan_white["reference_order"] == ["source_photo", "standard_template"]
    assert plan_white["use_3ref"] is False
    assert plan_white["uses_builtin_relight_backdrop"] is False


def test_gflow_nano3_thinking_level_and_jpg_output_compat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    photo = _write_rgb_png(tmp_path / "photo.png")
    tpl = resolve_standard_template("showroom_presenter")
    relight = render_studio_relight_backdrop("hologram_pure_black", tmp_path / "relight.png")
    out_png = tmp_path / "anchor.png"

    # 1. nano3 automatically appends --thinking-level high; legacy nano2 does not.
    p_nano3 = GoogleGFlowProvider(image_model="nano3")
    cmd3 = p_nano3.build_image_command("test prompt", [photo, tpl, relight], out_png)
    assert "--model" in cmd3 and cmd3[cmd3.index("--model") + 1] == "nano3"
    assert "--thinking-level" in cmd3 and cmd3[cmd3.index("--thinking-level") + 1] == "high"
    assert cmd3.count("--ref") == 3

    p_nano2 = GoogleGFlowProvider(image_model="nano2")
    cmd2 = p_nano2.build_image_command("test prompt", [photo], out_png)
    assert "--thinking-level" not in cmd2

    # 2. Simulate gflow 0.119.0 writing anchor.jpg even though --out-file anchor.png was requested.
    def fake_run(argv, **kwargs):
        assert kwargs.get("shell") is False
        out_idx = argv.index("--out-file") + 1
        requested = Path(argv[out_idx])
        actual_jpg = requested.with_suffix(".jpg")
        cv2.imwrite(str(actual_jpg), _make_hologram_portrait_canvas(1530, 2720), [cv2.IMWRITE_JPEG_QUALITY, 95])
        return subprocess.CompletedProcess(
            argv, 0, stdout=json.dumps({"ok": True, "out_file": str(actual_jpg)}), stderr=""
        )

    monkeypatch.setattr("avatar_pack.providers.google_gflow.subprocess.run", fake_run)
    res = p_nano3.generate_image(
        "test prompt",
        [photo, tpl, relight],
        out_png,
        framing="full_body",
        background_preset="hologram_pure_black",
        use_standard_template=True,
        width=1080,
        height=1920,
    )
    assert res["ok"] is True
    assert res["converted_from"].endswith(".jpg")
    assert out_png.is_file()
    assert not out_png.with_suffix(".jpg").exists()
    with Image.open(out_png) as final_im:
        assert final_im.format == "PNG"
        assert final_im.size == (1080, 1920)
    assert res["postprocess"]["applied"] is True
    assert res["postprocess"]["corner_max_rgb"] == [0, 0, 0]


def test_google_gemini_3ref_with_hologram_postprocess(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gem-key")
    photo = _write_rgb_png(tmp_path / "photo.png")
    tpl = resolve_standard_template("showroom_presenter")
    relight = render_studio_relight_backdrop("hologram_pure_black", tmp_path / "relight.png")
    out_png = tmp_path / "anchor.png"

    p = GoogleGeminiProvider()
    payload = p.build_image_payload("test 3ref", [photo, tpl, relight])
    parts = payload["contents"][0]["parts"]
    assert len(parts) == 4 and parts[-1] == {"text": "test 3ref"}

    ok, buf = cv2.imencode(".png", _make_hologram_portrait_canvas(1530, 2720))
    assert ok
    b64 = base64.b64encode(buf.tobytes()).decode("ascii")

    async def fake_req(session, method, url, **kwargs):
        return {"candidates": [{"content": {"parts": [{"inlineData": {"data": b64}}]}}]}

    monkeypatch.setattr(p, "_request_json", fake_req)
    res = p.generate_image(
        "test 3ref",
        [photo, tpl, relight],
        out_png,
        framing="full_body",
        background_preset="hologram_pure_black",
        use_standard_template=True,
        width=1080,
        height=1920,
    )
    assert res["ok"] is True
    assert res["postprocess"]["applied"] is True
    assert res["postprocess"]["corner_max_rgb"] == [0, 0, 0]


def test_cli_scenes_and_anchor_prompt_and_example_specs():
    runner = CliRunner()
    r_scenes = runner.invoke(main, ["scenes", "--json"])
    assert r_scenes.exit_code == 0, r_scenes.output
    data = json.loads(r_scenes.output)
    assert data["status"] == "PASS"
    assert any(s["id"] == "showroom_presenter" for s in data["scenes"])

    r_folded = runner.invoke(
        main,
        [
            "anchor-prompt",
            "--source-photo",
            "./raw.jpg",
            "--framing",
            "full_body",
            "--scene-preset",
            "showroom_presenter",
            "--anchor-pose",
            "folded_hands",
            "--json",
        ],
    )
    assert r_folded.exit_code == 0, r_folded.output
    folded_plan = json.loads(r_folded.output)
    assert folded_plan["use_standard_template"] is True
    assert folded_plan["anchor_pose"] == "folded_hands"
    assert folded_plan["reference_order"] == ["source_photo", "standard_template"]
    assert "腹部前方自然轻叠" in folded_plan["positive_prompt"]

    # Example specs load cleanly with new fields
    ex_gflow = load_spec(SKILL_ROOT / "examples" / "project.google_gflow.yaml")
    assert ex_gflow.scene_preset == "showroom_presenter"
    assert ex_gflow.anchor_pose == "natural_hands"
    assert ex_gflow.use_standard_template is True
    assert ex_gflow.provider.image_model == "nano3"

    ex_aliyun = load_spec(SKILL_ROOT / "examples" / "project.aliyun_anchor.yaml")
    assert ex_aliyun.scene_preset == "showroom_presenter"
    assert ex_aliyun.anchor_pose == "natural_hands"
    assert ex_aliyun.use_standard_template is True


def test_p0_1_multi_pose_and_framing_template_resolution_and_fallback(tmp_path: Path):
    # Built-in showroom_presenter: all 3 templates are materialized and resolve directly without fallback.
    tpl_default = resolve_standard_template()
    assert tpl_default.name == "standard_template_natural.jpg"
    assert tpl_default.is_file()
    tpl_natural = resolve_standard_template("showroom_presenter", framing="full_body", anchor_pose="natural_hands")
    assert tpl_natural.name == "standard_template_natural.jpg"
    tpl_folded = resolve_standard_template("showroom_presenter", framing="full_body", anchor_pose="folded_hands")
    assert tpl_folded.name == "standard_template.jpg"
    tpl_half = resolve_standard_template("showroom_presenter", framing="half_body")
    assert tpl_half.name == "standard_template_half_body.jpg"
    for tpl in (tpl_natural, tpl_folded, tpl_half):
        assert tpl.is_file()
        with Image.open(tpl) as im:
            assert im.size == (1080, 1920)
            assert im.mode == "RGB"

    # Custom scenes_root: verify exact match when natural & half_body files exist, and graceful fallback when absent.
    scene_dir = tmp_path / "demo_scene"
    scene_dir.mkdir(parents=True)
    _write_rgb_png(scene_dir / "standard_template.jpg", 1080, 1920)
    (scene_dir / "scene.json").write_text(
        json.dumps(
            {
                "id": "demo_scene",
                "standard_template": "standard_template.jpg",
                "templates": {
                    "full_body": {
                        "natural_hands": "standard_template_natural.jpg",
                        "folded_hands": "standard_template.jpg",
                    },
                    "half_body": "standard_template_half_body.jpg",
                },
                "poses": {
                    "natural_hands": {"prompt_2ref": "p2", "prompt_3ref": "p3"},
                    "folded_hands": {"prompt_2ref": "f2", "prompt_3ref": "f3"},
                },
            }
        ),
        encoding="utf-8",
    )
    assert resolve_standard_template("demo_scene", framing="full_body", anchor_pose="natural_hands", scenes_root=tmp_path).name == "standard_template.jpg"
    assert resolve_standard_template("demo_scene", framing="half_body", scenes_root=tmp_path).name == "standard_template.jpg"

    _write_rgb_png(scene_dir / "standard_template_natural.jpg", 1080, 1920)
    _write_rgb_png(scene_dir / "standard_template_half_body.jpg", 1080, 1920)
    assert resolve_standard_template("demo_scene", framing="full_body", anchor_pose="natural_hands", scenes_root=tmp_path).name == "standard_template_natural.jpg"
    assert resolve_standard_template("demo_scene", framing="full_body", anchor_pose="folded_hands", scenes_root=tmp_path).name == "standard_template.jpg"
    assert resolve_standard_template("demo_scene", framing="half_body", scenes_root=tmp_path).name == "standard_template_half_body.jpg"

    # Path traversal in templates map is strictly rejected.
    bad_dir = tmp_path / "bad_scene"
    bad_dir.mkdir(parents=True)
    _write_rgb_png(bad_dir / "standard_template.jpg", 1080, 1920)
    (bad_dir / "scene.json").write_text(
        json.dumps(
            {
                "id": "bad_scene",
                "standard_template": "standard_template.jpg",
                "templates": {"half_body": "../../etc/passwd"},
                "poses": {"natural_hands": {"prompt_2ref": "p2", "prompt_3ref": "p3"}},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(InputError, match="escapes"):
        load_scene_preset("bad_scene", scenes_root=tmp_path)


@pytest.mark.parametrize("kind", ["google_gflow", "google_gemini", "aliyun_dashscope"])
@pytest.mark.parametrize("bg", ["hologram_pure_black", "studio_white"])
def test_p0_2_half_body_seven_tenths_uses_showroom_scene_pipeline(tmp_path: Path, kind: str, bg: str):
    photo = _write_rgb_png(tmp_path / "photo.png")
    spec = ProjectSpec(
        preset=kind,
        anchor_mode="generate",
        framing="half_body",
        background_preset=bg,
        source_photo=photo,
        output_root=tmp_path,
    )
    assert spec.uses_standard_template_anchor is True
    plan = Pipeline(spec).anchor_plan()
    assert plan["use_standard_template"] is True
    expected_tpl = (
        "standard_template_half_body_dark3d.jpg"
        if bg == "hologram_pure_black"
        else "standard_template_half_body.jpg"
    )
    assert Path(plan["standard_template_path"]).name == expected_tpl
    pos = plan["positive_prompt"]
    assert "七分身" in pos and "大腿中段" in pos and "7%–9%" in pos and "≥384px" in pos
    assert "图1" in pos and "图2" in pos
    assert "bone structure" not in pos.lower()
    for bad in FORBIDDEN_PROMPT_WORDS:
        assert bad not in pos.lower()
    if kind in {"google_gflow", "google_gemini"} and bg == "hologram_pure_black":
        assert plan["reference_order"] == ["source_photo", "standard_template", "studio_relight_backdrop"]
        assert plan["use_3ref"] is True
    else:
        assert plan["reference_order"] == ["source_photo", "standard_template"]
        assert plan["use_3ref"] is False


def test_p1_1_hologram_dark_gray_haze_cleanup_and_studio_white_4_92_4_crop(tmp_path: Path):
    from avatar_pack.anchor import postprocess_hologram_anchor

    # 1. Dark-studio gray haze (RGB 18..28 corners) + dark subject interior (RGB 18,18,20 trousers)
    h, w = 1920, 1080
    dark_haze = np.full((h, w, 3), (26, 22, 18), dtype=np.uint8)  # BGR -> RGB (18,22,26)
    # Bright torso + dark trousers inside subject
    dark_haze[240:1100, 340:740] = (150, 145, 140)
    dark_haze[1100:1820, 380:700] = (140, 140, 140)
    # Interior dark patch inside subject (simulating dark hair/trousers)
    dark_haze[500:650, 480:600] = (20, 18, 18)
    src_dark = tmp_path / "dark_haze.png"
    out_dark = tmp_path / "dark_clean.png"
    cv2.imwrite(str(src_dark), dark_haze)

    res_dark = postprocess_hologram_anchor(
        src_dark,
        out_dark,
        framing="full_body",
        background_preset="hologram_pure_black",
        width=1080,
        height=1920,
    )
    assert res_dark["applied"] is True
    assert res_dark["cleaned_black"] is True
    assert res_dark["corner_max_rgb"] == [0, 0, 0]
    cleaned_img = cv2.imread(str(out_dark), cv2.IMREAD_COLOR)
    # Interior dark region inside protected subject survives (not crushed to 0)
    center_dark_region = cleaned_img[380:500, 500:580]
    assert float(center_dark_region.mean()) >= 12.0

    # 2. half_body + hologram_pure_black also cleans dark gray haze corners to [0,0,0]
    out_half = tmp_path / "half_clean.png"
    res_half = postprocess_hologram_anchor(
        src_dark,
        out_half,
        framing="half_body",
        background_preset="hologram_pure_black",
        width=1080,
        height=1920,
    )
    assert res_half["applied"] is True
    assert res_half["cleaned_black"] is True
    assert res_half["corner_max_rgb"] == [0, 0, 0]

    # 3. studio_white + full_body deterministic 4%/92%/4% crop (even when shoes hit bottom edge)
    white_canvas = np.full((h, w, 3), 252, dtype=np.uint8)
    white_canvas[180:1915, 340:740] = (90, 100, 120)
    src_white = tmp_path / "studio_white.png"
    out_white = tmp_path / "studio_white_cropped.png"
    cv2.imwrite(str(src_white), white_canvas)

    res_white = postprocess_hologram_anchor(
        src_white,
        out_white,
        framing="full_body",
        background_preset="studio_white",
        width=1080,
        height=1920,
    )
    assert res_white["applied"] is True
    assert res_white["cleaned_black"] is False
    assert 3.0 <= res_white["final_top_margin_pct"] <= 5.0
    assert 3.0 <= res_white["final_bottom_margin_pct"] <= 5.0
    assert 90.0 <= res_white["final_subject_height_pct"] <= 94.0
    assert min(res_white["corner_max_rgb"]) >= 245


def test_p1_2_gflow_wait_retry_thinking_fallback_and_force_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from avatar_pack.errors import RuntimeFailure

    photo = _write_rgb_png(tmp_path / "photo.png")
    out_png = tmp_path / "anchor.png"
    p = GoogleGFlowProvider(image_model="nano3")

    # 1. Transient next_action="wait" retries with backoff (3s, 6s) and succeeds on 3rd attempt
    sleeps: list[float] = []
    monkeypatch.setattr("avatar_pack.providers.google_gflow.time.sleep", lambda s: sleeps.append(s))
    attempts = {"n": 0}

    def fake_wait_then_ok(argv, **kwargs):
        attempts["n"] += 1
        if attempts["n"] <= 2:
            return subprocess.CompletedProcess(
                argv, 0, stdout=json.dumps({"ok": False, "next_action": "wait"}), stderr=""
            )
        req = Path(argv[argv.index("--out-file") + 1])
        cv2.imwrite(str(req), _make_hologram_portrait_canvas(1080, 1920))
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"ok": True, "out_file": str(req)}), stderr="")

    monkeypatch.setattr("avatar_pack.providers.google_gflow.subprocess.run", fake_wait_then_ok)
    res_wait = p.generate_image("prompt", [photo], out_png)
    assert res_wait["ok"] is True
    assert sleeps == [3.0, 6.0]
    assert res_wait["cli"]["wait_retries"] == 2

    # 2. Exhausting wait retries raises RuntimeFailure
    sleeps.clear()
    monkeypatch.setattr(
        "avatar_pack.providers.google_gflow.subprocess.run",
        lambda argv, **kw: subprocess.CompletedProcess(
            argv, 0, stdout=json.dumps({"next_action": "wait"}), stderr=""
        ),
    )
    with pytest.raises(RuntimeFailure, match="next_action='wait'"):
        p.generate_image("prompt", [photo], out_png)
    assert sleeps == [3.0, 6.0]

    # 3. nano3 --thinking-level high non-zero exit automatically falls back without --thinking-level
    seen_cmds: list[list[str]] = []

    def fake_thinking_fallback(argv, **kwargs):
        seen_cmds.append(list(argv))
        if "--thinking-level" in argv:
            return subprocess.CompletedProcess(argv, 2, stdout="", stderr="unsupported --thinking-level")
        req = Path(argv[argv.index("--out-file") + 1])
        cv2.imwrite(str(req), _make_hologram_portrait_canvas(1080, 1920))
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"ok": True}), stderr="")

    monkeypatch.setattr("avatar_pack.providers.google_gflow.subprocess.run", fake_thinking_fallback)
    res_fb = p.generate_image("prompt", [photo], out_png, force=True)
    assert res_fb["ok"] is True
    assert res_fb.get("thinking_level_fallback") is True
    assert len(seen_cmds) == 2
    assert "--thinking-level" in seen_cmds[0]
    assert "--thinking-level" not in seen_cmds[1]

    # 4. --force removes stale out_file (.png) before gflow writes sibling .jpg so new output is not masked
    stale = np.full((1920, 1080, 3), (10, 20, 240), dtype=np.uint8)
    cv2.imwrite(str(out_png), stale)

    def fake_write_jpg_only(argv, **kwargs):
        req = Path(argv[argv.index("--out-file") + 1])
        assert not req.exists(), "stale out_file should have been removed before gflow runs under force=True"
        fresh = np.full((1920, 1080, 3), (200, 150, 50), dtype=np.uint8)
        jpg = req.with_suffix(".jpg")
        cv2.imwrite(str(jpg), fresh, [cv2.IMWRITE_JPEG_QUALITY, 95])
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"ok": True, "out_file": str(jpg)}), stderr="")

    monkeypatch.setattr("avatar_pack.providers.google_gflow.subprocess.run", fake_write_jpg_only)
    res_force = p.generate_image("prompt", [photo], out_png, force=True)
    assert res_force["ok"] is True
    assert res_force["converted_from"].endswith(".jpg")
    final_img = cv2.imread(str(out_png), cv2.IMREAD_COLOR)
    # Verify new pixel color replaced stale red pixel
    assert int(final_img[100, 100, 0]) > 180 and int(final_img[100, 100, 2]) < 80


def test_p1_3_strict_spec_extra_forbid_typo_hints_and_precheck_json(tmp_path: Path):
    # 1. All bundled example YAMLs pass strict extra="forbid"
    examples_dir = SKILL_ROOT / "examples"
    yaml_files = sorted(examples_dir.glob("project.*.yaml"))
    assert len(yaml_files) >= 5
    for yf in yaml_files:
        spec = load_spec(yf)
        assert spec.character_id

    # 2. Common typos produce clear correction hints
    for bad_data, expected_hint in (
        ({"character_id": "demo", "output_dir": "./dist"}, "output_root"),
        ({"avatar_id": "demo"}, "character_id"),
        ({"character_id": "demo", "provider": {"kind": "google_gflow", "profile": "acct1"}}, "gflow_profile"),
    ):
        spec_file = tmp_path / f"bad_{expected_hint}.yaml"
        spec_file.write_text(json.dumps(bad_data), encoding="utf-8")
        with pytest.raises(InputError) as exc_info:
            load_spec(spec_file)
        assert expected_hint in str(exc_info.value)

    # 3. `avatar-pack precheck --json` is accepted without error
    img_path = _write_rgb_png(tmp_path / "portrait.png", 1080, 1920)
    runner = CliRunner()
    res = runner.invoke(main, ["precheck", str(img_path), "--mode", "photo", "--skip-cv", "--json"])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["status"] in {"PASS", "WARN"}


@pytest.mark.parametrize(
    "bg_preset,has_custom,pos_token,neg_token",
    [
        ("hologram_pure_black", False, "#000000", "light gray studio wall"),
        ("hologram_dark", False, "navy-black", "white background"),
        ("studio_white", False, "pure-white", "black background"),
        ("hologram_pure_black", True, "custom background", "background replacement"),
    ],
)
@pytest.mark.parametrize("provider_kind", ["aliyun_dashscope", "google_gflow"])
def test_video_p0_compile_video_prompt_background_lock_and_dashscope_limit(
    bg_preset: str,
    has_custom: bool,
    pos_token: str,
    neg_token: str,
    provider_kind: str,
):
    from avatar_pack.prompts import compile_video_prompt, load_prompts
    from avatar_pack.providers.aliyun_dashscope import MAX_DASHSCOPE_PROMPT_CHARS

    prompts = load_prompts()
    pos, neg = compile_video_prompt(
        prompts,
        "welcome",
        duration_s=4,
        resolution="1080x1920",
        provider_kind=provider_kind,
        background_preset=bg_preset,
        has_custom_background=has_custom,
    )
    if provider_kind == "aliyun_dashscope":
        zh_pos_map = {
            ("hologram_pure_black", False): "#000000",
            ("hologram_dark", False): "深海军蓝",
            ("studio_white", False): "纯白无缝",
            ("hologram_pure_black", True): "自定义固定场景",
        }
        assert zh_pos_map[(bg_preset, has_custom)] in pos
    else:
        assert pos_token in pos.lower()
    assert neg_token in neg.lower()
    assert "background color shift" in neg.lower()
    if provider_kind == "aliyun_dashscope":
        assert len(pos) <= MAX_DASHSCOPE_PROMPT_CHARS
    for bad in FORBIDDEN_PROMPT_WORDS:
        assert bad not in pos.lower()
        assert bad not in neg.lower()


def test_video_p0_mid_clip_background_jump_detection_and_stage_videos_warning(tmp_path: Path):
    from avatar_pack.media import check_video_background_stability, write_frames

    # 1. Synthetic clip: frame 0 & 9 pure black, frames 1..8 flash to light gray RGB ~200
    flash_frames: list[np.ndarray] = []
    for i in range(10):
        bg_val = 0 if i in (0, 9) else 200
        frame = np.full((288, 160, 3), bg_val, dtype=np.uint8)
        frame[40:260, 50:110] = (120, 130, 140)
        flash_frames.append(frame)
    flash_mp4 = write_frames(flash_frames, tmp_path / "flash_welcome.mp4", fps=24, preset="ultrafast")
    res_flash = check_video_background_stability(flash_mp4, background_preset="hologram_pure_black")
    assert res_flash["status"] == "FAIL"
    assert res_flash["max_corner_jump"] > 150.0
    assert res_flash["mid_max_channel_mean"] > 150.0

    # 2. Synthetic clip: all frames steady pure black -> PASS
    steady_frames = [flash_frames[0].copy() for _ in range(10)]
    steady_mp4 = write_frames(steady_frames, tmp_path / "steady_welcome.mp4", fps=24, preset="ultrafast")
    res_steady = check_video_background_stability(steady_mp4, background_preset="hologram_pure_black")
    assert res_steady["status"] == "PASS"
    assert res_steady["max_corner_jump"] <= 5.0
    assert res_steady["mid_max_channel_mean"] <= 5.0

    # 3. Pipeline.stage_videos records background_check and emits background_warnings on FAIL
    photo = _write_rgb_png(tmp_path / "source.png", 1080, 1920)
    spec = ProjectSpec(
        character_id="bgtest",
        preset="aliyun_dashscope",
        agent_goal="sample",
        review=True,
        anchor_mode="generate",
        framing="full_body",
        background_preset="hologram_pure_black",
        portrait_finish="showroom",
        source_photo=photo,
        output_root=tmp_path / "dist",
        max_cost_usd=2.0,
    )
    pipe = Pipeline(spec)
    seen_prompts: list[tuple[str, str]] = []

    class FakeVideoProvider:
        name = "aliyun_dashscope"

        def generate_image(self, prompt, refs, out_file, **kwargs):
            out_file.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(out_file), np.zeros((1920, 1080, 3), dtype=np.uint8))
            return {"ok": True, "path": str(out_file)}

        def generate_video(self, prompt, start, end, out_file, **kwargs):
            seen_prompts.append((prompt, str(kwargs.get("negative_prompt") or "")))
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_bytes(flash_mp4.read_bytes())
            return {"ok": True, "path": str(out_file)}

    pipe.provider = FakeVideoProvider()
    img_res = pipe.stage_images(confirm_brief=True, skip_cv=True)
    assert img_res["status"] == "AWAITING_ANCHOR_REVIEW"
    vid_res = pipe.stage_videos(only_states=["welcome"], confirm_anchor=True)
    assert vid_res["status"] == "AWAITING_SAMPLE_REVIEW"
    assert vid_res["videos"]["welcome"]["background_check"]["status"] == "FAIL"
    assert vid_res["background_checks"]["welcome"]["status"] == "FAIL"
    assert vid_res.get("background_warnings"), "expected highlighted background_warnings on FAIL"
    assert "#000000" in seen_prompts[0][0]
    assert "light gray studio wall" in seen_prompts[0][1]
    saved = json.loads((pipe.state_dir / "videos_report.json").read_text(encoding="utf-8"))
    assert saved["background_checks"]["welcome"]["status"] == "FAIL"
    assert saved.get("background_warnings")


def test_plan_a_dark3d_light_split_templates_fallback_and_path_traversal(tmp_path: Path):
    # 1. Built-in showroom_presenter: all 6/6 templates are materialized and resolve directly without fallback.
    dark_matrix = [
        ("full_body", "natural_hands", "standard_template_natural_dark3d.jpg"),
        ("full_body", "folded_hands", "standard_template_folded_dark3d.jpg"),
        ("half_body", "natural_hands", "standard_template_half_body_dark3d.jpg"),
    ]
    light_matrix = [
        ("full_body", "natural_hands", "standard_template_natural.jpg"),
        ("full_body", "folded_hands", "standard_template.jpg"),
        ("half_body", "natural_hands", "standard_template_half_body.jpg"),
    ]
    for dark_bg in ("hologram_pure_black", "hologram_dark"):
        for framing, pose, expected in dark_matrix:
            tpl_dark = resolve_standard_template(
                "showroom_presenter",
                framing=framing,
                anchor_pose=pose,
                background_preset=dark_bg,
            )
            assert tpl_dark.name == expected
            assert tpl_dark.is_file()
            with Image.open(tpl_dark) as im:
                assert im.size == (1080, 1920)
                assert im.mode == "RGB"
                assert len(im.getexif()) == 0

    for light_bg in ("studio_white", None, "custom_background"):
        for framing, pose, expected in light_matrix:
            tpl_light = resolve_standard_template(
                "showroom_presenter",
                framing=framing,
                anchor_pose=pose,
                background_preset=light_bg,
            )
            assert tpl_light.name == expected
            assert tpl_light.is_file()

    # 2. Missing dark_templates files gracefully fall back to the matching white-studio templates (isolated in tmp_path).
    fb_dir = tmp_path / "fallback_scene"
    fb_dir.mkdir(parents=True)
    _write_rgb_png(fb_dir / "standard_template.jpg", 1080, 1920)
    _write_rgb_png(fb_dir / "standard_template_natural.jpg", 1080, 1920)
    _write_rgb_png(fb_dir / "standard_template_half_body.jpg", 1080, 1920)
    (fb_dir / "scene.json").write_text(
        json.dumps(
            {
                "id": "fallback_scene",
                "standard_template": "standard_template.jpg",
                "templates": {
                    "full_body": {
                        "natural_hands": "standard_template_natural.jpg",
                        "folded_hands": "standard_template.jpg",
                    },
                    "half_body": "standard_template_half_body.jpg",
                },
                "dark_templates": {
                    "full_body": {
                        "natural_hands": "missing_natural_dark3d.jpg",
                        "folded_hands": "missing_folded_dark3d.jpg",
                    },
                    "half_body": "missing_half_body_dark3d.jpg",
                },
                "poses": {
                    "natural_hands": {"prompt_2ref": "p2", "prompt_3ref": "p3"},
                    "folded_hands": {"prompt_2ref": "f2", "prompt_3ref": "f3"},
                },
            }
        ),
        encoding="utf-8",
    )
    assert (
        resolve_standard_template(
            "fallback_scene",
            framing="full_body",
            anchor_pose="natural_hands",
            background_preset="hologram_pure_black",
            scenes_root=tmp_path,
        ).name
        == "standard_template_natural.jpg"
    )
    assert (
        resolve_standard_template(
            "fallback_scene",
            framing="full_body",
            anchor_pose="folded_hands",
            background_preset="hologram_dark",
            scenes_root=tmp_path,
        ).name
        == "standard_template.jpg"
    )
    assert (
        resolve_standard_template(
            "fallback_scene",
            framing="half_body",
            background_preset="hologram_pure_black",
            scenes_root=tmp_path,
        ).name
        == "standard_template_half_body.jpg"
    )

    # 3. Pipeline.anchor_plan & stage_anchor agree 100% on standard_template_path for dark vs white vs custom_bg.
    photo = _write_rgb_png(tmp_path / "photo.png")
    bg_img = _write_rgb_png(tmp_path / "bg.png")

    plan_dark = Pipeline(
        ProjectSpec(
            preset="aliyun_dashscope",
            anchor_mode="generate",
            framing="full_body",
            anchor_pose="natural_hands",
            background_preset="hologram_pure_black",
            source_photo=photo,
            output_root=tmp_path / "out_dark",
        )
    ).anchor_plan()
    assert Path(plan_dark["standard_template_path"]).name == "standard_template_natural_dark3d.jpg"

    plan_white = Pipeline(
        ProjectSpec(
            preset="aliyun_dashscope",
            anchor_mode="generate",
            framing="full_body",
            anchor_pose="natural_hands",
            background_preset="studio_white",
            source_photo=photo,
            output_root=tmp_path / "out_white",
        )
    ).anchor_plan()
    assert Path(plan_white["standard_template_path"]).name == "standard_template_natural.jpg"

    plan_custom = Pipeline(
        ProjectSpec(
            preset="aliyun_dashscope",
            anchor_mode="generate",
            framing="full_body",
            anchor_pose="natural_hands",
            background_image=bg_img,
            source_photo=photo,
            output_root=tmp_path / "out_custom",
        )
    ).anchor_plan()
    assert Path(plan_custom["standard_template_path"]).name == "standard_template_natural.jpg"

    # 4. Path traversal inside dark_templates is strictly rejected.
    bad_dir = tmp_path / "bad_dark_scene"
    bad_dir.mkdir(parents=True)
    _write_rgb_png(bad_dir / "standard_template.jpg", 1080, 1920)
    (bad_dir / "scene.json").write_text(
        json.dumps(
            {
                "id": "bad_dark_scene",
                "standard_template": "standard_template.jpg",
                "dark_templates": {"full_body": {"natural_hands": "../../etc/passwd"}},
                "poses": {"natural_hands": {"prompt_2ref": "p2", "prompt_3ref": "p3"}},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(InputError, match="escapes"):
        load_scene_preset("bad_dark_scene", scenes_root=tmp_path)


@pytest.mark.parametrize("framing", ["full_body", "half_body"])
@pytest.mark.parametrize("pose", ["natural_hands", "folded_hands"])
@pytest.mark.parametrize("use_3ref", [False, True])
@pytest.mark.parametrize("bg", ["hologram_pure_black", "hologram_dark"])
def test_plan_a_dark_studio_prompts_5600k_3to1_side_light_and_zero_flat_beauty_words(
    framing: str,
    pose: str,
    use_3ref: bool,
    bg: str,
):
    rendered = render_scene_anchor_prompt(
        "showroom_presenter",
        framing=framing,
        pose=pose,
        use_3ref=use_3ref,
        background=bg,
    )
    pos = rendered["positive_prompt"]
    neg = rendered["negative_prompt"]
    assert "5600K" in pos
    assert "3:1" in pos and "立体侧光" in pos
    assert "商业美颜" not in pos
    assert "美颜环灯" not in pos
    assert "正面平光" in neg and "美颜环灯" in neg and "偏暖发黄" in neg and "塑料磨皮" in neg
    for bad in FORBIDDEN_PROMPT_WORDS:
        assert bad not in pos.lower()
        assert bad not in neg.lower()
