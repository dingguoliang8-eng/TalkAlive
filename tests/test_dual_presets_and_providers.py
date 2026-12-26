"""Offline ($0) unit & mock tests for dual-base presets (Aliyun DashScope, Google Gemini, Google Flow CLI)."""

from __future__ import annotations

import base64
import io
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image

from avatar_pack.cli import main as cli_main
from avatar_pack.errors import InputError
from avatar_pack.jobs import JobLedger
from avatar_pack.media import strip_audio_inplace, video_info
from avatar_pack.pipeline import Pipeline
from avatar_pack.presets import list_presets
from avatar_pack.prompts import anchor_prompt, compile_video_prompt, load_prompts
from avatar_pack.providers import (
    AliyunDashScopeProvider,
    GoogleGeminiProvider,
    GoogleGFlowProvider,
    VideoGenProvider,
    create_provider,
)
from avatar_pack.providers._http_safety import (
    PublicResolver,
    _is_trusted_host,
    encode_rgb_data_uri,
    format_client_error,
    format_http_error,
    is_public_ip,
)
from avatar_pack.providers.aliyun_dashscope import (
    DASHSCOPE_LEGACY_KF2V_PATH,
    DASHSCOPE_UNIFIED_VIDEO_PATH,
    resolve_dashscope_endpoint,
)
from avatar_pack.providers.google_gemini import VERTEX_EXPRESS_VIDEO_BLOCK_MSG
from avatar_pack.spec import STATE_ORDER, ProjectSpec, load_spec


REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = REPO_ROOT / "skills" / "avatar-pack"
EXAMPLES_DIR = SKILL_ROOT / "examples"


def _make_portrait(width: int = 1080, height: int = 1920) -> np.ndarray:
    canvas = np.full((height, width, 3), (36, 40, 48), dtype=np.uint8)
    cv2.rectangle(
        canvas,
        (int(width * 0.28), int(height * 0.34)),
        (int(width * 0.72), int(height * 0.90)),
        (58, 66, 80),
        -1,
    )
    cv2.circle(canvas, (width // 2, int(height * 0.24)), int(width * 0.14), (145, 160, 180), -1)
    return canvas


def _write_png(path: Path, width: int = 1080, height: int = 1920) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), _make_portrait(width, height))
    return path


# ---------------------------------------------------------------------------
# 1. Anti-9x-burn: stage_images defaults to anchor_only=True (1 image call)
# ---------------------------------------------------------------------------


def test_stage_images_defaults_to_anchor_only_single_call(tmp_path: Path):
    src_photo = _write_png(tmp_path / "raw.png", 1080, 1920)
    calls: list[dict[str, Any]] = []

    class CountingProvider:
        name = "counting_mock"

        def generate_image(self, prompt: str, refs: list[Path], out_file: Path, **kwargs: Any):
            calls.append({"state": kwargs.get("state"), "out_file": Path(out_file)})
            _write_png(Path(out_file), 1080, 1920)
            return {"ok": True, "provider": self.name, "path": str(out_file)}

        def generate_video(self, prompt: str, start_img: Path, end_img: Path | None, out_file: Path, **kwargs: Any):
            return {"ok": True, "path": str(out_file)}

        def doctor(self):
            return {"ok": True, "provider": self.name}

    spec = ProjectSpec(
        character_id="demo",
        anchor_mode="generate",
        source_photo=src_photo,
        review=False,
        output_root=tmp_path / "dist",
        provider={"kind": "aliyun_dashscope"},
    )
    pipe = Pipeline(spec)
    pipe.provider = CountingProvider()

    # Default call MUST stop after 1 anchor image (no 9-state image burn)
    res = pipe.stage_images(skip_cv=True)
    assert res["status"] == "PASS"
    assert res["anchor_only"] is True
    assert len(calls) == 1
    assert calls[0]["state"] == "anchor"
    assert (pipe.anchors / "anchor.png").is_file()
    assert list(pipe.states_dir.glob("*.png")) == []

    # Opt-in generate_state_images=True still works when explicitly requested
    res_all = pipe.stage_images(skip_cv=True, only_states=["idle", "welcome"], generate_state_images=True)
    assert res_all["status"] == "PASS"
    assert res_all["anchor_only"] is False
    assert len(calls) == 3  # 1 cached anchor skipped + 2 state images


# ---------------------------------------------------------------------------
# 2. Prompt compilation: DashScope <=800 chars, negative stripped, Boss v3 lighting
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("size", [(640, 960), (720, 720), (1024, 576)])
def test_anchor_reference_provider_inputs(tmp_path, size):
    photo = _write_png(tmp_path / "source.png", *size)
    background = _write_png(tmp_path / "scene.png", 320, 400)
    prompt = anchor_prompt(load_prompts(), framing="full_body", has_background_image=True)
    refs = [photo, background]
    google = GoogleGeminiProvider().build_image_payload(prompt, refs)
    aliyun = AliyunDashScopeProvider().build_image_payload(prompt, refs)
    parts = google["contents"][0]["parts"]
    content = aliyun["input"]["messages"][0]["content"]
    assert len(parts) == len(content) == 3
    assert parts[-1] == content[-1] == {"text": prompt}
    for index, expected in enumerate((size, (320, 400))):
        for encoded in (parts[index]["inlineData"]["data"], content[index]["image"].split(",", 1)[1]):
            with Image.open(io.BytesIO(base64.b64decode(encoded))) as image:
                assert image.size == expected


def test_anchor_reference_legacy_override():
    prompts = load_prompts()
    prompts["anchor"]["background_presets"]["hologram_pure_black"] = "Legacy {{FRAMING_SPEC}}"
    prompts["anchor"]["framing_specs"]["full_body"]["prompt_fragment"] = "framing."
    assert anchor_prompt(prompts, framing="full_body") == "Legacy framing."


def test_dashscope_prompt_compilation_length_and_boss_v3_relighting():
    prompts = load_prompts()

    # Step 0 flagship 3-point lighting & background presets checks
    pure_black_p = anchor_prompt(prompts, has_background_image=False, framing="full_body")
    assert "5400K-5600K" in pure_black_p
    assert "85mm" in pure_black_p and "2.2:1-3:1" in pure_black_p
    assert "#000000" in pure_black_p
    assert "floor-horizon" not in pure_black_p.lower()
    assert "ground-contact shadows" not in pure_black_p.lower()

    custom_p = anchor_prompt(prompts, has_background_image=True, framing="full_body")
    assert "5400K-5600K" in custom_p
    assert "edge ambient wrap" in custom_p.lower()
    assert "soft ground-contact shadows" in custom_p.lower()

    # Step 1 DashScope 9-state compilation: all <= 800 chars (target <= 550), negative stripped
    for state in STATE_ORDER:
        pos4, neg4 = compile_video_prompt(
            prompts,
            state,
            duration_s=4,
            resolution="1080x1920",
            provider_kind="aliyun_dashscope",
        )
        assert len(pos4) <= 800, f"state={state} positive prompt too long: {len(pos4)}"
        assert len(pos4) <= 550, f"state={state} positive prompt exceeds 550 target: {len(pos4)}"
        assert "4.00s" in pos4
        assert "1080x1920" in pos4
        assert neg4, f"state={state} negative_prompt must be populated"
        assert "no wristwatch" not in pos4.lower()
        assert "wristwatch" in neg4.lower()

        pos5, _ = compile_video_prompt(
            prompts,
            state,
            duration_s=5,
            resolution="720x1280",
            provider_kind="aliyun_dashscope",
        )
        assert "5.00s" in pos5
        assert "720x1280" in pos5
        assert len(pos5) <= 800


# ---------------------------------------------------------------------------
# 3. DashScope model routing, 4s/96f vs 5s/120f auto-linkage, RGB data URI
# ---------------------------------------------------------------------------


def test_dashscope_models_4s_vs_5s_and_rgb_data_uri(tmp_path: Path):
    # Default flagship: wan2.7-image-pro + wan2.7-i2v -> 4s / frames=96 / adapter=100
    spec_prime = ProjectSpec(character_id="cn_demo", preset="aliyun_dashscope", output_root=tmp_path)
    assert spec_prime.review is True
    assert spec_prime.provider.region == "cn"
    assert spec_prime.provider.image_model == "wan2.7-image-pro"
    assert spec_prime.provider.video_model == "wan2.7-i2v"
    assert spec_prime.provider.duration == 4
    assert spec_prime.frames == 96
    assert spec_prime.resolved_adapter_frames == 100

    # qwen-image-3.0-pro remains selectable as an explicit override
    spec_qwen_img = ProjectSpec(
        character_id="cn_demo",
        preset="aliyun_dashscope",
        provider={"image_model": "qwen-image-3.0-pro"},
        output_root=tmp_path,
    )
    assert spec_qwen_img.provider.image_model == "qwen-image-3.0-pro"

    # wan3.0-video-prime remains selectable as an explicit override (4s / frames=96)
    spec_30 = ProjectSpec(
        character_id="cn_demo",
        preset="aliyun_dashscope",
        provider={"video_model": "wan3.0-video-prime"},
        output_root=tmp_path,
    )
    assert spec_30.provider.video_model == "wan3.0-video-prime"
    assert spec_30.provider.duration == 4
    assert spec_30.frames == 96

    # Legacy wan2.2-kf2v-flash auto-links 5s / frames=120 / adapter=125
    spec_kf2v = ProjectSpec(
        character_id="cn_demo",
        preset="aliyun_dashscope",
        provider={"video_model": "wan2.2-kf2v-flash"},
        output_root=tmp_path,
    )
    assert spec_kf2v.provider.duration == 5
    assert spec_kf2v.frames == 120
    assert spec_kf2v.resolved_adapter_frames == 125

    # Removed qwen-image-edit-plus MUST be rejected
    with pytest.raises(Exception, match="deprecated|removed"):
        ProjectSpec(
            character_id="cn_demo",
            provider={"kind": "aliyun_dashscope", "image_model": "qwen-image-edit-plus"},
        )

    # Endpoint resolution: cn / intl / workspace_id / base_url
    assert resolve_dashscope_endpoint(region="cn") == "https://dashscope.aliyuncs.com"
    assert resolve_dashscope_endpoint(region="intl") == "https://dashscope-intl.aliyuncs.com"
    assert (
        resolve_dashscope_endpoint(region="cn", workspace_id="ws-123")
        == "https://ws-123.cn-beijing.maas.aliyuncs.com"
    )
    assert (
        resolve_dashscope_endpoint(region="cn", base_url="https://custom.dashscope.example/")
        == "https://custom.dashscope.example"
    )

    # RGBA -> RGB stripping and auto JPEG q95 over max_bytes
    rgba_path = tmp_path / "rgba.png"
    Image.new("RGBA", (64, 64), (120, 140, 160, 128)).save(rgba_path, format="PNG")
    uri_png = encode_rgb_data_uri(rgba_path)
    assert uri_png.startswith("data:image/png;base64,")
    decoded = Image.open(io.BytesIO(base64.b64decode(uri_png.split(",", 1)[1])))
    assert decoded.mode == "RGB"

    uri_jpg = encode_rgb_data_uri(rgba_path, max_bytes=10)
    assert uri_jpg.startswith("data:image/jpeg;base64,")

    # Payload shape: unified video-synthesis vs legacy kf2v
    anchor = _write_png(tmp_path / "anchor.png", 64, 64)
    p_prime = create_provider(spec_prime)
    assert isinstance(p_prime, AliyunDashScopeProvider)
    assert isinstance(p_prime, VideoGenProvider)
    path_u, payload_u = p_prime.build_video_request("Short prompt", anchor, anchor, negative_prompt="teeth")
    assert path_u == DASHSCOPE_UNIFIED_VIDEO_PATH
    assert payload_u["parameters"]["duration"] == 4
    assert payload_u["parameters"]["audio"] is False
    assert [m["type"] for m in payload_u["input"]["media"]] == ["first_frame", "last_frame"]
    assert payload_u["input"]["negative_prompt"] == "teeth"

    p_kf2v = create_provider(spec_kf2v)
    assert isinstance(p_kf2v, AliyunDashScopeProvider)
    path_l, payload_l = p_kf2v.build_video_request("Short prompt", anchor, anchor, negative_prompt="teeth")
    assert path_l == DASHSCOPE_LEGACY_KF2V_PATH
    assert payload_l["parameters"]["duration"] == 5
    assert "audio" not in payload_l["parameters"]
    assert "first_frame_url" in payload_l["input"] and "last_frame_url" in payload_l["input"]


# ---------------------------------------------------------------------------
# 4. Google Gemini auth routing & VERTEX_API_KEY P0 interception
# ---------------------------------------------------------------------------


def test_google_gemini_vertex_express_blocked_in_doctor_and_videos_dry_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("VERTEX_API_KEY", "dummy-vertex-express-key")

    spec = ProjectSpec(
        character_id="gem_demo",
        preset="google_gemini",
        source_photo=_write_png(tmp_path / "src.png", 64, 64),
        output_root=tmp_path / "dist",
    )
    pipe = Pipeline(spec)
    doc = pipe.doctor()
    assert doc["ok"] is False
    pdoc = doc["checks"]["provider"]
    assert pdoc["backend"] == "vertex_express"
    assert pdoc["image_ready"] is True
    assert pdoc["video_ready"] is False
    assert "VERTEX_API_KEY" in pdoc["video_error"]

    # videos --dry-run MUST explicitly raise InputError and block!
    with pytest.raises(InputError, match="VERTEX_API_KEY"):
        pipe.stage_videos(dry_run=True)

    # Same via CLI
    spec_file = tmp_path / "gemini_express.yaml"
    spec_file.write_text(
        json.dumps(
            {
                "character_id": "gem_demo",
                "preset": "google_gemini",
                "output_root": str(tmp_path / "dist"),
            }
        ),
        encoding="utf-8",
    )
    runner = CliRunner()
    r_doc = runner.invoke(cli_main, ["doctor", "--spec", str(spec_file)])
    assert r_doc.exit_code != 0
    assert "VERTEX_API_KEY" in r_doc.output

    r_vid = runner.invoke(cli_main, ["videos", "--spec", str(spec_file), "--dry-run"])
    assert r_vid.exit_code == 2
    assert "VERTEX_API_KEY" in r_vid.output

    # Also verified against the shipped example YAML (even when backend: ai_studio is written)
    r_ex_doc = runner.invoke(cli_main, ["doctor", "--spec", str(EXAMPLES_DIR / "project.google_gemini.yaml")])
    assert r_ex_doc.exit_code != 0
    assert "VERTEX_API_KEY" in r_ex_doc.output
    r_ex_vid = runner.invoke(
        cli_main, ["videos", "--spec", str(EXAMPLES_DIR / "project.google_gemini.yaml"), "--dry-run"]
    )
    assert r_ex_vid.exit_code == 2
    assert "VERTEX_API_KEY" in r_ex_vid.output

    # Switch to GEMINI_API_KEY -> doctor ok & videos --dry-run PASS
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-ai-studio-key")
    r_doc_ok = runner.invoke(cli_main, ["doctor", "--spec", str(spec_file)])
    assert r_doc_ok.exit_code == 0, r_doc_ok.output
    assert json.loads(r_doc_ok.output)["ok"] is True

    r_vid_ok = runner.invoke(cli_main, ["videos", "--spec", str(spec_file), "--dry-run"])
    assert r_vid_ok.exit_code == 0, r_vid_ok.output
    assert json.loads(r_vid_ok.output)["status"] == "DRY_RUN"

    # vertex_adc endpoint check
    p_adc = GoogleGeminiProvider(backend="vertex_adc", vertex_project="demo-gcp-proj")
    assert (
        p_adc._interactions_base_url()
        == "https://aiplatform.googleapis.com/v1beta1/projects/demo-gcp-proj/locations/global/interactions"
    )


# ---------------------------------------------------------------------------
# 5. state/jobs.json crash-resume (GET only, zero duplicate POST)
# ---------------------------------------------------------------------------


def test_jobs_ledger_resume_only_polls_get_without_duplicate_post(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "dummy-dash-key")
    anchor = _write_png(tmp_path / "anchor.png", 64, 64)
    out_mp4 = tmp_path / "raw" / "idle.mp4"
    ledger = JobLedger(tmp_path / "state" / "jobs.json")

    # Simulate a previous run that crashed after POST succeeded and recorded task_id
    ledger.record_submitted(
        "video:idle",
        provider="aliyun_dashscope",
        model="wan3.0-video-prime",
        remote_id="task-existing-001",
    )

    provider = AliyunDashScopeProvider(poll_interval_seconds=0.01)
    methods_called: list[tuple[str, str]] = []

    async def fake_request_json(session, method: str, path: str, **kwargs):
        methods_called.append((method, path))
        if method == "POST":
            raise AssertionError("Duplicate POST must NOT be sent when resuming submitted job!")
        return {
            "output": {
                "task_status": "SUCCEEDED",
                "video_url": "https://cdn.example.com/idle.mp4",
            }
        }

    async def fake_download(session, target, out_file: Path, **kwargs):
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(b"resumed-mp4-bytes")

    monkeypatch.setattr(provider, "_request_json", fake_request_json)
    monkeypatch.setattr("avatar_pack.providers.aliyun_dashscope.download_public_file", fake_download)

    res = provider.generate_video(
        "Short safe prompt",
        anchor,
        anchor,
        out_mp4,
        state="idle",
        jobs_ledger=ledger,
        job_key="video:idle",
    )
    assert res["ok"] is True
    assert res["resumed"] is True
    assert res["task_id"] == "task-existing-001"
    assert methods_called == [("GET", "/api/v1/tasks/task-existing-001")]
    assert out_mp4.read_bytes() == b"resumed-mp4-bytes"
    assert ledger.get("video:idle")["status"] == "completed"


def test_gemini_jobs_ledger_resume_only_polls_get(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gem-key")
    anchor = _write_png(tmp_path / "anchor.png", 64, 64)
    out_mp4 = tmp_path / "raw" / "welcome.mp4"
    ledger = JobLedger(tmp_path / "state" / "jobs.json")
    ledger.record_submitted(
        "video:welcome",
        provider="google_gemini",
        model="gemini-omni-1.2-flash",
        remote_id="inter-existing-999",
    )

    provider = GoogleGeminiProvider(poll_interval_seconds=0.01)
    methods_called: list[tuple[str, str]] = []

    async def fake_request_json(session, method: str, url: str, **kwargs):
        methods_called.append((method, url))
        if method == "POST":
            raise AssertionError("Duplicate POST must NOT be sent on Gemini resume!")
        return {
            "status": "completed",
            "outputs": [{"data": base64.b64encode(b"gem-video-bytes").decode("ascii")}],
        }

    monkeypatch.setattr(provider, "_request_json", fake_request_json)
    res = provider.generate_video(
        "Short safe prompt",
        anchor,
        anchor,
        out_mp4,
        state="welcome",
        jobs_ledger=ledger,
        job_key="video:welcome",
    )
    assert res["ok"] is True
    assert res["resumed"] is True
    assert res["interaction_id"] == "inter-existing-999"
    assert len(methods_called) == 1 and methods_called[0][0] == "GET"
    assert out_mp4.read_bytes() == b"gem-video-bytes"
    assert ledger.get("video:welcome")["status"] == "completed"


# ---------------------------------------------------------------------------
# 6. Mock tests for google_gflow (shell=False), google_gemini (2K->1080x1920),
#    budget gate, mix-and-match providers, and 3-channel example dry-runs
# ---------------------------------------------------------------------------


def test_google_gflow_mock_shell_false_and_env_injection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GFLOW_PROFILE", "env_profile_demo")
    monkeypatch.setenv("GFLOW_PROJECT", "env_project_uuid")
    monkeypatch.setenv("GFLOW_CLI_MAX_CREDITS", "42")

    p = GoogleGFlowProvider(gflow_bin="gflow", image_model="nano-pro", video_model="omni-1.2-flash")
    assert isinstance(p, VideoGenProvider)

    src = _write_png(tmp_path / "src.png", 64, 64)
    out_img = tmp_path / "anchor.png"
    out_vid = tmp_path / "idle.mp4"
    recorded: list[tuple[list[str], bool]] = []

    def fake_run(argv, *, shell=True, **kwargs):
        recorded.append((list(argv), shell))
        out_idx = argv.index("--out-file") + 1
        target = Path(argv[out_idx])
        if target.suffix == ".png":
            _write_png(target, 1080, 1920)
        else:
            target.write_bytes(b"gflow-mp4")
        return subprocess.CompletedProcess(argv, 0, stdout='{"ok": true}', stderr="")

    monkeypatch.setattr("avatar_pack.providers.google_gflow.subprocess.run", fake_run)

    r_img = p.generate_image("-leading-dash studio prompt", [src], out_img)
    assert r_img["ok"] is True
    assert recorded[0][1] is False  # shell=False enforced
    assert "--prompt" not in recorded[0][0]
    assert recorded[0][0][-2:] == ["--", "-leading-dash studio prompt"]
    assert "--profile" in recorded[0][0] and "env_profile_demo" in recorded[0][0]
    assert "--project" in recorded[0][0] and "env_project_uuid" in recorded[0][0]
    assert "--model" in recorded[0][0] and "nano-pro" in recorded[0][0]

    r_vid = p.generate_video("idle prompt", out_img, out_img, out_vid)
    assert r_vid["ok"] is True
    assert recorded[1][1] is False
    assert "--prompt" not in recorded[1][0]
    assert recorded[1][0][-2:] == ["--", "idle prompt"]
    assert "--initial-frame" in recorded[1][0]
    assert "--end-frame" in recorded[1][0]
    assert "--resolution" in recorded[1][0] and "720p" in recorded[1][0]
    assert "--max-credits" in recorded[1][0] and "42" in recorded[1][0]

    # Zero-ref cast switches gflow image subcommand to t2i and allows explicit resolution override
    t2i_argv = p.build_image_command("zero-photo cast prompt", [], out_img)
    assert t2i_argv[:3] == ["gflow", "image", "t2i"]
    assert "--ref" not in t2i_argv
    vid_1080 = p.build_video_command("idle prompt", out_img, out_img, out_vid, resolution="1080p")
    assert vid_1080[vid_1080.index("--resolution") + 1] == "1080p"

    # AliyunDashScopeProvider zero-ref 9:16 wan2.7-image-pro emits 1152*2048 under cast (zero_ref=True), keeping 2K default
    ds = AliyunDashScopeProvider(region="cn", image_model="wan2.7-image-pro", width=1080, height=1920)
    ds_payload = ds.build_image_payload("zero-photo cast prompt", [], zero_ref=True)
    assert ds_payload["parameters"]["size"] == "1152*2048"
    assert ds.build_image_payload("legacy default", [])["parameters"]["size"] == "2K"


# ---------------------------------------------------------------------------
# 6a. Real-world P0 regression tests (Fake-IP proxy, error sanitization,
#     Gemini thought-part skip + Interactions API schema + x-goog-user-project,
#     gflow model aliases & DashScope default qwen-image-3.0-pro)
# ---------------------------------------------------------------------------


def test_http_safety_strict_public_ip_and_error_sanitization():
    # Strict is_public_ip rejects all private / loopback / cloud metadata / RFC2544 / multicast ranges
    for blocked in (
        "127.0.0.1",
        "::1",
        "169.254.169.254",
        "10.0.0.1",
        "172.16.0.1",
        "172.19.0.92",
        "192.168.1.1",
        "198.18.0.1",
        "fc00::1",
        "224.0.0.1",
    ):
        assert is_public_ip(blocked) is False, f"{blocked} must be rejected"
    assert is_public_ip("8.8.8.8") is True

    # _is_trusted_host strict domain boundary matching
    assert _is_trusted_host("dashscope.aliyuncs.com", ("aliyuncs.com",)) is True
    assert _is_trusted_host("aliyuncs.com", ("aliyuncs.com",)) is True
    assert _is_trusted_host("evil-aliyuncs.com", ("aliyuncs.com",)) is False
    assert _is_trusted_host("evilaliyuncs.com", ("aliyuncs.com",)) is False
    assert _is_trusted_host("172.19.0.92", ("aliyuncs.com", "172.19.0.92")) is False

    # Upstream HTTP error formatting surfaces code + message and redacts secrets
    err_msg = format_http_error(
        "aliyun_dashscope",
        "submit",
        400,
        json.dumps(
            {
                "code": "InvalidParameter",
                "message": "bad size with Bearer secretToken1234567890 and sk-abcdef1234567890123456",
            }
        ),
    )
    assert "aliyun_dashscope submit HTTP 400 (InvalidParameter):" in err_msg
    assert "secretToken1234567890" not in err_msg
    assert "sk-abcdef1234567890123456" not in err_msg
    assert "[REDACTED]" in err_msg

    # Client error formatting preserves exception class + sanitized detail
    cli_msg = format_client_error(
        "google_gemini",
        "submit",
        OSError("connect failed ?key=AIzaSyDummySecretKeyValue1234567890"),
    )
    assert "google_gemini submit failed (OSError:" in cli_msg
    assert "AIzaSyDummySecretKeyValue1234567890" not in cli_msg


async def test_public_resolver_trusted_suffixes_allows_tun_fake_ip_and_blocks_evil_hosts(
    monkeypatch: pytest.MonkeyPatch,
):
    from aiohttp.resolver import AsyncResolver

    dns_map = {
        "dashscope.aliyuncs.com": [{"host": "172.19.0.92", "port": 443}],
        "aiplatform.googleapis.com": [{"host": "198.18.0.42", "port": 443}],
        "evil-aliyuncs.com": [{"host": "172.19.0.92", "port": 443}],
        "evilaliyuncs.com": [{"host": "127.0.0.1", "port": 443}],
        "internal.corp": [{"host": "172.19.0.92", "port": 443}],
        "172.19.0.92": [{"host": "172.19.0.92", "port": 443}],
    }

    async def fake_resolve(self, host: str, port: int = 0, family: int = 0):
        return dns_map.get(host, [])

    monkeypatch.setattr(AsyncResolver, "resolve", fake_resolve)

    # Trusted Aliyun host resolving to Clash TUN Fake-IP (172.19.0.92) MUST pass
    r_ali = PublicResolver(trusted_suffixes=("aliyuncs.com", "alicdn.com"))
    try:
        ans = await r_ali.resolve("dashscope.aliyuncs.com", 443)
        assert ans == [{"host": "172.19.0.92", "port": 443}]

        # Spoofed suffix / internal host / literal IP MUST still raise OSError("non-public destination")
        for bad_host in ("evil-aliyuncs.com", "evilaliyuncs.com", "internal.corp", "172.19.0.92"):
            with pytest.raises(OSError, match="non-public destination"):
                await r_ali.resolve(bad_host, 443)
    finally:
        await r_ali.close()

    # Trusted Google host resolving to Fake-IP (198.18.0.42) MUST pass
    r_gem = PublicResolver(trusted_suffixes=("googleapis.com", "googleusercontent.com"))
    try:
        ans_g = await r_gem.resolve("aiplatform.googleapis.com", 443)
        assert ans_g == [{"host": "198.18.0.42", "port": 443}]
        with pytest.raises(OSError, match="non-public destination"):
            await r_gem.resolve("dashscope.aliyuncs.com", 443)
    finally:
        await r_gem.close()


def test_google_gemini_thought_skip_interactions_schema_and_vertex_user_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gem-key")
    p = GoogleGeminiProvider()

    # 1. _extract_image_bytes skips thought=True draft and picks LAST non-thought image part
    ok1, buf_draft = cv2.imencode(".png", _make_portrait(768, 1376))
    ok2, buf_mid = cv2.imencode(".png", _make_portrait(100, 100))
    ok3, buf_final = cv2.imencode(".png", _make_portrait(1440, 2560))
    assert ok1 and ok2 and ok3
    resp = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "thought": True,
                            "inlineData": {"data": base64.b64encode(buf_draft.tobytes()).decode("ascii")},
                        },
                        {
                            "inlineData": {"data": base64.b64encode(buf_mid.tobytes()).decode("ascii")},
                        },
                        {
                            "inlineData": {"data": base64.b64encode(buf_final.tobytes()).decode("ascii")},
                        },
                    ]
                }
            }
        ]
    }
    extracted = p._extract_image_bytes(resp)
    assert extracted == buf_final.tobytes()

    # 2. build_video_payload matches real Interactions API schema (background + response_format)
    anchor = _write_png(tmp_path / "anchor.png", 64, 64)
    vpayload = p.build_video_payload("looping idle", anchor, anchor)
    assert vpayload["background"] is True
    assert vpayload["response_format"] == [
        {
            "type": "video",
            "resolution": "1080p",
            "aspect_ratio": "9:16",
            "duration": "4s",
            "delivery": "inline",
        }
    ]

    # 3. _extract_interaction_status_and_media prefers steps[type=model_output].content[type=video]
    steps_resp = {
        "status": "completed",
        "steps": [
            {"type": "thought", "content": [{"type": "text", "text": "planning"}]},
            {
                "type": "model_output",
                "content": [
                    {"type": "text", "text": "done"},
                    {
                        "type": "video",
                        "data": base64.b64encode(b"steps-video-bytes").decode("ascii"),
                    },
                ],
            },
        ],
        "outputs": [{"data": base64.b64encode(b"fallback-bytes").decode("ascii")}],
    }
    st, raw_vid, url = p._extract_interaction_status_and_media(steps_resp)
    assert st == "completed"
    assert raw_vid == b"steps-video-bytes"
    assert url is None

    # 4. vertex_adc headers include x-goog-user-project
    monkeypatch.setenv("GOOGLE_ACCESS_TOKEN", "dummy-adc-token")
    p_adc = GoogleGeminiProvider(backend="vertex_adc", vertex_project="demo-gcp-proj")
    hdrs = p_adc._build_headers(stage="video")
    assert hdrs["authorization"] == "Bearer dummy-adc-token"
    assert hdrs["x-goog-user-project"] == "demo-gcp-proj"


def test_presets_gflow_aliases_and_dashscope_default_image_model():
    by_id = {item["id"]: item for item in list_presets()}
    assert by_id["aliyun_dashscope"]["image_model"] == "wan2.7-image-pro"
    assert by_id["aliyun_dashscope"]["video_model"] == "wan2.7-i2v"
    assert "qwen-image-3.0-pro" in by_id["aliyun_dashscope"]["supported_image_models"]
    assert "wan3.0-video-prime" in by_id["aliyun_dashscope"]["supported_video_models"]
    assert by_id["google_gflow"]["supported_image_models"] == [
        "nano3",
        "nano2",
        "nano-2.1",
        "nano-pro",
        "nano2-lite",
        "imagen4",
    ]
    ex_cn = load_spec(EXAMPLES_DIR / "project.aliyun_dashscope.yaml")
    assert ex_cn.provider.image_model == "wan2.7-image-pro"
    assert ex_cn.provider.video_model == "wan2.7-i2v"


def test_google_gemini_image_downsamples_2k_to_1080x1920(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gem-key")
    p = GoogleGeminiProvider()
    src = _write_png(tmp_path / "src.png", 64, 64)
    out_img = tmp_path / "anchor.png"

    # Encode a 2K 9:16 PNG (1440x2560)
    ok, buf = cv2.imencode(".png", _make_portrait(1440, 2560))
    assert ok
    b64_2k = base64.b64encode(buf.tobytes()).decode("ascii")

    async def fake_req(session, method, url, **kwargs):
        return {"candidates": [{"content": {"parts": [{"inlineData": {"data": b64_2k}}]}}]}

    monkeypatch.setattr(p, "_request_json", fake_req)
    res = p.generate_image("studio anchor", [src], out_img)
    assert res["ok"] is True
    img = cv2.imread(str(out_img))
    assert img is not None
    assert img.shape[1] == 1080 and img.shape[0] == 1920


def test_budget_hard_gate_and_provider_mix_and_match(tmp_path: Path):
    src = _write_png(tmp_path / "src.png", 1080, 1920)
    spec = ProjectSpec(
        character_id="mix_demo",
        source_photo=src,
        review=False,
        max_cost_usd=0.01,
        output_root=tmp_path / "dist",
        image_provider={"kind": "google_gemini"},
        video_provider={"kind": "aliyun_dashscope"},
    )
    pipe = Pipeline(spec)
    assert pipe.image_provider.name == "google_gemini"
    assert pipe.video_provider.name == "aliyun_dashscope"

    with pytest.raises(InputError, match="budget hard gate"):
        pipe.stage_anchor(skip_cv=True)


def test_cli_presets_and_three_channel_examples_dry_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    runner = CliRunner()

    # 1. avatar-pack presets --json
    r_pre = runner.invoke(cli_main, ["presets", "--json"])
    assert r_pre.exit_code == 0, r_pre.output
    presets_payload = json.loads(r_pre.output)
    by_id = {item["id"]: item for item in presets_payload["presets"]}
    assert by_id["aliyun_dashscope"]["status"] == "experimental"
    assert by_id["google_gemini"]["status"] == "experimental"
    assert by_id["google_gflow"]["status"] == "experimental"
    assert by_id["local_import"]["status"] == "verified"

    # 2. All 3 example YAMLs load cleanly and pass doctor + images --dry-run + videos --dry-run
    monkeypatch.setenv("DASHSCOPE_API_KEY", "dummy-dash-key")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gem-key")
    monkeypatch.delenv("VERTEX_API_KEY", raising=False)
    import shutil as _shutil

    _real_which = _shutil.which
    monkeypatch.setattr(
        "avatar_pack.providers.google_gflow.shutil.which",
        lambda name: "/usr/local/bin/gflow" if name == "gflow" else _real_which(name),
    )

    for yaml_name in (
        "project.aliyun_dashscope.yaml",
        "project.google_gemini.yaml",
        "project.google_gflow.yaml",
    ):
        spec_path = EXAMPLES_DIR / yaml_name
        spec = load_spec(spec_path)
        assert spec.review is True

        r_doc = runner.invoke(cli_main, ["doctor", "--spec", str(spec_path)])
        assert r_doc.exit_code == 0, f"{yaml_name} doctor failed: {r_doc.output}"
        assert json.loads(r_doc.output)["ok"] is True

        r_img = runner.invoke(
            cli_main,
            ["images", "--spec", str(spec_path), "--output-dir", str(tmp_path / yaml_name), "--dry-run"],
        )
        assert r_img.exit_code == 0, f"{yaml_name} images dry-run failed: {r_img.output}"
        img_out = json.loads(r_img.output)
        assert img_out["status"] == "DRY_RUN"
        assert img_out["anchor_only"] is True
        assert img_out["planned_image_calls"] == 1

        r_vid = runner.invoke(
            cli_main,
            ["videos", "--spec", str(spec_path), "--output-dir", str(tmp_path / yaml_name), "--dry-run"],
        )
        assert r_vid.exit_code == 0, f"{yaml_name} videos dry-run failed: {r_vid.output}"
        vid_out = json.loads(r_vid.output)
        assert vid_out["status"] == "DRY_RUN"
        assert len(vid_out["states"]) == 9


# ---------------------------------------------------------------------------
# 6b. stage_build auto-reuses anchors/anchor.png when present
# ---------------------------------------------------------------------------


def test_stage_build_reuses_stage0_anchor_png(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    spec = ProjectSpec(
        character_id="reuse_demo",
        output_root=tmp_path / "dist",
        frames=24,
        provider={"kind": "local_import"},
    )
    pipe = Pipeline(spec)
    pipe.ensure_dirs()
    _write_png(pipe.anchors / "anchor.png", 1080, 1920)
    for st in STATE_ORDER:
        (pipe.raw_dir / f"{st}.mp4").write_bytes(b"raw")

    captured: dict[str, Any] = {}
    monkeypatch.setattr("avatar_pack.pipeline.normalize_video", lambda src, dst, **kw: dst.write_bytes(b"norm"))
    monkeypatch.setattr("avatar_pack.pipeline.seamlock_clip", lambda src, anc, dst, **kw: dst.write_bytes(b"seam"))
    monkeypatch.setattr(
        "avatar_pack.pipeline.verify_pack",
        lambda *a, **kw: {"status": "PASS", "summary": {}, "states": {}, "media_spec": {}},
    )
    monkeypatch.setattr(
        "avatar_pack.pipeline.export_adapter",
        lambda *a, **kw: {"status": "PASS"},
    )
    monkeypatch.setattr(
        "avatar_pack.pipeline.verify_adapter",
        lambda *a, **kw: {"status": "PASS"},
    )

    def fake_manifest(*a, **kw):
        captured["anchor_method"] = kw.get("anchor_method")
        (pipe.pack_dir / "manifest.json").write_text("{}", encoding="utf-8")
        return {"qa_summary": {}}

    monkeypatch.setattr("avatar_pack.pipeline.build_manifest", fake_manifest)

    res = pipe.stage_build(make_demo=False, export_talkalive_zip=False)
    assert res["status"] == "PASS"
    assert res["anchor"]["method"] == "stage0_anchor"
    assert captured["anchor_method"] == "stage0_anchor"
    assert (pipe.anchors / "common_anchor.png").is_file()


def test_background_presets_and_security_tweaks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # 1. ProjectSpec defaults to hologram_pure_black
    spec_def = ProjectSpec(character_id="holo_demo", output_root=tmp_path)
    assert spec_def.background_preset == "hologram_pure_black"

    # 2. CLI anchor-prompt --background-preset switching
    runner = CliRunner()
    r_pb = runner.invoke(
        cli_main,
        ["anchor-prompt", "--source-photo", "./raw.jpg", "--framing", "full_body", "--json"],
    )
    assert r_pb.exit_code == 0, r_pb.output
    pb = json.loads(r_pb.output)
    assert pb["background_preset"] == "hologram_pure_black"
    assert "#000000" in pb["positive_prompt"]
    assert "floor-horizon" not in pb["positive_prompt"].lower()
    assert "ground-contact shadows" not in pb["positive_prompt"].lower()

    r_dark = runner.invoke(
        cli_main,
        [
            "anchor-prompt",
            "--source-photo",
            "./raw.jpg",
            "--framing",
            "full_body",
            "--background-preset",
            "hologram_dark",
            "--json",
        ],
    )
    assert r_dark.exit_code == 0, r_dark.output
    dark = json.loads(r_dark.output)
    assert dark["background_preset"] == "hologram_dark"
    assert "#050b14" in dark["positive_prompt"].lower()
    assert "floor-horizon" not in dark["positive_prompt"].lower()

    r_light = runner.invoke(
        cli_main,
        [
            "anchor-prompt",
            "--source-photo",
            "./raw.jpg",
            "--framing",
            "full_body",
            "--background-preset",
            "studio_light",
            "--json",
        ],
    )
    assert r_light.exit_code == 0, r_light.output
    light = json.loads(r_light.output)
    assert light["background_preset"] == "studio_light"
    assert "gradient studio backdrop" in light["positive_prompt"].lower()
    assert "ground-contact shadows" in light["positive_prompt"].lower()

    # 3. google_gemini custom base_url enforces https://
    with pytest.raises(InputError, match="https://"):
        GoogleGeminiProvider(base_url="http://insecure.example.com")
    p_https = GoogleGeminiProvider(base_url="https://proxy.example.com/")
    assert p_https.base_url == "https://proxy.example.com"

    # 4. google_gflow stderr is sanitized before raising RuntimeFailure
    from avatar_pack.errors import RuntimeFailure

    gflow = GoogleGFlowProvider()
    monkeypatch.setattr(
        "avatar_pack.providers.google_gflow.subprocess.run",
        lambda *a, **kw: subprocess.CompletedProcess(
            ["gflow"], 1, stdout="", stderr="failed auth Bearer SecretToken9876543210 AIzaSySecretKey1234567890"
        ),
    )
    with pytest.raises(RuntimeFailure) as exc_info:
        gflow._run_cli(["gflow"], operation="image")
    assert "SecretToken9876543210" not in str(exc_info.value)
    assert "AIzaSySecretKey1234567890" not in str(exc_info.value)
    assert "[REDACTED]" in str(exc_info.value)


def test_strip_audio_inplace_and_stage_videos_guarantees_silent_raw(tmp_path: Path):
    import shutil

    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None, "ffmpeg required for lossless audio-strip test"

    # Synthesize a real 1s MP4 containing BOTH a video stream and an AAC audio stream
    noisy_src = tmp_path / "noisy.mp4"
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x288:r=24:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(noisy_src),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    before = video_info(noisy_src)
    assert before.audio_streams == 1
    assert before.nb_frames == 24

    # 1. Direct strip_audio_inplace removes audio losslessly (-c:v copy) and preserves video stream
    work_copy = tmp_path / "direct_strip.mp4"
    shutil.copy2(noisy_src, work_copy)
    assert strip_audio_inplace(work_copy) is True
    after = video_info(work_copy)
    assert after.audio_streams == 0
    assert after.width == before.width
    assert after.height == before.height
    assert after.nb_frames == before.nb_frames
    assert after.codec == before.codec

    # 2. Second call is a zero-overhead no-op (returns False)
    assert strip_audio_inplace(work_copy) is False

    # 3. Pipeline.stage_videos automatically strips audio from raw/<state>.mp4
    class NoisyVideoProvider:
        name = "noisy_mock"

        def generate_image(self, prompt: str, refs: list[Path], out_file: Path, **kwargs: Any):
            return {"ok": True, "path": str(out_file)}

        def generate_video(
            self,
            prompt: str,
            start_img: Path,
            end_img: Path | None,
            out_file: Path,
            **kwargs: Any,
        ):
            out_file = Path(out_file)
            out_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(noisy_src, out_file)
            return {"ok": True, "provider": self.name, "path": str(out_file)}

        def doctor(self):
            return {"ok": True, "provider": self.name}

    spec = ProjectSpec(
        character_id="silent_demo",
        review=False,
        output_root=tmp_path / "dist",
        provider={"kind": "aliyun_dashscope"},
    )
    pipe = Pipeline(spec)
    pipe.provider = NoisyVideoProvider()
    pipe.ensure_dirs()
    _write_png(pipe.anchors / "anchor.png", 160, 288)

    res = pipe.stage_videos(only_states=["welcome"])
    assert res["status"] == "PASS"
    assert res["videos"]["welcome"]["audio_stripped"] is True
    raw_welcome = pipe.raw_dir / "welcome.mp4"
    assert video_info(raw_welcome).audio_streams == 0


# ---------------------------------------------------------------------------
# 7. Static privacy / sanitization scan across skills/avatar-pack/
# ---------------------------------------------------------------------------


def test_static_privacy_and_secret_sanitization_scan():
    forbidden_patterns = [
        re.compile(r"(?:/Users/|/home/|C:\\Users\\)[A-Za-z0-9._-]+", re.IGNORECASE),
        re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
        re.compile(r"sk-[0-9A-Za-z]{20,}"),
        re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
        re.compile(
            r"\b[A-Za-z0-9._%+-]+@(?:gmail|qq|163|126|icloud|outlook|hotmail)\.com\b",
            re.IGNORECASE,
        ),
    ]
    scanned = 0
    for path in SKILL_ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in {"__pycache__", ".git"} or part.endswith(".egg-info") for part in path.parts):
            continue
        if path.suffix.lower() not in {".py", ".yaml", ".yml", ".json", ".md", ".toml", ".txt"}:
            continue
        scanned += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pat in forbidden_patterns:
            match = pat.search(text)
            assert match is None, f"Forbidden secret/private pattern {pat.pattern!r} found in {path}: {match.group(0)!r}"
    assert scanned >= 20


@pytest.mark.parametrize("state", ["welcome", "happy"])
@pytest.mark.parametrize("provider", ["aliyun_dashscope", "google_gemini", "google_gflow"])
def test_friendly_expression_keeps_lips_sealed(state, provider):
    prompt, _ = compile_video_prompt(load_prompts(), state, provider_kind=provider)
    if provider == "google_gflow" and state == "welcome":
        assert "lips gently closed" in prompt.lower()
        assert "cheek lift" not in prompt.lower()
        assert "head nod" not in prompt.lower()
        return
    if provider != "aliyun_dashscope":
        assert "cheek lift" in prompt.lower()
        return
    assert "双唇轻抿闭合" in prompt
    assert "cheek lift" not in prompt.lower()
    assert "眼神" in prompt or "眉眼" in prompt
