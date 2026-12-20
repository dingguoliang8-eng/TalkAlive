"""Unit tests for scripts/bake_demo_showcase_colab.py (no GPU or network required)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.bake_demo_showcase_colab import (
    DEFAULT_VOICE_BY_STYLE,
    find_base_clip,
    load_lines,
    package_hd_web_mp4,
)


def test_load_lines_normalizes_defaults_and_rejects_empty(tmp_path: Path) -> None:
    lines_file = tmp_path / "lines.json"
    lines_file.write_text(
        json.dumps(
            [
                {"state": "welcome", "text": "欢迎来到直播间！"},
                {"state": "happy", "text": "谢谢点赞", "voice": "zh-CN-YunxiNeural", "out_name": "custom_happy.mp4"},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    loaded = load_lines(lines_file, DEFAULT_VOICE_BY_STYLE["female"])
    assert len(loaded) == 2
    assert loaded[0]["voice"] == "zh-CN-XiaoxiaoNeural"
    assert loaded[0]["out_name"] == "welcome_voiced_1080p.mp4"
    assert loaded[1]["voice"] == "zh-CN-YunxiNeural"
    assert loaded[1]["out_name"] == "custom_happy.mp4"

    empty_file = tmp_path / "empty.json"
    empty_file.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        load_lines(empty_file, DEFAULT_VOICE_BY_STYLE["female"])


def test_find_base_clip_prefers_exact_state_suffix_and_skips_probe(tmp_path: Path) -> None:
    (tmp_path / "muse_video_probe_idle.mp4").write_bytes(b"fake")
    (tmp_path / "00_idle_1080p.mp4").write_bytes(b"fake")
    (tmp_path / "livestream_host_splice_preview_1080p.mp4").write_bytes(b"fake")
    picked = find_base_clip(tmp_path, "idle")
    assert picked.name == "00_idle_1080p.mp4"


def test_package_hd_web_mp4_refuses_below_720p(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="below 720p"):
        package_hd_web_mp4(tmp_path / "in.mp4", None, tmp_path / "out.mp4", width=360, height=640)
