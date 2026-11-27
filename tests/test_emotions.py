"""Tests for Scheme A EmotionProfile (5 core + optional thinking), EmotionTextFilter, and EmotionPrefixParser."""

from __future__ import annotations

from pathlib import Path

from runtime.emotions import (
    EmotionPrefixParser,
    EmotionTextFilter,
    load_emotion_profile,
    render_emotion_prompt,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROFILE_PATH = REPO_ROOT / "config" / "emotions.default.json"


def test_load_default_scheme_a_emotion_profile():
    profile = load_emotion_profile(DEFAULT_PROFILE_PATH)
    expected_emotions = {"neutral", "welcome", "explain", "nod", "happy", "thinking"}
    assert set(profile.emotions.keys()) == expected_emotions

    expected_9_avatars = {
        "demo_idle",
        "demo_welcome",
        "demo_explain_base",
        "demo_explain_left",
        "demo_explain_right",
        "demo_explain",
        "demo_nod",
        "demo_happy",
        "demo_thinking",
    }
    assert set(profile.avatar_ids) == expected_9_avatars
    assert profile.idle_avatar_id == "demo_idle"
    assert profile.fallback.default_idle_emo == "neutral"
    assert profile.fallback.default_speaking_emo == "explain"
    assert profile.fallback.tool_only_emo == "thinking"

    # Verified smooth rhythm policy parameters
    p = profile.policy
    assert p.tail_lead_ms == 600
    assert p.tail_return_delay_ms == 350
    assert p.watchdog_buffer_ms == 300
    assert p.idle_retry_ms == [150, 300]
    assert p.min_hold_ms == 1000
    assert p.min_switch_interval_ms == 1000
    assert p.same_emo_cooldown_ms == 8000
    assert p.thinking_trigger_ms == 0
    assert p.long_speech_beat_ms == 1400
    assert p.short_text_max_chars == 12
    assert p.short_text_emo == "nod"
    assert p.forbid_consecutive_heavy is True

    # Multi-variant explain rotation configuration
    explain = profile.emotions["explain"]
    assert explain.repeat_mode == "alternate_variants"
    assert explain.rotation_emotions == ["nod"]
    assert [(v.avatar_id, v.weight, v.min_text_chars, v.cooldown_ms, v.is_heavy) for v in explain.variants] == [
        ("demo_explain_base", 6, 0, 0, False),
        ("demo_explain_left", 3, 18, 6000, False),
        ("demo_explain_right", 3, 18, 6000, False),
        ("demo_explain", 1, 28, 12000, True),
    ]

    # Aliases across all 5 core + optional thinking emotions
    assert profile.normalize_emotion("idle") == "neutral"
    assert profile.normalize_emotion("calm") == "neutral"
    assert profile.normalize_emotion("greet") == "welcome"
    assert profile.normalize_emotion("farewell") == "welcome"
    assert profile.normalize_emotion("explain_base") == "explain"
    assert profile.normalize_emotion("explain_left") == "explain"
    assert profile.normalize_emotion("explain_right") == "explain"
    assert profile.normalize_emotion("present") == "explain"
    assert profile.normalize_emotion("guide") == "explain"
    assert profile.normalize_emotion("serious") == "explain"
    assert profile.normalize_emotion("agree") == "nod"
    assert profile.normalize_emotion("listening") == "nod"
    assert profile.normalize_emotion("smile") == "happy"
    assert profile.normalize_emotion("thanks") == "happy"
    assert profile.normalize_emotion("ponder") == "thinking"
    assert profile.normalize_emotion("apologetic") == "thinking"

    assert set(profile.resting_poses) == {"neutral", "nod", "thinking"}
    assert profile.keyword_emotion("你好，欢迎来到 TalkAlive") == "welcome"
    assert profile.keyword_emotion("太开心了，谢谢你") == "happy"


def test_render_emotion_prompt_includes_core_and_optional_thinking():
    profile = load_emotion_profile(DEFAULT_PROFILE_PATH)
    rendered = render_emotion_prompt(profile)
    for name in ("neutral", "welcome", "explain", "nod", "happy", "thinking"):
        assert f"[emo:{name}]" in rendered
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

    malformed = "[emo:" + ("a" * 140)
    out1 = flt.feed("前缀" + malformed)
    assert out1 == "前缀"
    assert len(flt.pending) <= 128
    assert flt.dropping == "]"

    out2 = flt.feed("more_garbage]恢复正文")
    assert out2 == "恢复正文"
    assert flt.dropping is None


def test_emotion_text_filter_handles_truncated_emo_at_final():
    profile = load_emotion_profile(DEFAULT_PROFILE_PATH)
    flt = EmotionTextFilter(profile)
    out = flt.feed("你好世界[emo:hap") + flt.finish()
    assert out == "你好世界"


def test_emotion_prefix_parser_emits_events_in_order_and_normalizes_aliases():
    profile = load_emotion_profile(DEFAULT_PROFILE_PATH)
    parser = EmotionPrefixParser(profile)

    stream = ["[emo:wel", "come] 欢迎使用！", "(emo:explain_left) 看左侧内容", "(emo:happy) 真开心😊"]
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
        ("avatar.emotion", "explain"),
        ("delta", " 看左侧内容"),
        ("avatar.emotion", "happy"),
        ("delta", " 真开心"),
    ]
    emo_events = [e for e in events if e.kind == "avatar.emotion"]
    assert all(e.metadata["source"] == "llm" for e in emo_events)
