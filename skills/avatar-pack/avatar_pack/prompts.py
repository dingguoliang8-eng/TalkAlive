from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal

from .dashscope_anchor import generation_parameters, portrait_recipe, uses_studio_relight_backdrop
from .errors import InputError
from .scenes import (
    DEFAULT_ANCHOR_POSE,
    DEFAULT_SCENE_PRESET,
    render_scene_anchor_prompt,
    scene_silent_states,
    scene_states,
)
from .spec import BACKGROUND_PRESETS, DEFAULT_BACKGROUND_PRESET, SILENT_STATES, STATE_ORDER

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
                "three_quarter": {
                    "framing": "three_quarter",
                    "label": "Three-Quarter Portrait (Mid-Thigh / Above-Knee Up, Full Hands In Frame)",
                    "height_coverage": "mid_thigh_above_knee_up",
                    "headroom_pct": "7%-9%",
                    "footroom_pct": None,
                    "face_target_px": "native face width >= 384 px (ideal >= 512 px) at 1080x1920",
                    "prompt_fragment": (
                        "Centered three-quarter (mid-thigh / above-knee up) vertical 9:16 (1080x1920) "
                        "composition at eye level: top headroom ~7%-9%, both shoulders, arms, and both hands "
                        "completely inside the frame without cropping fingers at the bottom edge, "
                        "and crisp large front-facing face with native face width >= 384 px (ideal >= 512 px) "
                        "at 1080x1920."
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
                    "eye/brow features, and unmistakable likeness (no face-swap, no generic influencer face). "
                    "PRIORITY 2 (commercial 85mm flagship portrait polish): sculpted 3-point lighting with 45-degree 5400K-5600K "
                    "key softbox (clean 2.2:1-3:1 facial tonal modeling, never flat frontal flash or paper-cutout lighting), "
                    "bright rested healthy youthful radiance, delicately refined luminous skin (visibly soften under-eye bags, "
                    "dark circles, nasolabial folds, and mouth dullness while keeping fine micro-texture — zero plastic waxy smoothing), "
                    "crisp eye catchlights, tamed hair, crisp collar, upright shoulders, and calm confident closed-lip poise. "
                    "BACKGROUND (TRANSPARENT HOLOGRAM PURE BLACK): Solid pure pitch-black #000000 seamless void background — "
                    "zero glow, zero gradient, zero gray haze, zero floor plane, zero horizon line, and zero cast shadow. "
                    "Add subtle crisp cool-white rim/edge separation light along {{RIM_ZONES}}. "
                    "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry."
                ),
                "hologram_dark": (
                    "Create a native 9:16 (1080x1920) vertical dark-studio portrait anchor from Image 1. "
                    "PRIORITY 1 (identity fidelity): strictly preserve authentic bone structure, facial proportions, "
                    "eye/brow features, and unmistakable likeness (no face-swap, no generic influencer face). "
                    "PRIORITY 2 (commercial 85mm flagship portrait polish): sculpted 3-point lighting with 45-degree 5400K-5600K "
                    "key softbox (clean 2.2:1-3:1 facial tonal modeling, never flat frontal flash or paper-cutout lighting), "
                    "bright rested healthy youthful radiance, delicately refined luminous skin (visibly soften under-eye bags, "
                    "dark circles, nasolabial folds, and mouth dullness while keeping fine micro-texture — zero plastic waxy smoothing), "
                    "crisp eye catchlights, tamed hair, crisp collar, upright shoulders, and calm confident closed-lip poise. "
                    "BACKGROUND (HOLOGRAM DARK STUDIO): Deep dark studio void fading to near-pure black (#000000-#050B14) "
                    "with zero horizon line split, restrained subtle deep-navy backlight glow behind subject, and crisp dual-side rim light. "
                    "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry."
                ),
                "studio_light": (
                    "Create a native 9:16 (1080x1920) vertical studio portrait anchor from Image 1. "
                    "PRIORITY 1 (identity fidelity): strictly preserve authentic bone structure, facial proportions, "
                    "eye/brow features, and unmistakable likeness (no face-swap, no generic influencer face). "
                    "PRIORITY 2 (commercial 85mm flagship portrait polish): sculpted 3-point lighting with 45-degree 5400K-5600K "
                    "key softbox (clean 2.2:1-3:1 facial tonal modeling, never flat frontal flash or paper-cutout lighting), "
                    "bright rested healthy youthful radiance, delicately refined luminous skin (visibly soften under-eye bags, "
                    "dark circles, nasolabial folds, and mouth dullness while keeping fine micro-texture — zero plastic waxy smoothing), "
                    "crisp eye catchlights, gentle hair rim light, tamed hair, crisp collar, upright shoulders, and calm confident closed-lip poise. "
                    "Upscale static light blue-gray to neutral-gray gradient studio backdrop with soft bokeh falloff. "
                    "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry, "
                    "zero clutter and zero drift."
                ),
                "studio_white": (
                    "Create a native 9:16 (1080x1920) vertical commercial white-studio portrait anchor from Image 1. "
                    "PRIORITY 1 (identity fidelity): strictly preserve authentic bone structure, facial proportions, "
                    "eye/brow features, and unmistakable likeness (no face-swap, no generic influencer face). "
                    "PRIORITY 2 (commercial 85mm flagship portrait polish): sculpted 3-point lighting with 45-degree 5400K-5600K "
                    "key softbox (clean 2.2:1-3:1 facial tonal modeling, never flat frontal flash or paper-cutout lighting), "
                    "bright rested healthy youthful radiance, delicately refined luminous skin (visibly soften under-eye bags, "
                    "dark circles, nasolabial folds, and mouth dullness while keeping fine micro-texture — zero plastic waxy smoothing), "
                    "crisp eye catchlights, tamed hair, crisp collar, upright shoulders, and calm confident closed-lip poise. "
                    "Clean seamless pure-white commercial studio cyclorama backdrop with soft natural ground contact shadows. "
                    "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry, "
                    "zero clutter and zero drift."
                ),
                "green_screen": (
                    "Create a native 9:16 (1080x1920) vertical chroma-key green-screen portrait anchor from Image 1. "
                    "PRIORITY 1 (identity fidelity): strictly preserve authentic bone structure, facial proportions, "
                    "eye/brow features, and unmistakable likeness (no face-swap, no generic influencer face). "
                    "PRIORITY 2 (commercial 85mm flagship portrait polish): sculpted 3-point lighting with 45-degree 5400K-5600K "
                    "key softbox (clean 2.2:1-3:1 facial tonal modeling, never flat frontal flash or paper-cutout lighting), "
                    "bright rested healthy youthful radiance, delicately refined luminous skin (visibly soften under-eye bags, "
                    "dark circles, nasolabial folds, and mouth dullness while keeping fine micro-texture — zero plastic waxy smoothing), "
                    "crisp eye catchlights, tamed hair, crisp collar, upright shoulders, and calm confident closed-lip poise. "
                    "BACKGROUND (PURE MATTE GREEN SCREEN): Evenly lit uniform matte pure chroma-key green screen #00FF00 — "
                    "zero wrinkles, zero vignette, zero horizon line, zero specular glare, and zero hard cast shadow. "
                    "Add restrained warm-neutral rim separation light along {{RIM_ZONES}} to prevent green color spill; "
                    "strictly avoid green, cyan, olive, or mint clothing and reflective accessories. "
                    "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry."
                ),
            },
            "default_studio_prompt": (
                "Create a native 9:16 (1080x1920) vertical studio portrait anchor from Image 1. "
                "PRIORITY 1 (identity fidelity): strictly preserve authentic bone structure, facial proportions, "
                "eye/brow features, and unmistakable likeness (no face-swap, no generic influencer face). "
                "PRIORITY 2 (commercial 85mm flagship portrait polish): sculpted 3-point lighting with 45-degree 5400K-5600K "
                "key softbox (clean 2.2:1-3:1 facial tonal modeling, never flat frontal flash or paper-cutout lighting), "
                "bright rested healthy youthful radiance, delicately refined luminous skin (visibly soften under-eye bags, "
                "dark circles, nasolabial folds, and mouth dullness while keeping fine micro-texture — zero plastic waxy smoothing), "
                "crisp eye catchlights, gentle hair rim light, tamed hair, crisp collar, upright shoulders, and calm confident closed-lip poise. "
                "Upscale static light blue-gray to neutral-gray gradient studio backdrop with soft bokeh falloff. "
                "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry, "
                "zero clutter and zero drift."
            ),
            "custom_background_prompt": (
                "Create a native 9:16 (1080x1920) vertical portrait anchor from Image 1 naturally integrated into "
                "the custom background in Image 2. PRIORITY 1 (identity fidelity): strictly preserve authentic bone "
                "structure, facial proportions, eye/brow features, unmistakable likeness, and exact outfit of Image 1 "
                "(no face-swap, no generic influencer face). PRIORITY 2 (commercial 85mm flagship portrait polish): "
                "sculpted 3-point lighting with matched 45-degree 5400K-5600K key softbox (clean 2.2:1-3:1 facial tonal modeling), "
                "bright rested healthy youthful radiance, delicately refined luminous skin (visibly soften under-eye bags, "
                "dark circles, nasolabial folds, and mouth dullness while keeping fine micro-texture — zero plastic waxy smoothing), "
                "crisp eye catchlights, gentle rim light, tamed hair, "
                "crisp collar/garment, upright relaxed shoulders, and calm confident closed-lip warmth. "
                "Locked static camera perspective and cohesive edge ambient wrap light matching Image 2 (no harsh cutout or sticker look). "
                "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry."
            ),
            "negative_constraints": [
                "over-smoothed plastic waxy skin, heavy beauty filter, generic influencer face, altered bone structure",
                "tired sallow complexion, eye bags, dark circles, tear troughs, harsh nasolabial folds, coarse pores, rough grainy skin, dull shadows around mouth",
                "sloppy posture, messy flyaway hair, harsh flat frontal flash lighting, paper-cutout look",
                "open mouth, teeth, camera movement, extra people, wristwatch, bracelet, jewelry",
            ],
            "demo_casting_hard_base": "",
            "demo_casting_default_backgrounds": {},
            "demo_casting_backgrounds": {},
            "demo_casting_default_poses": {},
            "demo_casting_poses": {},
            "demo_casting_presets": {},
            "retry_prompts": {},
        },
        "states": states,
    }


def load_prompts(
    path: str | Path | None = None,
    *,
    scene_preset: str | None = None,
    scenes_root: Path | None = None,
) -> dict:
    path = Path(path) if path else DEFAULT_PROMPT_PATH
    if not path.is_file():
        base = _default_prompts()
    else:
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

    if scene_preset:
        try:
            custom_states = scene_states(scene_preset, scenes_root=scenes_root)
        except InputError:
            custom_states = []
        if custom_states:
            base["scene_preset"] = scene_preset
            base["state_order"] = [s["id"] for s in custom_states]
            base["silent_states"] = sorted(scene_silent_states(scene_preset, scenes_root=scenes_root))
            for item in custom_states:
                sid = item["id"]
                merged = dict(base["states"].get(sid, {}))
                merged.setdefault("id", sid)
                merged.setdefault("label", item.get("label_en") or item.get("label_zh") or sid)
                merged.update(item)
                base["states"][sid] = merged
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


def state_negative_prompt(prompts: dict, state: str, *, include_strict: bool = True) -> str:
    item = prompts["states"][state]
    neg_parts: list[str] = []
    base_neg = str(item.get("negative_prompt") or "").strip()
    if base_neg:
        neg_parts.append(base_neg)
    if include_strict:
        vp = item.get("video_prompt_5seg")
        if isinstance(vp, dict):
            strict_neg = str(vp.get("strict_negative_constraints") or "").strip()
            if strict_neg:
                neg_parts.append(strict_neg)
    return _sanitize("; ".join(neg_parts)).strip()


def _dedupe_negative_prompt(neg: str, *, strip_cjk: bool = False) -> str:
    seen: set[str] = set()
    tokens: list[str] = []
    for raw in re.split(r"[,;]+", neg):
        tok = raw.strip()
        if not tok:
            continue
        if strip_cjk and re.search(r"[\u4e00-\u9fff]", tok):
            continue
        key = tok.lower()
        if key not in seen:
            seen.add(key)
            tokens.append(tok)
    return ", ".join(tokens)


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


_TRAILING_RETURN_CLAUSE_RE = re.compile(
    r"[，,、；;]?\s*(?:随后|然后|最后|之后|动作完成后)\s*(?:平滑|顺滑|缓缓)?地?"
    r"(?:(?:回到|落回|放回|回落到|回落至|回归)(?:(?:初始|原始|起始)?(?:站姿|姿态|姿势|位置)|身侧|平静神态)|回正|收回)\s*$"
)


def _strip_trailing_return_clause(action: str) -> str:
    """Drop a trailing "随后平滑回到初始站姿"-style clause from a core action.

    The DashScope compilers already append their own timed return clause
    (``{settle}前平滑回到初始站姿``), so keeping the scene's copy would repeat it.
    """
    stripped = _TRAILING_RETURN_CLAUSE_RE.sub("", action).rstrip("。，、；.,; ")
    return stripped or action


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
    "green_screen": (
        "背景严格锁定为均匀柔光哑光纯绿幕 #00FF00，全程无褶皱、无暗角、无闪烁、无绿边溢色",
        "白色背景, 黑色背景, 绿幕褶皱, 渐变绿, 脚底绿影, 发丝泛绿, 绿边溢色, 背景变色, 背景闪变, 亮度跳变",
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
    "green_screen": (
        "Background lock: keep solid uniform matte pure chroma-key green screen #00FF00 across every frame; "
        "zero wrinkles, zero vignette, zero cast shadow, zero green spill, and zero brightness flicker.",
        "white background, black background, wrinkled green screen, gradient green, green spill on hair, green halo, background color shift, background flash, backdrop flicker",
    ),
    "custom_background": (
        "Background lock: keep the custom background 100% static and unchanged across every frame; "
        "zero background replacement, color shift, or brightness flash.",
        "background replacement, background color shift, background flash",
    ),
}


_DASHSCOPE_AWAKE_NEGATIVE_LOCK = (
    "closed eyes, closed eyes held, squinting, sleepy eyes, 闭眼, 眯眼, 长时间闭眼, 困倦眼"
)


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


def _compile_stylized_3d_video_prompt(
    prompts: dict,
    state: str,
    *,
    duration_s: int,
    resolution: str,
    provider_kind: str | None,
    max_chars: int | None,
    background_preset: str | None,
    has_custom_background: bool,
    lip_mode: Literal["auto", "closed_lips", "animated_talk"],
) -> tuple[str, str]:
    """Compile (positive_prompt, negative_prompt) for `stylized_3d` 3D cartoon / IP mode."""
    effective_lip_mode = "animated_talk" if lip_mode == "auto" else lip_mode
    silent_set = set(prompts.get("silent_states", SILENT_STATES))
    is_silent = state in silent_set
    animated_talk = effective_lip_mode == "animated_talk" and not is_silent

    item = prompts["states"][state]
    vp = item.get("video_prompt_5seg")
    action_zh = ""
    action_en = ""
    if isinstance(vp, dict):
        action_zh = str(vp.get("stylized_3d_core_action_zh") or vp.get("dashscope_core_action") or "").strip()
        action_en = str(vp.get("stylized_3d_core_action_en") or vp.get("core_action") or "").strip()
    elif isinstance(vp, str):
        action_zh = action_en = vp.strip()
    action_zh = _strip_trailing_return_clause(action_zh.rstrip("。，、；.,;")) if action_zh else ""
    action_zh = action_zh or "自然流畅的3D卡通角色动作"
    action_en = action_en.rstrip(".,;") or "natural lively 3D cartoon character gesture"

    dur_str = f"{duration_s:.2f}s"
    talk_end = f"{max(1.0, duration_s - 1.0):.2f}s"
    close_start = f"{max(1.0, duration_s - 0.8):.2f}s"
    close_end = f"{max(1.2, duration_s - 0.6):.2f}s"

    is_dashscope = provider_kind == "aliyun_dashscope"
    bg_pos_zh, bg_neg_zh = _resolve_video_background_lock_zh(
        background_preset=background_preset,
        has_custom_background=has_custom_background,
    )
    bg_pos_en, bg_neg_en = _resolve_video_background_lock(
        background_preset=background_preset,
        has_custom_background=has_custom_background,
    )

    neg_parts: list[str] = [
        "realistic human, photorealistic skin, changed head-to-body ratio, elongated proportions, "
        "missing accessories, removed goggles, removed wristband, removed bracelet, removed gloves, altered logo, "
        "camera movement, zoom, pan, tilt, background drift, flicker, "
        "写实真人, 真实皮肤, 比例拉长, 头身比改变, 丢失配饰, 删除护目镜, 删除手环, 删除手套, 镜头晃动, 变焦, 背景闪变"
    ]
    if not animated_talk:
        neg_parts.insert(0, _CLOSED_LIPS_NEGATIVE_LOCK)
    else:
        neg_parts.append(
            "open mouth at final frame, exaggerated wide O-mouth, exaggerated teeth, grimacing, "
            "excessive toothy grin, 尾帧张嘴, 结束未闭嘴, 大张O型嘴, 夸张龇牙, 过度露齿"
        )
    if bg_neg_en:
        neg_parts.append(bg_neg_en)
    if bg_neg_zh:
        neg_parts.append(bg_neg_zh)
    neg = "; ".join(neg_parts)

    if is_dashscope:
        bg_clause = bg_pos_zh if bg_pos_zh else "背景与首尾帧保持完全静止一致"
        if animated_talk:
            mouth_and_timing = (
                f"0.40s至{talk_end}中段自然生动地卡通动嘴说话并配合手势，口型自然克制（禁大张O型嘴、禁夸张龇牙或过度露齿），"
                f"{close_start}至{close_end}平滑闭唇成友善微笑且双手回落至初始站姿，"
                f"{close_end}至{dur_str}自然放松回归与尾帧一致的闭唇锚点。"
            )
        else:
            mouth_and_timing = (
                f"全程保持闭唇友善微笑（不张嘴、不说话），{close_start}前平滑回到初始站姿，"
                f"{close_start}至{dur_str}自然放松回归与尾帧一致的闭唇锚点。"
            )
        positive = (
            f"固定机位竖屏{resolution}，原生30fps流畅3D卡通动画，{bg_clause}。"
            f"严格锁定首尾帧3D卡通角色的PBR材质质感、原始头身比与全部原有配饰图案"
            f"（护目镜、手环、手套、服装印字等完整保留不丢失）。"
            f"动作：{action_zh}。{mouth_and_timing}"
        )
        positive = _sanitize(re.sub(r"\s+", " ", positive)).strip()
        limit = min(int(max_chars or 800), 800)
        if len(positive) > limit:
            positive = positive[: limit - 1].rstrip(" ,;.") + "。"
        return positive, neg

    bg_clause_en = f" {bg_pos_en}" if bg_pos_en else " Keep the background 100% static and identical to the start/end anchor frames."
    if animated_talk:
        mouth_en = (
            f"During 0.40s-{talk_end}, animate natural expressive 3D cartoon talking mouth movements synchronized with the gesture; "
            f"keep mouth shapes natural and restrained (no exaggerated wide O-mouth, no grimacing, no excessive teeth showing). "
            f"During {close_start}-{close_end}, smoothly close the lips into a gentle friendly smile and return both arms naturally to the initial standing pose. "
            f"Naturally settle during {close_end}-{dur_str} into the relaxed closed-lip end anchor pose."
        )
    else:
        mouth_en = (
            f"Keep lips gently closed in a friendly smile throughout (no talking, no open mouth). "
            f"Finish returning smoothly to the initial standing pose by {close_start}, "
            f"and naturally settle during {close_start}-{dur_str} into the relaxed closed-lip end anchor pose."
        )
    positive = (
        f"Static locked camera, vertical {resolution} (9:16), {dur_str} smooth 30fps stylized 3D cartoon/Pixar PBR animation. "
        f"Strictly preserve the exact character identity, original head-to-body proportions, 3D PBR shading, and ALL original accessories and markings "
        f"(goggles, wristbands, gloves, outfit prints — never remove or alter them, never turn realistic human). "
        f"Action: {action_en}. {mouth_en}{bg_clause_en}"
    )
    positive = _sanitize(re.sub(r"\s+", " ", positive)).strip()
    if max_chars is not None:
        limit = min(int(max_chars), 800)
        if len(positive) > limit:
            positive = positive[: limit - 1].rstrip(" ,;.") + "."
    return positive, neg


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
    avatar_style: Literal["realistic", "stylized_3d"] = "realistic",
    lip_mode: Literal["auto", "closed_lips", "animated_talk"] = "auto",
) -> tuple[str, str]:
    """Compile (positive_prompt, negative_prompt) for a state and target provider.

    - Dynamically substitutes `{{DURATION_S}}` and `{{RESOLUTION}}` (and adjusts 4.00s -> 5.00s).
    - Injects deterministic background lock directives for `hologram_pure_black`, `hologram_dark`,
      `studio_white`, or custom backgrounds in both positive and negative prompts.
    - For `aliyun_dashscope` (or when `max_chars` is specified), strips `strict_negative_constraints`
      into `negative_prompt` and compacts the positive prompt under `<= 800` chars while keeping
      the background lock intact.
    - For `avatar_style="stylized_3d"`, switches to 3D cartoon/IP templates preserving original
      proportions and accessories, with silent-state closed lips and speaking-state animated talk
      (when `effective_lip_mode == "animated_talk"`).
    """
    if avatar_style == "stylized_3d":
        return _compile_stylized_3d_video_prompt(
            prompts,
            state,
            duration_s=duration_s,
            resolution=resolution,
            provider_kind=provider_kind,
            max_chars=max_chars,
            background_preset=background_preset,
            has_custom_background=has_custom_background,
            lip_mode=lip_mode,
        )
    item = prompts["states"][state]
    vp = item.get("video_prompt_5seg")
    use_clean_neg = provider_kind in {"aliyun_dashscope", "google_gflow"}
    neg = state_negative_prompt(prompts, state, include_strict=not use_clean_neg)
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
        core_action = _strip_trailing_return_clause(core_action.rstrip("。，、；.,;"))
        dur_str = f"{duration_s:.2f}s"
        bg_zh, bg_neg_zh = _resolve_video_background_lock_zh(
            background_preset=background_preset,
            has_custom_background=has_custom_background,
        )
        if bg_neg_zh:
            neg = f"{neg}; {bg_neg_zh}" if neg else bg_neg_zh
        neg = f"{neg}; {_DASHSCOPE_AWAKE_NEGATIVE_LOCK}"
        bg_clause = bg_zh if bg_zh else "背景与首尾帧保持完全静止一致"
        compact = (
            f"固定机位竖屏{resolution}，{dur_str}，{bg_clause}，与首尾帧人物容貌、发型、面部配饰、服装和光影一致。"
            f"人物全程双眼清醒睁开、眼神明亮平视直视镜头、双唇轻抿闭合、下颌放松、神情自然。"
            f"动作：{core_action}，动作结束后柔和回到初始站姿，与尾帧自然衔接。"
        )
        positive = _sanitize(_render_runtime_placeholders(compact, duration_s=duration_s, resolution=resolution))
        positive = re.sub(r"\s+", " ", positive).strip()
        limit = min(int(effective_max or 800), 800)
        if len(positive) > limit:
            positive = positive[: limit - 1].rstrip(" ,;.") + "。"
        return positive, _dedupe_negative_prompt(neg)

    if provider_kind == "google_gflow":
        core_action = ""
        if isinstance(vp, dict):
            core_action = str(vp.get("core_action") or "").strip()
        elif isinstance(vp, str):
            core_action = vp.strip()
        # Strip exact timestamp ranges and trailing return clauses to avoid duplication/truncation
        core_action = re.sub(
            r"\bbetween\s+\d+(?:\.\d+)?s\s+and\s+\d+(?:\.\d+)?s,?\s*",
            "",
            core_action,
            flags=re.IGNORECASE,
        )
        core_action = re.sub(r"\brelaxed\b", "natural", core_action, flags=re.IGNORECASE)
        core_action = re.sub(r"\s*\([^)]*(?:wrist spinning|yaw|no talking)[^)]*\)", "", core_action, flags=re.IGNORECASE)
        core_action = re.sub(
            r",?\s*(?:then\s+)?smoothly\s+return(?:ing)?\s+to\s+(?:the\s+)?(?:neutral|exact|anchor)\s+[^.]*\.?",
            "",
            core_action,
            flags=re.IGNORECASE,
        )
        core_action = re.sub(r"\s+", " ", core_action).strip().rstrip(".,;")
        # Remove smile tokens that can trigger prominent-people filters on Flow video frames
        core_action = re.sub(r"\b(?:warm\s+|gentle\s+|soft\s+|slight\s+)?smil(?:e|ing)\b", "calm pleasant expression", core_action, flags=re.IGNORECASE)
        bg_clause = f" {bg_pos}" if bg_pos else " Static background unchanged."
        if state == "idle":
            action_sentence = ""
            head_clause = "Visible soft chest and shoulder breathing, natural subtle head micro-motion, one quick natural blink opening immediately. "
        elif state == "welcome":
            action_sentence = (
                "Only the arm on the left side of the image lifts smoothly to shoulder height in a "
                "natural, generous open-palm welcoming wave with bare wrist clearly away from the face; "
                "the opposite arm stays resting calmly in its starting position. "
            )
            head_clause = (
                "Head and neck stay completely level and still with zero nodding and zero bowing. "
                "Visible soft chest breathing and one quick natural blink opening immediately. "
            )
        elif state == "nod":
            action_sentence = (
                "Performs a tiny, barely perceptible upright nod (chin moves down only about 1 centimeter "
                "and returns immediately), keeping the face flat and strictly frontal toward the lens with "
                "no bowing, no downward head tilt, and eyes never looking down. "
                "Arms stay resting calmly in their starting position. "
            )
            head_clause = (
                "Neutral calm lips gently closed, zero smile. "
                "Visible soft chest breathing and one quick natural blink opening immediately. "
            )
        elif state in {"explain_left", "explain_right"}:
            side = "left" if state == "explain_left" else "right"
            action_sentence = (
                f"Keeps head, face, and eyes facing straight forward into the camera without turning the head. "
                f"Only the arm on the {side} side of the image bends at the elbow and lifts smoothly to "
                f"mid-chest height with an open palm gesture below chin level; "
                f"the opposite arm stays resting calmly in its starting position. "
            )
            head_clause = "Visible soft chest breathing and one quick natural blink opening immediately. "
        else:
            action_sentence = f"{core_action}. "
            head_clause = (
                "Visible soft chest and shoulder breathing, natural subtle head micro-motion, "
                "one quick natural blink opening immediately. "
            )
        compact = (
            f"Static camera,{bg_clause} "
            f"Stays wide awake looking straight into the lens with bright steady eyes and lips gently closed. "
            f"{head_clause}"
            f"{action_sentence}"
            f"Smoothly return to exact anchor pose with eyes open and lips closed."
        )
        positive = _sanitize(_render_runtime_placeholders(compact, duration_s=duration_s, resolution=resolution))
        positive = re.sub(r"\s+", " ", positive).strip()
        # Keep gflow negative prompt clean deduplicated English only (no CJK or code tokens)
        gflow_neg = _dedupe_negative_prompt(neg, strip_cjk=True)
        neg_low = gflow_neg.lower()
        extras = [t for t in ("closed eyes held", "sleepy eyes") if t not in neg_low]
        if extras:
            gflow_neg = ", ".join([gflow_neg, *extras]) if gflow_neg else ", ".join(extras)
        limit = min(int(effective_max or 800), 800)
        if len(positive) > limit:
            positive = positive[: limit - 1].rstrip(" ,;.") + "."
        return positive, gflow_neg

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
    framing: Literal["half_body", "three_quarter", "full_body"] = "half_body",
) -> dict[str, Any]:
    defaults = _default_prompts()["anchor"]["framing_specs"]
    specs = (prompts.get("anchor") or {}).get("framing_specs") or {}
    key = framing if framing in {"full_body", "three_quarter", "half_body"} else "half_body"
    merged = dict(defaults[key])
    if isinstance(specs.get(key), dict):
        merged.update(specs[key])
    return merged


def anchor_prompt(
    prompts: dict,
    *,
    has_background_image: bool = False,
    framing: Literal["half_body", "three_quarter", "full_body"] = "half_body",
    background_preset: Literal[
        "hologram_pure_black", "hologram_dark", "studio_light", "studio_white", "green_screen"
    ] = DEFAULT_BACKGROUND_PRESET,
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


def _format_pct(ratio: float) -> str:
    pct = ratio * 100.0
    return f"{int(round(pct))}%" if abs(pct - round(pct)) < 1e-6 else f"{pct:.1f}%"


def demo_casting_prompt(
    prompts: dict,
    archetype: str | None = None,
    *,
    background_preset: str | None = None,
    pose_preset: str | None = None,
    pose_description: str | None = None,
    subject_description: str | None = None,
    framing_ratios: tuple[float, float, float] | None = None,
) -> str:
    """Compose a zero-source-photo casting anchor prompt using 4 decoupled layers:

    1. Persona & framing layer: built-in ``demo_casting_presets`` archetype or
       user-supplied ``subject_description`` (``cast`` mode).
    2. Pose layer: decoupled ``demo_casting_poses`` preset (0-degree straight-on I2V-safe
       stance by default, optional ``framing_ratios=(headroom, fill, footroom)`` defaulting
       to ``(0.04, 0.92, 0.04)`` for full-body poses) or user-supplied ``pose_description``.
    3. Background layer: ``demo_casting_backgrounds`` (bright showroom / light-grey studio
       default for demos; ``hologram_pure_black`` opt-in with contrast hint).
    4. Immutable engineering hard base (``demo_casting_hard_base``: 9:16, closed lips,
       bare wrists, zero watch/necklace/brooch, refined rested lighting/skin).
    """
    anchor = prompts.get("anchor") or {}
    presets = anchor.get("demo_casting_presets") or {}
    backgrounds = anchor.get("demo_casting_backgrounds") or {}
    default_bgs = anchor.get("demo_casting_default_backgrounds") or {}
    poses = anchor.get("demo_casting_poses") or {}
    default_poses = anchor.get("demo_casting_default_poses") or {}
    hard_base = _sanitize(anchor.get("demo_casting_hard_base") or "").strip()

    custom_subject = _sanitize(subject_description or "").strip()
    if custom_subject:
        subject_text = custom_subject
        if archetype and archetype in presets and not background_preset:
            bg_key = str(default_bgs.get(archetype) or "showroom_bright")
        else:
            bg_key = str(background_preset or "showroom_bright").strip()
        if archetype and archetype in presets and not pose_preset:
            pose_key = str(default_poses.get(archetype) or "full_body_natural")
        else:
            pose_key = str(pose_preset or "full_body_natural").strip()
    else:
        if not archetype or archetype not in presets or not str(presets[archetype]).strip():
            supported = ", ".join(sorted(presets.keys())) or "none"
            raise InputError(f"unknown demo casting archetype '{archetype}' (available: {supported})")
        subject_text = _sanitize(presets[archetype]).strip()
        bg_key = str(background_preset or default_bgs.get(archetype) or "showroom_bright").strip()
        pose_key = str(pose_preset or default_poses.get(archetype) or "full_body_natural").strip()

    custom_pose = _sanitize(pose_description or "").strip()
    if custom_pose:
        pose_text = custom_pose if custom_pose.upper().startswith("POSE:") else f"POSE: {custom_pose}"
    else:
        if pose_key not in poses or not str(poses[pose_key]).strip():
            supported_poses = ", ".join(sorted(poses.keys())) or "none"
            raise InputError(f"unknown demo casting pose '{pose_key}' (available: {supported_poses})")
        pose_text = _sanitize(poses[pose_key]).strip()

    if framing_ratios is not None:
        if len(framing_ratios) != 3 or any(r < 0 for r in framing_ratios) or framing_ratios[1] <= 0.1 or abs(sum(framing_ratios) - 1.0) > 0.02:
            raise InputError("framing_ratios must be (headroom, fill, footroom) non-negative values summing to 1.0")
        hr, fr, br = framing_ratios
        framing_clause = (
            f"Locked vertical framing: exact {_format_pct(hr)} top headroom above hair crown, "
            f"{_format_pct(fr)} full-body height (head-to-sole), and {_format_pct(br)} clean floor margin below both shoe soles."
        )
        if "Locked vertical framing:" in pose_text:
            pose_text = re.sub(r"Locked vertical framing:[^.]*\.", framing_clause, pose_text, count=1)
        else:
            pose_text = f"{pose_text} {framing_clause}"

    if bg_key not in backgrounds or not str(backgrounds[bg_key]).strip():
        supported_bgs = ", ".join(sorted(backgrounds.keys())) or "none"
        raise InputError(f"unknown demo casting background '{bg_key}' (available: {supported_bgs})")
    bg_text = _sanitize(backgrounds[bg_key]).strip()

    parts = [p for p in (subject_text, pose_text, bg_text, hard_base) if p]
    return " ".join(parts)


def _stylized_3d_anchor_recipe(
    *,
    framing: Literal["half_body", "three_quarter", "full_body"],
    resolved_bg_preset: str,
    has_bg: bool,
    is_dashscope: bool,
    dashscope_finish: str | None,
    image_model: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build dedicated 3D cartoon / IP Step 0 anchor recipe (never injects realistic human templates)."""
    if framing == "full_body":
        framing_spec = {
            "framing": "full_body",
            "label": "Stylized 3D Full-Body Safe Box (Tier A: H 72%-76%, W <= 68%)",
            "height_coverage": "72%-76% (max width <= 68%)",
            "headroom_pct": ">=16%",
            "footroom_pct": "8%",
            "face_target_px": "stylized 3D IP (preserve native head-to-body ratio)",
        }
        framing_zh = "全身正面站姿居中构图：角色总高度占画幅 72%–76%，最大宽度 ≤68%，脚底留白约 8%，左右各留 ≥16% 安全边距，头顶留白 ≥16%，确保抬手挥手绝不出画"
        framing_en = (
            "Centered full-body vertical 9:16 composition: character height fills 72%-76% of frame height, "
            "maximum width <= 68% of frame width, ~8% bottom margin below shoes, >= 16% margin on left and right, "
            "and >= 16% top headroom so arm gestures never clip outside the frame."
        )
    elif framing == "three_quarter":
        framing_spec = {
            "framing": "three_quarter",
            "label": "Stylized 3D Three-Quarter Safe Box (Mid-Thigh Up, W <= 72%, Top >= 12%)",
            "height_coverage": "mid_thigh_above_knee_up (max width <= 72%)",
            "headroom_pct": ">=12%",
            "footroom_pct": None,
            "face_target_px": "stylized 3D IP (preserve native head-to-body ratio)",
        }
        framing_zh = "七分身正面居中构图（大腿中段/膝上）：角色最大宽度 ≤72%，头顶留白 ≥12%，双肩与双手完整保留在安全框内"
        framing_en = (
            "Centered three-quarter (mid-thigh / above-knee up) vertical 9:16 composition: "
            "maximum character width <= 72% of frame width, top headroom >= 12%, "
            "both shoulders and hands completely inside the frame with generous side margins."
        )
    else:
        framing_spec = {
            "framing": "half_body",
            "label": "Stylized 3D Half-Body Safe Box (W <= 72%, Top >= 12%)",
            "height_coverage": "half_body (max width <= 72%)",
            "headroom_pct": ">=12%",
            "footroom_pct": None,
            "face_target_px": "stylized 3D IP (preserve native head-to-body ratio)",
        }
        framing_zh = "半身正面居中构图：角色最大宽度 ≤72%，头顶留白 ≥12%，双手与肩部完整保留在安全框内"
        framing_en = (
            "Centered half-body vertical 9:16 composition: maximum character width <= 72% of frame width, "
            "top headroom >= 12%, both shoulders and hands completely inside the frame with generous side margins."
        )

    bg_map_zh = {
        "hologram_pure_black": "纯黑 #000000 无缝虚空背景，零灰雾、零渐变、零地板线、零投射阴影",
        "hologram_dark": "深海军蓝暗调径向暗角全息影棚背景，边缘自然渐暗至近纯黑，无杂物",
        "studio_white": "干净均匀的纯白无缝商业影棚背景，角色脚底带极轻柔自然接触阴影",
        "studio_light": "干净均匀的浅灰蓝至中性灰无缝渐变影棚背景，无杂物",
        "green_screen": "均匀柔光哑光纯绿幕 #00FF00 抠像背景，无褶皱、无暗角、无地平线、无反光、无脚底硬阴影，微暖/中性轮廓光防绿边溢色，强避绿色/青色系衣物与配饰",
        "custom_background": "自然融入图2的自定义静态背景中，边缘环境光融合自然、无生硬贴纸感",
    }
    bg_map_en = {
        "hologram_pure_black": "Solid pure pitch-black #000000 seamless void background — zero gray haze, zero gradient, zero floor line, and zero cast shadow.",
        "hologram_dark": "Deep dark navy-black radial-vignette hologram studio backdrop fading to near-black edges, zero clutter.",
        "studio_white": "Clean seamless pure-white commercial studio cyclorama backdrop with subtle soft ground-contact shadow.",
        "studio_light": "Clean uniform light blue-gray to neutral-gray gradient studio backdrop with zero clutter.",
        "green_screen": "Evenly lit uniform matte pure chroma-key green screen #00FF00 backdrop — zero wrinkles, zero vignette, zero horizon line, zero specular reflection, and restrained neutral rim light to prevent green spill (strictly avoid green/cyan garments or accessories).",
        "custom_background": "Naturally integrated into the custom static background in Image 2 with cohesive ambient edge wrap light and no harsh sticker cutout.",
    }
    bg_zh = bg_map_zh["custom_background"] if has_bg else bg_map_zh.get(resolved_bg_preset, bg_map_zh["hologram_pure_black"])
    bg_en = bg_map_en["custom_background"] if has_bg else bg_map_en.get(resolved_bg_preset, bg_map_en["hologram_pure_black"])

    if is_dashscope:
        pos = (
            f"以图1中的3D卡通/IP角色为唯一基准，生成一张 9:16 竖屏（1080x1920）标准定妆锚点图。"
            f"100% 严格保留原 IP 的头身比（如 Q 版三头身）、五官造型、3D 皮克斯/盲盒 PBR 材质质感与全部原有角色配饰和图案"
            f"（包括护目镜、手环、手套、服装印字、徽章等，绝不删除手环或手套、绝不改写图案、绝不写实真人化、绝不拉长成真人比例）。"
            f"仅将原图的 A-pose/T-pose 双臂自然放落收拢于身侧，调整为正面自然站姿，双眼直视镜头，闭唇友善微笑（无露齿）。"
            f"{framing_zh}。"
            f"背景：{bg_zh}。采用 5600K 3:1 立体轮廓光打光，沿角色头部、肩部与外轮廓勾勒清晰干净的分离光边。"
        )
        negs = [
            "写实真人, 真实皮肤纹理, 照片质感, 拉长成7.5头身比例, 头身比改变",
            "删除配饰, 删除护目镜, 删除手环, 删除手套, 删除服装印字, 更改颜色",
            "A-pose, T-pose, 双臂僵硬张开, 张嘴, 露齿, 多余人物, 文字水印",
        ]
        if resolved_bg_preset == "green_screen" and not has_bg:
            negs.append("绿幕褶皱, 渐变绿, 亮面反光绿幕, 脚底绿影, 发丝泛绿, 绿边溢色, 绿色衣服, 青色反光")
    else:
        pos = (
            f"Using the 3D cartoon / IP character in Image 1 as the sole character reference, create a native 9:16 (1080x1920) vertical anchor turnaround image. "
            f"Strictly preserve 100% of the original IP head-to-body ratio (e.g. chibi 3-head proportion), stylized facial design, 3D Pixar / blind-box toy PBR shading, "
            f"and ALL original character accessories, props, and prints (goggles, wristbands, bracelets, gloves, outfit lettering/logos — NEVER remove wristbands or gloves, "
            f"NEVER alter prints, NEVER convert into a realistic human, NEVER elongate into realistic 7.5-head proportions). "
            f"Only relax any A-pose or T-pose so both arms rest naturally and comfortably at the sides in a neutral front-facing standing pose, "
            f"looking straight at the camera with a warm closed-lip friendly smile (no teeth). "
            f"{framing_en} "
            f"BACKGROUND: {bg_en} "
            f"LIGHTING: sculpted 5600K 3:1 three-dimensional studio lighting with crisp rim/edge separation light around the head, shoulders, and outer silhouette."
        )
        negs = [
            "realistic human, photorealistic skin, elongated 7.5-head proportions, altered head-to-body ratio",
            "removed accessories, removed goggles, removed wristband, removed bracelet, removed gloves, altered outfit print",
            "A-pose, T-pose, stiff raised arms, open mouth, teeth, extra characters, watermark",
        ]
        if resolved_bg_preset == "green_screen" and not has_bg:
            negs.append("wrinkled green screen, gradient green, green spill on hair, green halo, green clothing, cyan reflection")

    recipe: dict[str, Any] = {
        "use_standard_template": False,
        "uses_builtin_relight_backdrop": False,
        "positive_prompt": pos,
        "negative_constraints": negs,
        "review_gate": (
            "stylized_3d visual review: inspect the anchor to confirm original IP head-to-body ratio, "
            "3D PBR texture, ALL original accessories/prints preserved (goggles/wristbands/gloves intact), "
            "relaxed standing pose (no A/T-pose), closed-lip friendly smile, and Tier A safe margins "
            "before generating 9-state videos."
        ),
    }
    if dashscope_finish is not None:
        recipe["portrait_finish"] = dashscope_finish
        recipe["generation_parameters"] = generation_parameters(image_model)
    return recipe, framing_spec


def build_anchor_prompt_plan(
    prompts: dict,
    *,
    anchor_mode: Literal["auto", "upload", "generate", "cast"] = "auto",
    source_photo: str | Path | None = None,
    background_image: str | Path | None = None,
    anchor_image: str | Path | None = None,
    framing: Literal["half_body", "three_quarter", "full_body"] = "half_body",
    background_preset: Literal[
        "hologram_pure_black", "hologram_dark", "studio_light", "studio_white", "custom_background", "green_screen"
    ] = DEFAULT_BACKGROUND_PRESET,
    dashscope_finish: str | None = None,
    scene_preset: str | None = None,
    anchor_pose: Literal["natural_hands", "folded_hands"] = DEFAULT_ANCHOR_POSE,
    use_standard_template: bool = False,
    provider_kind: str | None = None,
    image_model: str | None = None,
    use_relight_backdrop: bool | None = None,
    width: int = 1080,
    height: int = 1920,
    avatar_style: Literal["realistic", "stylized_3d"] = "realistic",
    casting_archetype: str | None = None,
    casting_pose: str | None = None,
    casting_pose_description: str | None = None,
    casting_subject: str | None = None,
    casting_background: str | None = None,
    casting_framing_ratios: tuple[float, float, float] | None = None,
) -> dict[str, Any]:
    """Build deterministic Step 0 anchor-preparation routing, reference order, and prompts."""
    if anchor_mode == "upload":
        resolved_mode: Literal["upload", "generate", "cast"] = "upload"
    elif anchor_mode == "generate":
        resolved_mode = "generate"
    elif anchor_mode == "cast":
        resolved_mode = "cast"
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
    is_stylized = avatar_style == "stylized_3d"
    active_standard_template = bool(
        not is_stylized
        and resolved_mode == "generate"
        and framing in {"full_body", "three_quarter", "half_body"}
        and use_standard_template
    )

    if resolved_mode == "cast":
        archetype = casting_archetype or (
            "stylized_3d_adult" if is_stylized else (None if casting_subject else "showroom_female")
        )
        default_bg_map = {
            "hologram_pure_black": "hologram_pure_black",
            "hologram_dark": "hologram_dark",
            "studio_light": "studio_light",
            "studio_white": "studio_white",
            "green_screen": "green_screen",
        }
        cast_bg = casting_background or (
            default_bg_map.get(resolved_bg_preset)
            if background_preset in default_bg_map
            else None
        )
        default_pose_for_framing = {
            "full_body": "full_body_folded" if anchor_pose == "folded_hands" else "full_body_natural",
            "three_quarter": "three_quarter_natural",
            "half_body": "half_body_desk" if archetype == "livestream_female" else "half_body_relaxed",
        }.get(framing, "full_body_natural")
        cast_pose = casting_pose or (None if casting_pose_description else default_pose_for_framing)
        cast_prompt = demo_casting_prompt(
            prompts,
            archetype,
            background_preset=cast_bg,
            pose_preset=cast_pose,
            pose_description=casting_pose_description,
            subject_description=casting_subject,
            framing_ratios=casting_framing_ratios,
        )
        neg_constraints = anchor_negative_constraints(prompts)
        if cast_bg == "green_screen":
            neg_constraints.append(
                "wrinkled green screen, gradient green, green spill on hair, green halo, green clothing, cyan reflection"
            )
        reference_images = []
        reference_order = []
        recipe = {
            "use_standard_template": False,
            "casting_archetype": archetype,
            "casting_background": cast_bg,
            "casting_pose": cast_pose,
            "positive_prompt": cast_prompt,
            "negative_constraints": neg_constraints,
            "review_gate": (
                "Review the generated zero-photo casting anchor (or 4-candidate grid) for original "
                "non-celebrity likeness, framing (4%/92%/4% for full-body), closed lips (zero teeth), "
                "bare wrists (no watch/jewelry), and lighting before generating 9-state videos."
            ),
        }
        if provider_kind == "aliyun_dashscope":
            recipe["generation_parameters"] = generation_parameters(
                image_model, width=width, height=height, zero_ref=True
            )
    elif resolved_mode == "upload":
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

        if is_stylized and resolved_mode == "generate":
            is_dashscope = provider_kind == "aliyun_dashscope" or dashscope_finish is not None
            recipe, framing_spec = _stylized_3d_anchor_recipe(
                framing=framing,
                resolved_bg_preset=resolved_bg_preset,
                has_bg=has_bg,
                is_dashscope=is_dashscope,
                dashscope_finish=dashscope_finish,
                image_model=image_model,
            )
        elif dashscope_finish and resolved_mode == "generate":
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
        "avatar_style": avatar_style,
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
