"""Safe persistent background image validation, storage, and role config helpers."""

from __future__ import annotations

import io
import os
import re
import uuid
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

ALLOWED_BACKGROUND_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_BACKGROUND_MIMES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
}
MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
MAX_BACKGROUND_BYTES = 10 * 1024 * 1024  # 10 MiB
MAX_BACKGROUND_DIM = 4096
MAX_IMAGE_PIXELS = 4096 * 4096  # Decompression bomb guard

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_SAFE_BG_FILENAME_RE = re.compile(r"^[0-9a-f]{32}\.(png|jpg|jpeg|webp)$")
_CHROMA_PRESETS = {"green", "blue", "custom"}
_CHROMA_MODES = {"auto", "picked"}
ALLOWED_BACKGROUND_PRESETS = {"green_screen", "real_scene"}
DEFAULT_CHROMA_SPILL = 0.65


def default_chroma_key(*, enabled: bool = False) -> dict[str, Any]:
    return {
        "enabled": bool(enabled),
        "mode": "auto",
        "preset": "green",
        "key_color": "#00FF00",
        "similarity": 0.14,
        "smoothness": 0.08,
        "spill": DEFAULT_CHROMA_SPILL,
    }


def normalize_background_preset(raw: str | None, *, default: str = "real_scene") -> str:
    val = str(raw or "").strip().lower()
    if val == "green_screen":
        return "green_screen"
    if val in {"real_scene", "non_green", "normal"}:
        return "real_scene"
    return default


class BackgroundValidationError(ValueError):
    """Raised when an uploaded background image or role config fails validation."""

    def __init__(self, code: str, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def detect_image_magic(raw_bytes: bytes) -> str | None:
    """Detect PNG, JPEG, or WebP strictly from magic header bytes."""
    if len(raw_bytes) >= 8 and raw_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if len(raw_bytes) >= 3 and raw_bytes[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return ".webp"
    return None


def validate_and_inspect_background(
    *,
    filename: str,
    content_type: str | None,
    raw_bytes: bytes,
) -> tuple[str, str, int, int]:
    """Validate uploaded background bytes strictly.

    Enforces:
    - Non-empty, <= 10 MiB
    - Extension whitelist (.png, .jpg, .jpeg, .webp; SVG strictly forbidden)
    - Content-Type matches allowed image MIMEs when provided
    - Magic bytes match declared extension family
    - PIL decode with MAX_IMAGE_PIXELS bomb protection and <= 4096x4096 dimensions

    Returns ``(normalized_ext, mime_type, width, height)``.
    """
    raw_name = (filename or "").strip()
    if (
        not raw_name
        or "\x00" in raw_name
        or "/" in raw_name
        or "\\" in raw_name
        or ".." in raw_name
        or Path(raw_name).name != raw_name
    ):
        raise BackgroundValidationError("INVALID_FILENAME", "背景图文件名非法或包含路径字符")

    ext = Path(raw_name).suffix.lower()
    if ext == ".svg":
        raise BackgroundValidationError("FORBIDDEN_FORMAT", "禁止上传 .svg 背景图（防 XSS）")
    if ext not in ALLOWED_BACKGROUND_EXTS:
        raise BackgroundValidationError(
            "INVALID_IMAGE_FORMAT",
            f"不支持的图片格式 '{ext or '(none)'}'，仅支持 .png / .jpg / .jpeg / .webp",
        )

    if not raw_bytes:
        raise BackgroundValidationError("EMPTY_FILE", "背景图内容不能为空")
    if len(raw_bytes) > MAX_BACKGROUND_BYTES:
        raise BackgroundValidationError("PAYLOAD_TOO_LARGE", "背景图大小不得超过 10 MiB", status_code=413)

    if content_type:
        ct = content_type.split(";", 1)[0].strip().lower()
        if ct and ct not in ALLOWED_BACKGROUND_MIMES and ct != "application/octet-stream":
            raise BackgroundValidationError("INVALID_CONTENT_TYPE", f"不支持的 Content-Type：{ct}")

    magic_ext = detect_image_magic(raw_bytes)
    if magic_ext is None:
        raise BackgroundValidationError("INVALID_IMAGE_CONTENT", "文件头校验失败：不是有效的 PNG / JPEG / WebP 图片")
    norm_ext = ".jpg" if ext == ".jpeg" else ext
    if magic_ext != norm_ext:
        raise BackgroundValidationError("INVALID_IMAGE_CONTENT", "文件扩展名与实际图片格式不一致")

    # Reject decompression bombs using Pillow's MAX_IMAGE_PIXELS guard
    prev_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            w, h = img.size
            if w <= 0 or h <= 0:
                raise BackgroundValidationError("INVALID_IMAGE_CONTENT", "图片尺寸无效")
            if w * h > MAX_IMAGE_PIXELS or w > MAX_BACKGROUND_DIM or h > MAX_BACKGROUND_DIM:
                raise BackgroundValidationError(
                    "IMAGE_DIMENSIONS_EXCEEDED",
                    f"图片分辨率超过上限（最大 {MAX_BACKGROUND_DIM}×{MAX_BACKGROUND_DIM}，当前 {w}×{h}）",
                )
            img.verify()
    except BackgroundValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise BackgroundValidationError("DECOMPRESSION_BOMB", f"图片像素总量超限，已拒绝：{exc}") from exc
    except Exception as exc:
        raise BackgroundValidationError("INVALID_IMAGE_CONTENT", f"无法解码图片：{exc}") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_max

    final_ext = ".jpg" if ext == ".jpeg" else ext
    return final_ext, MIME_BY_EXT[final_ext], int(w), int(h)


def save_background_file(backgrounds_dir: Path, raw_bytes: bytes, ext: str) -> tuple[str, Path]:
    """Atomically write validated background image as ``{uuid.hex}{ext}``."""
    backgrounds_dir.mkdir(parents=True, exist_ok=True)
    safe_ext = ext.lower()
    if safe_ext not in ALLOWED_BACKGROUND_EXTS:
        raise BackgroundValidationError("INVALID_IMAGE_FORMAT", "非法图片扩展名")
    filename = f"{uuid.uuid4().hex}{safe_ext}"
    root = backgrounds_dir.resolve()
    dest = (root / filename).resolve()
    if dest.parent != root:
        raise BackgroundValidationError("INVALID_PATH", "存储路径越界")
    tmp = root / f".{filename}.tmp"
    try:
        tmp.write_bytes(raw_bytes)
        os.replace(tmp, dest)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        raise BackgroundValidationError("STORAGE_ERROR", f"保存背景图失败：{exc}", status_code=500) from exc
    return filename, dest


def resolve_safe_background_path(backgrounds_dir: Path, filename: str) -> Path | None:
    """Resolve a public background filename safely under backgrounds_dir."""
    name = (filename or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name or "\x00" in name:
        return None
    if not _SAFE_BG_FILENAME_RE.match(name):
        return None
    root = backgrounds_dir.resolve()
    target = (root / name).resolve()
    if target.parent != root or not target.is_file():
        return None
    return target


def _validate_chroma_key_dict(raw_ck: Any) -> dict[str, Any]:
    if raw_ck is None:
        return default_chroma_key(enabled=False)
    if not isinstance(raw_ck, dict):
        raise BackgroundValidationError("VALIDATION_ERROR", "chroma_key 必须是对象")
    mode = str(raw_ck.get("mode") or "auto").strip().lower()
    if mode not in _CHROMA_MODES:
        raise BackgroundValidationError("VALIDATION_ERROR", f"chroma_key.mode 非法：{mode}")
    preset = str(raw_ck.get("preset") or "green").strip().lower()
    if preset not in _CHROMA_PRESETS:
        raise BackgroundValidationError("VALIDATION_ERROR", f"chroma_key.preset 非法：{preset}")
    key_color = str(raw_ck.get("key_color") or "#00FF00").strip().upper()
    if not _HEX_COLOR_RE.match(key_color):
        raise BackgroundValidationError("VALIDATION_ERROR", f"key_color 须为 #RRGGBB 格式：{key_color}")

    def _clamp_unit(name: str, default: float) -> float:
        val = raw_ck.get(name, default)
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise BackgroundValidationError("VALIDATION_ERROR", f"chroma_key.{name} 须为 0–1 之间的数字")
        fval = float(val)
        if fval < 0.0 or fval > 1.0:
            raise BackgroundValidationError("VALIDATION_ERROR", f"chroma_key.{name} 超出范围 [0, 1]：{fval}")
        return round(fval, 4)

    return {
        "enabled": bool(raw_ck.get("enabled", False)),
        "mode": mode,
        "preset": preset,
        "key_color": key_color,
        "similarity": _clamp_unit("similarity", 0.14),
        "smoothness": _clamp_unit("smoothness", 0.08),
        "spill": _clamp_unit("spill", DEFAULT_CHROMA_SPILL),
    }


def validate_avatar_background_config(
    raw_config: dict[str, Any] | None,
    *,
    store: Any,
) -> dict[str, Any] | None:
    """Validate and normalize avatar `default_background_config_json` payload."""
    if raw_config is None:
        return None
    if not isinstance(raw_config, dict):
        raise BackgroundValidationError("VALIDATION_ERROR", "background 配置必须是对象或 null")

    bg_id_raw = raw_config.get("background_id")
    bg_id: str | None = None
    if bg_id_raw is not None and str(bg_id_raw).strip():
        bg_id = str(bg_id_raw).strip()
        if store.get_background(bg_id) is None:
            raise BackgroundValidationError("NOT_FOUND", f"背景图不存在：{bg_id}", status_code=404)

    chroma_key = _validate_chroma_key_dict(raw_config.get("chroma_key"))
    return {"background_id": bg_id, "chroma_key": chroma_key}


def validate_role_background_override(
    raw_config: dict[str, Any] | None,
    *,
    store: Any,
) -> dict[str, Any] | None:
    """Validate role `background_config_json` override (ONLY `background_id`).

    Any `chroma_key` sent by legacy clients is ignored so chroma parameters
    are strictly owned by the avatar.
    """
    if raw_config is None:
        return None
    if not isinstance(raw_config, dict):
        raise BackgroundValidationError("VALIDATION_ERROR", "background 配置必须是对象或 null")
    bg_id_raw = raw_config.get("background_id")
    if bg_id_raw is None or not str(bg_id_raw).strip():
        return None
    bg_id = str(bg_id_raw).strip()
    if store.get_background(bg_id) is None:
        raise BackgroundValidationError("NOT_FOUND", f"背景图不存在：{bg_id}", status_code=404)
    return {"background_id": bg_id}


def validate_role_background_config(
    raw_config: dict[str, Any] | None,
    *,
    store: Any,
) -> dict[str, Any] | None:
    """Backward-compatible alias delegating to avatar background validation."""
    return validate_avatar_background_config(raw_config, store=store)


def enrich_background_config_for_client(
    role_config: dict[str, Any] | None,
    *,
    store: Any,
    avatar_background_preset: str = "unknown",
    avatar_default_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve effective role background_config for frontend consumption.

    Rules:
    - Non-green-screen avatars NEVER expose enabled chroma keying or background replacement.
    - `chroma_key` ALWAYS comes from `avatar_default_config` (never role override).
    - `background_id` follows `role_config.background_id -> avatar_default_config.background_id -> None`.
    """
    preset = str(avatar_background_preset or "unknown").strip() or "unknown"
    is_green = preset == "green_screen"
    if not is_green:
        return {
            "background_id": None,
            "background_url": None,
            "avatar_background_id": None,
            "background_source": "none",
            "chroma_key": default_chroma_key(enabled=False),
            "chroma_key_recommended": False,
            "is_green_screen": False,
            "avatar_background_preset": preset,
            "default_key_color": None,
        }

    av_cfg = avatar_default_config if isinstance(avatar_default_config, dict) else {}
    r_cfg = role_config if isinstance(role_config, dict) else {}

    av_bg_id = str(av_cfg.get("background_id") or "").strip() or None
    role_bg_id = str(r_cfg.get("background_id") or "").strip() or None

    if role_bg_id:
        eff_bg_id = role_bg_id
        bg_source = "role_override"
    elif av_bg_id:
        eff_bg_id = av_bg_id
        bg_source = "avatar_default"
    else:
        eff_bg_id = None
        bg_source = "none"

    bg_url: str | None = None
    if eff_bg_id and store is not None:
        bg = store.get_background(eff_bg_id)
        if bg:
            bg_url = bg["url"]
        else:
            eff_bg_id = None
            bg_source = "none"

    raw_ck = av_cfg.get("chroma_key")
    if isinstance(raw_ck, dict):
        ck = {
            **default_chroma_key(enabled=False),
            **{
                "enabled": bool(raw_ck.get("enabled", False)),
                "mode": str(raw_ck.get("mode") or "auto"),
                "preset": str(raw_ck.get("preset") or "green"),
                "key_color": str(raw_ck.get("key_color") or "#00FF00").upper(),
                "similarity": float(raw_ck.get("similarity", 0.14)),
                "smoothness": float(raw_ck.get("smoothness", 0.08)),
                "spill": float(raw_ck.get("spill", DEFAULT_CHROMA_SPILL)),
            },
        }
    else:
        ck = default_chroma_key(enabled=False)

    return {
        "background_id": eff_bg_id,
        "background_url": bg_url,
        "avatar_background_id": av_bg_id,
        "background_source": bg_source,
        "chroma_key": ck,
        "chroma_key_recommended": True,
        "is_green_screen": True,
        "avatar_background_preset": preset,
        "default_key_color": "#00FF00",
    }
