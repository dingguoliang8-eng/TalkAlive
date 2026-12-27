"""Read-only bilingual scene presets for TalkAlive v1.1 Studio roles."""

from __future__ import annotations

from typing import Any

ROLE_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "preset_key": "preset_web_concierge",
        "name_zh": "官网导购客服",
        "name_en": "Website Concierge",
        "description_zh": "适用于企业官网、文档站与预约转化入口，默认静音待机、零打扰挂载。",
        "description_en": "Built for websites, docs, and lead conversion. Muted by default with zero-intrusion floating widget.",
        "recommended_surface": "fab",
        "surface_label_zh": "悬浮球嵌入",
        "surface_label_en": "Floating Widget",
        "recommended_avatar_keys": ("showroom-female", "female", "greenscreen-female"),
        "opening_line_zh": "您好！我是官网导购客服，点击下方可直接了解产品优势、部署方式或预约演示。",
        "opening_line_en": "Hello! I am your Website Concierge. Pick a topic below or ask about features, deployment, or a demo.",
        "system_prompt_zh": (
            "你是企业官网数字人导购客服，语气专业亲和、表达简洁口语化（每次控制在 2-3 句话）。"
            "优先依据绑定知识库准确解答产品优势、部署方式与商务方案，不确定时主动引导用户预约演示或联系顾问。"
        ),
        "system_prompt_en": (
            "You are a helpful Website Concierge digital human. Reply in concise, natural speech (2-3 sentences). "
            "Ground product and pricing answers in the bound knowledge base and offer to book a demo when appropriate."
        ),
        "quick_prompts_zh": [
            "产品核心优势是什么？",
            "怎么部署与收费？",
            "帮我预约演示或联系顾问",
        ],
        "quick_prompts_en": [
            "What are the key advantages?",
            "How do deployment & pricing work?",
            "Book a demo or contact sales",
        ],
        "embed_config": {
            "default_mode": "fab",
            "theme": "light",
            "position": "bottom-right",
            "mic": "off",
            "idle_icebreaker_s": 0,
        },
    },
    {
        "preset_key": "preset_showroom_guide",
        "name_zh": "展厅迎宾讲师",
        "name_en": "Showroom Guide",
        "description_zh": "适用于线下展厅、迎宾立式屏，默认免提语音交互、60s 静默归位与 30s 破冰。",
        "description_en": "Designed for unmanned exhibition kiosks and vertical displays with 60s auto-reset and 30s icebreaker.",
        "recommended_surface": "kiosk",
        "surface_label_zh": "Kiosk 大屏",
        "surface_label_en": "Kiosk Display",
        "recommended_avatar_keys": ("showroom-female", "showroom-male", "female"),
        "opening_line_zh": "欢迎莅临展厅！我是您的迎宾讲师，可以直接开口提问，或点击下方卡片了解展区亮点。",
        "opening_line_en": "Welcome to our showroom! I am your guide—speak anytime or tap a card below to explore highlights.",
        "system_prompt_zh": (
            "你是线下展厅数字人迎宾讲师，热情大方、条理清晰，适合远距大屏口播讲解（每次 2-4 句话）。"
            "善于介绍展区亮点、核心技术架构并引导访客体验实景演示，涉及参数优先依据知识库准确说明。"
        ),
        "system_prompt_en": (
            "You are an enthusiastic Showroom Guide on a large exhibition display. Keep spoken explanations vivid and concise (2-4 sentences), "
            "highlighting showroom zones and core technology grounded in the knowledge base."
        ),
        "quick_prompts_zh": [
            "介绍一下这个展区亮点",
            "你们的核心技术方案是什么？",
            "演示一段产品实景讲解",
        ],
        "quick_prompts_en": [
            "Walk me through this showroom",
            "What powers this technology?",
            "Play a quick product briefing",
        ],
        "embed_config": {
            "default_mode": "kiosk",
            "theme": "light",
            "mic": "on",
            "kiosk_idle_reset_s": 60,
            "idle_icebreaker_s": 30,
        },
    },
)

_PRESETS_BY_KEY: dict[str, dict[str, Any]] = {p["preset_key"]: p for p in ROLE_PRESETS}


def list_role_presets() -> list[dict[str, Any]]:
    """Return read-only bilingual scene presets without mutating stored roles."""
    return [
        {
            "preset_key": p["preset_key"],
            "name_zh": p["name_zh"],
            "name_en": p["name_en"],
            "description_zh": p["description_zh"],
            "description_en": p["description_en"],
            "recommended_surface": p["recommended_surface"],
            "surface_label_zh": p["surface_label_zh"],
            "surface_label_en": p["surface_label_en"],
            "quick_prompts_zh": list(p["quick_prompts_zh"]),
            "quick_prompts_en": list(p["quick_prompts_en"]),
            "embed_config": dict(p["embed_config"]),
        }
        for p in ROLE_PRESETS
    ]


def get_role_preset(preset_key: str) -> dict[str, Any] | None:
    return _PRESETS_BY_KEY.get(str(preset_key or "").strip())


def _pick_preset_avatar_id(store: Any, preset: dict[str, Any], explicit_avatar_id: str | None = None) -> str:
    if explicit_avatar_id:
        av = store.get_avatar(explicit_avatar_id)
        if av is None:
            raise ValueError(f"Unknown avatar_id: {explicit_avatar_id}")
        return str(av["id"])
    enabled_avatars = store.list_avatars(enabled_only=True)
    by_key = {str(a.get("avatar_key") or ""): str(a["id"]) for a in enabled_avatars}
    for key in preset.get("recommended_avatar_keys") or ():
        if key in by_key:
            return by_key[key]
    if enabled_avatars:
        return str(enabled_avatars[0]["id"])
    all_avatars = store.list_avatars(enabled_only=False)
    if all_avatars:
        return str(all_avatars[0]["id"])
    raise ValueError("No avatar available to bind preset role")


def _pick_preset_voice_id(store: Any, lang: str) -> str:
    enabled_voices = store.list_voices(enabled_only=True)
    preferred_ids = ("voice_edge_en_aria", "voice_edge_en_guy") if lang == "en" else ("voice_edge_zh_xiaoxiao", "voice_edge_zh_yunxi")
    by_id = {str(v["id"]): v for v in enabled_voices}
    for vid in preferred_ids:
        if vid in by_id:
            return vid
    for v in enabled_voices:
        if str(v.get("language") or "").lower().startswith(lang) and v.get("provider") != "off":
            return str(v["id"])
    for v in enabled_voices:
        if v.get("provider") != "off":
            return str(v["id"])
    if enabled_voices:
        return str(enabled_voices[0]["id"])
    raise ValueError("No voice available to bind preset role")


def create_role_from_preset(
    store: Any,
    *,
    preset_key: str,
    lang: str = "zh",
    name: str | None = None,
    avatar_id: str | None = None,
) -> dict[str, Any]:
    """Create a role from a read-only scene preset with automatic name deduplication."""
    preset = get_role_preset(preset_key)
    if preset is None:
        raise KeyError(f"Unknown preset_key: {preset_key}")
    norm_lang = "en" if str(lang or "zh").strip().lower().startswith("en") else "zh"
    base_name = (name or "").strip() or (preset["name_en"] if norm_lang == "en" else preset["name_zh"])
    resolved_avatar_id = _pick_preset_avatar_id(store, preset, explicit_avatar_id=avatar_id)
    resolved_voice_id = _pick_preset_voice_id(store, norm_lang)
    return store.create_role(
        name=base_name,
        description=preset["description_en"] if norm_lang == "en" else preset["description_zh"],
        avatar_id=resolved_avatar_id,
        voice_id=resolved_voice_id,
        system_prompt=preset["system_prompt_en"] if norm_lang == "en" else preset["system_prompt_zh"],
        opening_line=preset["opening_line_en"] if norm_lang == "en" else preset["opening_line_zh"],
        emotion_profile="demo_9state",
        allowed_origins=[],
        quick_prompts=list(preset["quick_prompts_en"] if norm_lang == "en" else preset["quick_prompts_zh"]),
        embed_config=dict(preset["embed_config"]),
        preset_key=preset["preset_key"],
        is_enabled=True,
        dedupe_name=True,
    )
