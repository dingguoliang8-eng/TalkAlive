"""Thread-safe SQLite repository for TalkAlive Studio (zero external dependencies)."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from runtime.config import repo_root
from runtime.demo_avatars import avatar_pack_identity
from runtime.db.migrations_runner import apply_migrations
from runtime.db.repos import (
    AvatarsRepoMixin,
    BackgroundsRepoMixin,
    BakeJobsRepoMixin,
    DevicesRepoMixin,
    KnowledgeRepoMixin,
    ModelConfigsRepoMixin,
    RolesRepoMixin,
    SettingsRepoMixin,
    VoicesRepoMixin,
)
from runtime.db.repos._common import (
    ALLOWED_DEVICE_TYPES,
    ALLOWED_KB_EXTENSIONS,
    ALLOWED_MODEL_SLOTS,
    ALLOWED_PROVIDER_MODES,
    ALLOWED_VOICE_PROVIDERS_P1,
    AssetDisabledError,
    AssetInUseError,
    BackgroundInUseError,
    BakeInProgressError,
    BakeQueueFullError,
    VoiceInUseError,
    _new_id,
    _now_iso,
    _parse_knowledge_bindings,
    _row_to_dict,
    validate_rel_storage_dir,
    validate_safe_filename,
)
from runtime.db.schema import SCHEMA_VERSION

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

BUILTIN_MODEL_CONFIG_SEEDS: tuple[dict[str, Any], ...] = (
    {
        "id": "mc_seed_asr_off",
        "slot": "asr",
        "provider_id": "off",
        "name": "关闭语音识别（纯文字）",
        "mode": "local",
        "params": {},
        "api_key_env": "",
        "is_enabled": 1,
        "is_default": 0,
    },
    {
        "id": "mc_seed_asr_sensevoice",
        "slot": "asr",
        "provider_id": "sensevoice_local",
        "name": "SenseVoice 本地识别模板",
        "mode": "local",
        "params": {"url": "http://127.0.0.1:50000/api/v1/asr", "lang": "auto"},
        "api_key_env": "",
        "is_enabled": 0,
        "is_default": 0,
    },
    {
        "id": "mc_seed_llm_openai",
        "slot": "llm",
        "provider_id": "openai_compat",
        "name": "OpenAI 兼容 LLM 模板",
        "mode": "cloud",
        "params": {
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4o-mini",
            "temperature": 0.7,
            "timeout_s": 30.0,
        },
        "api_key_env": "OPENAI_API_KEY",
        "is_enabled": 0,
        "is_default": 0,
    },
    {
        "id": "mc_seed_llm_ollama",
        "slot": "llm",
        "provider_id": "openai_compat",
        "name": "Ollama 本地模型模板",
        "mode": "local",
        "params": {
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen3.5:4b",
            "temperature": 0.7,
            "timeout_s": 60.0,
            "thinking_mode": "off",
            "thinking_dialect": "openai_effort",
        },
        "api_key_env": "",
        "is_enabled": 0,
        "is_default": 0,
    },
    {
        "id": "mc_seed_tts_edge",
        "slot": "tts",
        "provider_id": "edge_tts",
        "name": "Edge-TTS（中文晓晓）",
        "mode": "cloud",
        "params": {"voice": "zh-CN-XiaoxiaoNeural", "rate": "+0%"},
        "api_key_env": "",
        "is_enabled": 1,
        "is_default": 0,
    },
    {
        "id": "mc_seed_tts_off",
        "slot": "tts",
        "provider_id": "off",
        "name": "静音字幕（关闭 TTS）",
        "mode": "local",
        "params": {},
        "api_key_env": "",
        "is_enabled": 1,
        "is_default": 0,
    },
    {
        "id": "mc_seed_lipsync_mock",
        "slot": "lipsync",
        "provider_id": "mock",
        "name": "Mock 渲染（纯 CPU 演练）",
        "mode": "local",
        "params": {},
        "api_key_env": "",
        "is_enabled": 1,
        "is_default": 0,
    },
    {
        "id": "mc_seed_lipsync_gpu",
        "slot": "lipsync",
        "provider_id": "livetalking",
        "name": "GPU 实时口型 Worker 模板",
        "mode": "local",
        "params": {
            "base_url": "http://127.0.0.1:8010",
            "backend": "musetalk-1.5",
            "pcm_v1_enabled": True,
        },
        "api_key_env": "",
        "is_enabled": 0,
        "is_default": 0,
    },
    {
        "id": "mc_seed_kb_local",
        "slot": "knowledge",
        "provider_id": "local_docs",
        "name": "内置本地知识库",
        "mode": "local",
        "params": {"docs_dir": "examples/knowledge", "top_k": 3},
        "api_key_env": "",
        "is_enabled": 0,
        "is_default": 0,
    },
    {
        "id": "mc_seed_kb_ragflow",
        "slot": "knowledge",
        "provider_id": "ragflow",
        "name": "RAGFlow 知识库模板",
        "mode": "local",
        "params": {
            "base_url": "http://127.0.0.1:9380",
            "dataset_ids": [],
            "similarity_threshold": 0.2,
            "top_k": 3,
            "timeout_s": 10.0,
        },
        "api_key_env": "",
        "is_enabled": 0,
        "is_default": 0,
    },
    {
        "id": "mc_seed_tools_default",
        "slot": "tools",
        "provider_id": "default",
        "name": "内置工具集（时间 / 搜索 / 天气 / 新闻）",
        "mode": "local",
        "params": {
            "time_enabled": True,
            "timezone": "Asia/Shanghai",
            "web_search_enabled": True,
            "web_search_provider": "auto",
            "searxng_url": "",
            "weather_enabled": True,
            "weather_provider": "open_meteo",
            "weather_api_host": "",
            "news_enabled": True,
            "news_rss_url": "",
            "webhook_enabled": False,
            "allowed_hosts": [],
        },
        "api_key_env": "",
        "is_enabled": 1,
        "is_default": 0,
    },
)

DEFAULT_SYSTEM_PROMPT = (
    "你是 TalkAlive 实时数字人助手，回答简洁自然、富有口语感。"
    "默认使用中文回复；当用户使用英文提问时，请自然地用英文回复。"
    "遇到时间或日期查询时，必须先调用 get_current_time 工具，禁止凭空猜测日期。"
)


class StudioStore(
    AvatarsRepoMixin,
    VoicesRepoMixin,
    KnowledgeRepoMixin,
    ModelConfigsRepoMixin,
    RolesRepoMixin,
    BakeJobsRepoMixin,
    BackgroundsRepoMixin,
    DevicesRepoMixin,
    SettingsRepoMixin,
):
    """Single-file SQLite store managing assets, model configs, roles, devices, and settings."""

    def __init__(self, db_path: str | Path, *, base_dir: Path | None = None) -> None:
        raw_path = str(db_path)
        if raw_path.startswith("sqlite:///"):
            raw_path = raw_path[len("sqlite:///") :]
        elif raw_path == "sqlite:///:memory:":
            raw_path = ":memory:"
        elif "://" in raw_path:
            raise NotImplementedError(
                f"DATABASE_URL scheme '{raw_path.split('://', 1)[0]}' is reserved for enterprise "
                "SQLAlchemy/Alembic deployments; OSS default supports SQLite only."
            )
        self.db_path = Path(raw_path)
        self.base_dir = Path(base_dir) if base_dir is not None else repo_root()
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self.last_migration_backup: Path | None = None

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            if str(self.db_path) != ":memory:":
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            if str(self.db_path) != ":memory:":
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
        """Apply SQLite migrations (with pre-migration backup) and idempotently seed built-in records."""
        with self._lock:
            conn = self._connect()
            latest_ver, _newly_applied, backup_path = apply_migrations(conn, self.db_path)
            self.last_migration_backup = backup_path
            now = _now_iso()
            conn.execute(
                """
                INSERT INTO settings (key, value_json, is_secret, updated_at)
                VALUES ('schema_version', ?, 0, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (json.dumps(latest_ver or SCHEMA_VERSION), now),
            )
            self._seed_voices(conn, now)
            self._seed_builtin_avatars(conn, builtin_avatars or {}, now)
            self._seed_builtin_backgrounds(conn, now)
            self._seed_default_role(conn, default_avatar_key, now)
            self._seed_default_model_configs(conn, now)
            self._recover_stale_bake_jobs_locked(conn, now)
            conn.commit()

    def list_migrations(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connect().execute(
                "SELECT version, filename, sha256, applied_at FROM schema_migrations ORDER BY version ASC"
            ).fetchall()
            return [dict(r) for r in rows]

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
            "showroom-female": "旗舰展厅女顾问",
            "showroom-male": "旗舰展厅男顾问",
            "greenscreen-female": "旗舰绿幕女主播",
            "greenscreen-male": "旗舰绿幕男主播",
        }
        existing_rows = conn.execute("SELECT avatar_key, manifest_json FROM avatars").fetchall()
        existing_keys = {str(r["avatar_key"] or "") for r in existing_rows}
        existing_identities: set[str] = set()
        for r in existing_rows:
            try:
                m_obj = json.loads(r["manifest_json"] or "{}")
            except json.JSONDecodeError:
                m_obj = {}
            ident = avatar_pack_identity(m_obj)
            if ident:
                existing_identities.add(ident)

        for key, manifest in catalog.items():
            if key in existing_keys:
                continue
            cand_ident = avatar_pack_identity(manifest)
            if cand_ident and cand_ident in existing_identities:
                continue
            asset_base = str(manifest.get("asset_base_url") or f"/assets/demo-avatar-{key}").lstrip("/")
            if not asset_base.startswith("assets/"):
                asset_base = "assets/demo-avatar"
            try:
                storage_dir = validate_rel_storage_dir(asset_base)
            except ValueError:
                continue
            states = manifest.get("states")
            state_count = len(states) if isinstance(states, (dict, list)) else 0
            avatar_style = str(manifest.get("avatar_style") or "realistic")
            lip_mode = str(manifest.get("lip_mode") or ("animated_talk" if avatar_style == "stylized_3d" else "closed_lips"))
            lip_sync_req = 1 if manifest.get("lip_sync_required", lip_mode != "animated_talk") else 0
            background_preset = str(manifest.get("background_preset") or "unknown").strip() or "unknown"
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
                    manifest_json, bake_status, bake_engine, background_preset,
                    is_enabled, created_at, updated_at
                ) VALUES (?, ?, ?, 'builtin', ?, ?, ?, ?, ?, ?, ?, 'ready', '', ?, 1, ?, ?)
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
                    background_preset,
                    now,
                    now,
                ),
            )
            existing_keys.add(key)
            if cand_ident:
                existing_identities.add(cand_ident)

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

    def _seed_builtin_backgrounds(self, conn: sqlite3.Connection, now: str) -> None:
        """Idempotently seed official 9:16 green-screen backgrounds on fresh start."""
        seeded_row = conn.execute(
            "SELECT value_json FROM settings WHERE key = 'builtin_backgrounds_seeded' LIMIT 1"
        ).fetchone()
        if seeded_row is not None:
            return
        bg_dir = self.base_dir / "assets" / "backgrounds"
        manifest_path = bg_dir / "manifest.json"
        if not manifest_path.is_file():
            return
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        items = payload.get("backgrounds") if isinstance(payload, dict) else None
        if not isinstance(items, list) or not items:
            return
        existing_rows = conn.execute("SELECT id, display_name, filename FROM backgrounds").fetchall()
        existing_ids = {str(r["id"] or "") for r in existing_rows}
        existing_names = {str(r["display_name"] or "").strip() for r in existing_rows}
        existing_files = {str(r["filename"] or "") for r in existing_rows}
        for item in items:
            if not isinstance(item, dict):
                continue
            bg_id = str(item.get("id") or "").strip()
            fname = str(item.get("filename") or "").strip()
            dname = str(item.get("display_name") or "").strip()
            if not bg_id or not fname or not dname:
                continue
            if bg_id in existing_ids or dname in existing_names or fname in existing_files:
                continue
            fpath = bg_dir / fname
            if not fpath.is_file():
                continue
            conn.execute(
                """
                INSERT OR IGNORE INTO backgrounds (
                    id, display_name, filename, mime_type, width, height, size_bytes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bg_id,
                    dname[:120],
                    fname,
                    str(item.get("mime_type") or "image/jpeg"),
                    int(item.get("width") or 1080),
                    int(item.get("height") or 1920),
                    int(item.get("size_bytes") or fpath.stat().st_size),
                    now,
                    now,
                ),
            )
            existing_ids.add(bg_id)
            existing_names.add(dname)
            existing_files.add(fname)
        conn.execute(
            """
            INSERT INTO settings (key, value_json, is_secret, updated_at)
            VALUES ('builtin_backgrounds_seeded', 'true', 0, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
            """,
            (now,),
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

    def _seed_default_model_configs(self, conn: sqlite3.Connection, now: str) -> None:
        """Idempotently seed out-of-the-box model_configs templates only for slots that have 0 rows."""
        empty_slots = {
            slot
            for slot in ALLOWED_MODEL_SLOTS
            if conn.execute("SELECT COUNT(*) FROM model_configs WHERE slot = ?", (slot,)).fetchone()[0] == 0
        }
        if not empty_slots:
            return
        for item in BUILTIN_MODEL_CONFIG_SEEDS:
            if item["slot"] not in empty_slots:
                continue
            conn.execute(
                """
                INSERT OR IGNORE INTO model_configs (
                    id, slot, provider_id, name, mode, params_json,
                    api_key_env, is_enabled, is_default, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item["id"],
                    item["slot"],
                    item["provider_id"],
                    item["name"],
                    item["mode"],
                    json.dumps(item["params"], ensure_ascii=False),
                    item["api_key_env"],
                    item["is_enabled"],
                    item["is_default"],
                    now,
                    now,
                ),
            )


__all__ = [
    "ALLOWED_DEVICE_TYPES",
    "ALLOWED_KB_EXTENSIONS",
    "ALLOWED_MODEL_SLOTS",
    "ALLOWED_PROVIDER_MODES",
    "ALLOWED_VOICE_PROVIDERS_P1",
    "AssetDisabledError",
    "AssetInUseError",
    "BUILTIN_MODEL_CONFIG_SEEDS",
    "BUILTIN_VOICE_SEEDS",
    "BackgroundInUseError",
    "BakeInProgressError",
    "BakeQueueFullError",
    "DEFAULT_SYSTEM_PROMPT",
    "StudioStore",
    "VoiceInUseError",
    "_new_id",
    "_now_iso",
    "_parse_knowledge_bindings",
    "_row_to_dict",
    "validate_rel_storage_dir",
    "validate_safe_filename",
]
