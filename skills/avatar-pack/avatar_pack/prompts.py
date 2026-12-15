from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal

from .errors import InputError
from .spec import STATE_ORDER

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
                    "label": "Full-Body Portrait (Official Female Host Golden Ratio)",
                    "height_coverage": "91%-93%",
                    "headroom_pct": "~5%",
                    "footroom_pct": "4%-5%",
                    "face_target_px": "native face height ~185-200 px at 1080x1920 (>= 95 px at 540x960)",
                    "prompt_fragment": (
                        "Full-body standing vertical 9:16 (1080x1920) composition locking the official "
                        "female-host golden ratio: subject fills 91%-93% of frame height, top headroom "
                        "strictly around ~5% (never leave excess empty wall above the head that shrinks "
                        "the subject), both shoes completely visible and naturally planted on the floor "
                        "with ~4%-5% footroom, natural ground-contact shadows and a subtle floor-horizon "
                        "transition, achieving native face height ~185-200 px at 1080x1920 "
                        "(>= 95 px when scaled to 540x960)."
                    ),
                },
                "half_body": {
                    "framing": "half_body",
                    "label": "Half-Body Portrait (Waist / Mid-Chest Up)",
                    "height_coverage": "waist_or_mid_chest_up",
                    "headroom_pct": "10%-12%",
                    "footroom_pct": None,
                    "face_target_px": "native face width >= 384 px (ideal >= 512 px) at 1080x1920",
                    "prompt_fragment": (
                        "Centered waist-up / mid-chest half-body vertical 9:16 (1080x1920) composition "
                        "at eye level: top headroom ~10%-12%, both shoulders and upper-arm/hand gesture "
                        "zone fully inside the frame, and native face width >= 384 px (ideal >= 512 px) "
                        "at 1080x1920."
                    ),
                },
            },
            "default_studio_prompt": (
                "Create a native 9:16 (1080x1920) vertical studio portrait anchor from Image 1. "
                "PRIORITY 1 (identity fidelity): strictly preserve authentic bone structure, facial proportions, "
                "eye/brow features, age, and natural likeness (no face-swap, no influencer face, no plastic smoothing). "
                "PRIORITY 2 (professional studio polish): diffused softbox key light, subtle eye catchlights, "
                "gentle hair rim light, natural skin texture with healthy radiance, tamed flyaway hair, neat collar/garment, "
                "upright relaxed posture, and warm closed-lip slight smile. "
                "Upscale static light blue-gray to neutral-gray gradient studio backdrop with soft bokeh falloff. "
                "{{FRAMING_SPEC}} Direct eye contact, zero teeth, bare wrists with zero watches or jewelry, "
                "zero clutter and zero drift."
            ),
            "custom_background_prompt": (
                "Create a native 9:16 (1080x1920) vertical portrait anchor from Image 1 naturally integrated into "
                "the custom background in Image 2. PRIORITY 1 (identity fidelity): strictly preserve authentic bone "
                "structure, facial proportions, eye/brow features, age, natural likeness, and exact outfit of Image 1 "
                "(no face-swap, no influencer face, no plastic smoothing). PRIORITY 2 (professional studio polish): "
                "matched softbox key light, subtle eye catchlights, gentle rim light, natural skin texture, tamed hair, "
                "neat collar/garment, upright relaxed posture, and warm closed-lip slight smile. "
                "Locked static camera perspective and cohesive ambient lighting (no harsh cutout or sticker look). "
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
) -> str:
    anchor_cfg = prompts.get("anchor") or {}
    if has_background_image:
        raw = anchor_cfg.get("custom_background_prompt") or anchor_cfg.get("image_prompt") or ""
    else:
        raw = anchor_cfg.get("default_studio_prompt") or anchor_cfg.get("image_prompt") or ""
    framing_fragment = str(anchor_framing_spec(prompts, framing).get("prompt_fragment") or "").strip()
    raw_str = str(raw or "")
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

    if resolved_mode == "upload":
        ref_path = str(anchor_image) if anchor_image is not None else (str(source_photo) if source_photo is not None else None)
        reference_images = [{"index": 1, "role": "anchor_image", "path": ref_path}]
        reference_order = ["anchor_image"]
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

    framing_spec = anchor_framing_spec(prompts, framing)
    positive_prompt = anchor_prompt(
        prompts,
        has_background_image=has_bg,
        framing=framing,
    )
    negative_constraints = anchor_negative_constraints(prompts)

    return {
        "step": "step0_anchor_preparation",
        "requested_anchor_mode": anchor_mode,
        "anchor_mode": resolved_mode,
        "background_mode": background_mode,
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
        "positive_prompt": positive_prompt,
        "negative_constraints": negative_constraints,
        "review_gate": (
            "Run `avatar-pack precheck <anchor.png> --mode anchor` and confirm facial identity, "
            "closed lips (no teeth), bare wrists (no watch/jewelry), and lighting before generating 9-state videos."
        ),
    }
