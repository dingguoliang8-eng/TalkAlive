"""Safe local avatar pack / short video importer reusing skills/avatar-pack local_import."""

from __future__ import annotations

import io
import json
import re
import shutil
import stat
import zipfile
from pathlib import Path
from typing import Any

from runtime.db.store import validate_rel_storage_dir

ALLOWED_AVATAR_MEDIA_EXTS = {".mp4", ".mov", ".png", ".jpg", ".jpeg", ".json"}
ALLOWED_VIDEO_EXTS = {".mp4", ".mov"}
MAX_AVATAR_UPLOAD_BYTES = 200 * 1024 * 1024  # 200 MiB
MAX_ZIP_ENTRIES = 128

_STATE_NAMES = (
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
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,48}$")


def sanitize_avatar_key(raw: str) -> str:
    clean = re.sub(r"[^a-z0-9_\-]+", "_", (raw or "").strip().lower()).strip("_-")
    if not clean:
        raise ValueError("Invalid avatar_key; use letters, numbers, '-' or '_'")
    if len(clean) < 2:
        clean = f"av_{clean}"
    clean = clean[:48]
    if not _SLUG_RE.match(clean):
        raise ValueError("avatar_key must match [a-z0-9][a-z0-9_-]{1,48}")
    return clean


def _validate_zip_member_name(name: str) -> str:
    norm = name.replace("\\", "/")
    if not norm or norm.startswith("/") or "\x00" in norm:
        raise ValueError(f"Unsafe archive entry path: {name!r}")
    if ":" in norm.split("/")[0]:
        raise ValueError(f"Archive entry contains drive prefix: {name!r}")
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in {".", ".."} for p in parts):
        raise ValueError(f"Archive entry attempts path traversal: {name!r}")
    # Flatten top-level wrapper folder when zip contains e.g. my_pack/demo_idle.mp4
    return parts[-1]


def _inspect_with_local_import(target_dir: Path, avatar_key: str) -> dict[str, Any]:
    """Use skills/avatar-pack's LocalImportProvider.doctor() when available."""
    try:
        from avatar_pack.providers.local_import import LocalImportProvider

        provider = LocalImportProvider(character_id=avatar_key, import_dir=target_dir)
        return provider.doctor()
    except ImportError:
        return {}


def import_avatar_payload(
    *,
    filename: str,
    raw_bytes: bytes,
    avatar_key: str,
    display_name: str,
    data_root: Path,
    avatar_style: str = "realistic",
    lip_mode: str = "closed_lips",
) -> dict[str, Any]:
    """Validate and unpack a 9-state zip pack or single short video into data/avatars/<key>/."""
    if not raw_bytes:
        raise ValueError("Uploaded file is empty")
    if len(raw_bytes) > MAX_AVATAR_UPLOAD_BYTES:
        raise ValueError("Uploaded file exceeds 200 MiB limit")

    safe_key = sanitize_avatar_key(avatar_key)
    ext = Path(filename or "").suffix.lower()
    if ext not in {".zip", *ALLOWED_VIDEO_EXTS}:
        raise ValueError(f"Unsupported upload type: {ext or '(none)'} (allowed: .zip, .mp4, .mov)")

    avatars_root = (data_root / "avatars").resolve()
    avatars_root.mkdir(parents=True, exist_ok=True)
    target_dir = (avatars_root / safe_key).resolve()
    if target_dir.parent != avatars_root:
        raise ValueError("Resolved target directory escaped data/avatars")
    if target_dir.exists():
        raise ValueError(f"Avatar directory for key {safe_key!r} already exists")

    style = avatar_style if avatar_style in {"realistic", "stylized_3d"} else "realistic"
    resolved_lip = lip_mode if lip_mode in {"closed_lips", "animated_talk"} else (
        "animated_talk" if style == "stylized_3d" else "closed_lips"
    )

    try:
        target_dir.mkdir(parents=True, exist_ok=False)
        extracted_files: list[str] = []

        if ext == ".zip":
            try:
                zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
            except zipfile.BadZipFile as exc:
                raise ValueError(f"Invalid zip archive: {exc}") from exc
            with zf:
                infos = [i for i in zf.infolist() if not i.is_dir()]
                if not infos:
                    raise ValueError("Zip archive contains no files")
                if len(infos) > MAX_ZIP_ENTRIES:
                    raise ValueError(f"Zip archive contains too many entries (max {MAX_ZIP_ENTRIES})")
                total_size = 0
                for info in infos:
                    # Reject symlinks
                    unix_mode = info.external_attr >> 16
                    if unix_mode and stat.S_ISLNK(unix_mode):
                        raise ValueError(f"Symlink entries are forbidden: {info.filename!r}")
                    base_name = _validate_zip_member_name(info.filename)
                    if base_name.startswith(".") or base_name.startswith("__MACOSX"):
                        continue
                    member_ext = Path(base_name).suffix.lower()
                    if member_ext not in ALLOWED_AVATAR_MEDIA_EXTS:
                        raise ValueError(
                            f"Forbidden file extension inside archive: {base_name!r} "
                            f"(allowed: {sorted(ALLOWED_AVATAR_MEDIA_EXTS)})"
                        )
                    total_size += max(0, info.file_size)
                    if total_size > MAX_AVATAR_UPLOAD_BYTES:
                        raise ValueError("Uncompressed archive exceeds 200 MiB safety limit")
                    dest = (target_dir / base_name).resolve()
                    if dest.parent != target_dir:
                        raise ValueError("Archive entry escaped target directory")
                    with zf.open(info, "r") as src, dest.open("wb") as out:
                        shutil.copyfileobj(src, out)
                    extracted_files.append(base_name)
        else:
            dest_name = f"{safe_key}_idle{ext}"
            dest = (target_dir / dest_name).resolve()
            dest.write_bytes(raw_bytes)
            extracted_files.append(dest_name)

        # Build normalized states map reusing LocalImportProvider when available
        states_map: dict[str, dict[str, Any]] = {}
        existing_manifest_path = target_dir / "manifest.json"
        existing_manifest: dict[str, Any] = {}
        if existing_manifest_path.is_file():
            try:
                loaded = json.loads(existing_manifest_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing_manifest = loaded
            except (OSError, json.JSONDecodeError):
                existing_manifest = {}

        if isinstance(existing_manifest.get("states"), dict):
            for sid, item in existing_manifest["states"].items():
                if not isinstance(item, dict):
                    continue
                vid = str(item.get("video") or "").strip()
                if vid and (target_dir / Path(vid).name).is_file():
                    states_map[str(sid)] = {
                        **item,
                        "avatar_id": str(item.get("avatar_id") or f"{safe_key}_{sid}"),
                        "video": Path(vid).name,
                    }

        doctor = _inspect_with_local_import(target_dir, safe_key)
        video_files = sorted(f for f in extracted_files if Path(f).suffix.lower() in ALLOWED_VIDEO_EXTS)
        for vname in video_files:
            stem = Path(vname).stem.lower()
            matched_state = None
            for st_name in _STATE_NAMES:
                if stem == st_name or stem.endswith(f"_{st_name}"):
                    matched_state = st_name
                    break
            state_id = matched_state or (stem if stem not in states_map else "idle")
            if state_id not in states_map:
                states_map[state_id] = {
                    "avatar_id": f"{safe_key}_{state_id}",
                    "video": vname,
                    "label_zh": state_id,
                    "label_en": state_id,
                }

        if not states_map:
            raise ValueError("Archive/upload must contain at least one .mp4 or .mov video file")

        fps_raw = existing_manifest.get("fps", 25)
        try:
            fps = float(fps_raw)
        except (TypeError, ValueError):
            fps = 25.0

        manifest: dict[str, Any] = {
            "avatar_pack": existing_manifest.get("avatar_pack") or safe_key,
            "avatar_key": safe_key,
            "display_name": (display_name or safe_key).strip()[:120],
            "source_type": "local_import",
            "avatar_style": style,
            "lip_mode": resolved_lip,
            "lip_sync_required": resolved_lip != "animated_talk",
            "fps": int(fps) if fps.is_integer() else fps,
            "asset_base_url": f"/data/avatars/{safe_key}",
            "states": states_map,
            "local_import_doctor": {
                "provider": doctor.get("provider", "local_import"),
                "found_videos": doctor.get("found_videos", list(states_map.keys())),
                "has_dynamic_idle": "idle" in states_map,
            },
        }
        (target_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        return {
            "avatar_key": safe_key,
            "display_name": manifest["display_name"],
            "source_type": "local_import",
            "storage_dir": validate_rel_storage_dir(f"data/avatars/{safe_key}"),
            "avatar_style": style,
            "lip_mode": resolved_lip,
            "lip_sync_req": manifest["lip_sync_required"],
            "fps": fps,
            "state_count": len(states_map),
            "manifest": manifest,
        }
    except Exception:
        shutil.rmtree(target_dir, ignore_errors=True)
        raise
