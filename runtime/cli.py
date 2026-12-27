"""Minimal diagnostic CLI for TalkAlive (`talkalive doctor` / `python -m runtime.cli doctor`).

Exit codes:
  0 - All checks passed (warnings / skipped checks allowed)
  1 - One or more blocking checks failed
  2 - Invalid CLI arguments or usage error
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import struct
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from runtime import __version__
from runtime.admin.security import (
    is_loopback_host,
    resolve_auth_mode_for_token,
    validate_listen_host_security,
)
from runtime.config import (
    TalkAliveConfig,
    has_turn_server,
    load_config,
    redact_ice_servers,
    resolve_repo_path,
    split_ice_urls,
)
from runtime.db.migrations_runner import discover_migrations
from runtime.demo_avatars import discover_demo_avatars
from runtime.emotions import load_emotion_profile
from runtime.gpu_detect import detect_local_accelerator, probe_worker_health
from runtime.providers.bootstrap import build_registries
from runtime.providers.check import VALID_SLOTS, _redact_value, _validate_target

EXIT_OK = 0
EXIT_CHECK_FAILED = 1
EXIT_USAGE_ERROR = 2

_ENV_SECRET_NAME_RE = re.compile(
    r"(?:^|_)(?:KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)$",
    re.IGNORECASE,
)
_EXTRA_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\btad_[A-Za-z0-9_-]{8,}\b"), "tad_***"),
)
_STUN_MAGIC_COOKIE = 0x2112A442


@dataclass
class DoctorCheck:
    id: str
    category: str  # "offline" | "network"
    status: str  # "pass" | "warn" | "fail" | "skip"
    summary: str
    details: dict[str, Any] = field(default_factory=dict)
    remediation: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "category": self.category,
            "status": self.status,
            "blocking": self.status == "fail",
            "summary": self.summary,
            "details": self.details,
        }
        if self.remediation:
            out["remediation"] = self.remediation
        return out


def _collect_runtime_secrets(cfg: TalkAliveConfig | None) -> tuple[str, ...]:
    secrets_set: set[str] = set()
    for env_k, env_v in os.environ.items():
        if _ENV_SECRET_NAME_RE.search(env_k) and len(env_v.strip()) >= 4:
            secrets_set.add(env_v.strip())
    if cfg is not None:
        candidates: list[str] = [
            cfg.admin.admin_token,
            cfg.llm.openai_compat.api_key,
            cfg.asr.openai_whisper.api_key,
            cfg.tts.openai_tts.api_key,
            cfg.knowledge.ragflow.api_key,
            cfg.lipsync.livetalking.turn_credential,
        ]
        for entry in cfg.lipsync.livetalking.ice_servers:
            if isinstance(entry, dict):
                cred = entry.get("credential")
                if isinstance(cred, str):
                    candidates.append(cred)
        for val in candidates:
            clean = str(val or "").strip()
            if len(clean) >= 4:
                secrets_set.add(clean)
    return tuple(sorted(secrets_set, key=len, reverse=True))


def _scrub_output(value: Any, *, secret_values: tuple[str, ...]) -> Any:
    scrubbed = _redact_value(value, secret_keys=set(), secret_values=secret_values)
    if isinstance(scrubbed, str):
        for pat, repl in _EXTRA_SECRET_PATTERNS:
            scrubbed = pat.sub(repl, scrubbed)
        return scrubbed
    if isinstance(scrubbed, dict):
        return {k: _scrub_output(v, secret_values=secret_values) for k, v in scrubbed.items()}
    if isinstance(scrubbed, list):
        return [_scrub_output(item, secret_values=secret_values) for item in scrubbed]
    return scrubbed


def _check_python_version() -> DoctorCheck:
    ver = sys.version_info
    ver_str = f"{ver.major}.{ver.minor}.{ver.micro}"
    ok = (ver.major, ver.minor) >= (3, 11)
    return DoctorCheck(
        id="python_version",
        category="offline",
        status="pass" if ok else "fail",
        summary=f"Python {ver_str} ({'meets >=3.11' if ok else 'requires >=3.11'})",
        details={"version": ver_str, "required": ">=3.11"},
        remediation="" if ok else "Upgrade to Python 3.11 or 3.12 (see pyproject.toml).",
    )


def _check_config_and_listen_guard(
    config_path: str | Path | None,
) -> tuple[DoctorCheck, TalkAliveConfig | None]:
    if config_path is not None:
        p = Path(config_path)
        if not p.is_file():
            return (
                DoctorCheck(
                    id="config_and_listen_guard",
                    category="offline",
                    status="fail",
                    summary=f"Config file not found: {p.name}",
                    details={"config_exists": False},
                    remediation="Pass a valid YAML file via --config or omit --config to use defaults.",
                ),
                None,
            )
    try:
        cfg = load_config(config_path)
    except Exception as exc:
        return (
            DoctorCheck(
                id="config_and_listen_guard",
                category="offline",
                status="fail",
                summary=f"Failed to parse config: {type(exc).__name__}: {exc}",
                remediation="Fix YAML syntax or environment variable overrides.",
            ),
            None,
        )

    auth_mode = resolve_auth_mode_for_token(cfg.admin.admin_token)
    loopback = is_loopback_host(cfg.server.host)
    details = {
        "host": cfg.server.host,
        "port": cfg.server.port,
        "loopback": loopback,
        "auth_mode": auth_mode,
        "lipsync_backend": cfg.lipsync.backend,
    }
    try:
        validate_listen_host_security(
            cfg.server.host,
            admin_token=cfg.admin.admin_token,
            allow_public=cfg.admin.allow_unauthenticated_public,
        )
    except ValueError as exc:
        return (
            DoctorCheck(
                id="config_and_listen_guard",
                category="offline",
                status="fail",
                summary=str(exc),
                details=details,
                remediation="Set a strong TALKALIVE_ADMIN_TOKEN or bind TALKALIVE_HOST=127.0.0.1.",
            ),
            cfg,
        )

    if not loopback and cfg.admin.allow_unauthenticated_public and not cfg.admin.admin_token:
        return (
            DoctorCheck(
                id="config_and_listen_guard",
                category="offline",
                status="warn",
                summary=f"Non-loopback host {cfg.server.host}:{cfg.server.port} running with TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1",
                details=details,
                remediation="Set TALKALIVE_ADMIN_TOKEN and disable TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC before public exposure.",
            ),
            cfg,
        )

    return (
        DoctorCheck(
            id="config_and_listen_guard",
            category="offline",
            status="pass",
            summary=f"Config valid ({cfg.server.host}:{cfg.server.port}, auth_mode={auth_mode}, lipsync={cfg.lipsync.backend})",
            details=details,
        ),
        cfg,
    )


def _check_sqlite_and_migrations(cfg: TalkAliveConfig | None) -> DoctorCheck:
    migrations = discover_migrations()
    if not migrations:
        return DoctorCheck(
            id="sqlite_integrity_and_migrations",
            category="offline",
            status="fail",
            summary="No SQL migration files discovered under runtime/db/migrations",
            remediation="Reinstall TalkAlive package so runtime/db/migrations/*.sql is present.",
        )

    latest_code_ver = migrations[-1][0]
    raw_db = cfg.admin.db_path if cfg is not None else "data/talkalive.db"
    if raw_db == ":memory:":
        return DoctorCheck(
            id="sqlite_integrity_and_migrations",
            category="offline",
            status="pass",
            summary=f"In-memory SQLite configured ({len(migrations)} migration(s) available, latest v{latest_code_ver})",
            details={"mode": "memory", "available_migrations": len(migrations), "latest_version": latest_code_ver},
        )

    db_path = resolve_repo_path(raw_db)
    if not db_path.exists():
        parent_writable = os.access(str(db_path.parent if db_path.parent.exists() else db_path.parent.parent), os.W_OK)
        return DoctorCheck(
            id="sqlite_integrity_and_migrations",
            category="offline",
            status="pass" if parent_writable else "warn",
            summary=f"SQLite DB not initialized yet ({len(migrations)} migration(s) ready, latest v{latest_code_ver})",
            details={
                "initialized": False,
                "parent_writable": parent_writable,
                "available_migrations": len(migrations),
                "latest_version": latest_code_ver,
            },
            remediation="" if parent_writable else "Ensure database parent directory is writable before starting server.",
        )

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        return DoctorCheck(
            id="sqlite_integrity_and_migrations",
            category="offline",
            status="fail",
            summary=f"Failed to open SQLite DB read-only: {exc}",
            remediation="Check file permissions or restore DB from automatic .bak-* backup.",
        )

    try:
        qc_rows = conn.execute("PRAGMA quick_check").fetchall()
        qc_ok = len(qc_rows) == 1 and str(qc_rows[0][0]).lower() == "ok"
        if not qc_ok:
            return DoctorCheck(
                id="sqlite_integrity_and_migrations",
                category="offline",
                status="fail",
                summary=f"SQLite quick_check failed: {qc_rows[:3]}",
                details={"quick_check": [r[0] for r in qc_rows[:3]]},
                remediation="Restore SQLite database from a healthy backup before starting.",
            )

        has_mig_table = bool(
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations' LIMIT 1"
            ).fetchone()
        )
        if not has_mig_table:
            return DoctorCheck(
                id="sqlite_integrity_and_migrations",
                category="offline",
                status="warn",
                summary="SQLite file exists without schema_migrations table (migrations pending on startup)",
                details={"initialized": True, "applied_versions": [], "pending_versions": [m[0] for m in migrations]},
            )

        applied_rows = conn.execute(
            "SELECT version, filename, sha256 FROM schema_migrations ORDER BY version ASC"
        ).fetchall()
        applied = {int(r[0]): (str(r[1]), str(r[2])) for r in applied_rows}
        mismatches: list[str] = []
        pending: list[int] = []
        for ver, fname, _path, digest in migrations:
            if ver in applied:
                rec_name, rec_sha = applied[ver]
                if rec_sha != digest:
                    mismatches.append(f"v{ver} ({rec_name})")
            else:
                pending.append(ver)

        if mismatches:
            return DoctorCheck(
                id="sqlite_integrity_and_migrations",
                category="offline",
                status="fail",
                summary=f"Migration SHA-256 mismatch for {', '.join(mismatches)}",
                details={"mismatches": mismatches, "applied_versions": sorted(applied)},
                remediation="Do not edit applied migration files; restore matching migrations or DB backup.",
            )

        if pending:
            return DoctorCheck(
                id="sqlite_integrity_and_migrations",
                category="offline",
                status="warn",
                summary=f"SQLite integrity ok; {len(pending)} pending migration(s): {pending}",
                details={"applied_versions": sorted(applied), "pending_versions": pending},
                remediation="Start TalkAlive runtime once to auto-backup and apply pending migrations.",
            )

        return DoctorCheck(
            id="sqlite_integrity_and_migrations",
            category="offline",
            status="pass",
            summary=f"SQLite quick_check ok; all {len(migrations)} migration(s) verified (v{latest_code_ver})",
            details={"applied_versions": sorted(applied), "latest_version": latest_code_ver},
        )
    except sqlite3.Error as exc:
        return DoctorCheck(
            id="sqlite_integrity_and_migrations",
            category="offline",
            status="fail",
            summary=f"SQLite inspection error: {exc}",
            remediation="Inspect database file integrity or restore from backup.",
        )
    finally:
        conn.close()


def _check_providers_offline_contract(cfg: TalkAliveConfig | None) -> DoctorCheck:
    async def _run_all() -> tuple[int, int, list[str]]:
        regs = build_registries(cfg or TalkAliveConfig())
        total = 0
        passed = 0
        failed_targets: list[str] = []
        for slot in VALID_SLOTS:
            reg = getattr(regs, slot)
            for pid in reg.names():
                total += 1
                cls = reg.get_provider_cls(pid)
                rep = await _validate_target(
                    target=f"{slot}:{pid}",
                    cls=cls,
                    expected_slot=slot,
                    factory=lambda r=reg, p=pid: r.create(p),
                    explicit_config=None,
                    smoke=False,
                    probe=False,
                    timeout_s=5.0,
                )
                if rep.ok:
                    passed += 1
                else:
                    failed_targets.append(rep.target)
        return total, passed, failed_targets

    total, passed, failed = asyncio.run(_run_all())
    if failed:
        return DoctorCheck(
            id="providers_offline_contract",
            category="offline",
            status="fail",
            summary=f"Provider offline contract failed ({passed}/{total} passed; failed: {', '.join(failed[:5])})",
            details={"total": total, "passed": passed, "failed": failed},
            remediation="Run `python -m runtime.providers.check --all` for detailed contract errors.",
        )
    return DoctorCheck(
        id="providers_offline_contract",
        category="offline",
        status="pass",
        summary=f"All {passed}/{total} built-in providers passed offline contract checks",
        details={"total": total, "passed": passed},
    )


def _check_accelerator_and_ffmpeg(cfg: TalkAliveConfig | None, timeout_s: float) -> DoctorCheck:
    accel = detect_local_accelerator(timeout_s=min(2.0, timeout_s))
    ffmpeg_path = shutil.which("ffmpeg")
    has_ffmpeg = bool(ffmpeg_path)
    backend = str(accel.get("backend") or "cpu")
    name = str(accel.get("name") or "")
    lipsync_backend = cfg.lipsync.backend if cfg is not None else "mock"

    details = {
        "accelerator_available": bool(accel.get("available")),
        "accelerator_backend": backend,
        "accelerator_name": name,
        "memory_total_mb": int(accel.get("memory_total_mb") or 0),
        "ffmpeg_available": has_ffmpeg,
    }
    if not has_ffmpeg:
        return DoctorCheck(
            id="accelerator_and_ffmpeg",
            category="offline",
            status="warn",
            summary=f"Accelerator={backend} ({name or 'CPU'}), ffmpeg not found in PATH",
            details=details,
            remediation="Install ffmpeg for TTS PCM/MP3 transcoding and avatar-pack processing.",
        )
    if lipsync_backend != "mock" and not accel.get("available"):
        return DoctorCheck(
            id="accelerator_and_ffmpeg",
            category="offline",
            status="warn",
            summary=f"lipsync={lipsync_backend} configured without local GPU/MPS (ensure remote GPU Worker is reachable); ffmpeg ok",
            details=details,
            remediation="Point LIVETALKING_URL to a reachable GPU Worker or use LIPSYNC_BACKEND=mock.",
        )
    label = f"{backend} ({name})" if name else backend
    return DoctorCheck(
        id="accelerator_and_ffmpeg",
        category="offline",
        status="pass",
        summary=f"Accelerator={label}, ffmpeg available",
        details=details,
    )


def _check_avatar_manifests(cfg: TalkAliveConfig | None) -> DoctorCheck:
    effective_cfg = cfg or TalkAliveConfig()
    try:
        profile_path = resolve_repo_path(effective_cfg.emotions.profile_path)
        profile = load_emotion_profile(profile_path, profile_name=effective_cfg.emotions.profile_name)
    except Exception as exc:
        return DoctorCheck(
            id="avatar_manifests",
            category="offline",
            status="fail",
            summary=f"Failed to load emotion profile: {exc}",
            remediation="Verify config/emotions.default.json exists and is valid JSON.",
        )

    profile_label = effective_cfg.emotions.profile_name or getattr(profile, "display_name", "default")
    avatars = discover_demo_avatars(resolve_path_fn=resolve_repo_path)
    if not avatars:
        return DoctorCheck(
            id="avatar_manifests",
            category="offline",
            status="warn",
            summary="No builtin avatar manifests discovered under assets/ (procedural canvas fallback will be used)",
            details={"avatar_count": 0, "emotion_profile": profile_label},
        )

    broken: list[str] = []
    missing_clips: list[str] = []
    for key, manifest in avatars.items():
        states = manifest.get("states")
        if not isinstance(states, dict) or "idle" not in states:
            broken.append(key)
            continue
        asset_base = str(manifest.get("asset_base_url") or "").strip().lstrip("/")
        if asset_base.startswith("assets/"):
            base_dir = resolve_repo_path(asset_base)
            for st_name, entry in states.items():
                if isinstance(entry, dict) and entry.get("video"):
                    clip = base_dir / str(entry["video"])
                    if not clip.is_file():
                        missing_clips.append(f"{key}:{st_name}")

    details = {
        "avatar_count": len(avatars),
        "avatars": sorted(avatars.keys()),
        "emotion_profile": profile_label,
        "broken_manifests": broken,
        "missing_clips_count": len(missing_clips),
    }
    if broken:
        return DoctorCheck(
            id="avatar_manifests",
            category="offline",
            status="fail",
            summary=f"Invalid avatar manifest(s) missing 'idle' state: {', '.join(broken)}",
            details=details,
            remediation="Fix manifest.json under assets/ so every avatar defines states.idle.",
        )
    if missing_clips:
        return DoctorCheck(
            id="avatar_manifests",
            category="offline",
            status="warn",
            summary=f"{len(avatars)} avatar manifest(s) loaded; {len(missing_clips)} video clip(s) missing on disk",
            details=details,
            remediation="Ensure demo MP4 clips exist under assets/ or switch to a complete avatar pack.",
        )
    return DoctorCheck(
        id="avatar_manifests",
        category="offline",
        status="pass",
        summary=f"{len(avatars)} avatar manifest(s) and emotion profile '{profile_label}' verified",
        details=details,
    )


def _check_public_turn_readiness(cfg: TalkAliveConfig | None) -> DoctorCheck:
    effective_cfg = cfg or TalkAliveConfig()
    ice_servers = effective_cfg.lipsync.livetalking.ice_servers
    turn_configured = has_turn_server(ice_servers)
    loopback = is_loopback_host(effective_cfg.server.host)
    redacted_ice = redact_ice_servers(ice_servers)
    details = {
        "host": effective_cfg.server.host,
        "loopback": loopback,
        "turn_configured": turn_configured,
        "ice_servers": redacted_ice,
    }

    if not loopback and not turn_configured:
        return DoctorCheck(
            id="public_turn_readiness",
            category="offline",
            status="warn",
            summary="Non-loopback listen host without TURN configured; WebRTC clients behind NAT/AutoDL may hit black screen",
            details=details,
            remediation="Configure symmetric TURN (Cloudflare Calls TURN or `docker compose --profile turn up`) — see docs/turn-setup.md.",
        )
    if turn_configured:
        return DoctorCheck(
            id="public_turn_readiness",
            category="offline",
            status="pass",
            summary=f"TURN relay configured ({len(redacted_ice)} ICE server group(s))",
            details=details,
        )
    return DoctorCheck(
        id="public_turn_readiness",
        category="offline",
        status="pass",
        summary=f"Loopback host with {len(redacted_ice)} STUN server group(s) configured (TURN optional locally)",
        details=details,
    )


def _probe_single_ice_url(url: str, timeout_s: float) -> dict[str, Any]:
    raw = str(url or "").strip()
    low = raw.lower()
    if low.startswith("turns:"):
        scheme = "turns"
        kind = "turn"
        default_port = 5349
        rest = raw[6:]
    elif low.startswith("turn:"):
        scheme = "turn"
        kind = "turn"
        default_port = 3478
        rest = raw[5:]
    elif low.startswith("stuns:"):
        scheme = "stuns"
        kind = "stun"
        default_port = 5349
        rest = raw[6:]
    elif low.startswith("stun:"):
        scheme = "stun"
        kind = "stun"
        default_port = 3478
        rest = raw[5:]
    else:
        return {"url": raw, "kind": "unknown", "reachable": False, "latency_ms": None, "error": "unsupported scheme"}

    parsed = urlsplit(f"//{rest}")
    host = parsed.hostname or ""
    port = parsed.port or default_port
    query = parse_qs(parsed.query)
    transport = (query.get("transport", [""])[0] or "").strip().lower()
    use_tls = scheme in {"turns", "stuns"}
    use_tcp = use_tls or transport == "tcp"

    if not host:
        return {"url": raw, "kind": kind, "reachable": False, "latency_ms": None, "error": "missing host"}

    t0 = time.monotonic()
    try:
        if use_tcp:
            with socket.create_connection((host, port), timeout=timeout_s) as sock:
                if use_tls:
                    ctx = ssl.create_default_context()
                    with ctx.wrap_socket(sock, server_hostname=host):
                        pass
            latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
            return {"url": raw, "kind": kind, "reachable": True, "latency_ms": latency_ms, "error": ""}

        # UDP RFC 5389 minimal STUN Binding Request
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_DGRAM)
        if not infos:
            return {"url": raw, "kind": kind, "reachable": False, "latency_ms": None, "error": "DNS resolution empty"}
        family, socktype, proto, _canon, sockaddr = infos[0]
        txn_id = secrets.token_bytes(12)
        packet = struct.pack("!HHI12s", 0x0001, 0, _STUN_MAGIC_COOKIE, txn_id)
        with socket.socket(family, socktype, proto) as udp:
            udp.settimeout(timeout_s)
            udp.sendto(packet, sockaddr)
            resp, _addr = udp.recvfrom(1500)
        if len(resp) >= 20 and resp[4:8] == struct.pack("!I", _STUN_MAGIC_COOKIE) and resp[8:20] == txn_id:
            latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
            return {"url": raw, "kind": kind, "reachable": True, "latency_ms": latency_ms, "error": ""}
        return {"url": raw, "kind": kind, "reachable": False, "latency_ms": None, "error": "invalid STUN response"}
    except Exception as exc:
        return {
            "url": raw,
            "kind": kind,
            "reachable": False,
            "latency_ms": None,
            "error": str(exc).strip() or type(exc).__name__,
        }


def probe_ice_urls(urls: list[str], timeout_s: float = 5.0) -> list[dict[str, Any]]:
    return [_probe_single_ice_url(u, timeout_s) for u in urls]


def _check_worker_online(
    cfg: TalkAliveConfig | None,
    *,
    offline: bool,
    timeout_s: float,
    http_client: httpx.Client | None = None,
) -> DoctorCheck:
    if offline:
        return DoctorCheck(
            id="worker_health_and_avatars",
            category="network",
            status="skip",
            summary="Skipped in --offline mode",
        )
    effective_cfg = cfg or TalkAliveConfig()
    worker_url = str(effective_cfg.lipsync.livetalking.base_url or "").strip().rstrip("/")
    gpu_required = effective_cfg.lipsync.backend != "mock"
    explicit_worker_env = bool(os.environ.get("LIVETALKING_URL", "").strip())

    if not gpu_required and not explicit_worker_env:
        return DoctorCheck(
            id="worker_health_and_avatars",
            category="network",
            status="skip",
            summary="lipsync.backend=mock; GPU Worker probe skipped",
            details={"lipsync_backend": "mock"},
        )

    owns_client = http_client is None
    client = http_client if http_client is not None else httpx.Client(trust_env=False, timeout=timeout_s)
    try:
        health = probe_worker_health(worker_url, timeout_s=timeout_s, client=client)
        if not health.get("reachable"):
            return DoctorCheck(
                id="worker_health_and_avatars",
                category="network",
                status="fail" if gpu_required else "warn",
                summary=f"GPU Worker /health unreachable ({worker_url}): {health.get('error') or 'unreachable'}",
                details={"worker_url": worker_url, "health": health},
                remediation="Start backends/livetalking worker or check LIVETALKING_URL / firewall rules.",
            )

        avatar_count = 0
        avatars_err = ""
        try:
            av_resp = client.get(f"{worker_url}/api/avatars", timeout=timeout_s)
            if av_resp.status_code == 200:
                raw = av_resp.json() if av_resp.content else {}
                data = raw.get("data") if isinstance(raw, dict) and isinstance(raw.get("data"), dict) else raw
                av_list = data.get("avatars") if isinstance(data, dict) else None
                if isinstance(av_list, list):
                    avatar_count = len(av_list)
            else:
                avatars_err = f"HTTP {av_resp.status_code}"
        except Exception as exc:
            avatars_err = str(exc).strip() or type(exc).__name__

        details = {
            "worker_url": worker_url,
            "model": health.get("model", ""),
            "active_sessions": health.get("active_sessions", 0),
            "avatar_count": avatar_count,
        }
        if avatars_err:
            return DoctorCheck(
                id="worker_health_and_avatars",
                category="network",
                status="warn",
                summary=f"Worker /health ok (model={health.get('model') or '?'}), but /api/avatars failed: {avatars_err}",
                details=details,
                remediation="Verify Worker routes and avatar directory permissions.",
            )
        if avatar_count == 0 and gpu_required:
            return DoctorCheck(
                id="worker_health_and_avatars",
                category="network",
                status="warn",
                summary=f"Worker /health ok (model={health.get('model') or '?'}), but 0 baked avatars found",
                details=details,
                remediation="Bake at least one avatar via Studio (#avatars -> Bake) or backends/livetalking/tools/bake_avatar.py.",
            )
        return DoctorCheck(
            id="worker_health_and_avatars",
            category="network",
            status="pass",
            summary=f"Worker reachable (model={health.get('model') or '?'}, avatars={avatar_count})",
            details=details,
        )
    finally:
        if owns_client:
            client.close()


def _check_ice_connectivity_online(
    cfg: TalkAliveConfig | None,
    *,
    offline: bool,
    timeout_s: float,
    ice_prober: Callable[[list[str], float], list[dict[str, Any]]] | None = None,
) -> DoctorCheck:
    if offline:
        return DoctorCheck(
            id="ice_stun_turn_connectivity",
            category="network",
            status="skip",
            summary="Skipped in --offline mode",
        )
    effective_cfg = cfg or TalkAliveConfig()
    all_urls: list[str] = []
    for entry in effective_cfg.lipsync.livetalking.ice_servers:
        if isinstance(entry, dict):
            all_urls.extend(split_ice_urls(entry.get("urls")))
    # Deduplicate preserving order
    dedup_urls = list(dict.fromkeys(all_urls))
    if not dedup_urls:
        return DoctorCheck(
            id="ice_stun_turn_connectivity",
            category="network",
            status="warn",
            summary="No STUN/TURN servers configured in ice_servers",
            details={"probes": []},
            remediation="Configure STUN/TURN servers in config or TALKALIVE_ICE_SERVERS_JSON.",
        )

    prober = ice_prober or probe_ice_urls
    probes = prober(dedup_urls, timeout_s)
    turn_probes = [p for p in probes if p.get("kind") == "turn"]
    stun_probes = [p for p in probes if p.get("kind") == "stun"]
    turn_ok = [p for p in turn_probes if p.get("reachable")]
    stun_ok = [p for p in stun_probes if p.get("reachable")]

    details = {
        "stun_total": len(stun_probes),
        "stun_reachable": len(stun_ok),
        "turn_total": len(turn_probes),
        "turn_reachable": len(turn_ok),
        "probes": probes,
    }
    if turn_probes and not turn_ok:
        return DoctorCheck(
            id="ice_stun_turn_connectivity",
            category="network",
            status="fail",
            summary=f"All {len(turn_probes)} configured TURN server(s) unreachable (STUN {len(stun_ok)}/{len(stun_probes)})",
            details=details,
            remediation="Check TURN host/port/TLS firewall rules and prefer turns:...:443?transport=tcp (see docs/turn-setup.md).",
        )
    if stun_probes and not stun_ok and not turn_ok:
        return DoctorCheck(
            id="ice_stun_turn_connectivity",
            category="network",
            status="fail" if effective_cfg.lipsync.backend != "mock" else "warn",
            summary=f"All {len(stun_probes)} STUN server(s) unreachable",
            details=details,
            remediation="Check outbound UDP connectivity or configure TCP/TLS TURN (see docs/turn-setup.md).",
        )
    return DoctorCheck(
        id="ice_stun_turn_connectivity",
        category="network",
        status="pass",
        summary=(
            f"ICE reachable (STUN {len(stun_ok)}/{len(stun_probes)}"
            + (f", TURN {len(turn_ok)}/{len(turn_probes)}" if turn_probes else "")
            + ")"
        ),
        details=details,
    )


def run_doctor(
    *,
    config_path: str | Path | None = None,
    offline: bool = False,
    timeout_s: float = 5.0,
    http_client: httpx.Client | None = None,
    ice_prober: Callable[[list[str], float], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Execute TalkAlive diagnostic checks and return a strictly redacted report."""
    checks: list[DoctorCheck] = []
    checks.append(_check_python_version())
    cfg_check, cfg = _check_config_and_listen_guard(config_path)
    checks.append(cfg_check)
    checks.append(_check_sqlite_and_migrations(cfg))
    checks.append(_check_providers_offline_contract(cfg))
    checks.append(_check_accelerator_and_ffmpeg(cfg, timeout_s))
    checks.append(_check_avatar_manifests(cfg))
    checks.append(_check_public_turn_readiness(cfg))
    checks.append(_check_worker_online(cfg, offline=offline, timeout_s=timeout_s, http_client=http_client))
    checks.append(_check_ice_connectivity_online(cfg, offline=offline, timeout_s=timeout_s, ice_prober=ice_prober))

    has_fail = any(c.status == "fail" for c in checks)
    report: dict[str, Any] = {
        "version": __version__,
        "ok": not has_fail,
        "exit_code": EXIT_CHECK_FAILED if has_fail else EXIT_OK,
        "offline": bool(offline),
        "summary": {
            "total": len(checks),
            "passed": sum(1 for c in checks if c.status == "pass"),
            "warned": sum(1 for c in checks if c.status == "warn"),
            "failed": sum(1 for c in checks if c.status == "fail"),
            "skipped": sum(1 for c in checks if c.status == "skip"),
        },
        "checks": [c.to_dict() for c in checks],
    }
    secret_values = _collect_runtime_secrets(cfg)
    return _scrub_output(report, secret_values=secret_values)


def _render_text_report(report: dict[str, Any]) -> str:
    tag_map = {"pass": "PASS", "warn": "WARN", "fail": "FAIL", "skip": "SKIP"}
    mode_lbl = "offline" if report.get("offline") else "online"
    lines = [f"TalkAlive Doctor v{report.get('version', __version__)} ({mode_lbl})"]
    for item in report.get("checks", []):
        tag = tag_map.get(item.get("status", ""), "INFO")
        lines.append(f"  [{tag}] {item.get('id')}: {item.get('summary')}")
        if item.get("remediation") and item.get("status") in {"warn", "fail"}:
            lines.append(f"         hint: {item['remediation']}")
    s = report.get("summary") or {}
    lines.append(
        f"Summary: {s.get('passed', 0)} passed, {s.get('warned', 0)} warned, "
        f"{s.get('failed', 0)} failed, {s.get('skipped', 0)} skipped"
    )
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="talkalive",
        description="TalkAlive runtime diagnostics CLI.",
    )
    parser.add_argument("--version", action="version", version=f"talkalive {__version__}")
    sub = parser.add_subparsers(dest="command")

    doc = sub.add_parser("doctor", help="Run offline & optional network diagnostics.")
    doc.add_argument("--offline", action="store_true", help="Run offline checks only (zero network requests).")
    doc.add_argument("--json", action="store_true", dest="as_json", help="Emit machine-readable JSON output.")
    doc.add_argument("--config", default=None, help="Path to YAML config file.")
    doc.add_argument("--timeout", type=float, default=5.0, help="Network probe timeout in seconds (default: 5).")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE_ERROR

    if args.command != "doctor":
        parser.print_usage(sys.stderr)
        return EXIT_USAGE_ERROR

    if not isinstance(args.timeout, (int, float)) or args.timeout <= 0:
        sys.stderr.write("error: --timeout must be greater than 0\n")
        return EXIT_USAGE_ERROR

    report = run_doctor(
        config_path=args.config,
        offline=bool(args.offline),
        timeout_s=float(args.timeout),
    )
    if args.as_json:
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(_render_text_report(report) + "\n")
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
