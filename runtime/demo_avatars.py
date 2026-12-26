"""Demo avatar manifest discovery, normalization, and alias resolution helpers."""

from __future__ import annotations

import json
import re
from typing import Any

from runtime.config import resolve_repo_path

_PACK_VER_SUFFIX_RE = re.compile(r"_v\d+$")


def avatar_pack_identity(manifest: dict[str, Any] | None) -> str:
    """Return a canonical pack identity used to deduplicate builtin vs local_import copies."""
    if not isinstance(manifest, dict):
        return ""
    states = manifest.get("states")
    if isinstance(states, dict):
        idle = states.get("idle")
        if isinstance(idle, dict):
            idle_id = str(idle.get("avatar_id") or "").strip().lower()
            if idle_id:
                return f"idle:{idle_id}"
    elif isinstance(states, list):
        for item in states:
            if isinstance(item, dict) and str(item.get("state_id") or item.get("state") or "").strip().lower() == "idle":
                idle_id = str(item.get("avatar_id") or "").strip().lower()
                if idle_id:
                    return f"idle:{idle_id}"
    pack = str(manifest.get("avatar_pack") or manifest.get("pack_id") or "").strip().lower()
    if pack:
        base = _PACK_VER_SUFFIX_RE.sub("", pack)
        return f"pack:{base}"
    return ""

KNOWN_AVATAR_DIRS: tuple[tuple[str, str], ...] = (
    ("female", "demo-avatar"),
    ("male", "demo-avatar-male"),
    ("stylized_3d", "demo-avatar-3d"),
)
AVATAR_KEY_ALIASES: dict[str, str] = {
    "female": "female",
    "default": "female",
    "male": "male",
    "3d": "stylized_3d",
    "stylized3d": "stylized_3d",
    "stylized_3d": "stylized_3d",
    "stylized-3d": "stylized_3d",
}


def normalize_avatar_key(raw: str | None) -> str:
    key = str(raw or "").strip().lower()
    if not key:
        return ""
    return AVATAR_KEY_ALIASES.get(key, key)


def parse_fps(raw: Any, default: int | float = 25) -> int | float:
    if isinstance(raw, bool) or raw is None:
        return default
    if isinstance(raw, (int, float)):
        val = float(raw)
        if val <= 0:
            return default
        return int(val) if val.is_integer() else round(val, 4)
    text = str(raw).strip()
    if "/" in text:
        parts = text.split("/", 1)
        try:
            num, den = float(parts[0]), float(parts[1])
            if num > 0 and den > 0:
                val = num / den
                return int(val) if val.is_integer() else round(val, 4)
        except ValueError:
            return default
    try:
        val = float(text)
        if val > 0:
            return int(val) if val.is_integer() else round(val, 4)
    except ValueError:
        pass
    return default


def normalize_demo_manifest(raw: dict[str, Any], *, avatar_key: str, subdir: str) -> dict[str, Any]:
    data = dict(raw)
    avatar_style = str(data.get("avatar_style") or "realistic").strip().lower()
    if avatar_style not in {"realistic", "stylized_3d"}:
        avatar_style = "realistic"

    raw_lip_mode = str(data.get("lip_mode") or "").strip().lower()
    if raw_lip_mode in {"closed_lips", "animated_talk"}:
        lip_mode = raw_lip_mode
    else:
        lip_mode = "animated_talk" if avatar_style == "stylized_3d" else "closed_lips"

    raw_lip_sync = data.get("lip_sync_required")
    if isinstance(raw_lip_sync, bool):
        lip_sync_required = raw_lip_sync
    else:
        lip_sync_required = not (avatar_style == "stylized_3d" or lip_mode == "animated_talk")

    raw_states = data.get("states")
    first_state_fps: Any = None
    if isinstance(raw_states, list):
        char_id = str(data.get("character_id") or avatar_key).strip()
        norm_states: dict[str, Any] = {}
        for item in raw_states:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("state_id") or item.get("state") or "").strip()
            if not sid:
                continue
            if first_state_fps is None and item.get("fps") is not None:
                first_state_fps = item.get("fps")
            video_rel = str(item.get("video") or item.get("path") or "").strip()
            norm_states[sid] = {
                **item,
                "avatar_id": str(item.get("avatar_id") or f"{char_id}_{sid}"),
                "video": video_rel,
            }
        data["states"] = norm_states
    elif not isinstance(raw_states, dict):
        data["states"] = {}

    if not data.get("avatar_pack") and data.get("pack_id"):
        data["avatar_pack"] = str(data["pack_id"])

    fps_source = data.get("fps")
    if fps_source is None and isinstance(data.get("media_spec"), dict):
        fps_source = data["media_spec"].get("fps")
    if fps_source is None:
        fps_source = first_state_fps
    data["fps"] = parse_fps(fps_source, default=25)
    data["avatar_style"] = avatar_style
    data["lip_mode"] = lip_mode
    data["lip_sync_required"] = lip_sync_required
    bg_preset = str(data.get("background_preset") or "").strip().lower()
    if bg_preset:
        data["background_preset"] = bg_preset
        data["is_green_screen"] = bg_preset == "green_screen"
        data["chroma_key_recommended"] = bg_preset == "green_screen"
    data["avatar_key"] = avatar_key
    data["asset_base_url"] = f"/assets/{subdir}"
    return data


def discover_demo_avatars(resolve_path_fn: Any = None) -> dict[str, dict[str, Any]]:
    resolver = resolve_path_fn or resolve_repo_path
    assets_dir = resolver("assets")
    if not assets_dir.is_dir():
        return {}
    discovered: dict[str, dict[str, Any]] = {}
    seen_subdirs: set[str] = set()

    for key, subdir in KNOWN_AVATAR_DIRS:
        manifest_path = assets_dir / subdir / "manifest.json"
        if manifest_path.is_file():
            try:
                raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(raw, dict):
                discovered[key] = normalize_demo_manifest(raw, avatar_key=key, subdir=subdir)
                seen_subdirs.add(subdir)

    for entry in sorted(assets_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_dir() or entry.name in seen_subdirs or not entry.name.startswith("demo-avatar-"):
            continue
        manifest_path = entry / "manifest.json"
        if not manifest_path.is_file():
            continue
        suffix = entry.name[len("demo-avatar-") :].strip().lower()
        key = normalize_avatar_key(suffix)
        if not key or key in discovered:
            continue
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(raw, dict):
            discovered[key] = normalize_demo_manifest(raw, avatar_key=key, subdir=entry.name)
            seen_subdirs.add(entry.name)

    return discovered


def merge_db_demo_avatars(store: Any, *, resolve_path_fn: Any = None) -> dict[str, dict[str, Any]]:
    """Merge filesystem demo avatars with DB enabled/background flags and enabled local imports.

    Prevents duplicate cards when an existing Studio DB already holds a local_import copy
    (e.g. `data/avatars/av_*`) of a newly added builtin pack with the same pack identity.
    """
    catalog = discover_demo_avatars(resolve_path_fn=resolve_path_fn)
    db_rows = store.list_avatars(enabled_only=False)
    db_keys = {str(r.get("avatar_key") or "") for r in db_rows}

    # Collect canonical pack identities already claimed by local_import rows in DB
    imported_identities: set[str] = set()
    for row in db_rows:
        if row.get("source_type") != "builtin":
            ident = avatar_pack_identity(row.get("manifest"))
            if ident:
                imported_identities.add(ident)

    if imported_identities:
        for bkey in list(catalog.keys()):
            if bkey in db_keys:
                continue
            if avatar_pack_identity(catalog[bkey]) in imported_identities:
                catalog.pop(bkey, None)

    for row in db_rows:
        key = row["avatar_key"]
        if not bool(row.get("is_enabled", True)):
            catalog.pop(key, None)
            continue
        preset = str(row.get("background_preset") or "unknown")
        if key in catalog:
            merged = dict(catalog[key])
            if preset and preset != "unknown":
                merged["background_preset"] = preset
                merged["chroma_key_recommended"] = preset == "green_screen"
                merged["is_green_screen"] = preset == "green_screen"
            catalog[key] = merged
        elif row.get("source_type") != "builtin" and isinstance(row.get("manifest"), dict):
            merged = dict(row["manifest"])
            if preset and preset != "unknown":
                merged["background_preset"] = preset
            merged["is_green_screen"] = str(merged.get("background_preset") or "") == "green_screen"
            merged["chroma_key_recommended"] = merged["is_green_screen"]
            catalog[key] = merged
    return catalog

