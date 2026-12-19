"""Pluggable scene preset registry & standard template loader for Step 0 anchor generation.

Adding a new scene preset (e.g. customer_service, livestream_host, lecturer, embodied_agent)
requires only placing `scene.json` and its `standard_template.jpg` under
`avatar_pack/resources/scenes/<scene_id>/` — zero changes to core pipeline code.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .errors import InputError

SCENES_ROOT = Path(__file__).with_name("resources") / "scenes"
DEFAULT_SCENE_PRESET = "showroom_presenter"
SUPPORTED_ANCHOR_POSES = ("natural_hands", "folded_hands")
DEFAULT_ANCHOR_POSE = "natural_hands"
DARK_TEMPLATE_BACKGROUNDS = frozenset({"hologram_pure_black", "hologram_dark"})

_SCENE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_STATE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")

DEFAULT_SCENE_STATE_ORDER: tuple[str, ...] = (
    "idle",
    "welcome",
    "thinking",
    "explain_base",
    "explain_left",
    "explain_right",
    "explain",
    "happy",
    "nod",
)
DEFAULT_SCENE_SILENT_STATES: frozenset[str] = frozenset({"idle", "thinking"})
DEFAULT_SCENE_EMOTION_ROUTING: dict[str, list[str]] = {
    "neutral": ["idle"],
    "welcome": ["welcome"],
    "thinking": ["thinking"],
    "explain": ["explain_base", "explain_left", "explain_right", "explain"],
    "happy": ["happy"],
    "nod": ["nod"],
}
DEFAULT_SCENE_SPLICE_SEQUENCE: tuple[str, ...] = (
    "idle",
    "welcome",
    "idle",
    "thinking",
    "idle",
    "explain_base",
    "explain_left",
    "explain_right",
    "explain",
    "happy",
    "nod",
    "idle",
)


def _validate_scene_id(scene_id: str) -> str:
    cleaned = str(scene_id or "").strip()
    if not _SCENE_ID_RE.fullmatch(cleaned):
        raise InputError(f"invalid scene_preset id {scene_id!r}; must match ^[a-z][a-z0-9_]{{1,63}}$")
    return cleaned


def _scenes_dir(scenes_root: Path | None = None) -> Path:
    return Path(scenes_root) if scenes_root is not None else SCENES_ROOT


def list_scene_presets(*, scenes_root: Path | None = None) -> list[dict[str, Any]]:
    """Discover all pluggable scene presets under `resources/scenes/<scene_id>/scene.json`."""
    root = _scenes_dir(scenes_root)
    if not root.is_dir():
        return []
    presets: list[dict[str, Any]] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        meta_path = entry / "scene.json"
        if not meta_path.is_file():
            continue
        try:
            preset = load_scene_preset(entry.name, scenes_root=root)
        except InputError:
            continue
        presets.append(
            {
                "id": preset["id"],
                "name_zh": preset.get("name_zh", preset["id"]),
                "name_en": preset.get("name_en", preset["id"]),
                "description_zh": preset.get("description_zh", ""),
                "description_en": preset.get("description_en", ""),
                "default_framing": preset.get("default_framing", "full_body"),
                "default_background": preset.get("default_background", "hologram_pure_black"),
                "supported_backgrounds": list(preset.get("supported_backgrounds") or []),
                "default_pose": preset.get("default_pose", DEFAULT_ANCHOR_POSE),
                "poses": [
                    {
                        "id": pid,
                        "label_zh": pdata.get("label_zh", pid),
                        "label_en": pdata.get("label_en", pid),
                    }
                    for pid, pdata in (preset.get("poses") or {}).items()
                    if isinstance(pdata, dict)
                ],
                "standard_template_path": str(preset["standard_template_path"]),
                "state_count": len(preset.get("states") or DEFAULT_SCENE_STATE_ORDER),
                "states": [
                    s["id"] for s in preset["states"]
                ] if preset.get("states") else list(DEFAULT_SCENE_STATE_ORDER),
            }
        )
    return presets


def _safe_scene_file(scene_dir: Path, rel: str, *, scene_id: str) -> Path:
    cleaned = str(rel or "").strip()
    if not cleaned:
        raise InputError(f"scene preset {scene_id!r} contains empty template path")
    candidate = Path(cleaned)
    if candidate.is_absolute():
        raise InputError(f"scene preset {scene_id!r} template path must be relative: {rel!r}")
    resolved = (scene_dir / candidate).resolve()
    if scene_dir not in resolved.parents:
        raise InputError(f"scene preset {scene_id!r} template path escapes scene dir: {rel!r}")
    return resolved


def _validate_scene_states(raw_states: Any, *, scene_id: str) -> list[dict[str, Any]] | None:
    """Validate optional `states` list in scene.json. Returns normalized list or None when omitted."""
    if raw_states is None:
        return None
    if not isinstance(raw_states, list) or not raw_states:
        raise InputError(f"scene preset {scene_id!r} 'states' must be a non-empty list")
    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_states):
        if not isinstance(item, dict):
            raise InputError(f"scene preset {scene_id!r} states[{idx}] must be a JSON object")
        state_id = str(item.get("id") or "").strip()
        if not _STATE_ID_RE.fullmatch(state_id):
            raise InputError(
                f"scene preset {scene_id!r} states[{idx}].id {state_id!r} must match ^[a-z][a-z0-9_]{{1,31}}$"
            )
        if state_id in seen:
            raise InputError(f"scene preset {scene_id!r} contains duplicate state id {state_id!r}")
        seen.add(state_id)
        required = item.get("required", True)
        if not isinstance(required, bool):
            raise InputError(f"scene preset {scene_id!r} state {state_id!r} 'required' must be boolean")
        silent = item.get("silent", state_id == "idle")
        if not isinstance(silent, bool):
            raise InputError(f"scene preset {scene_id!r} state {state_id!r} 'silent' must be boolean")
        entry = dict(item)
        entry["id"] = state_id
        entry["required"] = required
        entry["silent"] = silent
        normalized.append(entry)
    if "idle" not in seen:
        raise InputError(f"scene preset {scene_id!r} 'states' must include an 'idle' state")
    return normalized


def _validate_templates_map(
    templates: Any,
    scene_dir: Path,
    *,
    scene_id: str,
    field_name: str = "templates",
) -> None:
    if templates is None:
        return
    if not isinstance(templates, dict):
        raise InputError(f"scene preset {scene_id!r} '{field_name}' must be a JSON object")
    for framing_key, entry in templates.items():
        if isinstance(entry, str):
            _safe_scene_file(scene_dir, entry, scene_id=scene_id)
        elif isinstance(entry, dict):
            for pose_key, rel in entry.items():
                if not isinstance(rel, str):
                    raise InputError(
                        f"scene preset {scene_id!r} {field_name}.{framing_key}.{pose_key} must be a string path"
                    )
                _safe_scene_file(scene_dir, rel, scene_id=scene_id)
        else:
            raise InputError(
                f"scene preset {scene_id!r} {field_name}.{framing_key} must be a string path or pose mapping"
            )


def _lookup_template_file(
    templates: Any,
    scene_dir: Path,
    *,
    framing: str,
    anchor_pose: str,
    scene_id: str,
) -> Path | None:
    if not isinstance(templates, dict):
        return None
    entry = templates.get(framing)
    rel: str | None = None
    if isinstance(entry, str) and entry.strip():
        rel = entry.strip()
    elif isinstance(entry, dict):
        raw_rel = entry.get(anchor_pose) or entry.get("default")
        if isinstance(raw_rel, str) and raw_rel.strip():
            rel = raw_rel.strip()
    if not rel:
        return None
    candidate = _safe_scene_file(scene_dir, rel, scene_id=scene_id)
    if candidate.is_file() and candidate.stat().st_size > 0:
        return candidate
    return None


def load_scene_preset(
    scene_id: str = DEFAULT_SCENE_PRESET,
    *,
    scenes_root: Path | None = None,
) -> dict[str, Any]:
    """Load and validate a scene preset package from `resources/scenes/<scene_id>/scene.json`."""
    sid = _validate_scene_id(scene_id)
    root = _scenes_dir(scenes_root)
    scene_dir = (root / sid).resolve()
    if root.resolve() not in scene_dir.parents:
        raise InputError(f"scene_preset path escapes scenes root: {scene_id!r}")
    meta_path = scene_dir / "scene.json"
    if not meta_path.is_file():
        available = [d.name for d in sorted(root.iterdir()) if d.is_dir() and (d / "scene.json").is_file()] if root.is_dir() else []
        raise InputError(
            f"unknown scene_preset {sid!r}; available scene presets: {available}"
        )
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise InputError(f"cannot parse scene preset {meta_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise InputError(f"scene preset {meta_path} must be a JSON object")
    if data.get("id") != sid:
        raise InputError(f"scene preset id mismatch in {meta_path}: expected {sid!r}, got {data.get('id')!r}")
    poses = data.get("poses")
    if not isinstance(poses, dict) or not poses:
        raise InputError(f"scene preset {sid!r} must define non-empty 'poses'")
    tpl_rel = str(data.get("standard_template") or "standard_template.jpg").strip()
    tpl_path = _safe_scene_file(scene_dir, tpl_rel, scene_id=sid)
    if not tpl_path.is_file() or tpl_path.stat().st_size == 0:
        raise InputError(f"scene preset {sid!r} missing valid standard_template file: {tpl_rel!r}")
    _validate_templates_map(data.get("templates"), scene_dir, scene_id=sid, field_name="templates")
    _validate_templates_map(data.get("dark_templates"), scene_dir, scene_id=sid, field_name="dark_templates")
    normalized_states = _validate_scene_states(data.get("states"), scene_id=sid)

    out = dict(data)
    if normalized_states is not None:
        out["states"] = normalized_states
    out["scene_dir"] = scene_dir
    out["standard_template_path"] = tpl_path
    return out


def scene_states(
    scene_id: str = DEFAULT_SCENE_PRESET,
    *,
    scenes_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Return custom state definitions declared in scene.json, or [] when using default 9-state set."""
    preset = load_scene_preset(scene_id, scenes_root=scenes_root)
    return list(preset.get("states") or [])


def scene_state_order(
    scene_id: str = DEFAULT_SCENE_PRESET,
    *,
    scenes_root: Path | None = None,
) -> list[str]:
    """Return ordered state IDs for a scene preset (falls back to default 9-state STATE_ORDER)."""
    custom = scene_states(scene_id, scenes_root=scenes_root)
    if custom:
        return [s["id"] for s in custom]
    return list(DEFAULT_SCENE_STATE_ORDER)


def scene_silent_states(
    scene_id: str = DEFAULT_SCENE_PRESET,
    *,
    scenes_root: Path | None = None,
) -> frozenset[str]:
    """Return silent state IDs for a scene preset (falls back to default {'idle', 'thinking'})."""
    custom = scene_states(scene_id, scenes_root=scenes_root)
    if custom:
        return frozenset(s["id"] for s in custom if s.get("silent"))
    return DEFAULT_SCENE_SILENT_STATES


def scene_emotion_routing(
    scene_id: str = DEFAULT_SCENE_PRESET,
    *,
    scenes_root: Path | None = None,
) -> dict[str, list[str]]:
    """Return emotion->state_ids routing map for a scene preset."""
    preset = load_scene_preset(scene_id, scenes_root=scenes_root)
    routing = preset.get("emotion_routing")
    if isinstance(routing, dict) and routing:
        return {str(k): [str(s) for s in v] for k, v in routing.items() if isinstance(v, list) and v}
    custom = preset.get("states")
    if custom:
        out: dict[str, list[str]] = {}
        for item in custom:
            sid = item["id"]
            emo_key = "neutral" if sid == "idle" else sid
            out[emo_key] = [sid]
        return out
    return {k: list(v) for k, v in DEFAULT_SCENE_EMOTION_ROUTING.items()}


def scene_splice_sequence(
    scene_id: str = DEFAULT_SCENE_PRESET,
    *,
    scenes_root: Path | None = None,
) -> list[str]:
    """Return splice preview sequence for a scene preset."""
    preset = load_scene_preset(scene_id, scenes_root=scenes_root)
    seq = preset.get("splice_sequence")
    if isinstance(seq, list) and seq:
        return [str(s) for s in seq]
    custom = preset.get("states")
    if custom:
        ids = [s["id"] for s in custom]
        return ["idle", *[s for s in ids if s != "idle"], "idle"]
    return list(DEFAULT_SCENE_SPLICE_SEQUENCE)


def resolve_standard_template(
    scene_id: str = DEFAULT_SCENE_PRESET,
    *,
    framing: str = "full_body",
    anchor_pose: str = DEFAULT_ANCHOR_POSE,
    background_preset: str | None = None,
    scenes_root: Path | None = None,
) -> Path:
    """Return the validated absolute Path to the scene preset's royalty-free standard template image.

    When `background_preset` is a dark hologram studio preset (`hologram_pure_black` / `hologram_dark`),
    resolves against `dark_templates` first and gracefully falls back to white-studio `templates`
    (and then `standard_template`) if the dark 3D template file has not been materialized yet.
    For `studio_white` or `None` (including custom backgrounds), resolves directly against `templates`.
    """
    preset = load_scene_preset(scene_id, scenes_root=scenes_root)
    fallback = Path(preset["standard_template_path"])
    scene_dir = Path(preset["scene_dir"])
    sid = preset["id"]

    if background_preset in DARK_TEMPLATE_BACKGROUNDS:
        dark_hit = _lookup_template_file(
            preset.get("dark_templates"),
            scene_dir,
            framing=framing,
            anchor_pose=anchor_pose,
            scene_id=sid,
        )
        if dark_hit is not None:
            return dark_hit

    light_hit = _lookup_template_file(
        preset.get("templates"),
        scene_dir,
        framing=framing,
        anchor_pose=anchor_pose,
        scene_id=sid,
    )
    if light_hit is not None:
        return light_hit
    return fallback


def _replace_background_section(prompt: str, replacement: str) -> str:
    """Replace the third bracketed background section (【背景...】 or 【图3...】) with background override."""
    idx = prompt.rfind("【")
    if idx <= 0:
        return f"{prompt.rstrip()} {replacement}".strip()
    return f"{prompt[:idx].rstrip()}{replacement}".strip()


def _split_negative_constraints(neg: str) -> list[str]:
    parts = [part.strip() for part in str(neg or "").replace("\n", "；").split("；") if part.strip()]
    return parts


def render_scene_anchor_prompt(
    scene_id: str = DEFAULT_SCENE_PRESET,
    *,
    framing: str = "full_body",
    pose: str = DEFAULT_ANCHOR_POSE,
    use_3ref: bool = False,
    background: str = "hologram_pure_black",
    scenes_root: Path | None = None,
) -> dict[str, Any]:
    """Render deterministic 2-Ref or 3-Ref cross-person anchor prompts for a scene preset, framing & pose."""
    preset = load_scene_preset(scene_id, scenes_root=scenes_root)
    poses = preset["poses"]
    if pose not in poses or not isinstance(poses[pose], dict):
        raise InputError(
            f"unsupported anchor_pose {pose!r} for scene {scene_id!r}; choose from {sorted(poses.keys())}"
        )
    pose_cfg = poses[pose]
    prompt_key = "prompt_3ref" if use_3ref else "prompt_2ref"
    framing_prompts = preset.get("framing_prompts")
    framing_cfg = (
        framing_prompts.get(framing)
        if framing != "full_body" and isinstance(framing_prompts, dict) and isinstance(framing_prompts.get(framing), dict)
        else None
    )

    if framing_cfg is not None:
        positive = str(framing_cfg.get(prompt_key) or "").strip()
        if not positive:
            raise InputError(f"scene {scene_id!r} framing {framing!r} missing {prompt_key}")
        bg_directives = framing_cfg.get("background_directives") or preset.get("background_directives") or {}
        if background != "hologram_pure_black" and isinstance(bg_directives.get(background), dict):
            mode_key = "3ref" if use_3ref else "2ref"
            override = str(bg_directives[background].get(mode_key) or "").strip()
            if override:
                positive = _replace_background_section(positive, override)
        if background in {"studio_light", "studio_white", "custom_background"} and (
            framing_cfg.get("negative_prompt_light_bg") or preset.get("negative_prompt_light_bg")
        ):
            negative = str(
                framing_cfg.get("negative_prompt_light_bg") or preset.get("negative_prompt_light_bg")
            ).strip()
        else:
            negative = str(framing_cfg.get("negative_prompt") or preset.get("negative_prompt") or "").strip()
    else:
        positive = str(pose_cfg.get(prompt_key) or "").strip()
        if not positive:
            raise InputError(f"scene {scene_id!r} pose {pose!r} missing {prompt_key}")

        # For non-pure-black backgrounds, swap the background/lighting directive cleanly
        # while keeping hologram_pure_black byte-identical to the sealed benchmark prompts.
        bg_directives = preset.get("background_directives") or {}
        if background != "hologram_pure_black" and isinstance(bg_directives.get(background), dict):
            mode_key = "3ref" if use_3ref else "2ref"
            override = str(bg_directives[background].get(mode_key) or "").strip()
            if override:
                positive = _replace_background_section(positive, override)

        if background in {"studio_light", "studio_white", "custom_background"} and preset.get("negative_prompt_light_bg"):
            negative = str(preset["negative_prompt_light_bg"]).strip()
        else:
            negative = str(pose_cfg.get("negative_prompt") or preset.get("negative_prompt") or "").strip()

    resolved_template = resolve_standard_template(
        preset["id"],
        framing=framing,
        anchor_pose=pose,
        background_preset=None if background == "custom_background" else background,
        scenes_root=scenes_root,
    )

    return {
        "scene_preset": preset["id"],
        "scene_name_zh": preset.get("name_zh", preset["id"]),
        "scene_name_en": preset.get("name_en", preset["id"]),
        "framing": framing,
        "anchor_pose": pose,
        "anchor_pose_label_zh": pose_cfg.get("label_zh", pose),
        "anchor_pose_label_en": pose_cfg.get("label_en", pose),
        "use_standard_template": True,
        "use_3ref": bool(use_3ref),
        "standard_template_path": str(resolved_template),
        "positive_prompt": positive,
        "negative_prompt": negative,
        "negative_constraints": _split_negative_constraints(negative),
    }
