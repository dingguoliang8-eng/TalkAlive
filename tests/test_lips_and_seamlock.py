from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
AVATAR_PACK_ROOT = REPO_ROOT / "skills" / "avatar-pack"
if str(AVATAR_PACK_ROOT) not in sys.path:
    sys.path.insert(0, str(AVATAR_PACK_ROOT))

import cv2
import numpy as np
import pytest

from avatar_pack.adapter import DEFAULT_ENDPOINT_BLEND
from avatar_pack.anchor import align_anchor_to_video_domain
from avatar_pack.media import (
    check_video_mouth_closure,
    check_video_tail_convergence,
    write_frames,
)
from avatar_pack.prompts import compile_video_prompt, load_prompts
from avatar_pack.seamlock import DEFAULT_BLEND_FRAMES, seamlock_frames
from avatar_pack.spec import STATE_ORDER


# ---------------------------------------------------------------------------
# 1. DashScope 9-state lip-lock prompt front-loading & early settle (3.20s)
# ---------------------------------------------------------------------------


def test_dashscope_9states_lip_lock_frontloaded_and_early_settle():
    prompts = load_prompts()
    required_neg_tokens = [
        "open mouth",
        "parted lips",
        "talking",
        "speaking",
        "lip movement",
        "jaw movement",
        "teeth",
        "yawning",
        "shouting",
        "张嘴",
        "说话",
        "讲话",
        "开口",
        "露齿",
        "露牙",
        "大笑",
        "动嘴",
        "背景闪变",
    ]
    forbidden_positive_triggers = (
        "talking",
        "speaking",
        "teeth",
        "open mouth",
        "jaw movement",
        "说话",
        "讲话",
        "张嘴",
        "开口",
        "露齿",
        "露牙",
        "大笑",
        "conversational",
        "presenting",
        "emphasizing",
    )

    for state in STATE_ORDER:
        vp = prompts["states"][state]["video_prompt_5seg"]
        assert vp.get("dashscope_core_action"), f"state={state} missing dashscope_core_action"

        pos4, neg4 = compile_video_prompt(
            prompts,
            state,
            duration_s=4,
            resolution="1080x1920",
            provider_kind="aliyun_dashscope",
        )
        assert pos4.startswith("固定机位竖屏1080x1920"), f"state={state} must use Chinese positive template"
        assert "双唇轻抿闭合" in pos4
        assert "柔和回到初始站姿，与尾帧自然衔接" in pos4
        assert "3.40s" not in pos4
        assert len(pos4) <= 550, f"state={state} no-bg prompt too long: {len(pos4)}"
        for bad in forbidden_positive_triggers:
            assert bad not in pos4.lower(), f"state={state} contains anti-trigger {bad!r} in positive prompt: {pos4}"

        for bg in ("hologram_pure_black", "hologram_dark", "studio_white", "studio_light"):
            pos4_bg, neg4_bg = compile_video_prompt(
                prompts,
                state,
                duration_s=4,
                resolution="1080x1920",
                provider_kind="aliyun_dashscope",
                background_preset=bg,
            )
            assert len(pos4_bg) <= 800, f"state={state} bg={bg} exceeds 800 chars: {len(pos4_bg)}"
            if bg == "hologram_pure_black":
                assert "#000000" in pos4_bg
            for bad in forbidden_positive_triggers:
                assert bad not in pos4_bg.lower(), f"state={state} bg={bg} contains anti-trigger {bad!r}"
            for tok in required_neg_tokens:
                assert tok in neg4_bg.lower(), f"state={state} negative_prompt missing {tok!r}"

        pos5, _ = compile_video_prompt(
            prompts,
            state,
            duration_s=5,
            resolution="720x1280",
            provider_kind="aliyun_dashscope",
        )
        assert "柔和回到初始站姿，与尾帧自然衔接" in pos5
        assert "4.40s" not in pos5
        assert len(pos5) <= 800

    nod_pos, _ = compile_video_prompt(prompts, "nod", provider_kind="aliyun_dashscope")
    assert "点头" in nod_pos and "眼神始终平视直视镜头" in nod_pos
    happy_pos, happy_neg = compile_video_prompt(prompts, "happy", provider_kind="aliyun_dashscope")
    assert "眼神明亮愉悦" in happy_pos and "双眼清醒睁开" in happy_pos and "双唇始终紧闭" in happy_pos
    assert "弯笑" not in happy_pos and "浅笑" not in happy_pos
    assert "闭眼" in happy_neg and "眯眼" in happy_neg and "sleepy eyes" in happy_neg.lower()


def test_plan_b_2ref_strict_role_isolation_prompt():
    from avatar_pack.scenes import render_scene_anchor_prompt

    for framing in ("full_body", "half_body"):
        for pose in ("natural_hands", "folded_hands"):
            for bg in ("hologram_pure_black", "hologram_dark", "studio_white", "studio_light"):
                rendered = render_scene_anchor_prompt(
                    "showroom_presenter",
                    framing=framing,
                    pose=pose,
                    use_3ref=False,
                    background=bg,
                )
                pos = rendered["positive_prompt"]
                neg = rendered["negative_prompt"]
                assert "【图1】" in pos and "绝对禁止套用图2的任何衣物" in pos
                assert "【图2】仅作为暗棚/影棚布光风格" in pos
                assert "5600K" in pos and "3:1" in pos and "立体侧光" in pos
                assert "换衣服" in neg and "换裤子" in neg and "换鞋子" in neg and "套用图2衣物" in neg


# ---------------------------------------------------------------------------
# 2. Seamlock ghosting suppression, pure-black protection & video-domain align
# ---------------------------------------------------------------------------


def test_seamlock_narrow_window_prevents_tail_ghosting_and_protects_pure_black():
    assert DEFAULT_BLEND_FRAMES == 3
    assert DEFAULT_ENDPOINT_BLEND == 3

    h, w = 240, 160
    anchor = np.zeros((h, w, 3), dtype=np.uint8)
    anchor[60:200, 50:110] = (150, 148, 146)

    frames: list[np.ndarray] = []
    for i in range(48):
        f = np.zeros((h, w, 3), dtype=np.uint8)
        # Simulate shifted torso on f38..f44 (not yet returned to anchor) and -4 luma video domain
        shift = 12 if 38 <= i <= 44 else 0
        f[60:200, 50 + shift : 110 + shift] = (146, 144, 142)
        frames.append(f)

    locked = seamlock_frames(frames, anchor)
    assert np.array_equal(locked[0], anchor)
    assert np.array_equal(locked[-1], anchor)

    # Pure-black corner/background pixels must remain strictly #000000 (zero lift)
    for idx in (0, 1, 2, 5, 42, 45, 46, 47):
        assert int(locked[idx][:20, :20].max()) == 0
        assert int(locked[idx][-20:, -20:].max()) == 0

    # Shifted frame at idx=40 (8 frames from tail) must NOT have double-contour ghosting at x=50..60
    ghost_strip = locked[40][60:200, 50:60]
    assert int(ghost_strip.max()) == 0, "tail frame 8 frames before end must not ghost anchor pixels"


def test_align_anchor_to_video_domain_matches_foreground_and_keeps_black_zero(tmp_path: Path):
    h, w = 240, 160
    anchor = np.zeros((h, w, 3), dtype=np.uint8)
    anchor[50:200, 45:115] = (150, 148, 146)
    anchor_path = tmp_path / "common_anchor.png"
    cv2.imwrite(str(anchor_path), anchor)

    # Create a video whose foreground is systematically -4 luma darker than raw anchor.png
    vid_frame = np.zeros((h, w, 3), dtype=np.uint8)
    vid_frame[50:200, 45:115] = (146, 144, 142)
    clip_path = tmp_path / "idle.mp4"
    write_frames([vid_frame.copy() for _ in range(8)], clip_path, fps=24, preset="ultrafast")

    res = align_anchor_to_video_domain(anchor_path, [clip_path])
    assert res["applied"] is True
    assert res["has_black_bg"] is True

    aligned = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    assert aligned is not None
    # Background stays strictly #000000
    assert int(aligned[:30, :30].max()) == 0
    # Foreground moves close to video domain (~146, 144, 142)
    fg_mean = aligned[60:190, 55:105].mean(axis=(0, 1))
    assert abs(float(fg_mean[0]) - 146.0) <= 1.5
    assert abs(float(fg_mean[1]) - 144.0) <= 1.5
    assert abs(float(fg_mean[2]) - 142.0) <= 1.5


# ---------------------------------------------------------------------------
# 3. Deterministic mouth_closure & tail_convergence QA gates
# ---------------------------------------------------------------------------


def test_mouth_closure_and_tail_convergence_skip_gracefully_on_synthetic_and_nonface():
    blank = [np.full((180, 120, 3), 120, dtype=np.uint8) for _ in range(12)]
    res = check_video_mouth_closure("synthetic.mp4", frames=blank)
    assert res["status"] == "SKIPPED"
    assert res["reason"] == "no_face_detected"

    # Tail convergence warns when f[-4] has large foreground shift vs f[0]
    shifted = [np.zeros((180, 120, 3), dtype=np.uint8) for _ in range(16)]
    for i in range(16):
        off = 25 if i in (12, 13) else 0
        shifted[i][40:140, 30 + off : 80 + off] = 180
    tc = check_video_tail_convergence("shifted.mp4", frames=shifted)
    assert tc["status"] == "WARN"
    assert tc["tail_f_minus_4_fg_mad"] > 10.0


def test_mouth_closure_zero_false_positives_on_builtin_demo_avatars():
    demo_dirs = [
        (REPO_ROOT / "assets" / "demo-avatar", "demo_"),
        (REPO_ROOT / "assets" / "demo-avatar-male", "demo_male_"),
    ]
    checked = 0
    for demo_dir, prefix in demo_dirs:
        if not demo_dir.is_dir():
            continue
        for state in STATE_ORDER:
            clip = demo_dir / f"{prefix}{state}.mp4"
            if not clip.is_file():
                continue
            res = check_video_mouth_closure(clip)
            checked += 1
            assert "max_bright_teeth_ratio" in res and "p90_bright_teeth_ratio" in res
            assert res["status"] != "FAIL", f"False positive FAIL on built-in demo {clip.name}: {res}"
    assert checked == 18
