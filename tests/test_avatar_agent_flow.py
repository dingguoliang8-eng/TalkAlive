"""Agent-only intake and review gates. All provider calls use offline fixtures."""

import json

import pytest
from click.testing import CliRunner
from PIL import Image
from pydantic import ValidationError

from avatar_pack.cli import main
from avatar_pack.spec import STATE_ORDER, ProjectSpec


@pytest.fixture
def brief(tmp_path):
    Image.effect_noise((1080, 1920), 30).convert("RGB").save(tmp_path / "portrait.png", compress_level=1)
    return dict(
        agent_goal="pack", review=True, anchor_mode="generate", framing="full_body", output_root="dist",
        source_photo="portrait.png", background_preset="hologram_pure_black",
        portrait_finish="showroom", provider={"kind": "aliyun_dashscope"}, max_cost_usd=8,
    )


@pytest.mark.parametrize("key", ["review", "framing", "source_photo", "background_preset", "anchor_mode", "portrait_finish"])
def test_incomplete_agent_spec(brief, key):
    del brief[key]
    with pytest.raises(ValidationError):
        ProjectSpec(**brief)


def test_agent_upload_keeps_original_background_and_finish(brief):
    brief.update(anchor_mode="upload", portrait_finish="natural")
    with pytest.raises(ValidationError):
        ProjectSpec(**brief)
    del brief["background_preset"]
    assert ProjectSpec(**brief).resolved_anchor_mode == "upload"
    with pytest.raises(ValidationError):
        ProjectSpec(**brief, stage_background="bg.png")
    brief["portrait_finish"] = "showroom"
    with pytest.raises(ValidationError):
        ProjectSpec(**brief)


@pytest.fixture
def flow(tmp_path, brief, monkeypatch):
    calls = []

    class Recorder:
        name = "offline"

        def generate_image(self, prompt, refs, out_file, **kwargs):
            calls.append(kwargs["state"])
            out_file.write_bytes(refs[0].read_bytes())
            return {"ok": True}

        def generate_video(self, prompt, start, end, out_file, **kwargs):
            calls.append(kwargs["state"])
            out_file.write_bytes(b"offline sample")
            return {"ok": True}

    monkeypatch.setattr("avatar_pack.pipeline.create_provider", lambda spec: Recorder())
    spec = tmp_path / "project.json"

    def run(command, *args, blocked=False):
        spec.write_text(json.dumps(brief), encoding="utf-8")
        before = calls.copy()
        result = CliRunner().invoke(main, [command, "--spec", str(spec), *args])
        if blocked:
            assert result.exit_code in (2, 3), result.output
            assert before == calls
        else:
            assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert (payload.get("status") == "FAIL") == blocked
        return payload

    return run, calls


SAMPLE = ("--only-states", "welcome", "--confirm-anchor")


def test_agent_cli_order_and_idempotent_batch(flow):
    run, calls = flow
    assert run("images", "--dry-run")["planned_image_calls"] == 1
    assert run("videos", "--dry-run")["states"] == STATE_ORDER
    assert run("anchor-prompt", "--json")["portrait_finish"] == "showroom"
    assert run("anchor-prompt", "--portrait-finish", "natural", "--json")["portrait_finish"] == "natural"
    run("images", blocked=True)
    run("images", "--confirm-brief", "--confirm-anchor", blocked=True)
    run("images", "--confirm-brief", "--generate-state-images", blocked=True)
    run("videos", *SAMPLE, blocked=True)
    assert calls == []
    assert run("images", "--confirm-brief")["status"] == "AWAITING_ANCHOR_REVIEW"
    run("videos", "--only-states", "welcome", blocked=True)
    run("videos", "--confirm-anchor", blocked=True)
    run("videos", *SAMPLE, "--confirm-sample", blocked=True)
    run("videos", "--confirm-sample", blocked=True)
    assert calls == ["anchor"]
    assert run("videos", *SAMPLE)["status"] == "AWAITING_SAMPLE_REVIEW"
    run("videos", blocked=True)
    run("videos", "--only-states", "idle", blocked=True)
    run("videos", "--confirm-sample", "--force", blocked=True)
    run("videos", "--confirm-sample", "--only-states", "idle,idle", blocked=True)
    run("videos", "--confirm-sample", "--only-states", "idle", "--force", blocked=True)
    assert calls == ["anchor", "welcome"]
    for _ in range(2):
        batch = run("videos", "--confirm-sample")
        assert "welcome" not in batch["videos"]
    assert calls == ["anchor", "welcome", *[s for s in STATE_ORDER if s != "welcome"]]


@pytest.mark.parametrize("goal", ["anchor", "sample"])
def test_agent_goal_limits(flow, brief, goal):
    brief["agent_goal"] = goal
    run, calls = flow
    run("images", "--confirm-brief")
    run("videos", *SAMPLE, blocked=goal == "anchor")
    run("videos", "--confirm-sample", blocked=True)
    assert len(calls) == (1 if goal == "anchor" else 2)


@pytest.mark.parametrize("item", ["brief", "portrait.png", "bg.png", "anchors/anchor.png", "raw/welcome.mp4"])
def test_changed_inputs_or_artifacts_cannot_reuse_approvals(flow, brief, tmp_path, item):
    run, _ = flow
    del brief["background_preset"]
    brief["background_image"] = "bg.png"
    (tmp_path / "bg.png").write_bytes(b"reference")
    run("images", "--confirm-brief")
    run("videos", *SAMPLE)
    if item == "brief":
        brief["framing"] = "half_body"
    else:
        root = tmp_path / "dist/demo_v1" if "/" in item else tmp_path
        (root / item).write_bytes(b"changed")
    run("videos", "--confirm-sample", blocked=True)
    run("videos", *SAMPLE, blocked=True)
    run("images", "--confirm-brief", "--force", blocked=True)


def test_legacy_directory_cannot_substitute_for_agent_review(flow, tmp_path):
    run, _ = flow
    raw = tmp_path / "dist/demo_v1/raw"
    raw.mkdir(parents=True)
    (raw / "welcome.mp4").write_bytes(b"older clip")
    run("images", "--confirm-brief", blocked=True)
    run("videos", "--confirm-sample", blocked=True)


def test_missing_or_exceeded_agent_budget(flow, brief):
    run, _ = flow
    del brief["max_cost_usd"]
    run("images", "--confirm-brief", blocked=True)
    brief["max_cost_usd"] = 0
    run("images", "--confirm-brief", "--max-cost-usd", "10", blocked=True)
    brief["max_cost_usd"] = 1
    run("images", "--confirm-brief")
    run("videos", *SAMPLE, "--max-cost-usd", "0", blocked=True)


@pytest.mark.parametrize("bad", ["nan", "inf", "-1", "-inf"])
def test_agent_rejects_invalid_budget_or_rate(flow, brief, bad):
    run, _ = flow
    run("images", "--confirm-brief", "--max-cost-usd", bad, blocked=True)
    brief["provider"]["estimated_cost_usd_per_image"] = bad
    run("images", "--confirm-brief", blocked=True)


def test_agent_gflow_needs_credit_authorization(flow, brief):
    run, _ = flow
    brief["provider"] = {"kind": "google_gflow"}
    run("images", "--confirm-brief", blocked=True)
    brief["provider"]["max_credits"] = 0
    run("images", "--confirm-brief", blocked=True)
    brief["provider"]["max_credits"] = 5
    run("images", "--confirm-brief")
    run("videos", *SAMPLE)


def test_manual_cli_is_unchanged(flow, brief):
    run, calls = flow
    del brief["agent_goal"]
    brief["review"] = False
    run("images", "--confirm-brief", blocked=True)
    run("videos", "--confirm-sample", blocked=True)
    run("images")
    run("videos", "--only-states", "happy")
    assert calls == ["anchor", "happy"]


def test_agent_upload_has_no_image_generation(flow, brief):
    run, calls = flow
    brief.update(anchor_mode="upload", portrait_finish="natural")
    del brief["background_preset"]
    assert run("images", "--confirm-brief")["status"] == "AWAITING_ANCHOR_REVIEW"
    assert calls == []


def test_skill_and_readme_6q_intake_protocol_and_hygiene():
    """Guard the /grill-me 6-question intake, smart skip, cast mode, and hygiene rules in SKILL.md & README.md."""
    from pathlib import Path

    root = Path(__file__).parents[1] / "skills/avatar-pack"
    skill_md = (root / "SKILL.md").read_text(encoding="utf-8")
    readme_md = (root / "README.md").read_text(encoding="utf-8")

    # SKILL.md /grill-me逐题访谈 + 智能跳问 + 快捷默认 + cast 模式
    for token in (
        "/grill-me",
        "Q1 使用场景",
        "showroom_presenter",
        "Q2 投放载体与背景",
        "hologram_pure_black",
        "Q3 景别、站姿与占高比例",
        "full_body_natural",
        "full_body_folded",
        "framing_ratios",
        "Q4 照片与定妆方式",
        "cast",
        "Q5 商用形象精修档位",
        "Q6 模型通道与预算闸门",
        "nano3",
        "qwen-image-3.0-pro",
        "AWAITING_ANCHOR_REVIEW",
        "智能跳过已答与无关项",
        "其余默认",
    ):
        assert token in skill_md, f"missing required intake token in SKILL.md: {token}"

    # README.md parity
    for token in (
        "/grill-me",
        "Q1 Scene preset",
        "showroom_presenter",
        "full_body_natural",
        "full_body_folded",
        "framing_ratios",
        "demo_casting_prompt",
        "normalize_fullbody_framing",
        "nano3",
        "AWAITING_ANCHOR_REVIEW",
    ):
        assert token in readme_md, f"missing required intake token in README.md: {token}"

    # Open-source hygiene: zero specific real-person names, specific garments, or GPT image models
    for forbidden in ("夹克", "牛仔裤", "gpt-image"):
        assert forbidden not in skill_md.lower()
        assert forbidden not in readme_md.lower()
