from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .errors import InputError
from .media import sha256_file, video_info
from .scenes import DEFAULT_SCENE_EMOTION_ROUTING, DEFAULT_SCENE_PRESET
from .seamlock import DEFAULT_BLEND_FRAMES
from .spec import STATE_ORDER

_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_IGNORED_SUM_NAMES = frozenset({".DS_Store", "__pycache__"})


def _normalize_rel_posix(directory: Path, entry: str | Path) -> str:
    raw = str(entry).strip().lstrip("*")
    if not raw:
        raise InputError("SHA256SUMS entry path cannot be empty")
    candidate = Path(raw)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (directory / candidate).resolve()
    try:
        rel = resolved.relative_to(directory.resolve())
    except ValueError as exc:
        raise InputError(f"SHA256SUMS entry escapes pack directory: {entry}") from exc
    return rel.as_posix()


def write_sha256sums(
    directory: str | Path,
    *,
    filenames: Iterable[str | Path] | None = None,
    output_name: str = "SHA256SUMS",
    include_manifest: bool = True,
    recursive: bool = False,
) -> Path:
    """Generate a deterministic SHA256SUMS file that always includes `manifest.json` by default."""
    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        raise InputError(f"directory not found for SHA256SUMS: {root}")
    sums_path = root / output_name

    if filenames is None:
        iterator = root.rglob("*") if recursive else root.iterdir()
        rel_paths: set[str] = set()
        for p in iterator:
            if not p.is_file():
                continue
            rel = p.relative_to(root)
            if p.name == output_name or any(part in _IGNORED_SUM_NAMES or part.startswith(".") for part in rel.parts):
                continue
            rel_paths.add(rel.as_posix())
    else:
        rel_paths = {_normalize_rel_posix(root, item) for item in filenames}
        rel_paths.discard(output_name)

    if include_manifest:
        manifest_path = root / "manifest.json"
        if not manifest_path.is_file():
            raise InputError(f"manifest.json is required when generating {output_name}: {manifest_path}")
        rel_paths.add("manifest.json")

    lines: list[str] = []
    for rel_posix in sorted(rel_paths):
        target = root / rel_posix
        if not target.is_file():
            raise InputError(f"file listed for {output_name} does not exist: {target}")
        lines.append(f"{sha256_file(target)}  {rel_posix}")

    sums_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return sums_path


def verify_sha256sums(
    directory: str | Path,
    *,
    sums_path: str | Path | None = None,
    require_manifest: bool = True,
) -> dict[str, Any]:
    """Verify SHA256SUMS integrity, path confinement, and mandatory `manifest.json` presence."""
    root = Path(directory).expanduser().resolve()
    target_sums = Path(sums_path).expanduser().resolve() if sums_path else root / "SHA256SUMS"
    if not target_sums.is_file():
        return {
            "status": "FAIL",
            "ok": False,
            "sums_path": str(target_sums),
            "checked_count": 0,
            "manifest_included": False,
            "missing_files": [],
            "mismatched_files": [],
            "invalid_entries": [],
            "error": f"missing SHA256SUMS: {target_sums}",
        }

    parsed: dict[str, str] = {}
    invalid_entries: list[str] = []
    for raw_line in target_sums.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or not _SHA256_HEX_RE.match(parts[0]):
            invalid_entries.append(line)
            continue
        digest = parts[0].lower()
        rel_raw = parts[1].lstrip("*")
        if not rel_raw or rel_raw.startswith("/") or ".." in Path(rel_raw).parts:
            invalid_entries.append(line)
            continue
        try:
            rel_posix = _normalize_rel_posix(root, rel_raw)
        except InputError:
            invalid_entries.append(line)
            continue
        if rel_posix in parsed:
            invalid_entries.append(f"duplicate:{rel_posix}")
            continue
        parsed[rel_posix] = digest

    missing_files: list[str] = []
    mismatched_files: list[str] = []
    for rel_posix, expected_digest in sorted(parsed.items()):
        file_path = root / rel_posix
        if not file_path.is_file():
            missing_files.append(rel_posix)
            continue
        actual_digest = sha256_file(file_path).lower()
        if actual_digest != expected_digest:
            mismatched_files.append(rel_posix)

    manifest_included = "manifest.json" in parsed
    ok = (
        not invalid_entries
        and not missing_files
        and not mismatched_files
        and (manifest_included or not require_manifest)
    )
    result: dict[str, Any] = {
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "sums_path": str(target_sums),
        "checked_count": len(parsed),
        "manifest_included": manifest_included,
        "missing_files": missing_files,
        "mismatched_files": mismatched_files,
        "invalid_entries": invalid_entries,
    }
    if require_manifest and not manifest_included:
        result["error"] = "manifest_missing_from_sums"
    return result


def build_manifest(
    pack_dir: str | Path,
    *,
    character_id: str,
    qa_report: dict[str, Any],
    adapter_report: dict[str, Any] | None = None,
    adapter_verify: dict[str, Any] | None = None,
    provider_kind: str = "local_import",
    idle_source: str = "procedural_idle",
    seam_lock_frames: int = DEFAULT_BLEND_FRAMES,
    anchor_method: str = "median_composite",
    avatar_style: str = "realistic",
    lip_mode: str | None = None,
    lip_sync_required: bool | None = None,
    scene_preset: str = DEFAULT_SCENE_PRESET,
    states_order: list[str] | None = None,
    emotion_routing: dict[str, list[str]] | None = None,
    background_preset: str | None = None,
    display_name: str | None = None,
    talkalive_import_zip: dict[str, Any] | None = None,
) -> dict[str, Any]:
    pack_dir = Path(pack_dir).expanduser().resolve()
    anchor = pack_dir / "anchors" / "common_anchor.png"
    ordered_states = list(states_order) if states_order else list(STATE_ORDER)
    states = []
    for state in ordered_states:
        clip = pack_dir / "clips" / f"{character_id}_{state}.mp4"
        if not clip.is_file():
            clip = pack_dir / "clips" / f"{state}.mp4"
        info = video_info(clip)
        metrics = qa_report.get("states", {}).get(state, {})
        states.append(
            {
                "state_id": state,
                "source_kind": idle_source if state == "idle" else provider_kind,
                "path": str(clip.relative_to(pack_dir)),
                "sha256": sha256_file(clip),
                "bytes": clip.stat().st_size,
                "frame_count": info.nb_frames,
                "nb_frames": info.nb_frames,
                "fps": f"{info.fps_num}/{info.fps_den}",
                "duration": round(info.duration, 4),
                "width": info.width,
                "height": info.height,
                "first_frame_type": "I",
                "last_frame_type": "I",
                "seam_lock_frames": seam_lock_frames,
            }
        )

    summary = qa_report.get("summary", {})
    resolved_lip_mode = lip_mode if lip_mode and lip_mode != "auto" else (
        "animated_talk" if avatar_style == "stylized_3d" else "closed_lips"
    )
    resolved_lip_sync = (
        lip_sync_required
        if lip_sync_required is not None
        else (avatar_style == "realistic" or resolved_lip_mode == "closed_lips")
    )
    resolved_routing = (
        {k: list(v) for k, v in emotion_routing.items()}
        if emotion_routing
        else (
            {k: list(v) for k, v in DEFAULT_SCENE_EMOTION_ROUTING.items()}
            if ordered_states == list(STATE_ORDER)
            else {("neutral" if s == "idle" else s): [s] for s in ordered_states}
        )
    )
    manifest = {
        "schema_version": "1.0",
        "pack_id": f"{character_id}_v1",
        "character_id": character_id,
        "version": "v1",
        "scene_preset": scene_preset,
        "avatar_style": avatar_style,
        "lip_mode": resolved_lip_mode,
        "lip_sync_required": resolved_lip_sync,
        "provider": provider_kind,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "media_spec": qa_report.get("media_spec"),
        "anchor": {
            "path": "anchors/common_anchor.png",
            "sha256": sha256_file(anchor),
            "derivation_method": anchor_method,
            "source_clip_ids": [s for s in ordered_states if s != "idle"],
        },
        "states": states,
        "emotion_routing": resolved_routing,
        "qa_summary": {
            "status": qa_report.get("status"),
            "spec_ok": summary.get("spec_ok"),
            "boundary_keyframes_ok": summary.get("boundary_keyframes_ok"),
            "lossless_concat_ok": summary.get("lossless_concat_ok"),
            "splice_preview": qa_report.get("splice_preview"),
            "checked_at": datetime.now(timezone.utc).isoformat(),
        },
        "adapter": adapter_report,
        "adapter_verify": adapter_verify,
    }
    if background_preset:
        manifest["background_preset"] = background_preset
    if background_preset == "green_screen":
        manifest["chroma_key_recommended"] = True
        manifest["default_key_color"] = "#00FF00"
    if display_name:
        manifest["display_name"] = str(display_name).strip()[:120]
    if talkalive_import_zip is not None:
        manifest["talkalive_import_zip"] = talkalive_import_zip
    (pack_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest
