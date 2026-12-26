from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
AVATAR_PACK_ROOT = REPO_ROOT / "skills" / "avatar-pack"
if str(AVATAR_PACK_ROOT) not in sys.path:
    sys.path.insert(0, str(AVATAR_PACK_ROOT))

import cv2
import numpy as np
import pytest

from avatar_pack.errors import InputError
from avatar_pack.manifest import verify_sha256sums, write_sha256sums
from avatar_pack.media import (
    check_animated_talk_mouth_window,
    check_video_black_frames,
    check_video_boundary_speed,
    check_video_loop_and_freeze,
    normalize_video,
    resolve_auto_edge_trim,
    video_info,
    write_frames,
)
from avatar_pack.prompts import compile_video_prompt, load_prompts
from avatar_pack.scenes import load_scene_preset
from avatar_pack.seamlock import DEFAULT_BLEND_FRAMES, seamlock_frames
from avatar_pack.verify import verify_pack


# ---------------------------------------------------------------------------
# P0.1: Per-pixel motion-gated seamlock
# ---------------------------------------------------------------------------


def test_seamlock_pixel_motion_gate_prevents_double_arm_ghost_on_bright_bg():
    """On a non-black studio background where large static area keeps global MAD low,
    per-pixel motion gating must prevent an unreturned arm from creating double-arm ghosting
    while still smoothly blending static pixels and anchoring frame 0 / frame -1.
    """
    assert DEFAULT_BLEND_FRAMES == 3
    h, w = 240, 180
    bg_color = (225, 225, 225)
    body_color = (50, 70, 90)
    arm_color = (40, 50, 60)

    anchor = np.full((h, w, 3), bg_color, dtype=np.uint8)
    # Torso stays identical everywhere
    anchor[60:220, 65:115] = body_color
    # Anchor arm resting down at left side of torso (x=45..62, y=120..200)
    anchor[120:200, 45:62] = arm_color

    frames: list[np.ndarray] = []
    for i in range(40):
        f = np.full((h, w, 3), bg_color, dtype=np.uint8)
        f[60:220, 65:115] = body_color
        # Slight global brightness offset so we also verify static bg blending
        f = np.clip(f.astype(np.int16) - 2, 0, 255).astype(np.uint8)
        if i >= 32:
            # Arm is still raised out to the side (x=15..38, y=80..102) near the tail
            # Large static bright background keeps whole-frame MAD < 10!
            f[80:102, 15:38] = arm_color
        else:
            f[120:200, 45:62] = arm_color
        frames.append(f)

    # Global MAD on frame -2 is well below 10.0 because most pixels are static bright bg.
    global_mad = float(np.abs(frames[-2].astype(np.float32) - anchor.astype(np.float32)).mean())
    assert global_mad < 10.0, f"test setup expected low global MAD (<10), got {global_mad}"

    locked = seamlock_frames(frames, anchor, blend_frames=5)
    assert np.array_equal(locked[0], anchor)
    assert np.array_equal(locked[-1], anchor)

    # At tail frame -2 (base_alpha=0.85 with cosine_weights(5)), anchor's lowered arm spot
    # (x=45..62, y=120..200) MUST remain bright background (NO ghost of anchor arm),
    # and the frame's raised arm spot (x=15..38, y=80..102) MUST remain solid dark arm
    # (NO faded/ghosted background bled onto it).
    ghost_anchor_arm_region = locked[-2][130:190, 48:59]
    assert float(ghost_anchor_arm_region.mean()) > 210.0, (
        f"double-arm ghosting leaked anchor arm into background: mean={ghost_anchor_arm_region.mean():.2f}"
    )
    raised_arm_region = locked[-2][83:99, 18:35]
    assert float(raised_arm_region.mean()) < 60.0, (
        f"raised arm faded/ghosted by background blend: mean={raised_arm_region.mean():.2f}"
    )

    # Static background far from moving arm should smoothly blend toward anchor color
    static_bg_pixel = locked[-2][20:40, 140:160].mean()
    assert static_bg_pixel >= 224.0


def test_seamlock_pixel_motion_gate_preserves_pure_black_protection():
    h, w = 240, 160
    anchor = np.zeros((h, w, 3), dtype=np.uint8)
    anchor[60:200, 50:110] = (150, 148, 146)
    anchor[120:190, 32:48] = (120, 120, 120)

    frames: list[np.ndarray] = []
    for i in range(40):
        f = np.zeros((h, w, 3), dtype=np.uint8)
        f[60:200, 50:110] = (145, 143, 141)
        if i >= 34:
            f[75:95, 10:42] = (120, 120, 120)
        else:
            f[120:190, 32:48] = (120, 120, 120)
        frames.append(f)

    locked = seamlock_frames(frames, anchor, blend_frames=5)
    assert np.array_equal(locked[0], anchor)
    assert np.array_equal(locked[-1], anchor)
    for idx in range(len(locked)):
        assert int(locked[idx][:20, :20].max()) == 0
        assert int(locked[idx][-20:, -20:].max()) == 0
    # Unreturned arm region at anchor rest spot must stay pure black #000000 (zero ghost)
    assert int(locked[-2][130:180, 35:45].max()) == 0


# ---------------------------------------------------------------------------
# P0.2: wan2.7-i2v safe [3:-1] edge-frame brightness-jump trim
# ---------------------------------------------------------------------------


def test_resolve_auto_edge_trim_for_wan27_and_overrides():
    # Enabled automatically for wan2.7-i2v when nb_frames >= 24
    assert resolve_auto_edge_trim(96, video_model="wan2.7-i2v") == (3, 95)
    assert resolve_auto_edge_trim(24, video_model="wan2.7-i2v") == (3, 23)
    # Skipped for short clips (< 24 frames)
    assert resolve_auto_edge_trim(23, video_model="wan2.7-i2v") == (0, 0)
    assert resolve_auto_edge_trim(12, video_model="wan2.7-i2v") == (0, 0)
    # Skipped for other video models
    assert resolve_auto_edge_trim(96, video_model="wan3.0-video-prime") == (0, 0)
    assert resolve_auto_edge_trim(96, video_model="omni-1.2-flash") == (0, 0)
    # Explicit disable switch
    assert resolve_auto_edge_trim(96, video_model="wan2.7-i2v", auto_edge_trim=False) == (0, 0)
    # Explicit trim override (including negative relative end)
    assert resolve_auto_edge_trim(96, video_model="wan2.7-i2v", trim_start=1, trim_end=-2) == (1, 94)
    assert resolve_auto_edge_trim(96, video_model="wan2.7-i2v", trim_start=0, trim_end=0) == (0, 0)


def test_normalize_video_supports_negative_trim_end_safely(tmp_path: Path):
    src = tmp_path / "wan27_raw.mp4"
    out = tmp_path / "trimmed.mp4"
    frames: list[np.ndarray] = []
    for i in range(30):
        # Bright jump on f0..f2 and last frame (f29), steady 100 in [3:-1]
        val = 180 if (i < 3 or i == 29) else 100
        frames.append(np.full((160, 120, 3), val, dtype=np.uint8))
    write_frames(frames, src, fps=24, preset="ultrafast")

    normalize_video(src, out, width=120, height=160, trim_start=3, trim_end=-1, preset="ultrafast")
    info = video_info(out)
    assert info.nb_frames == 26  # 30 - 3 - 1

    cap = cv2.VideoCapture(str(out))
    ok0, f0 = cap.read()
    cap.release()
    assert ok0 and f0 is not None
    assert abs(float(f0.mean()) - 100.0) < 5.0


# ---------------------------------------------------------------------------
# P0.3: 4 new deterministic / warning QA gates
# ---------------------------------------------------------------------------


def test_black_frame_gate_catches_dead_frame_without_flagging_pure_black_bg_portrait():
    # Pure-black backdrop portrait: 75% pure black pixels, bright subject in center -> MUST PASS
    portrait_frames = []
    for _ in range(16):
        f = np.zeros((200, 160, 3), dtype=np.uint8)
        f[50:170, 55:105] = (140, 160, 190)
        portrait_frames.append(f)
    res_ok = check_video_black_frames("portrait.mp4", frames=portrait_frames)
    assert res_ok["status"] == "PASS"
    assert res_ok["has_black_bg"] is True
    assert res_ok["black_frame_count"] == 0

    # Dead pure-black frame inserted in the middle -> MUST FAIL
    with_dead = [f.copy() for f in portrait_frames]
    with_dead[7][:] = 0
    res_fail = check_video_black_frames("dead.mp4", frames=with_dead)
    assert res_fail["status"] == "FAIL"
    assert 7 in res_fail["black_frame_indices"]

    # Brief dark flash (dimmed foreground, not pure dead zero) -> WARN (not FAIL)
    with_dim = [f.copy() for f in portrait_frames]
    with_dim[8] = (with_dim[8].astype(np.float32) * 0.25).astype(np.uint8)
    res_warn = check_video_black_frames("dim.mp4", frames=with_dim)
    assert res_warn["status"] == "WARN"
    assert 8 in res_warn["dark_flash_indices"]


def test_boundary_speed_gate_warns_on_whip_head_or_tail():
    calm = []
    for i in range(20):
        f = np.full((160, 120, 3), 120, dtype=np.uint8)
        f[40:120, 30 + (i % 2) : 90 + (i % 2)] = 160
        calm.append(f)
    res_calm = check_video_boundary_speed("calm.mp4", frames=calm)
    assert res_calm["status"] == "PASS"
    assert "head_max_spd" in res_calm and "tail_max_spd" in res_calm

    whip = [f.copy() for f in calm]
    # Sudden huge jump between frame 0 and frame 1
    whip[0][:] = 240
    res_whip = check_video_boundary_speed("whip.mp4", frames=whip)
    assert res_whip["status"] == "WARN"
    assert res_whip["head_max_spd"] > res_calm["head_max_spd"]


def test_loop_and_freeze_gate_catches_ping_pong_and_frozen_clips():
    # Genuine ping-pong reverse playback clip with real motion -> WARN
    half = []
    for i in range(12):
        f = np.full((160, 120, 3), 100, dtype=np.uint8)
        x = 20 + i * 5
        f[40:130, x : x + 30] = 220
        half.append(f)
    ping_pong = half + [f.copy() for f in reversed(half)]
    res_pp = check_video_loop_and_freeze("pingpong.mp4", frames=ping_pong)
    assert res_pp["status"] == "WARN"
    assert res_pp["is_ping_pong_suspect"] is True
    assert res_pp["rev_sym_mad"] < 0.5

    # Natural asymmetric idle->idle round trip (different outbound vs return path) -> PASS
    natural = []
    for i in range(24):
        f = np.full((160, 120, 3), 100, dtype=np.uint8)
        t = i / 23.0
        # Outbound moves box horizontally; return moves vertically -> asymmetric
        if i <= 11:
            x = int(20 + 50 * (i / 11.0))
            y = 40
        else:
            x = int(70 - 50 * ((i - 11) / 12.0))
            y = int(40 + 25 * np.sin(np.pi * (i - 11) / 12.0))
        f[y : y + 50, x : x + 30] = 220
        natural.append(f)
    res_nat = check_video_loop_and_freeze("natural.mp4", frames=natural)
    assert res_nat["status"] == "PASS"
    assert res_nat["is_ping_pong_suspect"] is False

    # Mostly frozen clip (non-idle) -> WARN
    frozen = [half[0].copy() for _ in range(20)]
    frozen[10] = half[6].copy()
    res_frz = check_video_loop_and_freeze("frozen.mp4", frames=frozen, state="explain")
    assert res_frz["status"] == "WARN"
    assert res_frz["is_frozen_suspect"] is True
    assert res_frz["frozen_ratio"] > 0.8


def test_animated_talk_mouth_window_skips_closed_lips_and_no_face_and_detects_active_window():
    blank = [np.full((180, 140, 3), 120, dtype=np.uint8) for _ in range(16)]
    # closed_lips mode -> SKIPPED
    r_closed = check_animated_talk_mouth_window(
        "clip.mp4", frames=blank, avatar_style="realistic", lip_mode="closed_lips", state="explain"
    )
    assert r_closed["status"] == "SKIPPED"
    assert r_closed["reason"] == "closed_lips_mode"

    # silent state in stylized_3d -> SKIPPED
    r_idle = check_animated_talk_mouth_window(
        "clip.mp4", frames=blank, avatar_style="stylized_3d", lip_mode="animated_talk", state="idle"
    )
    assert r_idle["status"] == "SKIPPED"
    assert r_idle["reason"] == "silent_state"

    # animated_talk without detectable face -> SKIPPED
    r_noface = check_animated_talk_mouth_window(
        "clip.mp4", frames=blank, avatar_style="stylized_3d", lip_mode="animated_talk", state="explain"
    )
    assert r_noface["status"] == "SKIPPED"
    assert r_noface["reason"] == "no_face_detected"

    # animated_talk with explicit mouth_roi: mouth talks on frames 4..12, then closed-lip still on 13..29 -> WARN
    talking_frames = []
    for i in range(30):
        f = np.full((200, 160, 3), 180, dtype=np.uint8)
        if 4 <= i <= 12:
            # Oscillating dark mouth opening inside ROI (60, 110, 100, 140)
            gap = 12 if i % 2 == 0 else 4
            f[120 - gap // 2 : 120 + gap // 2, 70:90] = 30
        talking_frames.append(f)
    r_talk = check_animated_talk_mouth_window(
        "talk.mp4",
        frames=talking_frames,
        avatar_style="stylized_3d",
        lip_mode="animated_talk",
        state="explain",
        mouth_roi=(60, 110, 100, 140),
    )
    assert r_talk["status"] == "WARN"
    assert r_talk["active_start"] == 4
    assert r_talk["active_end"] == 12
    assert r_talk["trailing_still_frames"] == 17


def test_verify_pack_records_new_qa_metrics_in_report(tmp_path: Path):
    pack = tmp_path / "pack"
    (pack / "anchors").mkdir(parents=True)
    (pack / "clips").mkdir(parents=True)
    anchor = np.full((192, 128, 3), 140, dtype=np.uint8)
    cv2.imwrite(str(pack / "anchors" / "common_anchor.png"), anchor)
    frames = [anchor.copy() for _ in range(12)]
    for st in ("idle", "welcome"):
        write_frames(frames, pack / "clips" / f"{st}.mp4", fps=24, preset="veryfast")
    report = verify_pack(
        pack,
        width=128,
        height=192,
        fps=24,
        frames=12,
        states_order=["idle", "welcome"],
        splice_sequence=["idle", "welcome", "idle"],
        make_demo=False,
    )
    assert report["status"] == "PASS"
    assert report["schema_version"] == "3.0"
    for st in ("idle", "welcome"):
        st_rep = report["states"][st]
        assert "black_frames" in st_rep
        assert "boundary_speed" in st_rep
        assert "loop_and_freeze" in st_rep
        assert "animated_talk_window" in st_rep
    qa_on_disk = json.loads((pack / "qa" / "qa_report.json").read_text(encoding="utf-8"))
    assert "black_frames" in qa_on_disk["states"]["idle"]
    assert "warned_states" in qa_on_disk


# ---------------------------------------------------------------------------
# P0.4: Unified SHA256SUMS generator & verifier (mandatory manifest.json)
# ---------------------------------------------------------------------------


def test_sha256sums_requires_manifest_and_detects_tampering(tmp_path: Path):
    pack = tmp_path / "avatar_pkg"
    (pack / "showcase").mkdir(parents=True)
    (pack / "clip_idle.mp4").write_bytes(b"video-idle-bytes")
    (pack / "showcase" / "zh_welcome.mp4").write_bytes(b"video-showcase-bytes")

    # Missing manifest.json must raise InputError when include_manifest=True
    with pytest.raises(InputError):
        write_sha256sums(pack)

    (pack / "manifest.json").write_text('{"ok": true}\n', encoding="utf-8")
    # Even when caller passes explicit filenames forgetting manifest.json, helper includes it
    sums_path = write_sha256sums(pack, filenames=["clip_idle.mp4"])
    text = sums_path.read_text(encoding="utf-8")
    assert "manifest.json" in text
    assert "clip_idle.mp4" in text

    ver = verify_sha256sums(pack)
    assert ver["status"] == "PASS"
    assert ver["ok"] is True
    assert ver["manifest_included"] is True

    # Recursive write picks up showcase/*.mp4 + manifest.json
    sums_rec = write_sha256sums(pack, recursive=True)
    rec_text = sums_rec.read_text(encoding="utf-8")
    assert "showcase/zh_welcome.mp4" in rec_text
    assert verify_sha256sums(pack)["status"] == "PASS"

    # Removing manifest.json line from SHA256SUMS must FAIL verification
    filtered = "\n".join(line for line in rec_text.splitlines() if not line.endswith("  manifest.json")) + "\n"
    sums_rec.write_text(filtered, encoding="utf-8")
    ver_missing_manifest = verify_sha256sums(pack)
    assert ver_missing_manifest["status"] == "FAIL"
    assert ver_missing_manifest["manifest_included"] is False

    # Tampered file digest must FAIL verification
    write_sha256sums(pack, recursive=True)
    (pack / "clip_idle.mp4").write_bytes(b"TAMPERED")
    ver_tampered = verify_sha256sums(pack)
    assert ver_tampered["status"] == "FAIL"
    assert "clip_idle.mp4" in ver_tampered["mismatched_files"]


# ---------------------------------------------------------------------------
# P1: Prompts & SKILL.md guardrails
# ---------------------------------------------------------------------------


def test_prompts_wrist_spin_and_3d_mouth_restraint_and_skill_rules():
    prompts = load_prompts()
    for state in ("explain", "explain_base"):
        pos_en, neg_en = compile_video_prompt(prompts, state, provider_kind="google_gflow")
        combined_en = f"{pos_en}\n{neg_en}".lower()
        assert "wrist spinning" in combined_en and "palm-flipping" in combined_en
        pos_zh, neg_zh = compile_video_prompt(prompts, state, provider_kind="aliyun_dashscope")
        assert "禁止转手腕" not in pos_zh
        assert "转手腕" in neg_zh
        assert "面部下半区保持静止" not in pos_zh
        assert "眼镜" not in pos_zh
    idle_zh, idle_neg_zh = compile_video_prompt(prompts, "idle", provider_kind="aliyun_dashscope")
    assert "呼吸" in idle_zh and "目光平和直视镜头" in idle_zh and "双眼清醒睁开" in idle_zh
    assert "闭眼" in idle_neg_zh and "困倦眼" in idle_neg_zh and "closed eyes" in idle_neg_zh.lower()
    assert "约2秒" not in idle_zh and "快速轻眨眼一次" not in idle_zh and "3.40s" not in idle_zh
    assert "完全静止保持" not in idle_zh

    showroom = load_scene_preset("showroom_presenter")
    assert "转手腕" in showroom["negative_prompt"]

    livestream = load_scene_preset("livestream_host")
    assert "转手腕" in livestream["negative_prompt"]
    ls_states = {s["id"]: s for s in livestream["states"]}
    assert "wrist spinning" in ls_states["pitch_a"]["video_prompt_5seg"]["core_action"].lower()
    assert "转手腕" in ls_states["pitch_a"]["video_prompt_5seg"]["dashscope_core_action"]

    # stylized_3d animated_talk mouth restraint
    pos_3d_en, neg_3d_en = compile_video_prompt(
        prompts, "explain", provider_kind="google_gflow", avatar_style="stylized_3d", lip_mode="animated_talk"
    )
    assert "o-mouth" in f"{pos_3d_en}\n{neg_3d_en}".lower()
    assert "hold completely still" not in pos_3d_en.lower()

    # google_gflow battle-tested prompt invariants (subject-less, steady welcome, micro-nod, screen-side arms, standing/seated safe)
    for st in ("idle", "welcome", "nod", "explain_left", "explain_right"):
        p_g, _ = compile_video_prompt(prompts, st, provider_kind="google_gflow")
        assert "The subject" not in p_g
        assert "Stays wide awake" in p_g
        assert "stays down" not in p_g.lower()
        assert len(p_g) <= 800
    p_welcome, neg_welcome = compile_video_prompt(prompts, "welcome", provider_kind="google_gflow")
    assert "zero nodding and zero bowing" in p_welcome.lower()
    assert "head nod" not in p_welcome.lower() and "character's right hand" not in p_welcome.lower()
    assert "arm on the left side of the image" in p_welcome.lower()
    assert "no talking" not in neg_welcome.lower()
    p_nod, _ = compile_video_prompt(prompts, "nod", provider_kind="google_gflow")
    assert "zero smile" in p_nod.lower() and "1 centimeter" in p_nod.lower() and "no downward head tilt" in p_nod.lower()
    assert "starting position" in p_nod.lower()
    p_left, neg_left = compile_video_prompt(prompts, "explain_left", provider_kind="google_gflow")
    p_right, neg_right = compile_video_prompt(prompts, "explain_right", provider_kind="google_gflow")
    assert "arm on the left side of the image" in p_left.lower() and "without turning the head" in p_left.lower()
    assert "arm on the right side of the image" in p_right.lower() and "without turning the head" in p_right.lower()
    assert "starting position" in p_left.lower() and "starting position" in p_right.lower()
    assert "|yaw|" not in neg_left.lower() and "|yaw|" not in neg_right.lower()
    assert "no wrist spinning" not in neg_en.lower()

    # aliyun_dashscope parity for steady welcome, screen-side arms, upright micro-nod & clean deduped neg
    p_welcome_zh, neg_welcome_zh = compile_video_prompt(prompts, "welcome", provider_kind="aliyun_dashscope")
    assert "不点头不鞠躬" in p_welcome_zh and "画面左侧手臂" in p_welcome_zh and "人物右手" not in p_welcome_zh
    p_left_zh, neg_left_zh = compile_video_prompt(prompts, "explain_left", provider_kind="aliyun_dashscope")
    p_right_zh, neg_right_zh = compile_video_prompt(prompts, "explain_right", provider_kind="aliyun_dashscope")
    assert "画面左侧手臂" in p_left_zh and "人物自身右臂" not in p_left_zh
    assert "画面右侧手臂" in p_right_zh and "人物自身左臂" not in p_right_zh
    assert "|yaw|" not in neg_left_zh.lower() and "|yaw|" not in neg_right_zh.lower()
    assert neg_welcome_zh.lower().count("open mouth") == 1
    p_nod_zh, _ = compile_video_prompt(prompts, "nod", provider_kind="aliyun_dashscope")
    assert "约1厘米" in p_nod_zh and "不低头" in p_nod_zh

    # three_quarter framing preset support across prompts, dashscope_anchor, and ProjectSpec
    from avatar_pack.dashscope_anchor import portrait_recipe
    from avatar_pack.prompts import anchor_framing_spec, anchor_prompt
    from avatar_pack.spec import ProjectSpec

    tq_spec = anchor_framing_spec(prompts, "three_quarter")
    assert tq_spec["framing"] == "three_quarter"
    tq_prompt = anchor_prompt(prompts, framing="three_quarter")
    assert "three-quarter" in tq_prompt.lower() and "mid-thigh" in tq_prompt.lower()
    tq_recipe = portrait_recipe("three_quarter", "hologram_pure_black", "showroom")
    assert "七分身" in tq_recipe["positive_prompt"]
    ps_tq = ProjectSpec(character_id="demo_tq", framing="three_quarter")
    assert ps_tq.framing == "three_quarter"

    pos_3d_zh, neg_3d_zh = compile_video_prompt(
        prompts, "explain", provider_kind="aliyun_dashscope", avatar_style="stylized_3d", lip_mode="animated_talk"
    )
    assert "O型嘴" in f"{pos_3d_zh}\n{neg_3d_zh}" or "o型嘴" in f"{pos_3d_zh}\n{neg_3d_zh}"

    # SKILL.md iron laws and corrected heuristic statement
    skill_md = (AVATAR_PACK_ROOT / "SKILL.md").read_text(encoding="utf-8")
    assert "无脆弱像素启发式规则" not in skill_md
    for required in (
        "ping-pong",
        "idle→idle",
        "-c:v copy -an",
        "google_gflow",
        "720p",
        "wan2.7-i2v",
        "[3:-1]",
        "seam_lock_frames=10",
        "SHA256SUMS",
        "manifest.json",
        "demo_casting_hard_base",
        "demo_casting_poses",
        "pose_description",
        "demo_casting_backgrounds",
        "demo_casting_presets",
        "③ cast",
        "showroom_bright",
        "/grill-me",
        "每轮只问 1 题",
        "4% / 92% / 4%",
        "framing_ratios",
        "normalize_fullbody_framing",
        "4 选 1 候选四宫格",
    ):
        assert required in skill_md, f"missing required rule in SKILL.md: {required}"


def test_high_beauty_anchor_and_demo_casting_prompts():
    from avatar_pack.errors import InputError
    from avatar_pack.prompts import _default_prompts, anchor_negative_constraints, anchor_prompt, demo_casting_prompt

    prompts = load_prompts()
    for bg in ("hologram_pure_black", "hologram_dark", "studio_light"):
        p = anchor_prompt(prompts, framing="full_body", background_preset=bg).lower()
        assert "under-eye bags" in p and "dark circles" in p and "radiance" in p
        assert "never alter perceived age" not in p
        assert "real skin pores and texture" not in p

    p_custom = anchor_prompt(prompts, has_background_image=True, framing="half_body").lower()
    assert "under-eye bags" in p_custom and "radiance" in p_custom
    assert "never alter perceived age" not in p_custom

    fallback_p = anchor_prompt(_default_prompts(), framing="full_body", background_preset="studio_white").lower()
    assert "under-eye bags" in fallback_p and "dark circles" in fallback_p

    negs = " ".join(anchor_negative_constraints(prompts)).lower()
    assert "eye bags" in negs and "dark circles" in negs and "paper-cutout" in negs

    livestream = load_scene_preset("livestream_host")
    ls_pose = livestream["poses"]["natural_hands"]
    for field in ("prompt_2ref", "prompt_3ref"):
        assert "眼袋黑眼圈" in ls_pose[field]
        assert "去疲态" in ls_pose[field]
        assert "塑料磨皮" in ls_pose[field]
    assert "暗黄疲态" in livestream["negative_prompt"]
    assert "纸片人" in livestream["negative_prompt"]

    # Layer 1-4: bright/studio defaults, 0-degree straight-on pose lock, 4%/92%/4% full-body lock, and zero-accessory hard base.
    for archetype in ("showroom_female", "showroom_male", "livestream_female", "stylized_3d_adult"):
        cast_p = demo_casting_prompt(prompts, archetype).lower()
        assert "9:16" in cast_p and "zero teeth" in cast_p and "watermark" in cast_p
        assert "zero watches" in cast_p and "necklaces" in cast_p and "brooches" in cast_p
        assert "0-degree torso rotation" in cast_p and "zero tilt" in cast_p
        assert "#000000" not in cast_p
    for fb_arch in ("showroom_female", "showroom_male", "stylized_3d_adult"):
        fb_p = demo_casting_prompt(prompts, fb_arch).lower()
        assert "4% top headroom" in fb_p and "92% full-body height" in fb_p and "4% clean floor margin" in fb_p
    assert "travertine" in demo_casting_prompt(prompts, "showroom_female").lower()
    assert "travertine" in demo_casting_prompt(prompts, "showroom_male").lower()
    assert "light-grey seamless studio cyclorama" in demo_casting_prompt(prompts, "stylized_3d_adult").lower()
    assert "25-28 years old" in demo_casting_prompt(prompts, "stylized_3d_adult").lower()
    assert "both forearms and relaxed hands" in demo_casting_prompt(prompts, "livestream_female").lower()

    # Pose preset switch & opt-in hologram pure black with wardrobe contrast hint.
    folded_holo = demo_casting_prompt(
        prompts,
        "showroom_female",
        pose_preset="full_body_folded",
        background_preset="hologram_pure_black",
    ).lower()
    assert "folded in front of the abdomen" in folded_holo
    assert "#000000" in folded_holo and "wardrobe contrast" in folded_holo
    assert "travertine" not in folded_holo

    # Cast mode: user's persona + custom pose description still inherit hard base + decoupled background.
    custom_p = demo_casting_prompt(
        prompts,
        subject_description="27-year-old approachable female educator wearing a mist-blue tailored blazer.",
        pose_description="standing straight with right palm gently gesturing outward at waist height",
        background_preset="showroom_bright",
    ).lower()
    assert "mist-blue tailored blazer" in custom_p
    assert "pose: standing straight with right palm gently gesturing outward" in custom_p
    assert "travertine" in custom_p
    assert "zero teeth" in custom_p and "zero watches" in custom_p and "necklaces" in custom_p

    # Custom framing_ratios override replaces default 4%/92%/4% cleanly.
    custom_ratio_p = demo_casting_prompt(
        prompts,
        "showroom_male",
        framing_ratios=(0.06, 0.88, 0.06),
    ).lower()
    assert "6% top headroom" in custom_ratio_p and "88% full-body height" in custom_ratio_p and "6% clean floor margin" in custom_ratio_p
    assert "4% top headroom" not in custom_ratio_p and "92% full-body height" not in custom_ratio_p

    # Custom framing_ratios also works alongside custom pose_description.
    custom_pose_ratio_p = demo_casting_prompt(
        prompts,
        subject_description="28-year-old male presenter in navy suit.",
        pose_description="hands gently folded",
        framing_ratios=(0.08, 0.84, 0.08),
    ).lower()
    assert "pose: hands gently folded" in custom_pose_ratio_p
    assert "8% top headroom" in custom_pose_ratio_p and "84% full-body height" in custom_pose_ratio_p

    with pytest.raises(InputError):
        demo_casting_prompt(prompts, "nonexistent_archetype")
    with pytest.raises(InputError):
        demo_casting_prompt(prompts, "showroom_female", background_preset="nonexistent_bg")
    with pytest.raises(InputError):
        demo_casting_prompt(prompts, "showroom_female", pose_preset="nonexistent_pose")
    with pytest.raises(InputError):
        demo_casting_prompt(prompts, "showroom_female", framing_ratios=(0.1, 0.9, 0.1))


def test_normalize_fullbody_framing_fallback_and_validation(tmp_path):
    from avatar_pack.anchor import normalize_fullbody_framing
    from avatar_pack.errors import InputError

    # Blank image falls back cleanly without crashing.
    blank = tmp_path / "blank.png"
    out = tmp_path / "out.png"
    cv2.imwrite(str(blank), np.full((1920, 1080, 3), 220, dtype=np.uint8))
    meta = normalize_fullbody_framing(blank, out)
    assert meta["aligned"] is False
    assert out.exists()
    img = cv2.imread(str(out))
    assert img.shape[:2] == (1920, 1080)

    # Ratios not summing to 1.0 are rejected.
    with pytest.raises(InputError):
        normalize_fullbody_framing(blank, out, headroom_ratio=0.1, target_fill_ratio=0.92, footroom_ratio=0.1)


def test_cast_end_to_end_candidates_showroom_explain_and_seam_lock_frames(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from avatar_pack.cli import main
    from avatar_pack.dashscope_anchor import generation_parameters
    from avatar_pack.pipeline import Pipeline
    from avatar_pack.prompts import build_anchor_prompt_plan, demo_casting_prompt
    from avatar_pack.scene_pack import validate_scene_pack
    from avatar_pack.scenes import SCENES_ROOT, list_scene_presets, scene_state_order
    from avatar_pack.spec import ProjectSpec

    # 1. wan2.7-image-pro zero-ref 9:16 outputs 1152*2048 while guided default stays 2K
    assert generation_parameters("wan2.7-image-pro")["size"] == "2K"
    assert generation_parameters("wan2.7-image-pro", width=1080, height=1920, zero_ref=True)["size"] == "1152*2048"

    # 2. High-appeal non-celebrity demo_casting_presets & studio_white decoupled background
    prompts = load_prompts()
    f_cast = demo_casting_prompt(prompts, "showroom_female", background_preset="studio_white").lower()
    m_cast = demo_casting_prompt(prompts, "showroom_male", background_preset="studio_light").lower()
    assert "ivory cream" in f_cast and "bun" in f_cast and "distinct from any known celebrity" in f_cast
    assert "pure-white" in f_cast and "#000000" not in f_cast
    assert "slate blue-grey" in m_cast and "no tie" in m_cast and "distinct from any known celebrity" in m_cast
    assert "#000000" not in m_cast

    # 3. showroom_explain built-in 9-state no-thinking preset passes strict scene-pack/v1 validation
    se_dir = SCENES_ROOT / "showroom_explain"
    val = validate_scene_pack(se_dir)
    assert val["ok"] is True and val["legacy"] is False and val["errors"] == [] and val["warnings"] == []
    expected_states = [
        "idle", "welcome", "explain_base_a", "explain_base_b", "explain_base_c",
        "explain_left", "explain_right", "nod", "happy",
    ]
    assert scene_state_order("showroom_explain") == expected_states
    assert "thinking" not in expected_states
    assert any(p["id"] == "showroom_explain" and p["source"] == "builtin" for p in list_scene_presets())
    se_prompts = load_prompts(scene_preset="showroom_explain")
    for st in expected_states:
        pg, _ = compile_video_prompt(se_prompts, st, provider_kind="google_gflow")
        pz, _ = compile_video_prompt(se_prompts, st, provider_kind="aliyun_dashscope")
        assert "The subject" not in pg and len(pg) <= 800
        assert len(pz) <= 800

    # 4. anchor-prompt CLI accepts --anchor-mode cast & --framing three_quarter
    res = CliRunner().invoke(
        main,
        [
            "anchor-prompt",
            "--anchor-mode", "cast",
            "--casting-archetype", "showroom_male",
            "--framing", "three_quarter",
            "--background-preset", "studio_light",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    cli_plan = json.loads(res.output)
    assert cli_plan["anchor_mode"] == "cast"
    assert cli_plan["framing"] == "three_quarter"
    assert cli_plan["reference_order"] == []
    assert "slate blue-grey" in cli_plan["positive_prompt"].lower()

    # 5. ProjectSpec cast mode (no source_photo required) + candidates=4 grid + seam_lock_frames + gflow 720p default
    gflow_spec = ProjectSpec(
        character_id="cast_demo",
        anchor_mode="cast",
        scene_preset="showroom_explain",
        framing="full_body",
        background_preset="hologram_pure_black",
        casting_archetype="showroom_female",
        seam_lock_frames=10,
        output_root=tmp_path / "dist",
        provider={"kind": "google_gflow"},
    )
    assert gflow_spec.resolved_anchor_mode == "cast"
    assert gflow_spec.effective_video_provider_config.resolution == "720p"
    assert gflow_spec.seam_lock_frames == 10

    seen_refs = []

    class FakeCastProvider:
        name = "google_gflow"

        def generate_image(self, prompt, refs, out_file, **kwargs):
            seen_refs.append(list(refs))
            out_file.parent.mkdir(parents=True, exist_ok=True)
            canvas = np.zeros((1920, 1080, 3), dtype=np.uint8)
            cv2.rectangle(canvas, (340, 100), (740, 1820), (200, 195, 185), -1)
            cv2.imwrite(str(out_file), canvas)
            return {"ok": True, "provider": self.name, "path": str(out_file)}

    monkeypatch.setattr("avatar_pack.pipeline.create_provider", lambda spec, **kw: FakeCastProvider())
    pipe = Pipeline(gflow_spec)
    dry = pipe.stage_images(dry_run=True, candidates=4)
    assert dry["status"] == "DRY_RUN" and dry["planned_image_calls"] == 4 and dry["anchor_mode"] == "cast"

    cand_rep = pipe.stage_images(candidates=4)
    assert cand_rep["status"] == "AWAITING_ANCHOR_REVIEW"
    assert len(cand_rep["anchor_step0"]["candidates"]) == 4
    assert Path(cand_rep["anchor_step0"]["candidate_grid"]).is_file()
    assert all(r == [] for r in seen_refs)

    # Single-anchor DashScope cast dry-run exposes size=1152*2048
    ds_plan = build_anchor_prompt_plan(
        prompts,
        anchor_mode="cast",
        framing="full_body",
        background_preset="hologram_pure_black",
        provider_kind="aliyun_dashscope",
        image_model="wan2.7-image-pro",
        width=1080,
        height=1920,
    )
    assert ds_plan["generation_parameters"]["size"] == "1152*2048"

    # CLI build/rebuild expose --seam-lock-frames
    help_build = CliRunner().invoke(main, ["build", "--help"])
    help_rebuild = CliRunner().invoke(main, ["rebuild", "--help"])
    assert "--seam-lock-frames" in help_build.output
    assert "--seam-lock-frames" in help_rebuild.output
