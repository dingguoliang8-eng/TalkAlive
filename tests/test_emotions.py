"""Tests for 9-state EmotionProfile, EmotionTextFilter, and EmotionPrefixParser."""

from __future__ import annotations

from pathlib import Path

import pytest

from runtime.emotions import (
    EmotionPrefixParser,
    EmotionTextFilter,
    load_emotion_profile,
    render_emotion_prompt,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROFILE_PATH = REPO_ROOT / "config" / "emotions.default.json"


def test_load_default_9state_emotion_profile():
    profile = load_emotion_profile(DEFAULT_PROFILE_PATH)
    expected_9 = {
        "idle",
        "welcome",
        "thinking",
        "explain_base",
        "explain_left",
        "explain_right",
        "explain",
        "happy",
        "nod",
    }
    assert set(profile.emotions.keys()) == expected_9
    assert profile.idle_avatar_id == "demo_idle"
    assert profile.policy.thinking_trigger_ms == 450
    assert profile.policy.forbid_consecutive_heavy is True
    assert set(profile.resting_poses) == {"idle", "nod", "thinking", "explain_base"}
    assert profile.normalize_emotion("greet") == "welcome"
    assert profile.normalize_emotion("smile") == "happy"
    assert profile.keyword_emotion("你好，欢迎来到 TalkAlive") == "welcome"
    assert profile.keyword_emotion("太开心了，谢谢你") == "happy"


def test_render_emotion_prompt_includes_all_emotions():
    profile = load_emotion_profile(DEFAULT_PROFILE_PATH)
    rendered = render_emotion_prompt(profile)
    assert "[emo:welcome]" in rendered
    assert "[emo:thinking]" in rendered
    assert "[emo:explain_left]" in rendered
    assert "<avatar_emotion>" in rendered


def test_emotion_text_filter_strips_tags_parens_and_emoji_across_chunks():
    profile = load_emotion_profile(DEFAULT_PROFILE_PATH)
    flt = EmotionTextFilter(profile)

    chunks = [
        "[em",
        "o:welcome] 你好😊！",
        "今天很(emo:happy)开心🎉",
        "1️⃣测试",
        "[emo:unknown_tag]继续讲",
    ]
    out = "".join(flt.feed(c) for c in chunks) + flt.finish()
    assert out == "你好！今天很开心测试继续讲"
    assert "[emo:" not in out
    assert "(emo:" not in out
    assert "😊" not in out
    assert "🎉" not in out


def test_emotion_text_filter_128_char_malformed_tag_buffer_cap():
    profile = load_emotion_profile(DEFAULT_PROFILE_PATH)
    flt = EmotionTextFilter(profile)

    # Start a malformed unclosed tag exceeding 128 chars
    malformed = "[emo:" + ("a" * 140)
    out1 = flt.feed("前缀" + malformed)
    assert out1 == "前缀"
    # Buffer must not grow unbounded; pending was cleared and dropping mode activated
    assert len(flt.pending) <= 128
    assert flt.dropping == "]"

    # Subsequent garbage inside the malformed tag is dropped until closing bracket
    out2 = flt.feed("more_garbage]恢复正文")
    assert out2 == "恢复正文"
    assert flt.dropping is None


def test_emotion_text_filter_handles_truncated_emo_at_final():
    profile = load_emotion_profile(DEFAULT_PROFILE_PATH)
    flt = EmotionTextFilter(profile)
    out = flt.feed("你好世界[emo:hap") + flt.finish()
    assert out == "你好世界"


def test_emotion_prefix_parser_emits_events_in_order():
    profile = load_emotion_profile(DEFAULT_PROFILE_PATH)
    parser = EmotionPrefixParser(profile)

    stream = ["[emo:wel", "come] 欢迎使用！", "(emo:happy) 真开心😊"]
    events = []
    for chunk in stream:
        events.extend(parser.observe(chunk))
    events.extend(parser.observe("", final=True))

    kinds_and_payloads = [
        (e.kind, e.metadata.get("emo") if e.kind == "avatar.emotion" else e.text)
        for e in events
    ]
    assert kinds_and_payloads == [
        ("avatar.emotion", "welcome"),
        ("delta", "欢迎使用！"),
        ("avatar.emotion", "happy"),
        ("delta", " 真开心"),
    ]
    # Verify source is llm
    emo_events = [e for e in events if e.kind == "avatar.emotion"]
    assert all(e.metadata["source"] == "llm" for e in emo_events)
