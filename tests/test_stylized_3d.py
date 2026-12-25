from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from unittest import mock

import cv2
import numpy as np
import pytest
from click.testing import CliRunner
from pydantic import ValidationError

from avatar_pack.adapter import export_adapter, verify_adapter
from avatar_pack.anchor import postprocess_hologram_anchor
from avatar_pack.cli import main as cli_main
from avatar_pack.errors import InputError
from avatar_pack.media import (
    check_video_background_stability,
    check_video_mouth_closure,
    check_video_tail_convergence,
    keyframe_indices,
    normalize_video,
    parse_fps_value,
    video_info,
    write_frames,
)
from avatar_pack.pipeline import Pipeline
from avatar_pack.precheck import precheck_anchor, precheck_photo, precheck_source_photo
from avatar_pack.prompts import build_anchor_prompt_plan, compile_video_prompt, load_prompts
from avatar_pack.seamlock import seamlock_clip
from avatar_pack.spec import (
    BACKGROUND_PRESETS,
    SILENT_STATES,
    SPEAKING_STATES,
    SPLICE_SEQUENCE,
    STATE_ORDER,
    ProjectSpec,
    compute_adapter_frames,
    load_spec,
)
from avatar_pack.verify import splice_boundaries_are_keyframes, verify_pack

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_YAML = REPO_ROOT / "skills/avatar-pack/examples/project.aliyun_stylized_3d.yaml"

_SAMPLE_DIR_ENV = os.environ.get("TALKALIVE_STYLIZED_3D_SAMPLE_DIR", "").strip()
SAMPLE_3D_DIR = Path(_SAMPLE_DIR_ENV) if _SAMPLE_DIR_ENV else None
SAMPLE_3D_ANCHOR_RAW = (
    (SAMPLE_3D_DIR / os.environ.get("TALKALIVE_STYLIZED_3D_ANCHOR_FILE", "anchor_raw.png"))
    if SAMPLE_3D_DIR
    else None
)
SAMPLE_3D_EXPLAIN_RAW = (
    (SAMPLE_3D_DIR / os.environ.get("TALKALIVE_STYLIZED_3D_VIDEO_FILE", "explain_raw.mp4"))
    if SAMPLE_3D_DIR
    else None
)


def _make_synthetic_subject(path: Path, *, width: int = 1080, height: int = 1920, subj_w: int = 760, subj_h: int = 1700, bg: int = 0) -> Path:
    img = np.full((height, width, 3), bg, dtype=np.uint8)
    x0 = (width - subj_w) // 2
    y0 = (height - subj_h) // 2
    img[y0 : y0 + subj_h, x0 : x0 + subj_w] = (180, 140, 210)
    # Add texture so sharpness passes precheck if used there.
    rng = np.random.default_rng(42)
    noise = rng.integers(-30, 31, size=(subj_h, subj_w, 3), dtype=np.int16)
    img[y0 : y0 + subj_h, x0 : x0 + subj_w] = np.clip(
        img[y0 : y0 + subj_h, x0 : x0 + subj_w].astype(np.int16) + noise, 0, 255
    ).astype(np.uint8)
    cv2.imwrite(str(path), img)
    return path


def test_spec_defaults_and_compatibility() -> None:
    # Realistic default unchanged
    r = ProjectSpec(character_id="demo_real")
    assert r.avatar_style == "realistic"
    assert r.lip_mode == "auto"
    assert r.effective_lip_mode == "closed_lips"
    assert r.lip_sync_required is True
    assert r.fps == 24
    assert r.frames == 96
    assert r.uses_standard_template_anchor is True

    # Realistic allows arbitrary positive fps & long/native frames (default stays 24fps / 96f)
    r30 = ProjectSpec(character_id="demo_real", fps=30)
    assert r30.fps == 30
    assert r30.frames == 120
    assert r30.resolved_adapter_frames == 100

    r_long = ProjectSpec(character_id="demo_real", fps=30, frames=240, adapter_frames=600)
    assert r_long.fps == 30
    assert r_long.frames == 240
    assert r_long.resolved_adapter_frames == 600
    assert compute_adapter_frames(240, master_fps=30, target_fps=25) == 200

    r_native = ProjectSpec(character_id="demo_real", fps=None, frames=None)
    assert r_native.fps is None
    assert r_native.frames is None
    assert r_native.resolved_adapter_frames is None

    # Stylized 3D 4s defaults -> 30fps, 120 frames, animated_talk, no lip sync
    s4 = ProjectSpec(character_id="mascot_3d", avatar_style="stylized_3d")
    assert s4.avatar_style == "stylized_3d"
    assert s4.effective_lip_mode == "animated_talk"
    assert s4.lip_sync_required is False
    assert s4.fps == 30
    assert s4.frames == 120
    assert s4.uses_standard_template_anchor is False
    assert s4.resolved_adapter_frames == 100

    # Stylized 3D 5s -> 150 frames
    s5 = ProjectSpec(
        character_id="mascot_3d",
        avatar_style="stylized_3d",
        provider={"kind": "aliyun_dashscope", "video_model": "wan2.2-kf2v-flash"},
    )
    assert s5.fps == 30
    assert s5.frames == 150

    # Explicit closed_lips override flips lip_sync_required to True
    s_closed = ProjectSpec(character_id="mascot_3d", avatar_style="stylized_3d", lip_mode="closed_lips")
    assert s_closed.effective_lip_mode == "closed_lips"
    assert s_closed.lip_sync_required is True

    # Explicit fps=24 allowed in stylized_3d
    s24 = ProjectSpec(character_id="mascot_3d", avatar_style="stylized_3d", fps=24)
    assert s24.fps == 24
    assert s24.frames == 96

    # Arbitrary positive fps & unlimited frames (>5s / >300f) allowed in stylized_3d
    s60 = ProjectSpec(character_id="mascot_3d", avatar_style="stylized_3d", fps=60, frames=480)
    assert s60.fps == 60
    assert s60.frames == 480
    assert s60.resolved_adapter_frames == 200

    s_min = ProjectSpec(character_id="mascot_3d", avatar_style="stylized_3d", fps=48, frames=2)
    assert s_min.fps == 48
    assert s_min.frames == 2

    s_native = ProjectSpec(character_id="mascot_3d", avatar_style="stylized_3d", fps=None)
    assert s_native.fps is None
    assert s_native.frames is None

    # Only lower-bound checks remain (fps > 0, frames >= 2, adapter_frames >= 2)
    with pytest.raises(ValueError):
        ProjectSpec(character_id="mascot_3d", avatar_style="stylized_3d", fps=0)
    with pytest.raises(ValueError):
        ProjectSpec(character_id="mascot_3d", avatar_style="stylized_3d", fps=-24)
    with pytest.raises(ValueError):
        ProjectSpec(character_id="mascot_3d", avatar_style="stylized_3d", frames=1)
    with pytest.raises(ValueError):
        ProjectSpec(character_id="demo_real", adapter_frames=1)


def test_example_yaml_loads_cleanly() -> None:
    spec = load_spec(EXAMPLE_YAML)
    assert spec.avatar_style == "stylized_3d"
    assert spec.effective_lip_mode == "animated_talk"
    assert spec.lip_sync_required is False
    assert spec.fps == 30
    assert spec.frames == 120
    assert spec.framing == "full_body"
    assert spec.provider.kind == "aliyun_dashscope"
    assert spec.provider.image_model == "wan2.7-image-pro"
    assert spec.provider.video_model == "wan2.7-i2v"


def test_anchor_tier_a_safe_box_and_realistic_unchanged(tmp_path: Path) -> None:
    # Wide 3-head chibi-like subject (900x1200 in 1440x2560)
    wide_src = _make_synthetic_subject(tmp_path / "wide.png", width=1440, height=2560, subj_w=1050, subj_h=1500, bg=0)
    out_3d = tmp_path / "wide_3d.png"
    meta_3d = postprocess_hologram_anchor(wide_src, out_3d, framing="full_body", avatar_style="stylized_3d")
    assert meta_3d["applied"] is True
    assert meta_3d["avatar_style"] == "stylized_3d"
    assert meta_3d["final_subject_height_pct"] <= 76.5
    assert meta_3d["final_subject_width_pct"] <= 68.5
    assert meta_3d["final_side_margin_pct"] >= 15.5
    assert abs(meta_3d["final_bottom_margin_pct"] - 8.0) <= 0.6
    assert meta_3d["final_top_margin_pct"] >= 15.5
    assert meta_3d["corner_max_rgb"] == [0, 0, 0]

    # Tall subject constrained by height <= 76%
    tall_src = _make_synthetic_subject(tmp_path / "tall.png", width=1440, height=2560, subj_w=500, subj_h=2200, bg=0)
    meta_tall = postprocess_hologram_anchor(tall_src, tmp_path / "tall_3d.png", framing="full_body", avatar_style="stylized_3d")
    assert 75.0 <= meta_tall["final_subject_height_pct"] <= 76.5
    assert meta_tall["final_subject_width_pct"] <= 68.5
    assert abs(meta_tall["final_bottom_margin_pct"] - 8.0) <= 0.6

    # Realistic stays at ~92%
    meta_real = postprocess_hologram_anchor(tall_src, tmp_path / "tall_real.png", framing="full_body", avatar_style="realistic")
    assert meta_real["avatar_style"] == "realistic"
    assert 91.0 <= meta_real["final_subject_height_pct"] <= 93.0
    assert "final_subject_width_pct" in meta_real
    assert "final_side_margin_pct" in meta_real

    # Half body stylized_3d keeps width <= 72% and top >= 12%
    hb_src = _make_synthetic_subject(tmp_path / "hb.png", width=1440, height=2560, subj_w=1100, subj_h=2300, bg=0)
    meta_hb = postprocess_hologram_anchor(hb_src, tmp_path / "hb_3d.png", framing="half_body", avatar_style="stylized_3d")
    assert meta_hb["applied"] is True
    assert meta_hb["final_subject_width_pct"] <= 72.5
    assert meta_hb["final_top_margin_pct"] >= 11.5


def test_precheck_skips_cv_face_for_stylized_3d(tmp_path: Path) -> None:
    src = _make_synthetic_subject(tmp_path / "src.png", width=1080, height=1920, subj_w=600, subj_h=1200, bg=120)
    with mock.patch("avatar_pack.precheck.is_mediapipe_available", return_value=True), mock.patch(
        "avatar_pack.precheck.detect_faces", return_value=[]
    ) as mock_detect:
        rep_3d = precheck_source_photo(src, skip_cv=False, avatar_style="stylized_3d")
        assert rep_3d["status"] == "PASS"
        assert rep_3d["verdict"] == "pass_for_step0"
        assert rep_3d["avatar_style"] == "stylized_3d"
        mock_detect.assert_not_called()

        rep_photo = precheck_photo(src, skip_cv=False, avatar_style="stylized_3d")
        assert rep_photo["status"] == "PASS"
        mock_detect.assert_not_called()

        rep_anc = precheck_anchor(src, skip_cv=False, avatar_style="stylized_3d")
        assert rep_anc["status"] == "PASS"
        mock_detect.assert_not_called()


def test_anchor_prompt_plan_excludes_standard_template_for_stylized_3d() -> None:
    prompts = load_prompts()
    # 1-Ref without background
    plan_cn = build_anchor_prompt_plan(
        prompts,
        anchor_mode="generate",
        source_photo="/tmp/chibi.png",
        framing="full_body",
        background_preset="hologram_pure_black",
        use_standard_template=True,  # must be ignored for stylized_3d!
        provider_kind="aliyun_dashscope",
        avatar_style="stylized_3d",
    )
    assert plan_cn["avatar_style"] == "stylized_3d"
    assert plan_cn["reference_order"] == ["source_photo"]
    assert plan_cn["use_standard_template"] is False
    assert "standard_template" not in json.dumps(plan_cn["reference_images"])
    assert "3D" in plan_cn["positive_prompt"]
    assert "手环" in plan_cn["positive_prompt"]
    assert "72%–76%" in plan_cn["positive_prompt"]

    # 2-Ref with custom background (Google English)
    plan_en = build_anchor_prompt_plan(
        prompts,
        anchor_mode="generate",
        source_photo="/tmp/chibi.png",
        background_image="/tmp/bg.png",
        framing="full_body",
        use_standard_template=True,
        provider_kind="google_gemini",
        avatar_style="stylized_3d",
    )
    assert plan_en["reference_order"] == ["source_photo", "background_image"]
    assert "standard_template" not in plan_en["reference_order"]
    assert "NEVER remove wristbands or gloves" in plan_en["positive_prompt"]
    assert "Image 2" in plan_en["positive_prompt"]


def test_compile_video_prompt_split_and_char_limits() -> None:
    prompts = load_prompts()
    for state in STATE_ORDER:
        # Realistic unchanged (check closed-lip and bare wrists preserved on DashScope/compact)
        r_pos, r_neg = compile_video_prompt(prompts, state, provider_kind="aliyun_dashscope", background_preset="hologram_pure_black")
        assert "双唇轻抿闭合" in r_pos
        assert "open mouth" in r_neg

        for bg in (*BACKGROUND_PRESETS, "custom_background"):
            has_custom = bg == "custom_background"
            bg_arg = None if has_custom else bg
            pos_zh, neg_zh = compile_video_prompt(
                prompts,
                state,
                duration_s=4,
                provider_kind="aliyun_dashscope",
                background_preset=bg_arg,
                has_custom_background=has_custom,
                avatar_style="stylized_3d",
                lip_mode="auto",
            )
            assert len(pos_zh) <= 800, f"{state}/{bg} exceeded 800 chars: {len(pos_zh)}"
            assert "手腕裸露" not in pos_zh
            assert "无表无饰品" not in pos_zh
            if state in SILENT_STATES:
                assert "闭唇友善微笑" in pos_zh
                assert "open mouth," in neg_zh
            else:
                assert state in SPEAKING_STATES
                assert "0.40s至3.00s" in pos_zh
                assert "3.20s至3.40s" in pos_zh
                assert "open mouth," not in neg_zh
                assert "尾帧张嘴" in neg_zh

    # 5s timing check
    pos_5s, _ = compile_video_prompt(
        prompts, "welcome", duration_s=5, provider_kind="aliyun_dashscope", avatar_style="stylized_3d"
    )
    assert "0.40s至4.00s" in pos_5s
    assert "4.20s至4.40s" in pos_5s

    # Explicit closed_lips override on speaking state
    pos_cl, neg_cl = compile_video_prompt(
        prompts, "welcome", duration_s=4, provider_kind="aliyun_dashscope", avatar_style="stylized_3d", lip_mode="closed_lips"
    )
    assert "全程保持闭唇" in pos_cl
    assert "open mouth," in neg_cl

    # Google English
    pos_en, neg_en = compile_video_prompt(
        prompts, "explain", duration_s=4, provider_kind="google_gemini", avatar_style="stylized_3d", background_preset="hologram_pure_black"
    )
    assert "30fps" in pos_en
    assert "0.40s-3.00s" in pos_en
    assert "3.20s-3.40s" in pos_en
    assert "bare wrists" not in pos_en
    assert "open mouth," not in neg_en


def test_mouth_closure_gate_skips_stylized_3d(tmp_path: Path) -> None:
    dummy = tmp_path / "nonexistent.mp4"
    r1 = check_video_mouth_closure(dummy, avatar_style="stylized_3d", lip_mode="auto")
    assert r1["status"] == "SKIPPED"
    assert r1["reason"] == "stylized_3d_animated_talk"

    r2 = check_video_mouth_closure(dummy, avatar_style="stylized_3d", lip_mode="closed_lips")
    assert r2["status"] == "SKIPPED"
    assert r2["reason"] == "stylized_3d_non_human_face"

    r3 = check_video_mouth_closure(dummy, avatar_style="realistic", lip_mode="animated_talk")
    assert r3["status"] == "SKIPPED"
    assert r3["reason"] == "stylized_3d_animated_talk"


def test_pipeline_build_30fps_stylized_3d_and_manifest(tmp_path: Path) -> None:
    import_dir = tmp_path / "import"
    import_dir.mkdir()
    w, h, fps, n_frames = 128, 224, 30, 30
    anchor = np.zeros((h, w, 3), dtype=np.uint8)
    anchor[40:180, 30:98] = (200, 150, 100)
    anchor_path = import_dir / "anchor.png"
    cv2.imwrite(str(anchor_path), anchor)

    frames = []
    for i in range(n_frames):
        f = anchor.copy()
        if 5 <= i <= 20:
            cv2.circle(f, (64, 110), 8, (100, 220, 250), -1)
        frames.append(f)
    src_vid = import_dir / "base.mp4"
    write_frames(frames, src_vid, fps=fps, preset="veryfast", crf=18)
    for st in STATE_ORDER:
        shutil.copy2(src_vid, import_dir / f"{st}.mp4")

    spec = ProjectSpec(
        character_id="chibi_test",
        avatar_style="stylized_3d",
        width=w,
        height=h,
        frames=n_frames,
        output_root=tmp_path / "dist",
        provider={"kind": "local_import", "import_dir": import_dir, "anchor_image": anchor_path},
    )
    pipe = Pipeline(spec)
    res = pipe.stage_build(preset="veryfast")
    assert res["status"] == "PASS"
    assert res["fps"] == 30
    assert res["frames"] == n_frames
    assert res["adapter_skipped"] is True
    assert res["adapter_verify"] == "SKIPPED"

    manifest = json.loads((spec.pack_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["avatar_style"] == "stylized_3d"
    assert manifest["lip_mode"] == "animated_talk"
    assert manifest["lip_sync_required"] is False
    assert manifest["media_spec"]["fps"] == "30/1"
    assert manifest["adapter"] is None

    # Standalone verify_pack auto-reads fps=30 & avatar_style from manifest.json
    qa = verify_pack(spec.pack_dir, prefix="chibi_test")
    assert qa["status"] == "PASS"
    assert qa["splice"]["lossless_concat_ok"] is True
    assert qa["splice"]["frame_count"] == 12 * n_frames
    for st in STATE_ORDER:
        assert qa["states"][st]["keyframes"] == [0, n_frames - 1]
        assert qa["states"][st]["mouth_closure"]["status"] == "SKIPPED"
        assert qa["states"][st]["mouth_closure"]["reason"] == "stylized_3d_animated_talk"


def test_stylized_3d_60fps_480_frames_and_variable_length_verify(tmp_path: Path) -> None:
    # 1. Variable-length segment_frames helper check
    assert splice_boundaries_are_keyframes([0, 10, 25, 40], segment_frames=[10, 15, 15, 20]) is True
    assert splice_boundaries_are_keyframes([0, 10, 24, 40], segment_frames=[10, 15, 15, 20]) is False
    assert splice_boundaries_are_keyframes([0, 10, 25, 40], segment_frames=[]) is False

    # 2. 60fps / 8s (480 frames) stylized_3d master verify (symlinks across 9 states for speed)
    w, h = 128, 224
    anchor = np.zeros((h, w, 3), dtype=np.uint8)
    anchor[40:180, 30:98] = (200, 150, 100)

    pack_long = tmp_path / "long_60fps_v1"
    (pack_long / "anchors").mkdir(parents=True)
    (pack_long / "clips").mkdir(parents=True)
    anchor_long = pack_long / "anchors" / "common_anchor.png"
    cv2.imwrite(str(anchor_long), anchor)

    long_frames = [anchor.copy() for _ in range(480)]
    base_long = pack_long / "clips" / "_base_480.mp4"
    write_frames(long_frames, base_long, fps=60, preset="veryfast", crf=23)
    for st in STATE_ORDER:
        (pack_long / "clips" / f"m60_{st}.mp4").symlink_to(base_long)

    qa_long = verify_pack(
        pack_long,
        anchor_path=anchor_long,
        prefix="m60",
        frames=480,
        fps=60,
        width=w,
        height=h,
        avatar_style="stylized_3d",
        lip_mode="animated_talk",
    )
    assert qa_long["status"] == "PASS"
    assert qa_long["media_spec"]["fps"] == "60/1"
    assert qa_long["media_spec"]["frame_count"] == 480
    assert qa_long["splice"]["frame_count"] == 12 * 480
    assert qa_long["splice"]["lossless_concat_ok"] is True

    # 3. 9-state variable-length native 60fps stylized_3d pipeline build + verify
    var_counts = {
        "idle": 12,
        "welcome": 18,
        "thinking": 15,
        "explain_base": 24,
        "explain_left": 16,
        "explain_right": 20,
        "explain": 30,
        "happy": 22,
        "nod": 14,
    }
    import_dir = tmp_path / "import_var_3d"
    import_dir.mkdir()
    anchor_var = import_dir / "anchor.png"
    cv2.imwrite(str(anchor_var), anchor)
    for st, cnt in var_counts.items():
        seq = [anchor.copy() for _ in range(cnt)]
        if cnt > 4:
            cv2.circle(seq[cnt // 2], (64, 110), 6, (90, 210, 240), -1)
        write_frames(seq, import_dir / f"{st}.mp4", fps=60, preset="veryfast", crf=23)

    spec_var = ProjectSpec(
        character_id="var3d",
        avatar_style="stylized_3d",
        width=w,
        height=h,
        fps=None,
        frames=None,
        output_root=tmp_path / "dist_var",
        provider={"kind": "local_import", "import_dir": import_dir, "anchor_image": anchor_var},
    )
    res = Pipeline(spec_var).stage_build(preset="veryfast")
    assert res["status"] == "PASS"
    assert res["fps"] == 60
    assert res["frames"] is None
    assert res["adapter_skipped"] is True

    manifest = json.loads((spec_var.pack_dir / "manifest.json").read_text(encoding="utf-8"))
    by_state = {item["state_id"]: item for item in manifest["states"]}
    for st, cnt in var_counts.items():
        assert by_state[st]["nb_frames"] == cnt
        assert by_state[st]["frame_count"] == cnt
        assert by_state[st]["fps"] == "60/1"

    expected_total = sum(var_counts[s] for s in SPLICE_SEQUENCE)
    qa_var = verify_pack(spec_var.pack_dir, prefix="var3d")
    assert qa_var["status"] == "PASS"
    assert qa_var["media_spec"]["fps"] == "60/1"
    assert qa_var["media_spec"]["frame_count"] is None
    assert qa_var["media_spec"]["variable_length"] is True
    assert qa_var["splice"]["expected_frames"] == expected_total
    assert qa_var["splice"]["frame_count"] == expected_total
    assert qa_var["splice"]["lossless_concat_ok"] is True


def test_realistic_30fps_long_and_variable_length_adapter(tmp_path: Path) -> None:
    w, h = 128, 224
    anchor = np.zeros((h, w, 3), dtype=np.uint8)
    anchor[40:180, 30:98] = (170, 140, 120)

    # 1. 30fps / 8s (240 frames) realistic master -> 25fps adapter (200 frames)
    pack_long = tmp_path / "real_30fps_240_v1"
    (pack_long / "anchors").mkdir(parents=True)
    (pack_long / "clips").mkdir(parents=True)
    anchor_long = pack_long / "anchors" / "common_anchor.png"
    cv2.imwrite(str(anchor_long), anchor)

    base_240 = pack_long / "clips" / "_base_240.mp4"
    write_frames([anchor.copy() for _ in range(240)], base_240, fps=30, preset="veryfast", crf=18)
    for st in STATE_ORDER:
        (pack_long / "clips" / f"r30_{st}.mp4").symlink_to(base_240)

    qa_long = verify_pack(
        pack_long,
        anchor_path=anchor_long,
        prefix="r30",
        frames=240,
        fps=30,
        width=w,
        height=h,
        avatar_style="realistic",
    )
    assert qa_long["status"] == "PASS"

    adapter_dir = pack_long / "adapters" / "livetalking"
    am = export_adapter(
        pack_long,
        adapter_dir,
        avatar_id="r30",
        worker_model="musetalk",
        anchor_path=anchor_long,
        prefix="r30",
        preset="veryfast",
    )
    assert am["frame_count"] == 200
    assert am["states"]["idle"]["frame_count"] == 200

    av = verify_adapter(
        pack_long,
        avatar_id="r30",
        engine="musetalk",
        anchor_path=anchor_long,
        preset="veryfast",
    )
    assert av["status"] == "PASS"
    assert av["splice"]["expected_frames"] == 12 * 200
    assert av["splice"]["frame_count"] == 12 * 200
    assert av["splice"]["boundary_keyframes_ok"] is True

    # 2. Variable-length realistic 30fps -> per-state 25fps adapter via Pipeline
    var_master = {
        "idle": 30,          # -> 25
        "welcome": 60,       # -> 50
        "thinking": 36,      # -> 30
        "explain_base": 48,  # -> 40
        "explain_left": 24,  # -> 20
        "explain_right": 42, # -> 35
        "explain": 72,       # -> 60
        "happy": 30,         # -> 25
        "nod": 18,           # -> 15
    }
    var_adapter_expected = {
        st: compute_adapter_frames(cnt, master_fps=30, target_fps=25)
        for st, cnt in var_master.items()
    }
    import_dir = tmp_path / "import_var_real"
    import_dir.mkdir()
    anchor_var = import_dir / "anchor.png"
    cv2.imwrite(str(anchor_var), anchor)
    for st, cnt in var_master.items():
        write_frames([anchor.copy() for _ in range(cnt)], import_dir / f"{st}.mp4", fps=30, preset="veryfast", crf=18)

    spec_var = ProjectSpec(
        character_id="rvar",
        avatar_style="realistic",
        width=w,
        height=h,
        fps=None,
        frames=None,
        output_root=tmp_path / "dist_rvar",
        provider={"kind": "local_import", "import_dir": import_dir, "anchor_image": anchor_var},
    )
    res = Pipeline(spec_var).stage_build(preset="veryfast")
    assert res["status"] == "PASS"
    assert res["fps"] == 30
    assert res["adapter_skipped"] is False
    assert res["adapter_verify"] == "PASS"

    av_var = json.loads((spec_var.pack_dir / "qa" / "adapter_report.json").read_text(encoding="utf-8"))
    assert av_var["status"] == "PASS"
    assert av_var["media_spec"]["frame_count"] is None
    assert av_var["media_spec"]["variable_length"] is True
    for st, exp_n in var_adapter_expected.items():
        assert av_var["states"][st]["frame_count"] == exp_n
    expected_splice_total = sum(var_adapter_expected[s] for s in SPLICE_SEQUENCE)
    assert av_var["splice"]["expected_frames"] == expected_splice_total
    assert av_var["splice"]["frame_count"] == expected_splice_total
    assert av_var["splice"]["boundary_keyframes_ok"] is True

    # Verify fragment carries per-variant frame_count & duration_ms
    frag = json.loads(
        (spec_var.pack_dir / "adapters" / "livetalking" / "avatar_emotions.fragment.json").read_text(encoding="utf-8")
    )
    for emo in frag["profiles"]["rvar_v1"]["emotions"].values():
        for v in emo["variants"]:
            exp_n = var_adapter_expected[v["state"]]
            assert v["frame_count"] == exp_n
            assert v["duration_ms"] == exp_n * 1000 // 25

    # Standalone verify_adapter with no explicit frames also passes
    av_recheck = verify_adapter(spec_var.pack_dir, avatar_id="rvar", preset="veryfast")
    assert av_recheck["status"] == "PASS"


def test_variable_length_rebuild_ignores_stale_manifest(tmp_path: Path) -> None:
    w, h = 128, 224
    anchor = np.zeros((h, w, 3), dtype=np.uint8)
    anchor[40:180, 30:98] = (180, 150, 110)

    initial_counts = {
        "idle": 12,
        "welcome": 18,
        "thinking": 15,
        "explain_base": 20,
        "explain_left": 14,
        "explain_right": 16,
        "explain": 22,
        "happy": 18,
        "nod": 10,
    }
    import_dir = tmp_path / "import_rebuild"
    import_dir.mkdir()
    anchor_path = import_dir / "anchor.png"
    cv2.imwrite(str(anchor_path), anchor)
    for st, cnt in initial_counts.items():
        write_frames([anchor.copy() for _ in range(cnt)], import_dir / f"{st}.mp4", fps=30, preset="veryfast", crf=20)

    spec = ProjectSpec(
        character_id="rebvar",
        avatar_style="stylized_3d",
        width=w,
        height=h,
        fps=None,
        frames=None,
        output_root=tmp_path / "dist",
        provider={"kind": "local_import", "import_dir": import_dir, "anchor_image": anchor_path},
    )
    pipe = Pipeline(spec)
    res1 = pipe.stage_build(preset="veryfast")
    assert res1["status"] == "PASS"

    # Replace welcome in raw_dir with a different frame count (18 -> 34) and rebuild only welcome
    new_welcome = 34
    write_frames([anchor.copy() for _ in range(new_welcome)], pipe.raw_dir / "welcome.mp4", fps=30, preset="veryfast", crf=20)
    res2 = pipe.stage_rebuild(only_states=["welcome"], preset="veryfast")
    assert res2["status"] == "PASS"

    manifest = json.loads((spec.pack_dir / "manifest.json").read_text(encoding="utf-8"))
    by_state = {item["state_id"]: item for item in manifest["states"]}
    assert by_state["welcome"]["nb_frames"] == new_welcome
    assert by_state["welcome"]["frame_count"] == new_welcome
    assert by_state["idle"]["nb_frames"] == initial_counts["idle"]

    # Standalone verify_pack (default prefer_manifest_counts=True) passes against updated manifest
    qa = verify_pack(spec.pack_dir, prefix="rebvar")
    assert qa["status"] == "PASS"
    updated_counts = {**initial_counts, "welcome": new_welcome}
    assert qa["splice"]["expected_frames"] == sum(updated_counts[s] for s in SPLICE_SEQUENCE)

    # Re-running stage_build in place after changing nod length (10 -> 26) also passes
    write_frames([anchor.copy() for _ in range(26)], pipe.raw_dir / "nod.mp4", fps=30, preset="veryfast", crf=20)
    res3 = pipe.stage_build(preset="veryfast")
    assert res3["status"] == "PASS"
    manifest3 = json.loads((spec.pack_dir / "manifest.json").read_text(encoding="utf-8"))
    by_state3 = {item["state_id"]: item for item in manifest3["states"]}
    assert by_state3["nod"]["nb_frames"] == 26


def test_parse_fps_and_verify_pack_reject_invalid_fps(tmp_path: Path) -> None:
    assert parse_fps_value(float("nan")) is None
    assert parse_fps_value(float("inf")) is None
    assert parse_fps_value(float("-inf")) is None
    assert parse_fps_value("nan") is None
    assert parse_fps_value("inf") is None
    assert parse_fps_value("-inf") is None
    assert parse_fps_value(0) is None
    assert parse_fps_value(-24) is None
    assert parse_fps_value(True) is None

    w, h = 128, 224
    anchor = np.zeros((h, w, 3), dtype=np.uint8)
    pack_dir = tmp_path / "bad_fps_v1"
    (pack_dir / "anchors").mkdir(parents=True)
    (pack_dir / "clips").mkdir(parents=True)
    anchor_path = pack_dir / "anchors" / "common_anchor.png"
    cv2.imwrite(str(anchor_path), anchor)
    base = pack_dir / "clips" / "_base.mp4"
    write_frames([anchor.copy() for _ in range(10)], base, fps=24, preset="veryfast", crf=20)
    for st in STATE_ORDER:
        (pack_dir / "clips" / f"bf_{st}.mp4").symlink_to(base)

    for bad_fps in (0, -24, float("nan"), float("inf")):
        with pytest.raises(InputError, match="invalid fps"):
            verify_pack(pack_dir, anchor_path=anchor_path, prefix="bf", fps=bad_fps, width=w, height=h)

    runner = CliRunner()
    cli_res = runner.invoke(
        cli_main,
        ["verify", "--pack-dir", str(pack_dir), "--prefix", "bf", "--fps", "0", "--width", str(w), "--height", str(h)],
    )
    assert cli_res.exit_code != 0


def test_spec_rejects_boolean_for_fps_and_frames() -> None:
    for kwargs in (
        {"fps": True},
        {"fps": False},
        {"frames": True},
        {"frames": False},
        {"adapter_frames": True},
        {"adapter_frames": False},
    ):
        with pytest.raises(ValidationError):
            ProjectSpec(character_id="c1", **kwargs)


@pytest.mark.skipif(
    not (
        SAMPLE_3D_ANCHOR_RAW is not None
        and SAMPLE_3D_EXPLAIN_RAW is not None
        and SAMPLE_3D_ANCHOR_RAW.is_file()
        and SAMPLE_3D_EXPLAIN_RAW.is_file()
    ),
    reason="optional local stylized_3d real sample assets not configured via TALKALIVE_STYLIZED_3D_SAMPLE_DIR",
)
def test_real_stylized_3d_sample_offline_regression(tmp_path: Path) -> None:
    assert SAMPLE_3D_ANCHOR_RAW is not None and SAMPLE_3D_EXPLAIN_RAW is not None
    # 1. Anchor Tier A safe box
    anchor_out = tmp_path / "sample_3d_anchor_tier_a.png"
    meta = postprocess_hologram_anchor(
        SAMPLE_3D_ANCHOR_RAW,
        anchor_out,
        framing="full_body",
        background_preset="hologram_pure_black",
        avatar_style="stylized_3d",
    )
    assert meta["applied"] is True
    assert meta["avatar_style"] == "stylized_3d"
    assert meta["final_subject_height_pct"] <= 76.5
    assert meta["final_subject_width_pct"] <= 68.5
    assert meta["final_side_margin_pct"] >= 15.5
    assert abs(meta["final_bottom_margin_pct"] - 8.0) <= 0.6
    assert meta["corner_max_rgb"] == [0, 0, 0]

    # 2. 30fps zero-drop normalize + seamlock + background + tail + verify_pack
    pack_dir = tmp_path / "sample_3d_v1"
    (pack_dir / "anchors").mkdir(parents=True)
    (pack_dir / "clips").mkdir(parents=True)
    common_anchor = pack_dir / "anchors" / "common_anchor.png"
    shutil.copy2(anchor_out, common_anchor)

    norm = tmp_path / "explain_norm.mp4"
    normalize_video(SAMPLE_3D_EXPLAIN_RAW, norm, frames=120, fps=30, width=1080, height=1920, preset="veryfast")
    norm_info = video_info(norm)
    assert (norm_info.fps_num, norm_info.fps_den) == (30, 1)
    assert norm_info.nb_frames == 120

    # Use frame 0 of the raw 30fps clip as common_anchor so tail_convergence matches the clip's own framing.
    cap = cv2.VideoCapture(str(norm))
    ok, f0 = cap.read()
    cap.release()
    assert ok and f0 is not None
    cv2.imwrite(str(common_anchor), f0)

    locked = tmp_path / "explain_locked.mp4"
    seamlock_clip(norm, common_anchor, locked, blend_frames=3, fps=30, preset="veryfast")
    assert keyframe_indices(locked) == [0, 119]

    bg = check_video_background_stability(locked, background_preset="hologram_pure_black")
    assert bg["status"] == "PASS"

    tail = check_video_tail_convergence(locked)
    assert tail["status"] == "PASS"

    # Full 9-state 30fps verify_pack with symlinks to avoid duplicating 1080p clips
    for st in STATE_ORDER:
        (pack_dir / "clips" / f"sample3d_{st}.mp4").symlink_to(locked)
    qa = verify_pack(
        pack_dir,
        anchor_path=common_anchor,
        prefix="sample3d",
        frames=120,
        width=1080,
        height=1920,
        fps=30,
        avatar_style="stylized_3d",
        lip_mode="animated_talk",
    )
    assert qa["status"] == "PASS"
    assert qa["splice"]["lossless_concat_ok"] is True
    assert qa["splice"]["frame_count"] == 1440
    assert qa["states"]["explain"]["mouth_closure"]["status"] == "SKIPPED"
