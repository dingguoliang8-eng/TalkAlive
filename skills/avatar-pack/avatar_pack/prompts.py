from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal

from .dashscope_anchor import generation_parameters, portrait_recipe, uses_studio_relight_backdrop
from .errors import InputError
from .scenes import DEFAULT_ANCHOR_POSE, DEFAULT_SCENE_PRESET, render_scene_anchor_prompt
from .spec import BACKGROUND_PRESETS, DEFAULT_BACKGROUND_PRESET, STATE_ORDER

DEFAULT_PROMPT_PATH = Path(__file__).with_name("resources") / "prompts_9states.json"


def _sanitize(text: str) -> str:
    text = str(text or "")
    text = text.replace(
        "{{ACCESSORIES_AND_OUTFIT_LOCK}}",
        "the person's exact clothing, eyewear, jewelry, and accessories",
    )
    return re.sub(r"\{\{[^{}]{1,80}\}\}", "", text)


def _default_prompts() -> dict:
    states = {}
    for state in STATE_ORDER:
        states[state] = {
            "id": state,
            "label": state,
            "image_prompt": (
                "Same exact person, face, hairstyle, outfit, background, lighting, and camera "
                "as the reference anchor image. Change only the pose to the requested state. "
                "Keep lips gently closed, no teeth, no talking, hands away from mouth and eyes."
            ),
            "video_prompt_5seg": {},
            "negative_prompt": (
                "talking, open mouth, teeth, lip movement, hand covering mouth or eyes, "
                "camera movement, zoom, pan, tilt, background drift, identity change"
            ),
        }
    return {
        "schema_version": "1.1",
        "motion_policy": "lipsync_safe_visibility",
        "state_order": list(STATE_ORDER),
        "anchor": {
            "image_prompt": (
                "Create a 9:16 (1080x1920) studio portrait anchor of the reference person facing "
                "the camera at eye level, lips gently closed, neutral friendly expression, "
                "native face width >= 384px recommended for crisp lip-sync inference."
            ),
            "framing_specs": {
                "full_body": {
                    "framing": "full_body",
                    "label": "Full-Body Portrait (Compact High-Impact 92%-94% Framing)",
                    "height_coverage": "92%-94%",
                    "headroom_pct": "3%-5%",
                    "footroom_pct": "3%-5%",
                    "face_target_px": "native face height ~190-210 px at 1080x1920 (>= 95 px at 540x960)",
                    "prompt_fragment": (
                        "Full-body standing vertical 9:16 (1080x1920) composition: subject fills 92%-94% "
                        "of vertical frame height, tight top headroom strictly 3%-5% (crown of head close "
                        "to top safe margin, never leave 10%+ empty space above head), complete shoes visible "
                        "with 3%-5% bottom margin, achieving native face height ~190-210 px at 1080x1920 "
                        "(>= 95 px when scaled to 540x960)."
                    ),
                    "ground_contact_fragment": (
                        "Include natural soft ground-contact shadows beneath both shoes and a subtle "
                        "floor-horizon transition."
                    ),
                },
                "half_body": {
                    "framing": "half_body",
                    "label": "Seven-Tenths / Half-Body Portrait (Mid-Thigh / Above-Knee Up, Full Hands In Frame)",
                    "height_coverage": "mid_thigh_above_knee_up",
                    "headroom_pct": "7%-9%",
                    "footroom_pct": None,
                    "face_target_px": "native face width >= 384 px (ideal >= 512 px) at 1080x1920",
                    "prompt_fragment": (
                        "Centered seven-tenths / mid-thigh above-knee half-body vertical 9:16 (1080x1920) "
                        "composition at eye level: top headroom ~7%-9%, both shoulders, arms, and both hands "
                        "completely inside the frame without cropping fingers at the bottom edge, "
                        "and crisp large front-facing face with native face width >= 384 px (ideal >= 512 px) "
                        "at 1080x1920."
                    ),
                },
            },
            "default_background_preset": DEFAULT_BACKGROUND_PRESET,
            "background_presets": {
                "hologram_pure_black": (
                    "Create a native 9:16 (1080x1920) vertical portrait anchor from Image 1. "
                    "PRIORITY 1 (identity fidelity): strictly preserve authentic bone structure, facial proportions, "
                    "eye/brow features, age, and natural likeness (no face-swap, no influencer face, no plastic smoothing). "
                    "PRIORITY 2 (commercial 85mm executive portrait polish): sculpted 3-point lighting with 45-degree 5200K "
                    "key softbox (gentle 2.5:1 facial tonal modeling, never flat passport flash), subtle crisp eye catchlights, "
                    "real skin pores and texture, tamed hair, crisp collar, upright shoulders, and calm confident closed-lip poise. "
                    "BACKGROUND (TRANSPARENT HOLOGRAM PURE BLACK): Solid pure pitch-black #000000 seamless void background — "
                    "zero glow, zero gradient, zero gray haze, zero floor plane, zero horizon line, and zero cast shadow. "
                    "Add subtle crisp cool-white rim/edge separation light along {{RIM_ZONES}}. "
                    "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry."
                ),
                "hologram_dark": (
                    "Create a native 9:16 (1080x1920) vertical dark-studio portrait anchor from Image 1. "
                    "PRIORITY 1 (identity fidelity): strictly preserve authentic bone structure, facial proportions, "
                    "eye/brow features, age, and natural likeness (no face-swap, no influencer face, no plastic smoothing). "
                    "PRIORITY 2 (commercial 85mm executive portrait polish): sculpted 3-point lighting with 45-degree 5200K "
                    "key softbox (gentle 2.5:1 facial tonal modeling, never flat passport flash), subtle crisp eye catchlights, "
                    "real skin pores and texture, tamed hair, crisp collar, upright shoulders, and calm confident closed-lip poise. "
                    "BACKGROUND (HOLOGRAM DARK STUDIO): Deep dark studio void fading to near-pure black (#000000-#050B14) "
                    "with zero horizon line split, restrained subtle deep-navy backlight glow behind subject, and crisp dual-side rim light. "
                    "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry."
                ),
                "studio_light": (
                    "Create a native 9:16 (1080x1920) vertical studio portrait anchor from Image 1. "
                    "PRIORITY 1 (identity fidelity): strictly preserve authentic bone structure, facial proportions, "
                    "eye/brow features, age, and natural likeness (no face-swap, no influencer face, no plastic smoothing). "
                    "PRIORITY 2 (commercial 85mm executive portrait polish): sculpted 3-point lighting with 45-degree 5200K "
                    "key softbox (gentle 2.5:1 facial tonal modeling, never flat passport flash), subtle crisp eye catchlights, "
                    "gentle hair rim light, real skin pores and texture, tamed hair, crisp collar, upright shoulders, and calm confident closed-lip poise. "
                    "Upscale static light blue-gray to neutral-gray gradient studio backdrop with soft bokeh falloff. "
                    "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry, "
                    "zero clutter and zero drift."
                ),
                "studio_white": (
                    "Create a native 9:16 (1080x1920) vertical commercial white-studio portrait anchor from Image 1. "
                    "PRIORITY 1 (identity fidelity): strictly preserve authentic bone structure, facial proportions, "
                    "eye/brow features, age, and natural likeness (no face-swap, no influencer face, no plastic smoothing). "
                    "PRIORITY 2 (commercial 85mm portrait polish): sculpted 3-point lighting with 45-degree 5400K "
                    "key softbox (gentle 2.2:1 facial tonal modeling, never flat passport flash), subtle crisp eye catchlights, "
                    "real skin pores and texture, tamed hair, crisp collar, upright shoulders, and calm confident closed-lip poise. "
                    "Clean seamless pure-white commercial studio cyclorama backdrop with soft natural ground contact shadows. "
                    "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry, "
                    "zero clutter and zero drift."
                ),
            },
            "default_studio_prompt": (
                "Create a native 9:16 (1080x1920) vertical studio portrait anchor from Image 1. "
                "PRIORITY 1 (identity fidelity): strictly preserve authentic bone structure, facial proportions, "
                "eye/brow features, age, and natural likeness (no face-swap, no influencer face, no plastic smoothing). "
                "PRIORITY 2 (commercial 85mm executive portrait polish): sculpted 3-point lighting with 45-degree 5200K "
                "key softbox (gentle 2.5:1 facial tonal modeling, never flat passport flash), subtle crisp eye catchlights, "
                "gentle hair rim light, real skin pores and texture, tamed hair, crisp collar, upright shoulders, and calm confident closed-lip poise. "
                "Upscale static light blue-gray to neutral-gray gradient studio backdrop with soft bokeh falloff. "
                "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry, "
                "zero clutter and zero drift."
            ),
            "custom_background_prompt": (
                "Create a native 9:16 (1080x1920) vertical portrait anchor from Image 1 naturally integrated into "
                "the custom background in Image 2. PRIORITY 1 (identity fidelity): strictly preserve authentic bone "
                "structure, facial proportions, eye/brow features, age, natural likeness, and exact outfit of Image 1 "
                "(no face-swap, no influencer face, no plastic smoothing). PRIORITY 2 (commercial 85mm executive portrait polish): "
                "sculpted 3-point lighting with matched 45-degree 5200K key softbox (gentle 2.5:1 facial tonal modeling), "
                "subtle crisp eye catchlights, gentle rim light, real skin texture, tamed hair, "
                "crisp collar/garment, upright relaxed shoulders, and calm confident closed-lip warmth. "
                "Locked static camera perspective and cohesive edge ambient wrap light matching Image 2 (no harsh cutout or sticker look). "
                "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry."
            ),
            "negative_constraints": [
                "over-smoothed plastic skin, heavy beauty filter, generic influencer face, altered bone structure, age change",
                "sloppy posture, messy flyaway hair, harsh flat flash lighting",
                "open mouth, teeth, camera movement, extra people, wristwatch, bracelet, jewelry",
            ],
            "retry_prompts": {},
        },
        "states": states,
    }


def load_prompts(path: str | Path | None = None) -> dict:
    path = Path(path) if path else DEFAULT_PROMPT_PATH
    if not path.is_file():
        return _default_prompts()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise InputError(f"cannot parse prompt template {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise InputError(f"invalid prompt template: {path}")
    raw_states = data.get("states")
    if isinstance(raw_states, list):
        data["states"] = {
            str(item["id"]): item
            for item in raw_states
            if isinstance(item, dict) and item.get("id")
        }
    base = _default_prompts()
    base.update({k: v for k, v in data.items() if k not in {"states", "anchor"}})
    if isinstance(data.get("anchor"), dict):
        merged_anchor = dict(base.get("anchor", {}))
        merged_anchor.update(data["anchor"])
        base["anchor"] = merged_anchor
    for state in STATE_ORDER:
        merged = dict(base["states"].get(state, {}))
        merged.update((data.get("states") or {}).get(state, {}))
        base["states"][state] = merged
    base["_path"] = str(path)
    return base


def state_image_prompt(prompts: dict, state: str) -> str:
    item = prompts["states"][state]
    return _sanitize(item.get("image_prompt") or item.get("prompt") or "").strip()


def state_video_prompt(prompts: dict, state: str) -> str:
    item = prompts["states"][state]
    value = item.get("video_prompt_5seg")
    if isinstance(value, dict):
        order = [
            "camera_lock",
            "identity_environment_lock",
            "start_end_loop_constraint",
            "core_action",
            "strict_negative_constraints",
        ]
        parts = [str(value[k]).strip() for k in order if value.get(k)]
        return _sanitize("\n\n".join(parts))
    return _sanitize(value or "").strip()


def state_negative_prompt(prompts: dict, state: str) -> str:
    item = prompts["states"][state]
    neg_parts: list[str] = []
    base_neg = str(item.get("negative_prompt") or "").strip()
    if base_neg:
        neg_parts.append(base_neg)
    vp = item.get("video_prompt_5seg")
    if isinstance(vp, dict):
        strict_neg = str(vp.get("strict_negative_constraints") or "").strip()
        if strict_neg:
            neg_parts.append(strict_neg)
    return _sanitize("; ".join(neg_parts)).strip()


def _render_runtime_placeholders(text: str, *, duration_s: int, resolution: str) -> str:
    rendered = str(text or "")
    dur_str = f"{duration_s:.2f}s"
    settle_str = f"{max(0.5, duration_s - 0.8):.2f}s"
    rendered = rendered.replace("{{DURATION_S}}", dur_str)
    rendered = rendered.replace("{{SETTLE_S}}", settle_str)
    rendered = rendered.replace("{{RESOLUTION}}", resolution)
    if duration_s != 4:
        return_start = f"{max(0.5, duration_s - 0.6):.2f}s-{dur_str}"
        rendered = rendered.replace("3.50s-4.00s", return_start)
        rendered = rendered.replace("3.20s-4.00s", f"{settle_str}-{dur_str}")
        rendered = rendered.replace("3.20s", settle_str)
        rendered = rendered.replace("4.00s", dur_str)
    if resolution and resolution != "1080x1920":
        rendered = rendered.replace("1080x1920", resolution)
    return rendered


_CLOSED_LIPS_NEGATIVE_LOCK = (
    "open mouth, parted lips, talking, speaking, lip movement, jaw movement, "
    "teeth, toothy smile, grinning, laughing, yawning, shouting, "
    "张嘴, 说话, 讲话, 开口, 露齿, 露牙, 大笑, 咧嘴, 动嘴, 下巴动作, 背景闪变, 亮度跳变"
)


_VIDEO_BACKGROUND_LOCKS_ZH: dict[str, tuple[str, str]] = {
    "hologram_pure_black": (
        "背景严格锁定为均匀纯黑 #000000 虚空暗棚，全程无白墙、无灰雾、无地板线、无亮度跳变",
        "白色背景, 浅灰墙面, 明亮背景, 背景变色, 背景闪变, 背景闪烁",
    ),
    "hologram_dark": (
        "背景严格锁定为深海军蓝径向暗角全息暗棚，全程色彩与明暗稳定无跳变",
        "白色背景, 明亮影棚墙, 背景变色, 背景闪变",
    ),
    "studio_white": (
        "背景严格锁定为干净均匀的纯白无缝商业影棚，全程无变暗、无发灰、无闪烁",
        "黑色背景, 暗色影棚墙, 背景发灰, 背景变色, 背景闪变",
    ),
    "studio_light": (
        "背景严格锁定为干净均匀的浅灰蓝至中性灰无缝渐变影棚，全程色彩与明暗稳定无闪烁",
        "黑色背景, 背景变色, 背景闪变, 亮度跳变",
    ),
    "custom_background": (
        "背景严格锁定为首尾帧的自定义固定场景，全程静止无替换、无色偏、无亮度闪烁",
        "替换背景, 背景变色, 背景闪变, 亮度闪烁",
    ),
}


_VIDEO_BACKGROUND_LOCKS: dict[str, tuple[str, str]] = {
    "hologram_pure_black": (
        "Background lock: keep solid uniform pure pitch-black #000000 void background across every frame; "
        "never introduce a white wall, light gray studio backdrop, or brightness jump.",
        "white background, light gray studio wall, bright backdrop, background color shift, background flash, backdrop flicker",
    ),
    "hologram_dark": (
        "Background lock: keep the deep dark navy-black radial-vignette hologram studio backdrop unchanged across every frame; "
        "zero white wall or color shift.",
        "white background, bright studio wall, background color shift, background flash",
    ),
    "studio_white": (
        "Background lock: keep the clean pure-white seamless studio backdrop unchanged across every frame; "
        "zero darkening, gray wall shift, or flicker.",
        "black background, dark studio wall, background color shift, background flash",
    ),
    "custom_background": (
        "Background lock: keep the custom background 100% static and unchanged across every frame; "
        "zero background replacement, color shift, or brightness flash.",
        "background replacement, background color shift, background flash",
    ),
}


def _resolve_video_background_lock_zh(
    *,
    background_preset: str | None = None,
    has_custom_background: bool = False,
) -> tuple[str, str]:
    if has_custom_background:
        return _VIDEO_BACKGROUND_LOCKS_ZH["custom_background"]
    if background_preset and background_preset in _VIDEO_BACKGROUND_LOCKS_ZH:
        return _VIDEO_BACKGROUND_LOCKS_ZH[background_preset]
    return "", ""


def _resolve_video_background_lock(
    *,
    background_preset: str | None = None,
    has_custom_background: bool = False,
) -> tuple[str, str]:
    if has_custom_background:
        return _VIDEO_BACKGROUND_LOCKS["custom_background"]
    if background_preset and background_preset in _VIDEO_BACKGROUND_LOCKS:
        return _VIDEO_BACKGROUND_LOCKS[background_preset]
    return "", ""


def compile_video_prompt(
    prompts: dict,
    state: str,
    *,
    duration_s: int = 4,
    resolution: str = "1080x1920",
    provider_kind: str | None = None,
    max_chars: int | None = None,
    background_preset: str | None = None,
    has_custom_background: bool = False,
) -> tuple[str, str]:
    """Compile (positive_prompt, negative_prompt) for a state and target provider.

    - Dynamically substitutes `{{DURATION_S}}` and `{{RESOLUTION}}` (and adjusts 4.00s -> 5.00s).
    - Injects deterministic background lock directives for `hologram_pure_black`, `hologram_dark`,
      `studio_white`, or custom backgrounds in both positive and negative prompts.
    - For `aliyun_dashscope` (or when `max_chars` is specified), strips `strict_negative_constraints`
      into `negative_prompt` and compacts the positive prompt under `<= 800` chars while keeping
      the background lock intact.
    """
    item = prompts["states"][state]
    vp = item.get("video_prompt_5seg")
    neg = state_negative_prompt(prompts, state)
    neg = f"{_CLOSED_LIPS_NEGATIVE_LOCK}; {neg}" if neg else _CLOSED_LIPS_NEGATIVE_LOCK
    bg_pos, bg_neg = _resolve_video_background_lock(
        background_preset=background_preset,
        has_custom_background=has_custom_background,
    )
    if bg_neg:
        neg = f"{neg}; {bg_neg}" if neg else bg_neg

    effective_max = max_chars
    if provider_kind == "aliyun_dashscope" and effective_max is None:
        effective_max = 800

    if provider_kind == "aliyun_dashscope":
        core_action = ""
        if isinstance(vp, dict):
            core_action = str(vp.get("dashscope_core_action") or vp.get("core_action") or "").strip()
        elif isinstance(vp, str):
            core_action = vp.strip()
        core_action = core_action.rstrip("。，、；.,;")
        dur_str = f"{duration_s:.2f}s"
        settle_str = f"{max(0.5, duration_s - 0.8):.2f}s"
        bg_zh, bg_neg_zh = _resolve_video_background_lock_zh(
            background_preset=background_preset,
            has_custom_background=has_custom_background,
        )
        if bg_neg_zh:
            neg = f"{neg}; {bg_neg_zh}" if neg else bg_neg_zh
        bg_clause = bg_zh if bg_zh else "背景与首尾帧保持完全静止一致"
        compact = (
            f"固定机位竖屏{resolution}，{bg_clause}，与首尾帧人物容貌、发型、眼镜、服装和光影完全一致。"
            f"人物全程双唇轻抿紧闭成一条平静直线、神情沉稳专注、眼神直视镜头，面部下半区保持静止。"
            f"动作：{core_action}，{settle_str}前平滑回到初始站姿，{settle_str}至{dur_str}完全静止保持与尾帧一致。"
        )
        positive = _sanitize(_render_runtime_placeholders(compact, duration_s=duration_s, resolution=resolution))
        positive = re.sub(r"\s+", " ", positive).strip()
        limit = min(int(effective_max or 800), 800)
        if len(positive) > limit:
            positive = positive[: limit - 1].rstrip(" ,;.") + "。"
        return positive, neg

    if effective_max is not None:
        core_action = ""
        if isinstance(vp, dict):
            core_action = str(vp.get("core_action") or "").strip()
        elif isinstance(vp, str):
            core_action = vp.strip()
        dur_str = f"{duration_s:.2f}s"
        settle_str = f"{max(0.5, duration_s - 0.8):.2f}s"
        bg_clause = f" {bg_pos}" if bg_pos else ""
        compact = (
            f"SILENT MIME ONLY: lips stay sealed closed throughout, zero talking, zero lip or jaw movement, zero teeth. "
            f"Static camera {resolution} (9:16), {dur_str} 24fps. "
            f"Same face, hair, outfit, bare wrists, static background, direct eye contact. "
            f"Finish motion by {settle_str}, hold still in exact anchor pose {settle_str}-{dur_str}.{bg_clause} "
            f"Action: {core_action}"
        )
        positive = _sanitize(_render_runtime_placeholders(compact, duration_s=duration_s, resolution=resolution))
        positive = re.sub(r"\s+", " ", positive).strip()
        limit = min(int(effective_max or 800), 800)
        if len(positive) > limit:
            positive = positive[: limit - 1].rstrip(" ,;.") + "."
        return positive, neg

    positive = _render_runtime_placeholders(
        state_video_prompt(prompts, state),
        duration_s=duration_s,
        resolution=resolution,
    )
    if bg_pos:
        positive = f"{positive}\n\n{bg_pos}".strip() if positive else bg_pos
    return positive, neg


def anchor_framing_spec(
    prompts: dict,
    framing: Literal["half_body", "full_body"] = "half_body",
) -> dict[str, Any]:
    defaults = _default_prompts()["anchor"]["framing_specs"]
    specs = (prompts.get("anchor") or {}).get("framing_specs") or {}
    key = "full_body" if framing == "full_body" else "half_body"
    merged = dict(defaults[key])
    if isinstance(specs.get(key), dict):
        merged.update(specs[key])
    return merged


def anchor_prompt(
    prompts: dict,
    *,
    has_background_image: bool = False,
    framing: Literal["half_body", "full_body"] = "half_body",
    background_preset: Literal["hologram_pure_black", "hologram_dark", "studio_light", "studio_white"] = DEFAULT_BACKGROUND_PRESET,
) -> str:
    anchor_cfg = prompts.get("anchor") or {}
    if has_background_image:
        raw = anchor_cfg.get("custom_background_prompt") or anchor_cfg.get("image_prompt") or ""
        effective_preset = "custom_background"
    else:
        preset_key = background_preset if background_preset in BACKGROUND_PRESETS else DEFAULT_BACKGROUND_PRESET
        bg_presets = anchor_cfg.get("background_presets") or {}
        if isinstance(bg_presets, dict) and bg_presets.get(preset_key):
            raw = bg_presets[preset_key]
        elif preset_key == "studio_light":
            raw = anchor_cfg.get("default_studio_prompt") or anchor_cfg.get("image_prompt") or ""
        else:
            raw = (
                _default_prompts()["anchor"]["background_presets"].get(preset_key)
                or anchor_cfg.get("default_studio_prompt")
                or anchor_cfg.get("image_prompt")
                or ""
            )
        effective_preset = preset_key

    fspec = anchor_framing_spec(prompts, framing)
    framing_fragment = str(fspec.get("prompt_fragment") or "").strip()
    if framing == "full_body" and effective_preset in {"studio_light", "studio_white", "custom_background"}:
        ground_frag = str(fspec.get("ground_contact_fragment") or "").strip()
        if ground_frag:
            framing_fragment = f"{framing_fragment} {ground_frag}".strip()

    rim_zones = (
        "hair, shoulders, outer sleeves, dark trousers, and shoes"
        if framing == "full_body"
        else "hair, shoulders, and outer sleeves"
    )
    raw_str = str(raw or "").replace("{{RIM_ZONES}}", rim_zones)
    if "{{FRAMING_SPEC}}" in raw_str:
        raw_str = raw_str.replace("{{FRAMING_SPEC}}", framing_fragment)
    elif framing_fragment:
        raw_str = f"{raw_str.strip()} {framing_fragment}".strip()
    return _sanitize(raw_str).strip()


def anchor_negative_constraints(prompts: dict) -> list[str]:
    raw = (prompts.get("anchor") or {}).get("negative_constraints")
    if isinstance(raw, list):
        return [_sanitize(item).strip() for item in raw if str(item).strip()]
    if isinstance(raw, str) and raw.strip():
        return [_sanitize(raw).strip()]
    return []


def build_anchor_prompt_plan(
    prompts: dict,
    *,
    anchor_mode: Literal["auto", "upload", "generate"] = "auto",
    source_photo: str | Path | None = None,
    background_image: str | Path | None = None,
    anchor_image: str | Path | None = None,
    framing: Literal["half_body", "full_body"] = "half_body",
    background_preset: Literal["hologram_pure_black", "hologram_dark", "studio_light", "studio_white"] = DEFAULT_BACKGROUND_PRESET,
    dashscope_finish: str | None = None,
    scene_preset: str | None = None,
    anchor_pose: Literal["natural_hands", "folded_hands"] = DEFAULT_ANCHOR_POSE,
    use_standard_template: bool = False,
    provider_kind: str | None = None,
    image_model: str | None = None,
    use_relight_backdrop: bool | None = None,
    width: int = 1080,
    height: int = 1920,
) -> dict[str, Any]:
    """Build deterministic Step 0 anchor-preparation routing, reference order, and prompts."""
    if anchor_mode == "upload":
        resolved_mode: Literal["upload", "generate"] = "upload"
    elif anchor_mode == "generate":
        resolved_mode = "generate"
    else:
        resolved_mode = "upload" if anchor_image is not None else "generate"

    has_bg = background_image is not None
    background_mode: Literal["custom_background", "default_studio"] = (
        "custom_background" if has_bg else "default_studio"
    )
    resolved_bg_preset = (
        "custom_background"
        if has_bg
        else (background_preset if background_preset in BACKGROUND_PRESETS else DEFAULT_BACKGROUND_PRESET)
    )

    framing_spec = anchor_framing_spec(prompts, framing)
    active_standard_template = bool(
        resolved_mode == "generate" and framing in {"full_body", "half_body"} and use_standard_template
    )

    if resolved_mode == "upload":
        ref_path = str(anchor_image) if anchor_image is not None else (str(source_photo) if source_photo is not None else None)
        reference_images = [{"index": 1, "role": "anchor_image", "path": ref_path}]
        reference_order = ["anchor_image"]
        recipe: dict[str, Any] = {
            "positive_prompt": anchor_prompt(
                prompts, has_background_image=has_bg, framing=framing, background_preset=background_preset,
            ),
            "negative_constraints": anchor_negative_constraints(prompts),
            "review_gate": (
                "Run `avatar-pack precheck <anchor.png> --mode anchor` and confirm facial identity, "
                "closed lips (no teeth), bare wrists (no watch/jewelry), and lighting before generating 9-state videos."
            ),
        }
    elif active_standard_template:
        resolved_scene_id = scene_preset or DEFAULT_SCENE_PRESET
        is_hologram_bg = uses_studio_relight_backdrop(resolved_bg_preset) and not has_bg
        is_google = provider_kind in {"google_gflow", "google_gemini"}
        is_dashscope = provider_kind == "aliyun_dashscope" or dashscope_finish is not None
        if has_bg:
            wants_relight = False
            use_3ref = True
        elif is_hologram_bg:
            if use_relight_backdrop is not None:
                wants_relight = bool(use_relight_backdrop)
            elif is_google:
                # Google channels use 3-Ref [user_photo, standard_template, relight_backdrop] (T2/T3).
                wants_relight = True
            elif is_dashscope:
                # Qwen Image 3.0 Pro defaults to 2-Ref [user_photo, standard_template] (T1) for optimal skin & anti-glare.
                wants_relight = False
            else:
                wants_relight = False
            use_3ref = wants_relight
        else:
            wants_relight = False
            use_3ref = False

        scene_rendered = render_scene_anchor_prompt(
            resolved_scene_id,
            framing=framing,
            pose=anchor_pose,
            use_3ref=use_3ref,
            background=resolved_bg_preset,
        )
        reference_images = [
            {
                "index": 1,
                "role": "source_photo",
                "path": str(source_photo) if source_photo is not None else None,
            },
            {
                "index": 2,
                "role": "standard_template",
                "path": scene_rendered["standard_template_path"],
            },
        ]
        reference_order = ["source_photo", "standard_template"]
        if has_bg:
            reference_images.append(
                {
                    "index": 3,
                    "role": "background_image",
                    "path": str(background_image),
                }
            )
            reference_order.append("background_image")
        elif wants_relight:
            reference_images.append(
                {
                    "index": 3,
                    "role": "studio_relight_backdrop",
                    "path": f"builtin:{resolved_bg_preset}",
                }
            )
            reference_order.append("studio_relight_backdrop")

        recipe = {
            "scene_preset": scene_rendered["scene_preset"],
            "anchor_pose": scene_rendered["anchor_pose"],
            "use_standard_template": True,
            "standard_template_path": scene_rendered["standard_template_path"],
            "use_3ref": use_3ref,
            "uses_builtin_relight_backdrop": wants_relight,
            "positive_prompt": scene_rendered["positive_prompt"],
            "negative_constraints": scene_rendered["negative_constraints"],
            "review_gate": (
                "Review the master and working copy for identity, proportions, inferred details, "
                "lighting, hands and closed lips. Stop for user review. Never resubmit automatically."
                if dashscope_finish
                else (
                    "Run `avatar-pack precheck <anchor.png> --mode anchor` and confirm facial identity, "
                    "closed lips (no teeth), bare wrists (no watch/jewelry), and lighting before generating 9-state videos."
                )
            ),
        }
        if dashscope_finish:
            recipe["portrait_finish"] = dashscope_finish
            recipe["generation_parameters"] = generation_parameters(image_model)
    else:
        reference_images = [
            {
                "index": 1,
                "role": "source_photo",
                "path": str(source_photo) if source_photo is not None else None,
            }
        ]
        reference_order = ["source_photo"]
        if has_bg:
            reference_images.append(
                {
                    "index": 2,
                    "role": "background_image",
                    "path": str(background_image),
                }
            )
            reference_order.append("background_image")

        if dashscope_finish and resolved_mode == "generate":
            recipe = portrait_recipe(framing, resolved_bg_preset, dashscope_finish, model=image_model)
            if recipe.get("uses_builtin_relight_backdrop") and not has_bg:
                reference_images.append(
                    {
                        "index": 2,
                        "role": "studio_relight_backdrop",
                        "path": f"builtin:{resolved_bg_preset}",
                    }
                )
                reference_order.append("studio_relight_backdrop")
        else:
            recipe = {
                "positive_prompt": anchor_prompt(
                    prompts, has_background_image=has_bg, framing=framing, background_preset=background_preset,
                ),
                "negative_constraints": anchor_negative_constraints(prompts),
                "review_gate": (
                    "Run `avatar-pack precheck <anchor.png> --mode anchor` and confirm facial identity, "
                    "closed lips (no teeth), bare wrists (no watch/jewelry), and lighting before generating 9-state videos."
                ),
            }

    return {
        "step": "step0_anchor_preparation",
        "requested_anchor_mode": anchor_mode,
        "anchor_mode": resolved_mode,
        "background_mode": background_mode,
        "background_preset": resolved_bg_preset,
        "framing": framing,
        "framing_spec": {
            "framing": framing_spec["framing"],
            "label": framing_spec["label"],
            "height_coverage": framing_spec["height_coverage"],
            "headroom_pct": framing_spec["headroom_pct"],
            "footroom_pct": framing_spec["footroom_pct"],
            "face_target_px": framing_spec["face_target_px"],
        },
        "aspect_ratio": "9:16",
        "target_resolution": [width, height],
        "skip_generation": resolved_mode == "upload",
        "reference_order": reference_order,
        "reference_images": reference_images,
        **recipe,
    }
