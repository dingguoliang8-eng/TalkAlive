"""Export a flat, zero-config TalkAlive Studio import bundle (.zip)."""

from __future__ import annotations

import json
import os
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import cv2

from .adapter import _EMOTION_META
from .errors import InputError, QAFailure
from .media import fps_matches, read_first_frame, sha256_file, video_info
from .scenes import (
    DEFAULT_SCENE_EMOTION_ROUTING,
    DEFAULT_SCENE_PRESET,
    load_scene_preset,
)
from .spec import STATE_ORDER, validate_character_id

MAX_TALKALIVE_BUNDLE_BYTES = 200 * 1024 * 1024  # 200 MiB
_TOKEN_RE = re.compile(r"^[a-z_]{2,24}$")

_SCENE_MAP = {
    "showroom_explain": "showroom_presenter",
    "showroom_presenter": "showroom_presenter",
    "livestream_host": "livestream_host",
    "stylized_3d": "stylized_3d",
}

_DEFAULT_STATE_LABELS: dict[str, tuple[str, str]] = {
    "idle": ("呼吸待机", "Idle breathing"),
    "welcome": ("欢迎开场", "Welcome / greeting"),
    "thinking": ("思考查询", "Thinking / lookup"),
    "explain_base": ("基础讲解", "Explain — base"),
    "explain_base_a": ("常规讲解 A", "Explain — base A"),
    "explain_base_b": ("常规讲解 B", "Explain — base B"),
    "explain_base_c": ("常规讲解 C", "Explain — base C"),
    "explain_left": ("左向讲解", "Explain — gesture left"),
    "explain_right": ("右向讲解", "Explain — gesture right"),
    "explain": ("强调讲解", "Explain — emphasis"),
    "happy": ("开心微笑", "Happy smile"),
    "nod": ("点头认可", "Nod / acknowledge"),
}


def map_talkalive_scene(raw_scene: str | None) -> str:
    """Map an avatar-pack scene_preset to a canonical TalkAlive Studio scene id."""
    clean = str(raw_scene or "").strip().lower()
    return _SCENE_MAP.get(clean, "custom")


def map_talkalive_background_preset(raw_bg: str | None) -> str:
    """Map an avatar-pack background preset to TalkAlive's green_screen | real_scene."""
    clean = str(raw_bg or "").strip().lower()
    return "green_screen" if clean == "green_screen" else "real_scene"


def _sanitize_token(raw: str, fallback: str = "emo") -> str:
    cleaned = re.sub(r"[^a-z_]+", "_", str(raw or "").strip().lower()).strip("_")
    if len(cleaned) < 2:
        cleaned = re.sub(r"[^a-z_]+", "_", fallback.lower()).strip("_") or "emo"
        if len(cleaned) < 2:
            cleaned = f"{cleaned}_a"
    return cleaned[:24]


def _resolve_clip_source(
    pack_dir: Path,
    pack_manifest: dict[str, Any],
    *,
    source_char_id: str,
) -> tuple[Path, list[tuple[str, Path]], bool]:
    """Select clips_25fps/ when present, else clips/, returning (source_dir, [(state_id, path)], from_adapter)."""
    adapter_clips_dir = pack_dir / "adapters" / "livetalking" / "clips_25fps"
    master_clips_dir = pack_dir / "clips"

    ordered_states: list[str] = []
    raw_states = pack_manifest.get("states")
    if isinstance(raw_states, list):
        for item in raw_states:
            if isinstance(item, dict) and item.get("state_id"):
                sid = str(item["state_id"]).strip()
                if sid and sid not in ordered_states:
                    ordered_states.append(sid)
    elif isinstance(raw_states, dict):
        for sid in raw_states:
            clean = str(sid).strip()
            if clean and clean not in ordered_states:
                ordered_states.append(clean)

    def _find_in(folder: Path) -> list[tuple[str, Path]]:
        if not folder.is_dir():
            return []
        found: list[tuple[str, Path]] = []
        seen: set[str] = set()
        if ordered_states:
            for sid in ordered_states:
                for name in (f"{source_char_id}_{sid}.mp4", f"{sid}.mp4"):
                    cand = folder / name
                    if cand.is_file():
                        found.append((sid, cand))
                        seen.add(sid)
                        break
        # Fallback discovery if manifest had no states or extra files exist
        if not found:
            for mp4 in sorted(folder.glob("*.mp4")):
                stem = mp4.stem
                prefix = f"{source_char_id}_"
                sid = stem[len(prefix):] if stem.startswith(prefix) and len(stem) > len(prefix) else stem
                if sid not in seen:
                    found.append((sid, mp4))
                    seen.add(sid)
        return found

    adapter_found = _find_in(adapter_clips_dir)
    if adapter_found and (not ordered_states or len(adapter_found) == len(ordered_states)):
        return adapter_clips_dir, adapter_found, True

    master_found = _find_in(master_clips_dir)
    if adapter_found and len(adapter_found) >= len(master_found):
        return adapter_clips_dir, adapter_found, True
    if master_found:
        return master_clips_dir, master_found, False
    raise InputError(f"no video clips found under {adapter_clips_dir} or {master_clips_dir}")


def _export_poster_jpg(
    pack_dir: Path,
    fallback_clip: Path,
    out_jpg: Path,
    *,
    max_w: int = 1080,
    max_h: int = 1920,
    quality: int = 90,
) -> Path:
    img = None
    for candidate in (
        pack_dir / "anchors" / "common_anchor.png",
        pack_dir / "anchors" / "anchor.png",
    ):
        if candidate.is_file():
            img = cv2.imread(str(candidate), cv2.IMREAD_COLOR)
            if img is not None:
                break
    if img is None:
        img = read_first_frame(fallback_clip)
    if img is None or img.size == 0:
        raise InputError(f"cannot extract poster image from {pack_dir}")

    h, w = img.shape[:2]
    if w > max_w or h > max_h:
        scale = min(max_w / float(w), max_h / float(h))
        nw = max(2, int(round(w * scale)))
        nh = max(2, int(round(h * scale)))
        img = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)

    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    ok = cv2.imwrite(str(out_jpg), img, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    if not ok or not out_jpg.is_file():
        raise QAFailure(f"failed to encode poster JPEG: {out_jpg}")
    return out_jpg


def _build_emotion_slots_and_default_profile(
    *,
    pack_dir: Path,
    char_id: str,
    states_dict: dict[str, dict[str, Any]],
    emotion_routing: dict[str, list[str]],
    scene_data: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    fragment_path = pack_dir / "adapters" / "livetalking" / "avatar_emotions.fragment.json"
    raw_profile: dict[str, Any] = {}
    if fragment_path.is_file():
        try:
            frag = json.loads(fragment_path.read_text(encoding="utf-8"))
            profiles = frag.get("profiles") if isinstance(frag, dict) else None
            if isinstance(profiles, dict) and profiles:
                def_key = str(frag.get("default_profile") or "")
                cand = profiles.get(def_key) or next(iter(profiles.values()))
                if isinstance(cand, dict):
                    raw_profile = cand
        except (OSError, json.JSONDecodeError):
            raw_profile = {}

    state_meta_map: dict[str, dict[str, Any]] = {
        str(item["id"]): item
        for item in (scene_data.get("states") or [])
        if isinstance(item, dict) and item.get("id")
    }

    slots: dict[str, dict[str, Any]] = {}
    used_tokens: set[str] = set()
    used_aliases: set[str] = set()
    raw_entries: list[tuple[str, dict[str, Any], list[str], list[str]]] = []

    raw_emotions = raw_profile.get("emotions")
    if isinstance(raw_emotions, dict) and raw_emotions:
        for raw_tok, action in raw_emotions.items():
            if not isinstance(action, dict):
                continue
            tok = _sanitize_token(str(raw_tok))
            if tok in used_tokens:
                continue
            variant_ids: list[str] = []
            for var in action.get("variants") or []:
                if not isinstance(var, dict):
                    continue
                sid = str(var.get("state") or "").strip()
                if not sid:
                    raw_aid = str(var.get("avatar_id") or "").strip()
                    for cand_sid, st_obj in states_dict.items():
                        if raw_aid == st_obj["avatar_id"] or raw_aid.endswith(f"_{cand_sid}"):
                            sid = cand_sid
                            break
                if sid in states_dict:
                    remapped_aid = states_dict[sid]["avatar_id"]
                    if remapped_aid not in variant_ids:
                        variant_ids.append(remapped_aid)
            if not variant_ids:
                continue
            used_tokens.add(tok)
            cand_aliases = [
                _sanitize_token(str(a))
                for a in (action.get("aliases") or [])
                if str(a).strip()
            ]
            raw_entries.append((tok, action, variant_ids, cand_aliases))
    else:
        source_routing = emotion_routing or (
            DEFAULT_SCENE_EMOTION_ROUTING
            if set(states_dict) == set(STATE_ORDER)
            else {("neutral" if sid == "idle" else sid): [sid] for sid in states_dict}
        )
        for raw_tok, member_states in source_routing.items():
            tok = _sanitize_token(str(raw_tok))
            if tok in used_tokens:
                continue
            valid_sids = [s for s in member_states if s in states_dict]
            if not valid_sids:
                continue
            variant_ids = [states_dict[s]["avatar_id"] for s in valid_sids]
            meta = _EMOTION_META.get(tok, {})
            primary_meta = state_meta_map.get(valid_sids[0], {})
            desc = str(
                meta.get("description")
                or primary_meta.get("description_zh")
                or primary_meta.get("label_zh")
                or states_dict[valid_sids[0]].get("label_zh")
                or tok
            )
            repeat_mode = str(meta.get("repeat_mode") or primary_meta.get("repeat_mode") or "")
            if repeat_mode not in {"loop_idle", "once_then_explain", "alternate_variants"}:
                if tok in {"neutral", "idle"}:
                    repeat_mode = "loop_idle"
                elif len(variant_ids) > 1:
                    repeat_mode = "alternate_variants"
                else:
                    repeat_mode = "once_then_explain"
            cand_aliases = []
            for a in meta.get("aliases") or []:
                cand_aliases.append(_sanitize_token(str(a)))
            for sid in valid_sids:
                if sid != tok:
                    cand_aliases.append(_sanitize_token(sid))
                for a in state_meta_map.get(sid, {}).get("aliases") or []:
                    cand_aliases.append(_sanitize_token(str(a)))
            action_obj: dict[str, Any] = {
                "description": desc,
                "repeat_mode": repeat_mode,
            }
            if "short_text_fallback" in meta:
                action_obj["short_text_fallback"] = meta["short_text_fallback"]
            if "rotation_emotions" in meta:
                action_obj["rotation_emotions"] = list(meta["rotation_emotions"])
            used_tokens.add(tok)
            raw_entries.append((tok, action_obj, variant_ids, cand_aliases))

    if not raw_entries and states_dict:
        first_sid = next(iter(states_dict))
        tok = "neutral" if first_sid == "idle" else _sanitize_token(first_sid)
        used_tokens.add(tok)
        raw_entries.append(
            (
                tok,
                {"description": states_dict[first_sid].get("label_zh") or tok, "repeat_mode": "loop_idle"},
                [states_dict[first_sid]["avatar_id"]],
                [],
            )
        )

    all_tokens = set(used_tokens)
    for tok, action, variant_ids, cand_aliases in raw_entries:
        dedup_aliases: list[str] = []
        for alias in cand_aliases:
            if (
                not alias
                or not _TOKEN_RE.match(alias)
                or alias == tok
                or alias in all_tokens
                or alias in used_aliases
                or alias in dedup_aliases
            ):
                continue
            dedup_aliases.append(alias)
            used_aliases.add(alias)
        repeat_mode = str(action.get("repeat_mode") or "")
        if repeat_mode not in {"loop_idle", "once_then_explain", "alternate_variants"}:
            repeat_mode = (
                "loop_idle"
                if tok in {"neutral", "idle"}
                else ("alternate_variants" if len(variant_ids) > 1 else "once_then_explain")
            )
        entry: dict[str, Any] = {
            "description": str(action.get("description") or tok)[:120],
            "primary": variant_ids[0],
            "variants": variant_ids,
            "repeat_mode": repeat_mode,
            "aliases": dedup_aliases,
            "enabled": True,
        }
        st_fb = action.get("short_text_fallback")
        if isinstance(st_fb, str) and st_fb in all_tokens:
            entry["short_text_fallback"] = st_fb
        rot = [
            str(r)
            for r in (action.get("rotation_emotions") or [])
            if isinstance(r, str) and r in all_tokens and r != tok
        ]
        if rot:
            entry["rotation_emotions"] = list(dict.fromkeys(rot))
        if tok == "thinking":
            entry["optional"] = True
            entry["thinking_trigger_ms"] = 0
        slots[tok] = entry

    fb_in = raw_profile.get("fallback") if isinstance(raw_profile.get("fallback"), dict) else {}
    def_idle = str(fb_in.get("default_idle_emo") or "").strip()
    if def_idle not in slots:
        def_idle = "neutral" if "neutral" in slots else ("idle" if "idle" in slots else next(iter(slots)))
    def_speak = str(fb_in.get("default_speaking_emo") or "").strip()
    if def_speak not in slots:
        def_speak = (
            "explain"
            if "explain" in slots
            else (
                "pitch"
                if "pitch" in slots
                else next((k for k in slots if k != def_idle), def_idle)
            )
        )
    tool_only = str(fb_in.get("tool_only_emo") or "").strip()
    if tool_only not in slots:
        tool_only = "thinking" if "thinking" in slots else def_idle

    default_profile = {
        "default_speaking_emo": def_speak,
        "default_idle_emo": def_idle,
        "tool_only_emo": tool_only,
    }
    return slots, default_profile


def export_talkalive_bundle(
    pack_dir: str | Path,
    *,
    out_zip: str | Path | None = None,
    avatar_id: str | None = None,
    display_name: str | None = None,
    scene: str | None = None,
    background_preset: str | None = None,
    strict_size_limit: int = MAX_TALKALIVE_BUNDLE_BYTES,
) -> dict[str, Any]:
    """Package a built avatar-pack directory into a flat zero-config TalkAlive Studio import .zip."""
    pack_path = Path(pack_dir).expanduser().resolve()
    if not pack_path.is_dir():
        raise InputError(f"pack_dir not found: {pack_path}")

    pack_manifest: dict[str, Any] = {}
    mp = pack_path / "manifest.json"
    if mp.is_file():
        try:
            parsed = json.loads(mp.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                pack_manifest = parsed
        except (OSError, json.JSONDecodeError) as exc:
            raise InputError(f"cannot read pack manifest.json: {exc}") from exc

    source_char_id = str(pack_manifest.get("character_id") or "").strip()
    if not source_char_id:
        folder_name = pack_path.name
        source_char_id = folder_name[:-3] if folder_name.endswith("_v1") else folder_name
    raw_char_id = (avatar_id or source_char_id).strip()
    try:
        char_id = validate_character_id(raw_char_id)
    except ValueError as exc:
        raise InputError(str(exc)) from exc

    raw_scene_preset = str(
        scene or pack_manifest.get("raw_scene_preset") or pack_manifest.get("scene_preset") or DEFAULT_SCENE_PRESET
    ).strip()
    mapped_scene = map_talkalive_scene(raw_scene_preset)
    scene_data: dict[str, Any] = {}
    try:
        scene_data = load_scene_preset(raw_scene_preset)
    except InputError:
        scene_data = {}
    scene_state_meta = {
        str(item["id"]): item
        for item in (scene_data.get("states") or [])
        if isinstance(item, dict) and item.get("id")
    }

    raw_bg = str(
        background_preset
        or pack_manifest.get("background_preset")
        or ("green_screen" if pack_manifest.get("chroma_key_recommended") else "real_scene")
    ).strip()
    mapped_bg = map_talkalive_background_preset(raw_bg)
    chroma_rec = mapped_bg == "green_screen"

    avatar_style = str(pack_manifest.get("avatar_style") or "realistic").strip().lower()
    if avatar_style not in {"realistic", "stylized_3d"}:
        avatar_style = "realistic"
    lip_mode = str(pack_manifest.get("lip_mode") or "").strip().lower()
    if lip_mode not in {"closed_lips", "animated_talk"}:
        lip_mode = "animated_talk" if avatar_style == "stylized_3d" else "closed_lips"
    lip_sync_required = bool(
        pack_manifest.get("lip_sync_required", avatar_style == "realistic" or lip_mode == "closed_lips")
    )

    clip_source_dir, clip_pairs, from_adapter = _resolve_clip_source(
        pack_path, pack_manifest, source_char_id=source_char_id
    )

    states_dict: dict[str, dict[str, Any]] = {}
    zip_video_entries: list[tuple[str, Path]] = []
    all_25fps_cfr = True
    resolution: list[int] = [0, 0]
    first_frame_count = 0
    first_duration_ms = 0
    first_fps_num = 25.0
    total_uncompressed = 0

    for idx, (sid, src_clip) in enumerate(clip_pairs):
        info = video_info(src_clip)
        clip_fps_float = (info.fps_num / info.fps_den) if info.fps_den else 25.0
        clip_fps_val: int | float = (
            int(round(clip_fps_float))
            if abs(clip_fps_float - round(clip_fps_float)) < 0.05
            else round(clip_fps_float, 3)
        )
        duration_ms = int(round((info.nb_frames * 1000.0) / clip_fps_float)) if (info.nb_frames > 0 and clip_fps_float > 0) else int(round(info.duration * 1000.0))
        if not (
            info.codec == "h264"
            and info.pix_fmt == "yuv420p"
            and info.audio_streams == 0
            and fps_matches(info.fps_num, info.fps_den, 25)
        ):
            all_25fps_cfr = False
        if idx == 0:
            resolution = [int(info.width), int(info.height)]
            first_frame_count = int(info.nb_frames)
            first_duration_ms = duration_ms
            first_fps_num = clip_fps_val

        st_meta = scene_state_meta.get(sid, {})
        def_zh, def_en = _DEFAULT_STATE_LABELS.get(sid, (sid, sid))
        label_zh = str(st_meta.get("label_zh") or def_zh)
        label_en = str(st_meta.get("label_en") or def_en)
        target_name = f"{char_id}_{sid}.mp4"
        states_dict[sid] = {
            "avatar_id": f"{char_id}_{sid}",
            "video": target_name,
            "label": label_zh,
            "label_zh": label_zh,
            "label_en": label_en,
            "fps": clip_fps_val,
            "frame_count": int(info.nb_frames),
            "duration_ms": duration_ms,
            "sha256": sha256_file(src_clip),
        }
        zip_video_entries.append((target_name, src_clip))
        total_uncompressed += src_clip.stat().st_size

    raw_routing = pack_manifest.get("emotion_routing")
    if isinstance(raw_routing, dict) and raw_routing:
        emotion_routing = {
            str(k): [str(s) for s in v if str(s) in states_dict]
            for k, v in raw_routing.items()
            if isinstance(v, list)
        }
        emotion_routing = {k: v for k, v in emotion_routing.items() if v}
    elif isinstance(scene_data.get("emotion_routing"), dict) and scene_data["emotion_routing"]:
        emotion_routing = {
            str(k): [str(s) for s in v if str(s) in states_dict]
            for k, v in scene_data["emotion_routing"].items()
            if isinstance(v, list)
        }
        emotion_routing = {k: v for k, v in emotion_routing.items() if v}
    else:
        emotion_routing = {("neutral" if sid == "idle" else sid): [sid] for sid in states_dict}

    emotion_slots, default_profile = _build_emotion_slots_and_default_profile(
        pack_dir=pack_path,
        char_id=char_id,
        states_dict=states_dict,
        emotion_routing=emotion_routing,
        scene_data=scene_data,
    )

    seam_lock_raw = pack_manifest.get("seam_lock_frames")
    if seam_lock_raw is None and isinstance(pack_manifest.get("states"), list) and pack_manifest["states"]:
        first_st = pack_manifest["states"][0]
        if isinstance(first_st, dict):
            seam_lock_raw = first_st.get("seam_lock_frames")
    try:
        seam_lock_frames = int(seam_lock_raw) if seam_lock_raw is not None else 3
    except (TypeError, ValueError):
        seam_lock_frames = 3

    resolved_display_name = str(
        (display_name or "").strip() or (pack_manifest.get("display_name") or "").strip() or char_id
    )[:120]

    manifest_payload: dict[str, Any] = {
        "schema_version": "1.2",
        "talkalive_import_bundle": True,
        "prebuilt_25fps_cfr": all_25fps_cfr,
        "avatar_pack": f"{char_id}_v1",
        "character_id": char_id,
        "avatar_key": char_id,
        "display_name": resolved_display_name,
        "scene": mapped_scene,
        "scene_preset": mapped_scene,
        "raw_scene_preset": raw_scene_preset,
        "avatar_style": avatar_style,
        "lip_mode": lip_mode,
        "lip_sync_required": lip_sync_required,
        "background_preset": mapped_bg,
        "chroma_key_recommended": chroma_rec,
        "fps": 25 if all_25fps_cfr else first_fps_num,
        "resolution": resolution,
        "frame_count": first_frame_count,
        "duration_ms": first_duration_ms,
        "seam_lock_frames": seam_lock_frames,
        "poster": "poster.jpg",
        "states": states_dict,
        "emotion_routing": emotion_routing,
        "emotion_slots": emotion_slots,
        "default_profile": default_profile,
    }
    if chroma_rec:
        manifest_payload["default_key_color"] = "#00FF00"

    target_zip = (
        Path(out_zip).expanduser().resolve()
        if out_zip is not None
        else (pack_path / f"{char_id}_talkalive_import.zip").resolve()
    )
    target_zip.parent.mkdir(parents=True, exist_ok=True)

    manifest_bytes = json.dumps(manifest_payload, ensure_ascii=False, indent=2).encode("utf-8")
    total_uncompressed += len(manifest_bytes)

    fd_tmp_dir = Path(tempfile.mkdtemp(prefix=".ta_bundle_", dir=str(target_zip.parent)))
    tmp_poster = fd_tmp_dir / "poster.jpg"
    tmp_zip = fd_tmp_dir / f".{target_zip.name}.tmp"
    try:
        _export_poster_jpg(pack_path, clip_pairs[0][1], tmp_poster, max_w=1080, max_h=1920, quality=90)
        total_uncompressed += tmp_poster.stat().st_size
        if total_uncompressed > strict_size_limit:
            raise QAFailure(
                f"TalkAlive import bundle exceeds size limit ({total_uncompressed} > {strict_size_limit} bytes)"
            )

        with zipfile.ZipFile(tmp_zip, mode="w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("manifest.json", manifest_bytes, compress_type=zipfile.ZIP_STORED)
            zf.write(tmp_poster, arcname="poster.jpg", compress_type=zipfile.ZIP_STORED)
            for arcname, clip_file in zip_video_entries:
                zf.write(clip_file, arcname=arcname, compress_type=zipfile.ZIP_STORED)

        zip_bytes = tmp_zip.stat().st_size
        if zip_bytes > strict_size_limit:
            raise QAFailure(
                f"TalkAlive import bundle zip exceeds size limit ({zip_bytes} > {strict_size_limit} bytes)"
            )

        os.replace(tmp_zip, target_zip)
    finally:
        for p in (tmp_poster, tmp_zip):
            if p.exists():
                p.unlink(missing_ok=True)
        try:
            fd_tmp_dir.rmdir()
        except OSError:
            pass

    digest = sha256_file(target_zip)
    return {
        "status": "PASS",
        "zip_path": str(target_zip),
        "zip_name": target_zip.name,
        "zip_bytes": target_zip.stat().st_size,
        "sha256": digest,
        "character_id": char_id,
        "display_name": resolved_display_name,
        "scene": mapped_scene,
        "raw_scene_preset": raw_scene_preset,
        "background_preset": mapped_bg,
        "chroma_key_recommended": chroma_rec,
        "avatar_style": avatar_style,
        "lip_mode": lip_mode,
        "lip_sync_required": lip_sync_required,
        "fps": manifest_payload["fps"],
        "resolution": resolution,
        "frame_count": first_frame_count,
        "duration_ms": first_duration_ms,
        "prebuilt_25fps_cfr": all_25fps_cfr,
        "clip_source": str(clip_source_dir),
        "from_adapter": from_adapter,
        "poster": "poster.jpg",
        "state_count": len(states_dict),
        "states": list(states_dict.keys()),
    }
