"""Safe local avatar pack / short video importer reusing skills/avatar-pack local_import."""

from __future__ import annotations

import io
import json
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from runtime.db.store import validate_rel_storage_dir

ALLOWED_AVATAR_MEDIA_EXTS = {".mp4", ".mov", ".png", ".jpg", ".jpeg", ".json"}
ALLOWED_VIDEO_EXTS = {".mp4", ".mov"}
MAX_AVATAR_UPLOAD_BYTES = 200 * 1024 * 1024  # 200 MiB
STREAM_CHUNK_BYTES = 1024 * 1024  # 1 MiB chunked streaming write
MAX_ZIP_ENTRIES = 128
MAX_VIDEO_DURATION_S = 60.0
MIN_VIDEO_SHORT_EDGE = 480
WARN_VIDEO_SHORT_EDGE = 720
MAX_VIDEO_LONG_EDGE = 1920

ALLOWED_AVATAR_SCENES = (
    "showroom_presenter",
    "livestream_host",
    "stylized_3d",
    "custom",
)
_SCENE_ALIASES = {
    "showroom_explain": "showroom_presenter",
}
_STATE_NAMES = (
    "explain_base_a",
    "explain_base_b",
    "explain_base_c",
    "explain_base",
    "explain_left",
    "explain_right",
    "idle",
    "welcome",
    "thinking",
    "explain",
    "happy",
    "nod",
)
_POSTER_EXTS = {".jpg", ".jpeg", ".png"}
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,48}$")
STATE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")


def validate_clip_state_id(raw: str) -> str:
    clean = (raw or "").strip()
    if not STATE_ID_RE.match(clean):
        raise ValueError("动作 ID 须以小写字母开头，仅含小写字母、数字与下划线，长度 2–32 位（如 wave_bye）")
    return clean


def add_avatar_clip_from_path(
    *,
    filename: str,
    payload_path: Path,
    avatar_key: str,
    state_id: str,
    data_root: Path,
) -> dict[str, Any]:
    """Validate, 25fps-CFR normalize, and atomically store a single clip under data/avatars/<avatar_key>/."""
    if not payload_path.is_file():
        raise ValueError("Uploaded file is missing")
    file_size = payload_path.stat().st_size
    if file_size == 0:
        raise ValueError("Uploaded file is empty")
    if file_size > MAX_AVATAR_UPLOAD_BYTES:
        raise ValueError("Uploaded file exceeds 200 MiB limit")

    safe_key = sanitize_avatar_key(avatar_key)
    safe_state = validate_clip_state_id(state_id)
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_VIDEO_EXTS:
        raise ValueError(f"仅支持 .mp4 或 .mov 视频文件（当前：{ext or '(none)'}）")

    avatars_root = (data_root / "avatars").resolve()
    avatars_root.mkdir(parents=True, exist_ok=True)
    target_dir = (avatars_root / safe_key).resolve()
    if target_dir.parent != avatars_root:
        raise ValueError("Resolved avatar directory escaped data/avatars")
    target_dir.mkdir(parents=True, exist_ok=True)

    source_dir = (target_dir / "source").resolve()
    if source_dir.parent != target_dir:
        raise ValueError("Resolved source directory escaped avatar folder")
    source_dir.mkdir(parents=True, exist_ok=True)

    safe_name = f"{safe_key}_{safe_state}.mp4"
    final_path = (target_dir / safe_name).resolve()
    if final_path.parent != target_dir:
        raise ValueError("Resolved clip file escaped avatar folder")

    orig_backup = (source_dir / f"{safe_key}_{safe_state}{ext}").resolve()
    tmp_orig = source_dir / f".{safe_key}_{safe_state}.{secrets.token_hex(4)}{ext}"
    tmp_norm = target_dir / f".{safe_key}_{safe_state}.{secrets.token_hex(4)}.norm.mp4"
    try:
        shutil.copy2(payload_path, tmp_orig)
        norm_res = normalize_video_25fps_cfr(tmp_orig, tmp_norm, target_fps=25)
        tmp_orig.replace(orig_backup)
        tmp_norm.replace(final_path)
    finally:
        tmp_orig.unlink(missing_ok=True)
        tmp_norm.unlink(missing_ok=True)

    return {
        "video": safe_name,
        "meta": norm_res.get("meta") or {},
        "warnings": list(norm_res.get("warnings") or []),
    }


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


def normalize_avatar_scene(raw: str | None) -> str:
    clean = (raw or "").strip().lower()
    clean = _SCENE_ALIASES.get(clean, clean)
    return clean if clean in ALLOWED_AVATAR_SCENES else "custom"


def generate_unique_avatar_key(
    data_root: Path,
    existing_keys: set[str] | None = None,
    *,
    max_attempts: int = 32,
) -> str:
    avatars_root = (data_root / "avatars").resolve()
    used = {str(k).strip().lower() for k in (existing_keys or set()) if k}
    for _ in range(max_attempts):
        candidate = f"av_{secrets.token_hex(4)}"
        if candidate in used:
            continue
        if (avatars_root / candidate).exists():
            continue
        return candidate
    raise RuntimeError("Failed to generate a unique avatar_key")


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


async def save_upload_stream_to_temp(
    upload_file: Any,
    *,
    suffix: str = ".bin",
    max_bytes: int = MAX_AVATAR_UPLOAD_BYTES,
    chunk_bytes: int = STREAM_CHUNK_BYTES,
) -> tuple[Path, int]:
    """Stream an UploadFile to a temporary file in fixed-size chunks (never loads 200 MiB into RAM)."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="ta_avatar_upload_"))
    tmp_path = tmp_dir / f"payload{suffix}"
    total = 0
    try:
        with tmp_path.open("wb") as out:
            while True:
                chunk = await upload_file.read(chunk_bytes)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"Uploaded file exceeds {max_bytes // (1024 * 1024)} MiB limit")
                out.write(chunk)
        if total == 0:
            raise ValueError("Uploaded file is empty")
        return tmp_path, total
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


def _parse_fps_ratio(raw: str) -> float:
    text = (raw or "").strip()
    if not text:
        return 0.0
    if "/" in text:
        num_s, den_s = text.split("/", 1)
        try:
            num, den = float(num_s), float(den_s)
            return num / den if den > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def probe_video_metadata(video_path: Path) -> dict[str, Any]:
    """Inspect video codec, pixel format, resolution, fps, audio streams, duration, and frame count using ffprobe."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {
            "available": False,
            "width": 0,
            "height": 0,
            "fps": 25.0,
            "r_fps": 25.0,
            "avg_fps": 25.0,
            "codec": "",
            "pix_fmt": "",
            "audio_streams": 0,
            "has_audio": False,
            "duration_s": 0.0,
            "frame_count": 0,
        }
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name,pix_fmt,width,height,r_frame_rate,avg_frame_rate,nb_frames,duration",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise ValueError(f"无法读取视频信息：{video_path.name} ({(proc.stderr or '').strip()[:160]})")
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"ffprobe 输出解析失败：{exc}") from exc
    streams = data.get("streams") or []
    video_streams = [s for s in streams if isinstance(s, dict) and s.get("codec_type", "video") == "video"]
    audio_streams = sum(1 for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio")
    if not video_streams:
        raise ValueError(f"视频文件不含有效视频轨道：{video_path.name}")
    st = video_streams[0]
    width = int(st.get("width") or 0)
    height = int(st.get("height") or 0)
    codec = str(st.get("codec_name") or "").strip().lower()
    pix_fmt = str(st.get("pix_fmt") or "").strip().lower()
    r_fps = _parse_fps_ratio(str(st.get("r_frame_rate") or ""))
    avg_fps = _parse_fps_ratio(str(st.get("avg_frame_rate") or ""))
    fps = r_fps or avg_fps or 25.0
    dur_raw = st.get("duration") or (data.get("format") or {}).get("duration") or 0.0
    try:
        duration_s = float(dur_raw)
    except (TypeError, ValueError):
        duration_s = 0.0
    nb_raw = st.get("nb_frames")
    try:
        nb_frames = int(nb_raw) if nb_raw and str(nb_raw).isdigit() else 0
    except (TypeError, ValueError):
        nb_frames = 0
    if nb_frames <= 0 and duration_s > 0 and fps > 0:
        nb_frames = int(round(duration_s * fps))
    return {
        "available": True,
        "width": width,
        "height": height,
        "fps": round(fps, 3) if fps > 0 else 25.0,
        "r_fps": round(r_fps, 3) if r_fps > 0 else 0.0,
        "avg_fps": round(avg_fps, 3) if avg_fps > 0 else 0.0,
        "codec": codec,
        "pix_fmt": pix_fmt,
        "audio_streams": audio_streams,
        "has_audio": audio_streams > 0,
        "duration_s": round(duration_s, 3),
        "frame_count": nb_frames,
    }


def validate_video_specs(meta: dict[str, Any], filename: str) -> tuple[list[str], tuple[int, int] | None]:
    """Validate resolution and duration; return (warnings, optional_target_scale_wh)."""
    if not meta.get("available"):
        return [], None
    w = int(meta.get("width") or 0)
    h = int(meta.get("height") or 0)
    dur = float(meta.get("duration_s") or 0.0)
    if dur > MAX_VIDEO_DURATION_S:
        raise ValueError(f"视频时长 {dur:.1f}s 超过上限 {MAX_VIDEO_DURATION_S:.0f}s，请裁剪后再上传 ({filename})")
    if w <= 0 or h <= 0:
        raise ValueError(f"无法识别视频分辨率：{filename}")
    short_edge = min(w, h)
    long_edge = max(w, h)
    warnings: list[str] = []
    if short_edge < MIN_VIDEO_SHORT_EDGE:
        raise ValueError(
            f"视频短边分辨率过低（{w}×{h}，要求短边 ≥ {MIN_VIDEO_SHORT_EDGE}px）：{filename}"
        )
    if short_edge < WARN_VIDEO_SHORT_EDGE:
        warnings.append(
            f"视频分辨率偏低（{w}×{h}，建议短边 ≥ {WARN_VIDEO_SHORT_EDGE}px），嘴部细节可能偏软"
        )
    scale_wh: tuple[int, int] | None = None
    if long_edge > MAX_VIDEO_LONG_EDGE:
        ratio = MAX_VIDEO_LONG_EDGE / float(long_edge)
        nw = max(2, int(round(w * ratio)) & ~1)
        nh = max(2, int(round(h * ratio)) & ~1)
        scale_wh = (nw, nh)
        warnings.append(f"视频长边超过 {MAX_VIDEO_LONG_EDGE}px（{w}×{h}），烘焙副本已等比缩放至 {nw}×{nh}")
    return warnings, scale_wh


def _is_compliant_25fps_cfr(
    meta: dict[str, Any],
    *,
    src_path: Path,
    target_fps: int = 25,
    scale_wh: tuple[int, int] | None = None,
) -> bool:
    """Return True when input MP4 already meets H.264/yuv420p/no-audio/target_fps CFR constraints."""
    if not meta.get("available") or scale_wh is not None:
        return False
    if src_path.suffix.lower() != ".mp4":
        return False
    w = int(meta.get("width") or 0)
    h = int(meta.get("height") or 0)
    if w <= 0 or h <= 0 or (w % 2 != 0) or (h % 2 != 0):
        return False
    if str(meta.get("codec") or "").lower() != "h264":
        return False
    if str(meta.get("pix_fmt") or "").lower() != "yuv420p":
        return False
    if int(meta.get("audio_streams") or 0) != 0:
        return False
    r_fps = float(meta.get("r_fps") or 0.0)
    avg_fps = float(meta.get("avg_fps") or 0.0)
    if r_fps <= 0 or avg_fps <= 0:
        return False
    return abs(r_fps - target_fps) <= 0.05 and abs(avg_fps - target_fps) <= 0.05


def normalize_video_25fps_cfr(
    src_path: Path,
    dst_path: Path,
    *,
    target_fps: int = 25,
    timeout_s: int = 120,
) -> dict[str, Any]:
    """Validate specs and normalize video to 25fps CFR H.264 yuv420p (lossless passthrough if already compliant)."""
    meta = probe_video_metadata(src_path)
    warnings, scale_wh = validate_video_specs(meta, src_path.name)
    if _is_compliant_25fps_cfr(meta, src_path=src_path, target_fps=target_fps, scale_wh=scale_wh):
        if src_path.resolve() != dst_path.resolve():
            shutil.copy2(src_path, dst_path)
        return {
            "normalized": False,
            "passthrough": True,
            "warnings": warnings,
            "meta": meta,
            "source_meta": meta,
            "reason": "already_compliant_25fps_cfr",
        }
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        if src_path.resolve() != dst_path.resolve():
            shutil.copy2(src_path, dst_path)
        return {"normalized": False, "warnings": warnings, "meta": meta, "reason": "ffmpeg_not_found"}

    vf_parts = [f"fps={target_fps}"]
    if scale_wh is not None:
        nw, nh = scale_wh
        vf_parts.append(f"scale={nw}:{nh}:flags=lanczos")
    else:
        # Ensure even dimensions for yuv420p
        vf_parts.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    vf = ",".join(vf_parts)

    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(src_path),
        "-vf",
        vf,
        "-r",
        str(target_fps),
        "-vsync",
        "cfr",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-an",
        str(dst_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, check=False)
    if proc.returncode != 0:
        raise ValueError(f"FFmpeg 25fps 标准化失败 ({src_path.name})：{(proc.stderr or '')[-240:]}")
    out_meta = probe_video_metadata(dst_path)
    return {
        "normalized": True,
        "warnings": warnings,
        "meta": out_meta,
        "source_meta": meta,
    }


def _build_converged_single_video_emotion_slots(safe_key: str) -> dict[str, Any]:
    """Converge all standard emotion slots back to `{safe_key}_idle` for single-video imports."""
    idle_id = f"{safe_key}_idle"
    return {
        "neutral": {
            "description": "自然呼吸待机",
            "primary": idle_id,
            "variants": [idle_id],
            "repeat_mode": "loop_idle",
            "aliases": ["idle", "calm"],
            "enabled": True,
        },
        "welcome": {
            "description": "开场问候（单视频回退待机）",
            "primary": idle_id,
            "variants": [idle_id],
            "repeat_mode": "once_then_explain",
            "aliases": ["greet", "greeting"],
            "enabled": True,
        },
        "explain": {
            "description": "日常讲解（单视频回退待机）",
            "primary": idle_id,
            "variants": [idle_id],
            "repeat_mode": "once_then_explain",
            "aliases": ["present", "guide"],
            "enabled": True,
        },
        "nod": {
            "description": "点头确认（单视频回退待机）",
            "primary": idle_id,
            "variants": [idle_id],
            "repeat_mode": "once_then_explain",
            "aliases": ["agree", "ack"],
            "enabled": True,
        },
        "happy": {
            "description": "开心微笑（单视频回退待机）",
            "primary": idle_id,
            "variants": [idle_id],
            "repeat_mode": "once_then_explain",
            "aliases": ["smile", "thanks"],
            "enabled": True,
        },
        "thinking": {
            "description": "思考过渡（单视频回退待机）",
            "primary": idle_id,
            "variants": [idle_id],
            "repeat_mode": "once_then_explain",
            "aliases": ["ponder", "wait"],
            "optional": True,
            "thinking_trigger_ms": 0,
            "enabled": True,
        },
    }


def import_avatar_from_path(
    *,
    filename: str,
    payload_path: Path,
    avatar_key: str = "",
    display_name: str = "",
    data_root: Path,
    avatar_style: str = "",
    lip_mode: str = "",
    scene: str = "",
    background_preset: str = "",
    existing_keys: set[str] | None = None,
    normalize_videos: bool = False,
) -> dict[str, Any]:
    """Validate and unpack a streamed zip pack or single video file without loading 200 MiB into RAM."""
    if not payload_path.is_file():
        raise ValueError("Uploaded file is missing")
    file_size = payload_path.stat().st_size
    if file_size == 0:
        raise ValueError("Uploaded file is empty")
    if file_size > MAX_AVATAR_UPLOAD_BYTES:
        raise ValueError("Uploaded file exceeds 200 MiB limit")

    raw_key = (avatar_key or "").strip()
    safe_key = (
        sanitize_avatar_key(raw_key)
        if raw_key
        else generate_unique_avatar_key(data_root, existing_keys=existing_keys)
    )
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

    warnings: list[str] = []
    probed_first_meta: dict[str, Any] = {}
    passthrough_count = 0
    try:
        target_dir.mkdir(parents=True, exist_ok=False)
        extracted_files: list[str] = []

        if ext == ".zip":
            try:
                zf = zipfile.ZipFile(payload_path)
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
                        shutil.copyfileobj(src, out, length=STREAM_CHUNK_BYTES)
                    extracted_files.append(base_name)
        else:
            dest_name = f"{safe_key}_idle{ext}"
            dest = (target_dir / dest_name).resolve()
            shutil.copy2(payload_path, dest)
            extracted_files.append(dest_name)

        # Optionally standardize uploaded videos to 25fps CFR (lossless passthrough if already compliant)
        if normalize_videos:
            source_dir = target_dir / "source"
            source_dir.mkdir(parents=True, exist_ok=True)
            norm_files: list[str] = []
            for fname in extracted_files:
                fpath = target_dir / fname
                if fpath.suffix.lower() not in ALLOWED_VIDEO_EXTS:
                    norm_files.append(fname)
                    continue
                orig_backup = source_dir / fname
                shutil.copy2(fpath, orig_backup)
                out_name = f"{fpath.stem}.mp4"
                out_tmp = target_dir / f".{fpath.stem}.norm.mp4"
                res = normalize_video_25fps_cfr(orig_backup, out_tmp, target_fps=25)
                if res.get("passthrough"):
                    passthrough_count += 1
                if not probed_first_meta and isinstance(res.get("meta"), dict):
                    probed_first_meta = res["meta"]
                warnings.extend(res.get("warnings") or [])
                out_final = target_dir / out_name
                if fpath != out_final and fpath.exists():
                    fpath.unlink(missing_ok=True)
                out_tmp.replace(out_final)
                norm_files.append(out_name)
            extracted_files = norm_files

        # Read existing manifest.json before resolving metadata so empty form fields defer to bundle manifest.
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

        explicit_style = (avatar_style or "").strip().lower()
        manifest_style = str(existing_manifest.get("avatar_style") or "").strip().lower()
        if explicit_style in {"realistic", "stylized_3d"}:
            style = explicit_style
        elif manifest_style in {"realistic", "stylized_3d"}:
            style = manifest_style
        else:
            style = "realistic"

        explicit_lip = (lip_mode or "").strip().lower()
        manifest_lip = str(existing_manifest.get("lip_mode") or "").strip().lower()
        if explicit_lip in {"closed_lips", "animated_talk"}:
            resolved_lip = explicit_lip
        elif manifest_lip in {"closed_lips", "animated_talk"}:
            resolved_lip = manifest_lip
        else:
            resolved_lip = "animated_talk" if style == "stylized_3d" else "closed_lips"

        explicit_scene = (scene or "").strip()
        manifest_scene = str(existing_manifest.get("scene") or existing_manifest.get("scene_preset") or "").strip()
        if explicit_scene:
            resolved_scene = normalize_avatar_scene(explicit_scene)
        elif manifest_scene:
            resolved_scene = normalize_avatar_scene(manifest_scene)
        else:
            resolved_scene = "custom"

        resolved_display_name = (
            (display_name or "").strip()
            or str(existing_manifest.get("display_name") or "").strip()
            or safe_key
        )[:120]

        def _ingest_manifest_state(sid_raw: Any, item: dict[str, Any]) -> None:
            sid = str(sid_raw or "").strip()
            if not sid:
                return
            vid = str(item.get("video") or item.get("path") or "").strip()
            base_vid = Path(vid).name
            if normalize_videos and base_vid and Path(base_vid).suffix.lower() in ALLOWED_VIDEO_EXTS:
                cand_mp4 = f"{Path(base_vid).stem}.mp4"
                if (target_dir / cand_mp4).is_file():
                    base_vid = cand_mp4
            if base_vid and (target_dir / base_vid).is_file():
                label_zh = str(item.get("label_zh") or item.get("label") or sid)
                label_en = str(item.get("label_en") or sid)
                entry: dict[str, Any] = {
                    **item,
                    "avatar_id": str(item.get("avatar_id") or f"{safe_key}_{sid}"),
                    "video": base_vid,
                    "label": str(item.get("label") or label_zh),
                    "label_zh": label_zh,
                    "label_en": label_en,
                }
                entry.pop("state_id", None)
                entry.pop("path", None)
                states_map[sid] = entry

        raw_m_states = existing_manifest.get("states")
        if isinstance(raw_m_states, dict):
            for sid, item in raw_m_states.items():
                if isinstance(item, dict):
                    _ingest_manifest_state(sid, item)
        elif isinstance(raw_m_states, list):
            for item in raw_m_states:
                if isinstance(item, dict):
                    _ingest_manifest_state(item.get("state_id") or item.get("id"), item)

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

        is_single_video = len(states_map) == 1 and "idle" in states_map
        explicit_preset = str(background_preset or "").strip().lower()
        manifest_preset = str(existing_manifest.get("background_preset") or "").strip().lower()
        if explicit_preset in {"green_screen", "real_scene"}:
            raw_bg_preset = explicit_preset
        elif manifest_preset in {"green_screen", "real_scene"}:
            raw_bg_preset = manifest_preset
        elif existing_manifest.get("chroma_key_recommended") is True:
            raw_bg_preset = "green_screen"
        else:
            raw_bg_preset = "real_scene"
        chroma_rec = raw_bg_preset == "green_screen"
        default_key_color = str(existing_manifest.get("default_key_color") or ("#00FF00" if chroma_rec else "")).strip() if chroma_rec else ""

        fps_raw = 25 if normalize_videos else existing_manifest.get("fps", 25)
        try:
            fps = float(fps_raw)
        except (TypeError, ValueError):
            fps = 25.0

        # Resolve poster image (preserve manifest poster or detect standard filenames)
        poster_name = ""
        manifest_poster = str(existing_manifest.get("poster") or "").strip()
        if manifest_poster:
            cand_poster = Path(manifest_poster).name
            if cand_poster.lower().endswith(tuple(_POSTER_EXTS)) and (target_dir / cand_poster).is_file():
                poster_name = cand_poster
        if not poster_name:
            for cand_poster in ("poster.jpg", "poster.png", "poster.jpeg", "common_anchor.png"):
                if (target_dir / cand_poster).is_file():
                    poster_name = cand_poster
                    break

        manifest: dict[str, Any] = {
            "avatar_pack": existing_manifest.get("avatar_pack") or safe_key,
            "avatar_key": safe_key,
            "display_name": resolved_display_name,
            "source_type": "local_import",
            "scene": resolved_scene,
            "scene_preset": resolved_scene,
            "avatar_style": style,
            "lip_mode": resolved_lip,
            "lip_sync_required": resolved_lip != "animated_talk",
            "background_preset": raw_bg_preset,
            "chroma_key_recommended": chroma_rec,
            "fps": int(fps) if fps.is_integer() else fps,
            "asset_base_url": f"/data/avatars/{safe_key}",
            "states": states_map,
            "local_import_doctor": {
                "provider": doctor.get("provider", "local_import"),
                "found_videos": doctor.get("found_videos", list(states_map.keys())),
                "has_dynamic_idle": "idle" in states_map,
            },
        }
        if poster_name:
            manifest["poster"] = poster_name
        if isinstance(existing_manifest.get("resolution"), list) and len(existing_manifest["resolution"]) == 2:
            manifest["resolution"] = existing_manifest["resolution"]
        elif probed_first_meta.get("width") and probed_first_meta.get("height"):
            manifest["resolution"] = [int(probed_first_meta["width"]), int(probed_first_meta["height"])]
        for extra_key in ("frame_count", "duration_ms", "seam_lock_frames", "raw_scene_preset"):
            if existing_manifest.get(extra_key) is not None:
                manifest[extra_key] = existing_manifest[extra_key]
        if isinstance(existing_manifest.get("showcase_clips"), list) and existing_manifest["showcase_clips"]:
            manifest["showcase_clips"] = existing_manifest["showcase_clips"]
        if isinstance(existing_manifest.get("default_profile"), dict) and existing_manifest["default_profile"]:
            manifest["default_profile"] = existing_manifest["default_profile"]
        if existing_manifest.get("prebuilt_25fps_cfr") is True:
            manifest["prebuilt_25fps_cfr"] = True
        if normalize_videos and passthrough_count > 0:
            manifest["passthrough_25fps_count"] = passthrough_count
        if default_key_color:
            manifest["default_key_color"] = default_key_color
        if isinstance(existing_manifest.get("emotion_slots"), dict) and existing_manifest["emotion_slots"]:
            manifest["emotion_slots"] = existing_manifest["emotion_slots"]
        elif is_single_video:
            # Converge missing emotion slots back to {safe_key}_idle so Mock mode never falls back to waveform.
            manifest["emotion_slots"] = _build_converged_single_video_emotion_slots(safe_key)
        if isinstance(existing_manifest.get("emotion_routing"), dict) and existing_manifest["emotion_routing"]:
            manifest["emotion_routing"] = existing_manifest["emotion_routing"]
        if warnings:
            manifest["import_warnings"] = warnings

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
            "background_preset": raw_bg_preset,
            "manifest": manifest,
            "warnings": warnings,
        }
    except Exception:
        shutil.rmtree(target_dir, ignore_errors=True)
        raise


def import_avatar_payload(
    *,
    filename: str,
    raw_bytes: bytes,
    avatar_key: str = "",
    display_name: str = "",
    data_root: Path,
    avatar_style: str = "",
    lip_mode: str = "",
    scene: str = "",
    background_preset: str = "",
    existing_keys: set[str] | None = None,
    normalize_videos: bool = False,
) -> dict[str, Any]:
    """Backward-compatible wrapper around ``import_avatar_from_path`` for in-memory payloads."""
    if not raw_bytes:
        raise ValueError("Uploaded file is empty")
    if len(raw_bytes) > MAX_AVATAR_UPLOAD_BYTES:
        raise ValueError("Uploaded file exceeds 200 MiB limit")
    ext = Path(filename or "").suffix.lower() or ".bin"
    tmp_dir = Path(tempfile.mkdtemp(prefix="ta_avatar_bytes_"))
    tmp_path = tmp_dir / f"payload{ext}"
    try:
        tmp_path.write_bytes(raw_bytes)
        res = import_avatar_from_path(
            filename=filename,
            payload_path=tmp_path,
            avatar_key=avatar_key,
            display_name=display_name,
            data_root=data_root,
            avatar_style=avatar_style,
            lip_mode=lip_mode,
            scene=scene,
            background_preset=background_preset,
            existing_keys=existing_keys,
            normalize_videos=normalize_videos,
        )
        res.pop("warnings", None)
        return res
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
