"""Tests for scripts/build_stylized_3d_showcase.py (0-GPU full-cycle 24-clip synthesizer)."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from scripts.build_stylized_3d_showcase import (
    CLOSED_LIP_STATES,
    EXPLAIN_VARIANT_SEQUENCES,
    STATE_ORDER,
    build_showcase_spec,
    build_stylized_3d_showcase,
    extract_spoken_texts_from_live_demo,
    optimize_clause_starts,
    probe_media,
    render_aligned_audio,
    select_full_cycle_states,
    split_audio_clauses,
    validate_spoken_states,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Command failed: {' '.join(cmd)}\n{res.stderr}"


def _make_synthetic_3d_pack(pack_dir: Path, *, fps: int = 24, duration_s: float = 1.0) -> None:
    pack_dir.mkdir(parents=True, exist_ok=True)
    colors = {
        "idle": "0x1122aa",
        "welcome": "0x22aa33",
        "thinking": "0xaa9911",
        "explain_base": "0xaa3322",
        "explain_left": "0xaa2288",
        "explain_right": "0x22aaaa",
        "explain": "0xdd6611",
        "happy": "0xee4466",
        "nod": "0x33bb88",
    }
    states = {}
    for state in STATE_ORDER:
        clip_name = f"src_{state}.mp4"
        clip_path = pack_dir / clip_name
        _run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color=c={colors[state]}:s=360x640:r={fps}:d={duration_s}",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(clip_path),
            ]
        )
        states[state] = {
            "avatar_id": f"src_{state}",
            "video": clip_name,
        }
    manifest = {
        "schema_version": "1.2",
        "avatar_pack": "src_3d",
        "avatar_style": "stylized_3d",
        "lip_mode": "animated_talk",
        "lip_sync_required": False,
        "fps": fps,
        "resolution": [360, 640],
        "states": states,
    }
    (pack_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _make_sine_wav(path: Path, duration_s: float) -> None:
    _run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=24000:duration={duration_s}",
            "-c:a",
            "pcm_s16le",
            str(path),
        ]
    )


def test_extract_texts_and_24_clip_spec_forbids_closed_lip_states() -> None:
    live_demo_js = REPO_ROOT / "docs" / "live-demo" / "live-demo.js"
    texts = extract_spoken_texts_from_live_demo(live_demo_js)
    assert "zh_rehearsal_1_welcome" in texts
    assert "en_rehearsal_1_welcome" in texts
    assert "[emo:" not in texts["zh_rehearsal_1_welcome"]
    assert "欢迎来到" in texts["zh_rehearsal_1_welcome"]
    assert "TalkAlive" in texts["en_quick_explain"]

    specs = build_showcase_spec(live_demo_js)
    assert len(specs) == 24
    stems = [s.stem for s in specs]
    assert len(set(stems)) == 24
    for spec in specs:
        assert spec.states, f"{spec.stem} has empty states"
        for st in spec.states:
            assert st not in CLOSED_LIP_STATES, (
                f"Spoken showcase clip {spec.stem} must not map to closed-lip state '{st}'"
            )
    for lang in ("zh", "en"):
        for v in ("v1", "v2", "v3"):
            item = next(s for s in specs if s.stem == f"{lang}_rehearsal_2_explain_{v}")
            assert item.states == EXPLAIN_VARIANT_SEQUENCES[v]
            item_q = next(s for s in specs if s.stem == f"{lang}_quick_explain_{v}")
            assert item_q.states == EXPLAIN_VARIANT_SEQUENCES[v]
        thinking_item = next(s for s in specs if s.stem == f"{lang}_rehearsal_3_thinking")
        assert thinking_item.states == ["nod"]


def test_validate_spoken_states_rejects_closed_lip_and_empty() -> None:
    validate_spoken_states(["nod"], stem="zh_rehearsal_3_thinking")
    validate_spoken_states(["explain_base", "explain_left", "explain"], stem="zh_quick_explain_v1")
    with pytest.raises(ValueError, match="closed-lip"):
        validate_spoken_states(["thinking"], stem="zh_rehearsal_3_thinking")
    with pytest.raises(ValueError, match="closed-lip"):
        validate_spoken_states(["explain_base", "idle"], stem="bad_tail")
    with pytest.raises(ValueError, match="at least one state"):
        validate_spoken_states([], stem="empty_clip")


def test_select_full_cycle_states_chooses_integer_cycles() -> None:
    # 2.8s single clause fits in 1 x 4.0s cycle
    s1 = select_full_cycle_states(["nod"], clauses=[(0.2, 3.0)], cycle_dur_s=4.0)
    assert s1 == ["nod"]

    # 6.2s two-clause speech fits in 2 x 4.0s cycles using first two states of explain variant
    s2 = select_full_cycle_states(
        ["explain_base", "explain_left", "explain"],
        clauses=[(0.2, 2.0), (2.5, 6.4)],
        cycle_dur_s=4.0,
    )
    assert s2 == ["explain_base", "explain_left"]

    # 10.1s three-clause speech needs 3 x 4.0s cycles
    s3 = select_full_cycle_states(
        ["explain_base", "explain_left", "explain"],
        clauses=[(0.2, 4.2), (4.7, 7.6), (8.0, 10.3)],
        cycle_dur_s=4.0,
    )
    assert s3 == ["explain_base", "explain_left", "explain"]

    # Single-state clip longer than 1 cycle repeats cleanly at full-cycle boundaries
    s4 = select_full_cycle_states(["happy"], clauses=[(0.2, 5.5)], cycle_dur_s=4.0)
    assert s4 == ["happy", "happy"]


def test_clause_split_and_alignment_respects_closed_lip_anchor_window() -> None:
    sr = 16000
    total = np.zeros((int(8.0 * sr), 2), dtype=np.float32)
    # Two voiced bursts separated by 0.5s silence
    t1 = np.linspace(0, 2.0, int(2.0 * sr), endpoint=False)
    t2 = np.linspace(0, 2.0, int(2.0 * sr), endpoint=False)
    total[int(0.2 * sr) : int(2.2 * sr), :] = (0.2 * np.sin(2 * np.pi * 220 * t1))[:, None]
    total[int(2.7 * sr) : int(4.7 * sr), :] = (0.2 * np.sin(2 * np.pi * 220 * t2))[:, None]

    clauses = split_audio_clauses(total, sr, min_pause_s=0.28, max_clauses=3)
    assert len(clauses) == 2

    # Two 4.0s cycles (192 frames @ 24fps): mouth active on [14..74] and [110..170]
    vid_op = np.zeros(192, dtype=bool)
    vid_op[14:75] = True
    vid_op[110:171] = True
    vid_act = vid_op.copy()

    starts, gaps, metrics = optimize_clause_starts(
        total, sr, clauses, vid_op, vid_act, fps=24.0, total_dur_s=8.0
    )
    assert len(starts) == 2
    assert len(gaps) == 1
    assert starts[1] > starts[0] + (clauses[0][1] - clauses[0][0])
    # Speech finishes before the final closed-lip anchor window
    assert starts[1] + (clauses[1][1] - clauses[1][0]) <= 8.0 - 0.25
    assert metrics["active_in_voiced_pct"] >= 85.0

    rendered = render_aligned_audio(total, sr, clauses, starts, total_dur_s=8.0)
    assert rendered.shape == (int(8.0 * sr), 2)


def test_dry_run_creates_no_output(tmp_path: Path) -> None:
    src = tmp_path / "src_pack"
    out = tmp_path / "out_pack"
    _make_synthetic_3d_pack(src, fps=24, duration_s=1.0)

    summary = build_stylized_3d_showcase(
        input_dir=src,
        output_dir=out,
        live_demo_js=REPO_ROOT / "docs" / "live-demo" / "live-demo.js",
        dry_run=True,
    )
    assert summary["dry_run"] is True
    assert summary["stitch_mode"] == "full_cycle_anchor"
    assert len(summary["base_clips"]) == 9
    assert len(summary["showcase_clips"]) == 24
    assert not out.exists()


def test_end_to_end_offline_full_cycle_synthesis_and_sha256(tmp_path: Path) -> None:
    src = tmp_path / "src_pack"
    out = tmp_path / "out_pack"
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()

    fps = 24
    cycle_s = 1.0
    cycle_frames = int(fps * cycle_s)
    _make_synthetic_3d_pack(src, fps=fps, duration_s=cycle_s)

    # Representative subset: single state, multi-cycle explain variant, and spoken thinking -> nod
    subset = [
        "zh_rehearsal_1_welcome",
        "zh_rehearsal_2_explain_v1",
        "en_rehearsal_3_thinking",
    ]
    durations = {
        "zh_rehearsal_1_welcome": 0.7,
        "zh_rehearsal_2_explain_v1": 1.5,
        "en_rehearsal_3_thinking": 0.6,
    }
    for stem, dur in durations.items():
        _make_sine_wav(audio_dir / f"{stem}.wav", dur)

    summary = build_stylized_3d_showcase(
        input_dir=src,
        output_dir=out,
        live_demo_js=REPO_ROOT / "docs" / "live-demo" / "live-demo.js",
        audio_dir=audio_dir,
        only_clips=subset,
    )
    assert summary["fps"] == fps
    assert summary["stitch_mode"] == "full_cycle_anchor"
    assert len(summary["base_clips"]) == 9
    assert len(summary["showcase_clips"]) == 3

    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["avatar_style"] == "stylized_3d"
    assert manifest["lip_mode"] == "animated_talk"
    assert manifest["lip_sync_required"] is False
    assert manifest["fps"] == fps
    assert manifest["resolution"] == [540, 960]
    assert manifest["states"]["idle"]["lip_mode"] == "closed_lips"
    assert manifest["states"]["thinking"]["lip_mode"] == "closed_lips"
    assert manifest["states"]["nod"]["lip_mode"] == "animated_talk"

    # Verify normalized base clip specs
    idle_info = probe_media(out / "demo_3d_idle.mp4")
    assert idle_info["width"] == 540 and idle_info["height"] == 960
    assert round(idle_info["fps"]) == fps
    assert idle_info["codec_name"] == "h264"
    assert idle_info["profile"] == "High"
    assert idle_info["pix_fmt"] == "yuv420p"
    assert idle_info["color_space"] == "bt709"
    assert idle_info["has_audio"] is False

    # Verify showcase clips: exact integer multiples of cycle_frames, no closed-lip states, cuts only at cycle boundaries
    by_stem = {item["stem"]: item for item in summary["showcase_clips"]}
    for stem in subset:
        clip = out / "showcase" / f"{stem}.mp4"
        assert clip.is_file()
        info = probe_media(clip)
        assert info["width"] == 540 and info["height"] == 960
        assert round(info["fps"]) == fps
        assert info["codec_name"] == "h264"
        assert info["profile"] == "High"
        assert info["pix_fmt"] == "yuv420p"
        assert info["color_space"] == "bt709"
        assert info["has_audio"] is True
        assert info["audio_codec"] == "aac"
        assert info["nb_frames"] % cycle_frames == 0, (
            f"{stem}: nb_frames={info['nb_frames']} is not a multiple of cycle_frames={cycle_frames}"
        )
        item = by_stem[stem]
        for seg in item["segments"]:
            assert seg["state"] not in CLOSED_LIP_STATES
            assert seg["frames"] == cycle_frames
        for cut in item["cut_frames"]:
            assert cut % cycle_frames == 0

    assert by_stem["en_rehearsal_3_thinking"]["segments"] == [{"state": "nod", "frames": cycle_frames}]
    assert len(by_stem["zh_rehearsal_2_explain_v1"]["segments"]) == 2
    assert by_stem["zh_rehearsal_2_explain_v1"]["cut_frames"] == [cycle_frames]

    # Verify SHA256SUMS matches all generated files
    sums_path = out / "SHA256SUMS"
    assert sums_path.is_file()
    lines = [ln for ln in sums_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 1 + 9 + 3
    for ln in lines:
        digest, rel = ln.split("  ", 1)
        actual = hashlib.sha256((out / rel).read_bytes()).hexdigest()
        assert digest == actual
