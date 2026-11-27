from __future__ import annotations

import json
import re
from pathlib import Path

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
            "negative_constraints": "open mouth, teeth, camera movement, extra people",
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
    base.update({k: v for k, v in data.items() if k != "states"})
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


def anchor_prompt(prompts: dict) -> str:
    return _sanitize(prompts["anchor"].get("image_prompt") or "").strip()
