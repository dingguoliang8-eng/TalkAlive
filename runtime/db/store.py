"""Thread-safe SQLite repository for TalkAlive Studio (zero external dependencies)."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from runtime.admin.security import generate_device_token, generate_token, sha256_hex
from runtime.config import repo_root
from runtime.db.schema import SCHEMA_SQL, SCHEMA_VERSION

ALLOWED_KB_EXTENSIONS = {".md", ".txt", ".json"}
ALLOWED_DEVICE_TYPES = {"web_kiosk", "display_screen", "android", "desktop", "custom"}
ALLOWED_VOICE_PROVIDERS_P1 = {"edge_tts", "openai_tts", "off"}

_KEY_LIKE_NAME_RE = re.compile(r"(api[_-]?key|secret|token|password|private[_-]?key)", re.IGNORECASE)
_SECRET_VALUE_RE = re.compile(r"(?:^|[^A-Za-z0-9])(sk-[A-Za-z0-9_-]{12,}|AIza[A-Za-z0-9_-]{20,})")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._\-\u4e00-\u9fff ]+$")

BUILTIN_VOICE_SEEDS: tuple[dict[str, Any], ...] = (
    {
        "id": "voice_edge_zh_xiaoxiao",
        "voice_key": "edge_zh_xiaoxiao",
        "display_name": "晓晓（中文女声 · 默认）",
        "provider": "edge_tts",
        "provider_voice": "zh-CN-XiaoxiaoNeural",
        "language": "zh",
        "rate": "+0%",
        "sample_text": "你好，欢迎体验 TalkAlive 实时数字人引擎。",
    },
    {
        "id": "voice_edge_zh_yunxi",
        "voice_key": "edge_zh_yunxi",
        "display_name": "云希（中文男声）",
        "provider": "edge_tts",
        "provider_voice": "zh-CN-YunxiNeural",
        "language": "zh",
        "rate": "+0%",
        "sample_text": "你好，我是 TalkAlive 中文男声讲解员。",
    },
    {
        "id": "voice_edge_en_aria",
        "voice_key": "edge_en_aria",
        "display_name": "Aria (English Female)",
        "provider": "edge_tts",
        "provider_voice": "en-US-AriaNeural",
        "language": "en",
        "rate": "+0%",
        "sample_text": "Hello! Welcome to TalkAlive Studio.",
    },
    {
        "id": "voice_edge_en_guy",
        "voice_key": "edge_en_guy",
        "display_name": "Guy (English Male)",
        "provider": "edge_tts",
        "provider_voice": "en-US-GuyNeural",
        "language": "en",
        "rate": "+0%",
        "sample_text": "Hi there, this is the TalkAlive English preview voice.",
    },
    {
        "id": "voice_openai_alloy",
        "voice_key": "openai_alloy",
        "display_name": "OpenAI Alloy",
        "provider": "openai_tts",
        "provider_voice": "alloy",
        "language": "auto",
        "rate": "+0%",
        "sample_text": "你好，这是 OpenAI Alloy 音色试听。",
    },
    {
        "id": "voice_openai_nova",
        "voice_key": "openai_nova",
        "display_name": "OpenAI Nova",
        "provider": "openai_tts",
        "provider_voice": "nova",
        "language": "auto",
        "rate": "+0%",
        "sample_text": "Hello, this is OpenAI Nova voice preview.",
    },
    {
        "id": "voice_off",
        "voice_key": "silent_off",
        "display_name": "静音字幕（关闭 TTS）",
        "provider": "off",
        "provider_voice": "off",
        "language": "auto",
        "rate": "+0%",
        "sample_text": "",
    },
)

DEFAULT_SYSTEM_PROMPT = (
    "你是 TalkAlive 实时数字人助手，回答简洁自然、富有口语感。"
    "默认使用中文回复；当用户使用英文提问时，请自然地用英文回复。"
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex
    return f"{prefix}_{raw[:16]}" if prefix else str(uuid.uuid4())


def validate_safe_filename(filename: str, *, allowed_exts: set[str] | None = None) -> str:
    name = (filename or "").strip()
    if not name or name in {".", ".."}:
        raise ValueError("Invalid filename")
    if "/" in name or "\\" in name or "\x00" in name or ".." in name:
        raise ValueError("Filename contains forbidden path characters")
    if Path(name).is_absolute() or Path(name).name != name:
        raise ValueError("Filename must not contain directory segments")
    if not _SAFE_FILENAME_RE.match(name):
        raise ValueError("Filename contains unsupported characters")
    ext = Path(name).suffix.lower()
    allowed = allowed_exts if allowed_exts is not None else ALLOWED_KB_EXTENSIONS
    if allowed and ext not in allowed:
        raise ValueError(f"Unsupported file extension: {ext or '(none)'}")
    return name


def validate_rel_storage_dir(storage_dir: str) -> str:
    raw = (storage_dir or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or "\x00" in raw:
        raise ValueError("storage_dir must be a non-empty relative path")
    parts = [p for p in raw.split("/") if p]
    if not parts or any(p in {".", ".."} for p in parts):
        raise ValueError("storage_dir must not contain traversal segments")
    return "/".join(parts)


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


class StudioStore:
    """Single-file SQLite store managing admins, sessions, assets, roles, devices, and settings."""

    def __init__(self, db_path: str | Path, *, base_dir: Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.base_dir = Path(base_dir) if base_dir is not None else repo_root()
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute("PRAGMA busy_timeout=5000;")
            self._conn = conn
        return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def initialize(
        self,
        *,
        builtin_avatars: dict[str, dict[str, Any]] | None = None,
        default_avatar_key: str = "female",
    ) -> None:
        """Create schema and idempotently seed built-in voices, avatars, optional KB, and default role."""
        with self._lock:
            conn = self._connect()
            conn.executescript(SCHEMA_SQL)
            now = _now_iso()
            conn.execute(
                """
                INSERT INTO settings (key, value_json, is_secret, updated_at)
                VALUES ('schema_version', ?, 0, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (json.dumps(SCHEMA_VERSION), now),
            )
            self._seed_voices(conn, now)
            self._seed_builtin_avatars(conn, builtin_avatars or {}, now)
            self._seed_default_role(conn, default_avatar_key, now)
            conn.commit()

    def _seed_voices(self, conn: sqlite3.Connection, now: str) -> None:
        for item in BUILTIN_VOICE_SEEDS:
            conn.execute(
                """
                INSERT OR IGNORE INTO voices (
                    id, voice_key, display_name, provider, provider_voice,
                    language, rate, sample_text, config_json, is_builtin, is_enabled,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', 1, 1, ?, ?)
                """,
                (
                    item["id"],
                    item["voice_key"],
                    item["display_name"],
                    item["provider"],
                    item["provider_voice"],
                    item["language"],
                    item["rate"],
                    item["sample_text"],
                    now,
                    now,
                ),
            )

    def _seed_builtin_avatars(
        self,
        conn: sqlite3.Connection,
        builtin_avatars: dict[str, dict[str, Any]],
        now: str,
    ) -> None:
        catalog = builtin_avatars
        if not catalog:
            assets_dir = self.base_dir / "assets"
            if assets_dir.is_dir():
                for entry in sorted(assets_dir.iterdir(), key=lambda p: p.name):
                    manifest_file = entry / "manifest.json"
                    if not entry.is_dir() or not entry.name.startswith("demo-avatar") or not manifest_file.is_file():
                        continue
                    try:
                        raw = json.loads(manifest_file.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        continue
                    if not isinstance(raw, dict):
                        continue
                    if entry.name == "demo-avatar":
                        key = "female"
                    elif entry.name == "demo-avatar-male":
                        key = "male"
                    elif entry.name == "demo-avatar-3d":
                        key = "stylized_3d"
                    else:
                        key = entry.name[len("demo-avatar-") :].strip().lower()
                    raw = dict(raw)
                    raw["asset_base_url"] = f"/assets/{entry.name}"
                    catalog[key] = raw

        display_map = {
            "female": "演示女主播（默认）",
            "male": "演示男主播",
            "stylized_3d": "3D 卡通形象",
        }
        for key, manifest in catalog.items():
            asset_base = str(manifest.get("asset_base_url") or f"/assets/demo-avatar-{key}").lstrip("/")
            if not asset_base.startswith("assets/"):
                asset_base = f"assets/demo-avatar"
            try:
                storage_dir = validate_rel_storage_dir(asset_base)
            except ValueError:
                continue
            states = manifest.get("states")
            state_count = len(states) if isinstance(states, (dict, list)) else 0
            avatar_style = str(manifest.get("avatar_style") or "realistic")
            lip_mode = str(manifest.get("lip_mode") or ("animated_talk" if avatar_style == "stylized_3d" else "closed_lips"))
            lip_sync_req = 1 if manifest.get("lip_sync_required", lip_mode != "animated_talk") else 0
            fps_val = manifest.get("fps")
            try:
                fps = float(fps_val) if fps_val is not None else 25.0
            except (TypeError, ValueError):
                fps = 25.0
            display_name = display_map.get(key) or str(manifest.get("display_name") or manifest.get("avatar_pack") or key)
            conn.execute(
                """
                INSERT OR IGNORE INTO avatars (
                    id, avatar_key, display_name, source_type, storage_dir,
                    avatar_style, lip_mode, lip_sync_req, fps, state_count,
                    manifest_json, is_enabled, created_at, updated_at
                ) VALUES (?, ?, ?, 'builtin', ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    f"avatar_{key}",
                    key,
                    display_name,
                    storage_dir,
                    avatar_style,
                    lip_mode,
                    lip_sync_req,
                    fps,
                    state_count,
                    json.dumps(manifest, ensure_ascii=False),
                    now,
                    now,
                ),
            )

        # Fallback placeholder if assets directory is empty in an isolated test workspace
        existing = conn.execute("SELECT COUNT(*) FROM avatars").fetchone()[0]
        if existing == 0:
            conn.execute(
                """
                INSERT OR IGNORE INTO avatars (
                    id, avatar_key, display_name, source_type, storage_dir,
                    avatar_style, lip_mode, lip_sync_req, fps, state_count,
                    manifest_json, is_enabled, created_at, updated_at
                ) VALUES ('avatar_female', 'female', '演示女主播（默认）', 'builtin', 'assets/demo-avatar',
                    'realistic', 'closed_lips', 1, 25.0, 0, '{}', 1, ?, ?)
                """,
                (now, now),
            )

    def _seed_default_role(self, conn: sqlite3.Connection, default_avatar_key: str, now: str) -> None:
        role_count = conn.execute("SELECT COUNT(*) FROM roles").fetchone()[0]
        if role_count > 0:
            return
        av = conn.execute("SELECT id FROM avatars WHERE avatar_key=? LIMIT 1", (default_avatar_key,)).fetchone()
        if av is None:
            av = conn.execute("SELECT id FROM avatars ORDER BY created_at ASC LIMIT 1").fetchone()
        voice = conn.execute(
            "SELECT id FROM voices WHERE provider_voice='zh-CN-XiaoxiaoNeural' LIMIT 1"
        ).fetchone()
        if voice is None:
            voice = conn.execute("SELECT id FROM voices ORDER BY created_at ASC LIMIT 1").fetchone()
        if av is None or voice is None:
            return
        conn.execute(
            """
            INSERT INTO roles (
                id, name, description, avatar_id, voice_id, knowledge_base_id,
                system_prompt, opening_line, emotion_profile, is_default, is_enabled,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, NULL, ?, ?, 'demo_9state', 1, 1, ?, ?)
            """,
            (
                "role_default",
                "默认助手",
                "开箱即用默认角色（绑定演示形象与中文晓晓音色）",
                av["id"],
                voice["id"],
                DEFAULT_SYSTEM_PROMPT,
                "你好！欢迎体验 TalkAlive 实时数字人。",
                now,
                now,
            ),
        )

    # ── Admins & Sessions ────────────────────────────────────────────

    def count_admins(self) -> int:
        with self._lock:
            row = self._connect().execute("SELECT COUNT(*) FROM admins WHERE is_active = 1").fetchone()
            return int(row[0]) if row else 0

    def create_admin(self, username: str, password_hash: str, role: str = "admin") -> dict[str, Any]:
        clean = (username or "").strip()
        if not clean or len(clean) < 3 or len(clean) > 64:
            raise ValueError("Username must be 3-64 characters")
        now = _now_iso()
        admin_id = _new_id("adm")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO admins (id, username, password_hash, role, is_active, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 1, ?, ?)
                    """,
                    (admin_id, clean, password_hash, role, now, now),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Admin username {clean!r} already exists") from exc
        return {
            "id": admin_id,
            "username": clean,
            "role": role,
            "is_active": True,
            "created_at": now,
            "updated_at": now,
        }

    def get_admin_for_login(self, username: str) -> dict[str, Any] | None:
        clean = (username or "").strip()
        with self._lock:
            row = self._connect().execute(
                "SELECT id, username, password_hash, role, is_active, created_at, updated_at "
                "FROM admins WHERE username = ? LIMIT 1",
                (clean,),
            ).fetchone()
            return _row_to_dict(row)

    def create_session(self, admin_id: str, *, ttl_days: int = 7) -> tuple[str, dict[str, Any]]:
        raw_token = generate_token(32)
        token_hash = sha256_hex(raw_token)
        csrf_token = generate_token(24)
        sess_id = _new_id("ses")
        now_dt = datetime.now(timezone.utc)
        now = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        expires_at = (now_dt + timedelta(days=max(1, ttl_days))).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                INSERT INTO sessions (id, admin_id, token_hash, csrf_token, expires_at, created_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (sess_id, admin_id, token_hash, csrf_token, expires_at, now, now),
            )
            conn.commit()
        return raw_token, {
            "id": sess_id,
            "admin_id": admin_id,
            "csrf_token": csrf_token,
            "expires_at": expires_at,
            "created_at": now,
            "last_seen_at": now,
        }

    def get_session_by_token(self, raw_token: str | None) -> dict[str, Any] | None:
        if not raw_token:
            return None
        token_hash = sha256_hex(raw_token)
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                """
                SELECT s.id, s.admin_id, s.csrf_token, s.expires_at, s.created_at, s.last_seen_at,
                       a.username, a.role, a.is_active
                FROM sessions s
                JOIN admins a ON a.id = s.admin_id
                WHERE s.token_hash = ? LIMIT 1
                """,
                (token_hash,),
            ).fetchone()
            if row is None:
                return None
            if not row["is_active"] or row["expires_at"] <= now:
                conn.execute("DELETE FROM sessions WHERE id = ?", (row["id"],))
                conn.commit()
                return None
            conn.execute("UPDATE sessions SET last_seen_at = ? WHERE id = ?", (now, row["id"]))
            conn.commit()
            data = dict(row)
            data["last_seen_at"] = now
            return data

    def delete_session_by_token(self, raw_token: str | None) -> bool:
        if not raw_token:
            return False
        with self._lock:
            conn = self._connect()
            cur = conn.execute("DELETE FROM sessions WHERE token_hash = ?", (sha256_hex(raw_token),))
            conn.commit()
            return cur.rowcount > 0

    def cleanup_expired_sessions(self) -> int:
        with self._lock:
            conn = self._connect()
            cur = conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (_now_iso(),))
            conn.commit()
            return cur.rowcount

    # ── Avatars ──────────────────────────────────────────────────────

    def _fmt_avatar(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["is_enabled"] = bool(d["is_enabled"])
        d["lip_sync_req"] = bool(d["lip_sync_req"])
        try:
            d["manifest"] = json.loads(d.pop("manifest_json") or "{}")
        except json.JSONDecodeError:
            d["manifest"] = {}
        return d

    def list_avatars(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM avatars"
        if enabled_only:
            sql += " WHERE is_enabled = 1"
        sql += " ORDER BY CASE source_type WHEN 'builtin' THEN 0 ELSE 1 END, created_at ASC"
        with self._lock:
            rows = self._connect().execute(sql).fetchall()
            return [self._fmt_avatar(r) for r in rows]

    def get_avatar(self, avatar_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connect().execute(
                "SELECT * FROM avatars WHERE id = ? OR avatar_key = ? LIMIT 1", (avatar_id, avatar_id)
            ).fetchone()
            return self._fmt_avatar(row) if row else None

    def create_avatar(
        self,
        *,
        avatar_key: str,
        display_name: str,
        source_type: str,
        storage_dir: str,
        avatar_style: str = "realistic",
        lip_mode: str = "closed_lips",
        lip_sync_req: bool = True,
        fps: float = 25.0,
        state_count: int = 0,
        manifest: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rel_dir = validate_rel_storage_dir(storage_dir)
        clean_key = (avatar_key or "").strip().lower()
        if not re.match(r"^[a-z0-9][a-z0-9_\-]{1,63}$", clean_key):
            raise ValueError("avatar_key must match [a-z0-9][a-z0-9_-]{1,63}")
        now = _now_iso()
        aid = _new_id("av")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO avatars (
                        id, avatar_key, display_name, source_type, storage_dir,
                        avatar_style, lip_mode, lip_sync_req, fps, state_count,
                        manifest_json, is_enabled, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        aid,
                        clean_key,
                        (display_name or clean_key).strip()[:120],
                        source_type,
                        rel_dir,
                        avatar_style,
                        lip_mode,
                        1 if lip_sync_req else 0,
                        float(fps),
                        int(state_count),
                        json.dumps(manifest or {}, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Avatar key {clean_key!r} already exists") from exc
        result = self.get_avatar(aid)
        assert result is not None
        return result

    def update_avatar(
        self,
        avatar_id: str,
        *,
        display_name: str | None = None,
        is_enabled: bool | None = None,
    ) -> dict[str, Any]:
        current = self.get_avatar(avatar_id)
        if current is None:
            raise KeyError("Avatar not found")
        next_name = display_name.strip()[:120] if display_name is not None and display_name.strip() else current["display_name"]
        next_enabled = current["is_enabled"] if is_enabled is None else bool(is_enabled)
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                "UPDATE avatars SET display_name = ?, is_enabled = ?, updated_at = ? WHERE id = ?",
                (next_name, 1 if next_enabled else 0, now, current["id"]),
            )
            conn.commit()
        updated = self.get_avatar(current["id"])
        assert updated is not None
        return updated

    def delete_avatar(self, avatar_id: str) -> dict[str, Any]:
        current = self.get_avatar(avatar_id)
        if current is None:
            raise KeyError("Avatar not found")
        if current["source_type"] == "builtin":
            raise ValueError("Built-in avatars cannot be deleted")
        with self._lock:
            conn = self._connect()
            used = conn.execute("SELECT COUNT(*) FROM roles WHERE avatar_id = ?", (current["id"],)).fetchone()[0]
            if used > 0:
                raise ValueError("Avatar is referenced by one or more roles; reassign them first")
            conn.execute("DELETE FROM avatars WHERE id = ?", (current["id"],))
            conn.commit()
        return current

    # ── Voices ───────────────────────────────────────────────────────

    def _fmt_voice(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["is_builtin"] = bool(d["is_builtin"])
        d["is_enabled"] = bool(d["is_enabled"])
        try:
            d["config"] = json.loads(d.pop("config_json") or "{}")
        except json.JSONDecodeError:
            d["config"] = {}
        return d

    def list_voices(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM voices"
        if enabled_only:
            sql += " WHERE is_enabled = 1"
        sql += " ORDER BY is_builtin DESC, created_at ASC"
        with self._lock:
            rows = self._connect().execute(sql).fetchall()
            return [self._fmt_voice(r) for r in rows]

    def get_voice(self, voice_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connect().execute(
                "SELECT * FROM voices WHERE id = ? OR voice_key = ? LIMIT 1", (voice_id, voice_id)
            ).fetchone()
            return self._fmt_voice(row) if row else None

    def create_voice(
        self,
        *,
        voice_key: str,
        display_name: str,
        provider: str,
        provider_voice: str,
        language: str = "zh",
        rate: str = "+0%",
        sample_text: str = "",
        is_enabled: bool = True,
    ) -> dict[str, Any]:
        if provider not in ALLOWED_VOICE_PROVIDERS_P1:
            raise ValueError(f"Provider {provider!r} is not editable in Phase 1 (allowed: edge_tts, openai_tts, off)")
        clean_key = (voice_key or "").strip().lower()
        if not re.match(r"^[a-z0-9][a-z0-9_\-]{1,63}$", clean_key):
            raise ValueError("voice_key must match [a-z0-9][a-z0-9_-]{1,63}")
        vid = _new_id("vc")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO voices (
                        id, voice_key, display_name, provider, provider_voice,
                        language, rate, sample_text, config_json, is_builtin, is_enabled,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', 0, ?, ?, ?)
                    """,
                    (
                        vid,
                        clean_key,
                        (display_name or clean_key).strip()[:120],
                        provider,
                        provider_voice.strip()[:120],
                        (language or "zh").strip()[:16],
                        (rate or "+0%").strip()[:16],
                        (sample_text or "")[:500],
                        1 if is_enabled else 0,
                        now,
                        now,
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Voice key {clean_key!r} already exists") from exc
        result = self.get_voice(vid)
        assert result is not None
        return result

    def update_voice(
        self,
        voice_id: str,
        *,
        display_name: str | None = None,
        provider_voice: str | None = None,
        language: str | None = None,
        rate: str | None = None,
        sample_text: str | None = None,
        is_enabled: bool | None = None,
    ) -> dict[str, Any]:
        current = self.get_voice(voice_id)
        if current is None:
            raise KeyError("Voice not found")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                UPDATE voices
                SET display_name = ?, provider_voice = ?, language = ?, rate = ?,
                    sample_text = ?, is_enabled = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    display_name.strip()[:120] if display_name is not None and display_name.strip() else current["display_name"],
                    provider_voice.strip()[:120] if provider_voice is not None and provider_voice.strip() else current["provider_voice"],
                    language.strip()[:16] if language is not None and language.strip() else current["language"],
                    rate.strip()[:16] if rate is not None and rate.strip() else current["rate"],
                    sample_text[:500] if sample_text is not None else current["sample_text"],
                    1 if (current["is_enabled"] if is_enabled is None else bool(is_enabled)) else 0,
                    now,
                    current["id"],
                ),
            )
            conn.commit()
        updated = self.get_voice(current["id"])
        assert updated is not None
        return updated

    def delete_voice(self, voice_id: str) -> None:
        current = self.get_voice(voice_id)
        if current is None:
            raise KeyError("Voice not found")
        if current["is_builtin"]:
            raise ValueError("Built-in voices cannot be deleted")
        with self._lock:
            conn = self._connect()
            used = conn.execute("SELECT COUNT(*) FROM roles WHERE voice_id = ?", (current["id"],)).fetchone()[0]
            if used > 0:
                raise ValueError("Voice is referenced by one or more roles; reassign them first")
            conn.execute("DELETE FROM voices WHERE id = ?", (current["id"],))
            conn.commit()

    # ── Knowledge Bases & Docs ───────────────────────────────────────

    def _fmt_kb(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["is_enabled"] = bool(d["is_enabled"])
        return d

    def list_knowledge_bases(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connect().execute(
                """
                SELECT kb.*, (SELECT COUNT(*) FROM knowledge_docs kd WHERE kd.kb_id = kb.id) AS doc_count
                FROM knowledge_bases kb
                ORDER BY kb.created_at ASC
                """
            ).fetchall()
            return [self._fmt_kb(r) for r in rows]

    def get_knowledge_base(self, kb_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connect().execute(
                """
                SELECT kb.*, (SELECT COUNT(*) FROM knowledge_docs kd WHERE kd.kb_id = kb.id) AS doc_count
                FROM knowledge_bases kb
                WHERE kb.id = ? LIMIT 1
                """,
                (kb_id,),
            ).fetchone()
            return self._fmt_kb(row) if row else None

    def create_knowledge_base(
        self,
        *,
        name: str,
        description: str = "",
        top_k: int = 3,
        is_enabled: bool = True,
    ) -> dict[str, Any]:
        clean = (name or "").strip()
        if not clean:
            raise ValueError("Knowledge base name is required")
        kb_id = _new_id("kb")
        docs_dir = validate_rel_storage_dir(f"data/knowledge/{kb_id}")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO knowledge_bases (id, name, description, docs_dir, top_k, is_enabled, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (kb_id, clean[:120], (description or "")[:500], docs_dir, max(1, min(int(top_k), 20)), 1 if is_enabled else 0, now, now),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Knowledge base {clean!r} already exists") from exc
        result = self.get_knowledge_base(kb_id)
        assert result is not None
        return result

    def update_knowledge_base(
        self,
        kb_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        top_k: int | None = None,
        is_enabled: bool | None = None,
    ) -> dict[str, Any]:
        current = self.get_knowledge_base(kb_id)
        if current is None:
            raise KeyError("Knowledge base not found")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE knowledge_bases
                    SET name = ?, description = ?, top_k = ?, is_enabled = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        name.strip()[:120] if name is not None and name.strip() else current["name"],
                        description[:500] if description is not None else current["description"],
                        max(1, min(int(top_k), 20)) if top_k is not None else current["top_k"],
                        1 if (current["is_enabled"] if is_enabled is None else bool(is_enabled)) else 0,
                        now,
                        kb_id,
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Knowledge base {name!r} already exists") from exc
        updated = self.get_knowledge_base(kb_id)
        assert updated is not None
        return updated

    def delete_knowledge_base(self, kb_id: str) -> dict[str, Any]:
        current = self.get_knowledge_base(kb_id)
        if current is None:
            raise KeyError("Knowledge base not found")
        with self._lock:
            conn = self._connect()
            conn.execute("DELETE FROM knowledge_bases WHERE id = ?", (kb_id,))
            conn.commit()
        return current

    def list_knowledge_docs(self, kb_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connect().execute(
                "SELECT * FROM knowledge_docs WHERE kb_id = ? ORDER BY filename ASC", (kb_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_knowledge_doc(self, doc_id: str, *, kb_id: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            if kb_id:
                row = self._connect().execute(
                    "SELECT * FROM knowledge_docs WHERE id = ? AND kb_id = ? LIMIT 1", (doc_id, kb_id)
                ).fetchone()
            else:
                row = self._connect().execute(
                    "SELECT * FROM knowledge_docs WHERE id = ? LIMIT 1", (doc_id,)
                ).fetchone()
            return dict(row) if row else None

    def upsert_knowledge_doc(self, kb_id: str, filename: str, raw_bytes: bytes) -> dict[str, Any]:
        safe_name = validate_safe_filename(filename, allowed_exts=ALLOWED_KB_EXTENSIONS)
        ext = Path(safe_name).suffix.lower()
        content_sha = sha256_hex(raw_bytes.decode("utf-8"))
        size_bytes = len(raw_bytes)
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            existing = conn.execute(
                "SELECT id FROM knowledge_docs WHERE kb_id = ? AND filename = ? LIMIT 1", (kb_id, safe_name)
            ).fetchone()
            if existing is not None:
                doc_id = existing["id"]
                conn.execute(
                    """
                    UPDATE knowledge_docs SET ext = ?, content_sha256 = ?, size_bytes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (ext, content_sha, size_bytes, now, doc_id),
                )
            else:
                doc_id = _new_id("doc")
                conn.execute(
                    """
                    INSERT INTO knowledge_docs (id, kb_id, filename, ext, content_sha256, size_bytes, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (doc_id, kb_id, safe_name, ext, content_sha, size_bytes, now, now),
                )
            conn.commit()
        res = self.get_knowledge_doc(doc_id)
        assert res is not None
        return res

    def update_knowledge_doc_meta(
        self,
        doc_id: str,
        *,
        filename: str,
        raw_bytes: bytes,
    ) -> dict[str, Any]:
        safe_name = validate_safe_filename(filename, allowed_exts=ALLOWED_KB_EXTENSIONS)
        ext = Path(safe_name).suffix.lower()
        content_sha = sha256_hex(raw_bytes.decode("utf-8"))
        size_bytes = len(raw_bytes)
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE knowledge_docs
                    SET filename = ?, ext = ?, content_sha256 = ?, size_bytes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (safe_name, ext, content_sha, size_bytes, now, doc_id),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Document {safe_name!r} already exists in this knowledge base") from exc
        res = self.get_knowledge_doc(doc_id)
        if res is None:
            raise KeyError("Document not found")
        return res

    def delete_knowledge_doc(self, doc_id: str) -> dict[str, Any]:
        doc = self.get_knowledge_doc(doc_id)
        if doc is None:
            raise KeyError("Document not found")
        with self._lock:
            conn = self._connect()
            conn.execute("DELETE FROM knowledge_docs WHERE id = ?", (doc_id,))
            conn.commit()
        return doc

    # ── Roles ────────────────────────────────────────────────────────

    def _fmt_role(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["is_default"] = bool(d["is_default"])
        d["is_enabled"] = bool(d["is_enabled"])
        return d

    def _role_select(self, where: str = "", params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        sql = f"""
            SELECT r.*,
                   a.avatar_key, a.display_name AS avatar_name, a.avatar_style, a.lip_mode,
                   v.voice_key, v.display_name AS voice_name, v.provider AS tts_provider,
                   v.provider_voice, v.language AS voice_language,
                   kb.name AS knowledge_base_name, kb.docs_dir AS knowledge_docs_dir, kb.top_k AS knowledge_top_k
            FROM roles r
            JOIN avatars a ON a.id = r.avatar_id
            JOIN voices v ON v.id = r.voice_id
            LEFT JOIN knowledge_bases kb ON kb.id = r.knowledge_base_id
            {where}
            ORDER BY r.is_default DESC, r.created_at ASC
        """
        rows = self._connect().execute(sql, params).fetchall()
        return [self._fmt_role(r) for r in rows]

    def list_roles(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            return self._role_select("WHERE r.is_enabled = 1" if enabled_only else "")

    def get_role(self, role_id: str) -> dict[str, Any] | None:
        with self._lock:
            rows = self._role_select("WHERE r.id = ?", (role_id,))
            return rows[0] if rows else None

    def get_default_role(self) -> dict[str, Any] | None:
        with self._lock:
            rows = self._role_select("WHERE r.is_default = 1")
            if rows:
                return rows[0]
            all_rows = self._role_select("WHERE r.is_enabled = 1")
            return all_rows[0] if all_rows else None

    def create_role(
        self,
        *,
        name: str,
        avatar_id: str,
        voice_id: str,
        system_prompt: str,
        description: str = "",
        knowledge_base_id: str | None = None,
        opening_line: str = "",
        emotion_profile: str = "demo_9state",
        is_enabled: bool = True,
    ) -> dict[str, Any]:
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Role name is required")
        rid = _new_id("role")
        now = _now_iso()
        kb_val = knowledge_base_id or None
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO roles (
                        id, name, description, avatar_id, voice_id, knowledge_base_id,
                        system_prompt, opening_line, emotion_profile, is_default, is_enabled,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (
                        rid,
                        clean_name[:120],
                        (description or "")[:500],
                        avatar_id,
                        voice_id,
                        kb_val,
                        (system_prompt or DEFAULT_SYSTEM_PROMPT)[:8000],
                        (opening_line or "")[:500],
                        (emotion_profile or "demo_9state")[:64],
                        1 if is_enabled else 0,
                        now,
                        now,
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Cannot create role (duplicate name or invalid asset reference): {exc}") from exc
        res = self.get_role(rid)
        assert res is not None
        return res

    def update_role(
        self,
        role_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        avatar_id: str | None = None,
        voice_id: str | None = None,
        knowledge_base_id: str | None = "__KEEP__",
        system_prompt: str | None = None,
        opening_line: str | None = None,
        emotion_profile: str | None = None,
        is_enabled: bool | None = None,
    ) -> dict[str, Any]:
        current = self.get_role(role_id)
        if current is None:
            raise KeyError("Role not found")
        next_kb = current["knowledge_base_id"] if knowledge_base_id == "__KEEP__" else (knowledge_base_id or None)
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE roles
                    SET name = ?, description = ?, avatar_id = ?, voice_id = ?,
                        knowledge_base_id = ?, system_prompt = ?, opening_line = ?,
                        emotion_profile = ?, is_enabled = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        name.strip()[:120] if name is not None and name.strip() else current["name"],
                        description[:500] if description is not None else current["description"],
                        avatar_id or current["avatar_id"],
                        voice_id or current["voice_id"],
                        next_kb,
                        system_prompt[:8000] if system_prompt is not None else current["system_prompt"],
                        opening_line[:500] if opening_line is not None else current["opening_line"],
                        emotion_profile[:64] if emotion_profile is not None and emotion_profile.strip() else current["emotion_profile"],
                        1 if (current["is_enabled"] if is_enabled is None else bool(is_enabled)) else 0,
                        now,
                        role_id,
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Cannot update role: {exc}") from exc
        updated = self.get_role(role_id)
        assert updated is not None
        return updated

    def set_default_role(self, role_id: str) -> dict[str, Any]:
        if self.get_role(role_id) is None:
            raise KeyError("Role not found")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute("UPDATE roles SET is_default = 0 WHERE is_default = 1")
            conn.execute(
                "UPDATE roles SET is_default = 1, is_enabled = 1, updated_at = ? WHERE id = ?",
                (now, role_id),
            )
            conn.commit()
        updated = self.get_role(role_id)
        assert updated is not None
        return updated

    def delete_role(self, role_id: str) -> None:
        current = self.get_role(role_id)
        if current is None:
            raise KeyError("Role not found")
        if current["is_default"]:
            raise ValueError("Default role cannot be deleted; set another role as default first")
        with self._lock:
            conn = self._connect()
            conn.execute("DELETE FROM roles WHERE id = ?", (role_id,))
            conn.commit()

    # ── Devices ──────────────────────────────────────────────────────

    def _compute_device_status(self, row: dict[str, Any], offline_after_seconds: int = 90) -> str:
        if row.get("status") == "revoked" or not row.get("token_prefix"):
            return "revoked"
        ts = row.get("last_heartbeat_at")
        if not ts:
            return "offline"
        try:
            seen = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        except ValueError:
            return "offline"
        age = (datetime.now(timezone.utc) - seen).total_seconds()
        return "online" if age <= offline_after_seconds else "offline"

    def _fmt_device(self, row: sqlite3.Row, offline_after_seconds: int = 90) -> dict[str, Any]:
        d = dict(row)
        d.pop("token_hash", None)
        d["status"] = self._compute_device_status(d, offline_after_seconds=offline_after_seconds)
        return d

    def list_devices(self, *, offline_after_seconds: int = 90) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connect().execute(
                """
                SELECT d.*,
                       r.name AS role_name,
                       pr.name AS pending_role_name
                FROM devices d
                LEFT JOIN roles r ON r.id = d.role_id
                LEFT JOIN roles pr ON pr.id = d.pending_role_id
                ORDER BY d.created_at DESC
                """
            ).fetchall()
            return [self._fmt_device(r, offline_after_seconds=offline_after_seconds) for r in rows]

    def get_device(self, device_id: str, *, offline_after_seconds: int = 90) -> dict[str, Any] | None:
        with self._lock:
            row = self._connect().execute(
                """
                SELECT d.*,
                       r.name AS role_name,
                       pr.name AS pending_role_name
                FROM devices d
                LEFT JOIN roles r ON r.id = d.role_id
                LEFT JOIN roles pr ON pr.id = d.pending_role_id
                WHERE d.id = ? LIMIT 1
                """,
                (device_id,),
            ).fetchone()
            return self._fmt_device(row, offline_after_seconds=offline_after_seconds) if row else None

    def get_device_by_token(self, raw_token: str | None, *, offline_after_seconds: int = 90) -> dict[str, Any] | None:
        if not raw_token:
            return None
        token_hash = sha256_hex(raw_token)
        with self._lock:
            row = self._connect().execute(
                """
                SELECT d.*,
                       r.name AS role_name,
                       pr.name AS pending_role_name
                FROM devices d
                LEFT JOIN roles r ON r.id = d.role_id
                LEFT JOIN roles pr ON pr.id = d.pending_role_id
                WHERE d.token_hash = ? AND d.status != 'revoked' LIMIT 1
                """,
                (token_hash,),
            ).fetchone()
            return self._fmt_device(row, offline_after_seconds=offline_after_seconds) if row else None

    def create_device(
        self,
        device_name: str,
        device_type: str = "web_kiosk",
        *,
        role_id: str | None = None,
        notes: str = "",
    ) -> tuple[dict[str, Any], str]:
        clean_name = (device_name or "").strip()
        if not clean_name:
            raise ValueError("device_name is required")
        if device_type not in ALLOWED_DEVICE_TYPES:
            raise ValueError(f"Unsupported device_type: {device_type}")
        raw_token, token_hash, prefix = generate_device_token()
        dev_id = _new_id("dev")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO devices (
                        id, device_name, device_type, token_hash, token_prefix,
                        role_id, pending_role_id, status, client_version, last_ip,
                        last_heartbeat_at, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, NULL, 'offline', '', '', NULL, ?, ?, ?)
                    """,
                    (dev_id, clean_name[:120], device_type, token_hash, prefix, role_id or None, (notes or "")[:500], now, now),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Invalid role reference: {exc}") from exc
        dev = self.get_device(dev_id)
        assert dev is not None
        return dev, raw_token

    def update_device(
        self,
        device_id: str,
        *,
        device_name: str | None = None,
        device_type: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        current = self.get_device(device_id)
        if current is None:
            raise KeyError("Device not found")
        next_type = device_type or current["device_type"]
        if next_type not in ALLOWED_DEVICE_TYPES:
            raise ValueError(f"Unsupported device_type: {next_type}")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                "UPDATE devices SET device_name = ?, device_type = ?, notes = ?, updated_at = ? WHERE id = ?",
                (
                    device_name.strip()[:120] if device_name is not None and device_name.strip() else current["device_name"],
                    next_type,
                    notes[:500] if notes is not None else current["notes"],
                    now,
                    device_id,
                ),
            )
            conn.commit()
        updated = self.get_device(device_id)
        assert updated is not None
        return updated

    def rotate_device_token(self, device_id: str) -> tuple[dict[str, Any], str]:
        if self.get_device(device_id) is None:
            raise KeyError("Device not found")
        raw_token, token_hash, prefix = generate_device_token()
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                UPDATE devices
                SET token_hash = ?, token_prefix = ?, status = 'offline', updated_at = ?
                WHERE id = ?
                """,
                (token_hash, prefix, now, device_id),
            )
            conn.commit()
        updated = self.get_device(device_id)
        assert updated is not None
        return updated, raw_token

    def revoke_device(self, device_id: str) -> dict[str, Any]:
        if self.get_device(device_id) is None:
            raise KeyError("Device not found")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                UPDATE devices
                SET token_hash = NULL, token_prefix = '', status = 'revoked', updated_at = ?
                WHERE id = ?
                """,
                (now, device_id),
            )
            conn.commit()
        updated = self.get_device(device_id)
        assert updated is not None
        return updated

    def assign_device_role(self, device_id: str, role_id: str) -> dict[str, Any]:
        if self.get_device(device_id) is None:
            raise KeyError("Device not found")
        if self.get_role(role_id) is None:
            raise KeyError("Role not found")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                "UPDATE devices SET pending_role_id = ?, updated_at = ? WHERE id = ?",
                (role_id, now, device_id),
            )
            conn.commit()
        updated = self.get_device(device_id)
        assert updated is not None
        return updated

    def record_device_heartbeat(
        self,
        device_id: str,
        *,
        client_version: str = "",
        reported_role_id: str | None = None,
        client_ip: str = "",
    ) -> dict[str, Any]:
        current = self.get_device(device_id)
        if current is None:
            raise KeyError("Device not found")
        now = _now_iso()
        next_role = current["role_id"]
        next_pending = current["pending_role_id"]
        if next_pending and reported_role_id == next_pending:
            next_role = next_pending
            next_pending = None
        elif not next_role and reported_role_id and self.get_role(reported_role_id):
            next_role = reported_role_id
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                UPDATE devices
                SET status = 'online', client_version = ?, last_ip = ?,
                    last_heartbeat_at = ?, role_id = ?, pending_role_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    (client_version or current["client_version"])[:64],
                    (client_ip or current["last_ip"])[:64],
                    now,
                    next_role,
                    next_pending,
                    now,
                    device_id,
                ),
            )
            conn.commit()
        updated = self.get_device(device_id)
        assert updated is not None
        return updated

    def delete_device(self, device_id: str) -> None:
        if self.get_device(device_id) is None:
            raise KeyError("Device not found")
        with self._lock:
            conn = self._connect()
            conn.execute("DELETE FROM devices WHERE id = ?", (device_id,))
            conn.commit()

    # ── Settings (non-sensitive only in Phase 1) ─────────────────────

    def _guard_non_secret(self, key: str, value: Any, is_secret: bool) -> None:
        if is_secret:
            raise ValueError("Phase 1 forbids persisting secrets (is_secret=1) to SQLite; API keys stay in memory/env only")
        if _KEY_LIKE_NAME_RE.search(key):
            raise ValueError(f"Refusing to persist secret/API key setting {key!r} to SQLite")
        serialized = json.dumps(value, ensure_ascii=False)
        if _SECRET_VALUE_RE.search(serialized):
            raise ValueError("Refusing to persist plaintext API key value to SQLite")

    def set_setting(self, key: str, value: Any, *, is_secret: bool = False) -> None:
        clean_key = (key or "").strip()
        if not clean_key:
            raise ValueError("Setting key is required")
        self._guard_non_secret(clean_key, value, is_secret)
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                INSERT INTO settings (key, value_json, is_secret, updated_at)
                VALUES (?, ?, 0, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, is_secret = 0, updated_at = excluded.updated_at
                """,
                (clean_key, json.dumps(value, ensure_ascii=False), now),
            )
            conn.commit()

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._connect().execute(
                "SELECT value_json FROM settings WHERE key = ? AND is_secret = 0 LIMIT 1", (key,)
            ).fetchone()
            if row is None:
                return default
            try:
                return json.loads(row["value_json"])
            except json.JSONDecodeError:
                return default

    def list_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._connect().execute(
                "SELECT key, value_json FROM settings WHERE is_secret = 0 ORDER BY key ASC"
            ).fetchall()
            out: dict[str, Any] = {}
            for row in rows:
                try:
                    out[row["key"]] = json.loads(row["value_json"])
                except json.JSONDecodeError:
                    continue
            return out
