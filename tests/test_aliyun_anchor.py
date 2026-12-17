"""Offline coverage for the optional DashScope single-portrait brief."""

import base64
import io
import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image

from avatar_pack.anchor import postprocess_hologram_anchor
from avatar_pack.cli import main
from avatar_pack.dashscope_anchor import render_studio_relight_backdrop
from avatar_pack.errors import InputError, QAFailure, RuntimeFailure
from avatar_pack.pipeline import Pipeline
from avatar_pack.providers import AliyunDashScopeProvider
from avatar_pack.providers.aliyun_dashscope import DASHSCOPE_ASYNC_IMAGE_PATH
from avatar_pack.spec import ProjectSpec, load_spec


EXAMPLE = Path(__file__).parents[1] / "skills/avatar-pack/examples/project.aliyun_anchor.yaml"


def brief(path, **options):
    fields = dict(
        preset="aliyun_dashscope",
        agent_goal="anchor",
        review=True,
        max_cost_usd=0.10,
        source_photo=path / "portrait.jpg",
        output_root=path,
        anchor_mode="generate",
        portrait_finish="showroom",
        framing="full_body",
    )
    if "background_image" not in options:
        fields["background_preset"] = "hologram_pure_black"
    return Pipeline(ProjectSpec(**{**fields, **options}))


def portrait(path, size=(900, 720), rotation=1):
    exif = Image.Exif()
    exif[274] = rotation
    Image.effect_noise(size, 35).convert("RGB").save(path, exif=exif)


def test_aliyun_example_cli_and_generation_match(tmp_path):
    spec = load_spec(EXAMPLE)
    assert spec.agent_goal == "anchor" and spec.provider.kind == "aliyun_dashscope"
    assert spec.review and spec.provider.image_model == "wan2.7-image-pro"
    cli = CliRunner().invoke(main, ["anchor-prompt", "--spec", str(EXAMPLE), "--json"])
    plan = Pipeline(spec, output_dir=tmp_path).anchor_plan()
    assert json.loads(cli.output) == plan
    assert plan["generation_parameters"] == {
        "size": "2K",
        "n": 1,
        "prompt_extend": False,
        "watermark": False,
    }
    assert plan["use_standard_template"] is True
    assert plan["scene_preset"] == "showroom_presenter"
    assert plan["anchor_pose"] == "natural_hands"
    assert plan["uses_builtin_relight_backdrop"] is False
    assert plan["reference_order"] == ["source_photo", "standard_template"]
    assert plan["target_resolution"] == [1080, 1920]
    assert "1080" not in plan["positive_prompt"]


@pytest.mark.parametrize("background", ["hologram_pure_black", "hologram_dark", "studio_light", "custom"])
@pytest.mark.parametrize("frame", ["full_body", "half_body"])
@pytest.mark.parametrize("finish", ["natural", "showroom"])
def test_scoped_prompt_matrix(tmp_path, background, frame, finish):
    opts = {"background_image": tmp_path / "scene.png"} if background == "custom" else {"background_preset": background}
    plan = brief(tmp_path, framing=frame, portrait_finish=finish, use_standard_template=False, **opts).anchor_plan()
    p = plan["positive_prompt"]
    uses_img2 = background in {"custom", "hologram_pure_black", "hologram_dark"}
    assert ("图2" in p) == uses_img2
    assert plan["uses_builtin_relight_backdrop"] == (background in {"hologram_pure_black", "hologram_dark"})
    assert ("#000000" in p) == (background == "hologram_pure_black")
    assert ("商业形象照" in p) == (finish == "showroom")
    assert ("双脚" in p) == (frame == "full_body")
    assert ("92%" in p) == (frame == "full_body")
    assert "骨相" in p and "身材" in p and "闭唇" in p and "图1" in p
    assert not any(word in p for word in ("高管", "夹克", "牛仔裤", "西装", "{{"))


@pytest.mark.parametrize("size,rotation", [((640, 960), 1), ((880, 880), 1), ((1060, 760), 1), ((960, 640), 6)])
def test_one_post_and_master_survives_normalization(tmp_path, size, rotation, monkeypatch):
    bg = tmp_path / "scene.png"
    Image.new("RGB", (640, 520), "white").save(bg)
    pipe = brief(tmp_path, background_image=bg)
    pipe.image_provider.poll_interval_seconds = 0.01
    portrait(pipe.spec.source_photo, size, rotation)
    posts = []
    polls = []
    original = io.BytesIO()
    Image.new("RGB", (1530, 2720), "gray").save(original, "PNG")

    async def request(session, method, path, **kwargs):
        if method == "POST":
            assert path == DASHSCOPE_ASYNC_IMAGE_PATH
            assert kwargs.get("async_enable") is True
            posts.append(json.loads(kwargs["data"]))
            return {"output": {"task_id": "img_task_001", "task_status": "PENDING"}}
        assert method == "GET" and path == "/api/v1/tasks/img_task_001"
        polls.append(path)
        return {
            "output": {
                "task_status": "SUCCEEDED",
                "choices": [{"message": {"content": [{"image": "https://example.com/result.png"}]}}],
            }
        }

    async def download(session, target, out_file, **kwargs):
        out_file.write_bytes(original.getvalue())

    monkeypatch.setattr(pipe.image_provider, "_request_json", request)
    monkeypatch.setattr("avatar_pack.providers.aliyun_dashscope.download_public_file", download)
    plan = pipe.anchor_plan()
    dry = pipe.stage_images(dry_run=True)
    assert dry["generation_parameters"] == plan["generation_parameters"]
    assert dry["planned_image_calls"] == 1 and dry["budget_ok"] and not posts
    res = pipe.stage_images(confirm_brief=True)
    assert res["status"] == "AWAITING_ANCHOR_REVIEW"
    assert res["images"]["anchor"]["task_id"] == "img_task_001"
    with pytest.raises(QAFailure):
        pipe.stage_images(confirm_brief=True, force=True)
    assert len(posts) == 1 and len(polls) == 1
    request_data = posts[0]
    assert request_data["parameters"] == {
        **plan["generation_parameters"],
        "negative_prompt": "; ".join(plan["negative_constraints"]),
    }
    content = request_data["input"]["messages"][0]["content"]
    # full_body + custom background_image with use_standard_template=True -> 3-Ref [source, standard_template, background]
    assert len(content) == 4
    assert content[3] == {"text": plan["positive_prompt"]}
    for item, expected in zip((content[0], content[2]), (size[::-1] if rotation == 6 else size, (640, 520))):
        with Image.open(io.BytesIO(base64.b64decode(item["image"].split(",")[1]))) as img:
            assert img.size == expected
    with Image.open(io.BytesIO(base64.b64decode(content[1]["image"].split(",")[1]))) as tpl_img:
        assert tpl_img.size == (1080, 1920)
    assert (pipe.anchors / "anchor_master.png").read_bytes() == original.getvalue()
    with Image.open(pipe.anchors / "anchor.png") as hd:
        assert hd.size == (1080, 1920)


def test_builtin_relight_backdrop_and_async_poll_resume_no_double_post(tmp_path, monkeypatch):
    pipe = brief(tmp_path, background_preset="hologram_pure_black")
    pipe.image_provider.poll_interval_seconds = 0.01
    portrait(pipe.spec.source_photo, (900, 1200))
    posts = []
    poll_count = {"n": 0}
    original = io.BytesIO()
    Image.new("RGB", (1530, 2720), "gray").save(original, "PNG")

    async def request(session, method, path, **kwargs):
        if method == "POST":
            posts.append(json.loads(kwargs["data"]))
            return {"output": {"task_id": "img_resume_42", "task_status": "PENDING"}}
        poll_count["n"] += 1
        if poll_count["n"] == 1:
            raise TimeoutError()
        return {
            "output": {
                "task_status": "SUCCEEDED",
                "choices": [{"message": {"content": [{"image": "https://example.com/resumed.png"}]}}],
            }
        }

    async def download(session, target, out_file, **kwargs):
        out_file.write_bytes(original.getvalue())

    monkeypatch.setattr(pipe.image_provider, "_request_json", request)
    monkeypatch.setattr("avatar_pack.providers.aliyun_dashscope.download_public_file", download)

    # First run submits once, saves task_id in jobs.json, then times out during poll.
    with pytest.raises(RuntimeFailure, match="timed out"):
        pipe.stage_images(confirm_brief=True)
    assert len(posts) == 1
    # Built-in dark studio relight backdrop was automatically attached as Image 2.
    assert len(posts[0]["input"]["messages"][0]["content"]) == 3
    assert pipe.jobs_ledger.get_resumable_id("image:anchor", provider="aliyun_dashscope") == "img_resume_42"

    # Re-running the exact same confirmed brief resumes via GET only (zero duplicate POST).
    resumed = pipe.stage_images(confirm_brief=True)
    assert resumed["status"] == "AWAITING_ANCHOR_REVIEW"
    assert resumed["images"]["anchor"]["resumed"] is True
    assert len(posts) == 1 and poll_count["n"] == 2


def test_postprocess_hologram_anchor_frames_to_92pct_and_pure_black(tmp_path):
    bg_path = render_studio_relight_backdrop("hologram_pure_black", tmp_path / "bg.png", width=1530, height=2720)
    canvas = cv2.imread(str(bg_path), cv2.IMREAD_COLOR)
    # Paint a synthetic textured full-body subject with excessive headroom (14%) and bottom clipping (0%).
    rng = np.random.default_rng(7)
    y0, y1 = int(2720 * 0.14), 2719
    x0, x1 = int(1530 * 0.34), int(1530 * 0.66)
    torso = rng.integers(110, 175, size=(y1 - y0 + 1, x1 - x0 + 1, 3), dtype=np.uint8)
    canvas[y0 : y1 + 1, x0 : x1 + 1] = torso
    raw_master = tmp_path / "anchor_master.png"
    cv2.imwrite(str(raw_master), canvas)

    out_work = tmp_path / "anchor.png"
    meta = postprocess_hologram_anchor(
        raw_master,
        out_work,
        framing="full_body",
        background_preset="hologram_pure_black",
        width=1080,
        height=1920,
    )
    assert meta["applied"] is True
    assert 90.0 <= meta["final_subject_height_pct"] <= 94.0
    assert 3.0 <= meta["final_top_margin_pct"] <= 5.0
    assert 3.0 <= meta["final_bottom_margin_pct"] <= 5.0
    assert meta["corner_max_rgb"] == [0, 0, 0]


def test_ambiguous_submit_never_retries(tmp_path, monkeypatch):
    pipe = brief(tmp_path)
    portrait(pipe.spec.source_photo)
    calls = []

    def timeout(*args, **kwargs):
        calls.append(1)
        raise RuntimeFailure("unknown status")

    monkeypatch.setattr(pipe.image_provider, "generate_image", timeout)
    with pytest.raises(RuntimeFailure):
        pipe.stage_images(confirm_brief=True)
    with pytest.raises(QAFailure):
        pipe.stage_images(confirm_brief=True)
    assert calls == [1]


def test_reject_unusable_source_and_zero_price_before_post(tmp_path, monkeypatch):
    pipe = brief(tmp_path)
    portrait(pipe.spec.source_photo, (320, 240))
    monkeypatch.setattr(pipe.image_provider, "generate_image", lambda *a, **kw: pytest.fail("unexpected submit"))
    with pytest.raises(QAFailure):
        pipe.stage_images(confirm_brief=True)
    portrait(pipe.spec.source_photo)
    pipe.spec.provider.estimated_cost_usd_per_image = 0
    with pytest.raises(InputError):
        pipe.stage_images(confirm_brief=True)


@pytest.mark.parametrize("kind", ["google_gemini", "google_gflow"])
def test_google_image_override_is_never_a_dashscope_request(tmp_path, kind):
    config = dict(kind=kind)
    pipe = Pipeline(ProjectSpec(provider={"kind": "aliyun_dashscope"}, image_provider=config))
    assert pipe.anchor_plan() == Pipeline(ProjectSpec(provider=config)).anchor_plan()
    assert "generation_parameters" not in pipe.anchor_plan()
    assert "portrait_finish" not in pipe.anchor_plan()
    legacy = AliyunDashScopeProvider(image_model="qwen-image-3.0-pro").build_image_payload("test", [])
    assert legacy["parameters"] == {"size": "1080*1920", "n": 1, "watermark": False}
    wan27_default = AliyunDashScopeProvider().build_image_payload("test", [])
    assert wan27_default["model"] == "wan2.7-image-pro"
    assert wan27_default["parameters"] == {"size": "2K", "n": 1, "prompt_extend": False, "watermark": False}


def test_qwen_image_30_pro_explicit_override_and_wan27_non_guided_async_2k(tmp_path, monkeypatch):
    # Explicit qwen-image-3.0-pro override preserves guided anchor 7-key generation_parameters
    qwen_pipe = brief(tmp_path / "qwen", provider={"kind": "aliyun_dashscope", "image_model": "qwen-image-3.0-pro"})
    assert qwen_pipe.spec.uses_dashscope_anchor is True
    qwen_plan = qwen_pipe.anchor_plan()
    assert qwen_plan["generation_parameters"] == {
        "size": "1530*2720",
        "n": 1,
        "watermark": False,
        "seed": 42,
        "prompt_extend": True,
        "prompt_extend_mode": "direct",
        "enable_thinking": True,
    }
    src = tmp_path / "src.png"
    portrait(src, (640, 960))
    qwen_payload = qwen_pipe.image_provider.build_image_payload("test", [src], qwen_anchor=True, state="anchor")
    assert qwen_payload["parameters"] == qwen_plan["generation_parameters"]

    # wan2.7-image-pro without qwen_anchor still uses async 2K endpoint, retains 1535x2730 master, and postprocesses
    provider = AliyunDashScopeProvider(image_model="wan2.7-image-pro", poll_interval_seconds=0.01)
    posts = []
    master_buf = io.BytesIO()
    canvas = np.zeros((2730, 1535, 3), dtype=np.uint8)
    canvas[300:2450, 500:1035] = 160
    Image.fromarray(canvas, "RGB").save(master_buf, "PNG")

    async def fake_req(session, method, path, **kwargs):
        if method == "POST":
            assert path == DASHSCOPE_ASYNC_IMAGE_PATH
            assert kwargs.get("async_enable") is True
            posts.append(json.loads(kwargs["data"]))
            return {"output": {"task_id": "wan27_task_1", "task_status": "PENDING"}}
        return {
            "output": {
                "task_status": "SUCCEEDED",
                "choices": [{"message": {"content": [{"image": "https://example.com/w27.png"}]}}],
            }
        }

    async def fake_dl(session, target, out_file, **kwargs):
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(master_buf.getvalue())

    monkeypatch.setattr(provider, "_request_json", fake_req)
    monkeypatch.setattr("avatar_pack.providers.aliyun_dashscope.download_public_file", fake_dl)
    out_img = tmp_path / "anchors" / "anchor.png"
    res = provider.generate_image(
        "test wan27",
        [src],
        out_img,
        framing="full_body",
        background_preset="hologram_pure_black",
    )
    assert res["ok"] is True
    assert res["master_resolution"] == [1535, 2730]
    assert "postprocess" in res and res["postprocess"]["applied"] is True
    assert posts[0]["parameters"] == {"size": "2K", "n": 1, "prompt_extend": False, "watermark": False}
    assert out_img.with_name("anchor_master.png").is_file()
    with Image.open(out_img) as work_img:
        assert work_img.size == (1080, 1920)
