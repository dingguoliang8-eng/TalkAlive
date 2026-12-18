"""Tests for scripts/build_stylized_3d_showcase.py (0-GPU 30fps zero-bake 24-clip synthesizer)."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

from scripts.build_stylized_3d_showcase import (
    EXPLAIN_VARIANT_SEQUENCES,
    STATE_ORDER,
    build_showcase_spec,
    build_stylized_3d_showcase,
    extract_spoken_texts_from_live_demo,
    probe_media,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Command failed: {' '.join(cmd)}\n{res.stderr}"


def _make_synthetic_3d_pack(pack_dir: Path, *, fps: int = 30, duration_s: float = 1.0) -> None:
    pack_dir.mkdir(parents=True, exist_ok=True)
    # Give idle a distinct solid blue color so we can verify closed-lip tail padding,
    # and talking states distinct colors.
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


def _sample_last_frame_rgb(video_path: Path) -> tuple[int, int, int]:
    res = subprocess.run(
        [
            "ffmpeg",
            "-sseof",
            "-0.08",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            "1x1",
            "pipe:1",
        ],
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0 and len(res.stdout) >= 3
    return res.stdout[0], res.stdout[1], res.stdout[2]


def test_extract_texts_and_24_clip_spec_alignment() -> None:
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
    for lang in ("zh", "en"):
        for v in ("v1", "v2", "v3"):
            item = next(s for s in specs if s.stem == f"{lang}_rehearsal_2_explain_{v}")
            assert item.states == EXPLAIN_VARIANT_SEQUENCES[v]
            item_q = next(s for s in specs if s.stem == f"{lang}_quick_explain_{v}")
            assert item_q.states == EXPLAIN_VARIANT_SEQUENCES[v]
        thinking_item = next(s for s in specs if s.stem == f"{lang}_rehearsal_3_thinking")
        assert thinking_item.states == ["thinking"]


def test_dry_run_creates_no_output(tmp_path: Path) -> None:
    src = tmp_path / "src_pack"
    out = tmp_path / "out_pack"
    _make_synthetic_3d_pack(src, fps=30, duration_s=0.5)

    summary = build_stylized_3d_showcase(
        input_dir=src,
        output_dir=out,
        live_demo_js=REPO_ROOT / "docs" / "live-demo" / "live-demo.js",
        dry_run=True,
    )
    assert summary["dry_run"] is True
    assert len(summary["base_clips"]) == 9
    assert len(summary["showcase_clips"]) == 24
    assert not out.exists()


def test_end_to_end_offline_synthesis_specs_and_idle_tail(tmp_path: Path) -> None:
    src = tmp_path / "src_pack"
    out = tmp_path / "out_pack"
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()

    _make_synthetic_3d_pack(src, fps=30, duration_s=0.6)

    # Synthesize a representative subset covering single talking state, closed-lip thinking, and 3-state explain variant
    subset = [
        "zh_rehearsal_1_welcome",
        "zh_rehearsal_2_explain_v1",
        "en_rehearsal_3_thinking",
    ]
    durations = {
        "zh_rehearsal_1_welcome": 0.9,
        "zh_rehearsal_2_explain_v1": 1.2,
        "en_rehearsal_3_thinking": 0.7,
    }
    for stem, dur in durations.items():
        _make_sine_wav(audio_dir / f"{stem}.wav", dur)

    tail_pad_s = 0.25
    summary = build_stylized_3d_showcase(
        input_dir=src,
        output_dir=out,
        live_demo_js=REPO_ROOT / "docs" / "live-demo" / "live-demo.js",
        audio_dir=audio_dir,
        tail_pad_s=tail_pad_s,
        only_clips=subset,
    )
    assert summary["fps"] == 30
    assert len(summary["base_clips"]) == 9
    assert len(summary["showcase_clips"]) == 3

    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["avatar_style"] == "stylized_3d"
    assert manifest["lip_mode"] == "animated_talk"
    assert manifest["lip_sync_required"] is False
    assert manifest["fps"] == 30
    assert manifest["resolution"] == [540, 960]
    assert manifest["states"]["idle"]["lip_mode"] == "closed_lips"
    assert manifest["states"]["thinking"]["lip_mode"] == "closed_lips"
    assert manifest["states"]["welcome"]["lip_mode"] == "animated_talk"

    # Verify normalized base clip specs (silent, 540x960, 30fps, H.264 High, yuv420p, bt709)
    idle_info = probe_media(out / "demo_3d_idle.mp4")
    assert idle_info["width"] == 540 and idle_info["height"] == 960
    assert round(idle_info["fps"]) == 30
    assert idle_info["codec_name"] == "h264"
    assert idle_info["profile"] == "High"
    assert idle_info["pix_fmt"] == "yuv420p"
    assert idle_info["color_space"] == "bt709"
    assert idle_info["has_audio"] is False

    # Verify showcase clips: 540x960, 30fps, AAC audio, exact duration = audio_dur + tail_pad_s, last frame is idle blue
    for stem, audio_dur in durations.items():
        clip = out / "showcase" / f"{stem}.mp4"
        assert clip.is_file()
        info = probe_media(clip)
        assert info["width"] == 540 and info["height"] == 960
        assert round(info["fps"]) == 30
        assert info["codec_name"] == "h264"
        assert info["profile"] == "High"
        assert info["pix_fmt"] == "yuv420p"
        assert info["color_space"] == "bt709"
        assert info["has_audio"] is True
        assert info["audio_codec"] == "aac"
        expected_dur = audio_dur + tail_pad_s
        assert abs(info["duration"] - expected_dur) <= 0.12, (
            f"{stem}: duration {info['duration']} != expected {expected_dur}"
        )
        r, g, b = _sample_last_frame_rgb(clip)
        # Idle color is 0x1122aa (blue channel dominant)
        assert b > r + 60 and b > g + 60, f"{stem}: last frame RGB {(r, g, b)} is not idle closed-lip tail"

    # Verify SHA256SUMS matches all generated files
    sums_path = out / "SHA256SUMS"
    assert sums_path.is_file()
    lines = [ln for ln in sums_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 1 + 9 + 3
    for ln in lines:
        digest, rel = ln.split("  ", 1)
        actual = hashlib.sha256((out / rel).read_bytes()).hexdigest()
        assert digest == actual
