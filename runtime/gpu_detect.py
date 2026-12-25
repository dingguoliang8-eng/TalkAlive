"""Lightweight NVIDIA GPU auto-detection and LiveTalking worker health probe."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from typing import Any

import httpx

_NON_COMMERCIAL_NOTICES: dict[str, str] = {
    "quicktalk": "QuickTalk depends on InsightFace / non-commercial checkpoints. Research use only; requires ENABLE_QUICKTALK=1.",
    "wav2lip-256": "Wav2Lip-256 weights are trained on LRS2. Non-commercial research use only.",
    "wav2lip-384": "Wav2Lip-384 weights are trained on LRS2. Non-commercial research use only.",
    "wav2lip": "Wav2Lip weights are trained on LRS2. Non-commercial research use only.",
}


def license_notice_for_backend(backend: str | None) -> str | None:
    key = str(backend or "").strip().lower()
    if not key or key == "mock":
        return None
    if key in _NON_COMMERCIAL_NOTICES:
        return _NON_COMMERCIAL_NOTICES[key]
    for prefix, notice in _NON_COMMERCIAL_NOTICES.items():
        if key.startswith(prefix):
            return notice
    return None


def detect_nvidia_gpu(
    *,
    timeout_s: float = 2.0,
    runner: Callable[..., Any] = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
) -> dict[str, Any]:
    """Run `nvidia-smi` with a short timeout; gracefully report unavailable on CPU hosts."""
    smi_path = which("nvidia-smi")
    if not smi_path:
        return {
            "available": False,
            "count": 0,
            "name": "",
            "driver_version": "",
            "memory_total_mb": 0,
            "reason": "nvidia-smi not found",
        }

    try:
        proc = runner(
            [
                smi_path,
                "--query-gpu=name,driver_version,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "available": False,
            "count": 0,
            "name": "",
            "driver_version": "",
            "memory_total_mb": 0,
            "reason": f"nvidia-smi timeout after {timeout_s:g}s",
        }
    except OSError as exc:
        return {
            "available": False,
            "count": 0,
            "name": "",
            "driver_version": "",
            "memory_total_mb": 0,
            "reason": f"nvidia-smi failed: {exc}",
        }

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
        return {
            "available": False,
            "count": 0,
            "name": "",
            "driver_version": "",
            "memory_total_mb": 0,
            "reason": f"nvidia-smi error: {err[:160]}",
        }

    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    if not lines:
        return {
            "available": False,
            "count": 0,
            "name": "",
            "driver_version": "",
            "memory_total_mb": 0,
            "reason": "no NVIDIA GPU reported",
        }

    parts = [p.strip() for p in lines[0].split(",")]
    name = parts[0] if len(parts) >= 1 else "NVIDIA GPU"
    driver = parts[1] if len(parts) >= 2 else ""
    mem_mb = 0
    if len(parts) >= 3:
        try:
            mem_mb = int(float(parts[2]))
        except ValueError:
            mem_mb = 0

    return {
        "available": True,
        "count": len(lines),
        "name": name,
        "driver_version": driver,
        "memory_total_mb": mem_mb,
        "reason": "",
    }


def probe_worker_health(
    base_url: str,
    *,
    timeout_s: float = 2.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Probe a LiveTalking worker `/health` endpoint with graceful fallback."""
    clean_url = (base_url or "").strip().rstrip("/")
    if not clean_url:
        return {
            "reachable": False,
            "url": "",
            "status_code": 0,
            "model": "",
            "active_sessions": 0,
            "license_notice": None,
            "error": "LIVETALKING_URL not configured",
        }

    owns_client = client is None
    http = client if client is not None else httpx.Client(trust_env=False, timeout=timeout_s)
    try:
        resp = http.get(f"{clean_url}/health", timeout=timeout_s)
        if resp.status_code != 200:
            return {
                "reachable": False,
                "url": clean_url,
                "status_code": resp.status_code,
                "model": "",
                "active_sessions": 0,
                "license_notice": None,
                "error": f"worker /health returned HTTP {resp.status_code}",
            }
        try:
            data = resp.json() if resp.content else {}
        except ValueError:
            data = {}
        model = str(data.get("model") or data.get("backend") or "")
        sessions = data.get("sessions", data.get("active_sessions", 0))
        try:
            sessions_int = int(sessions)
        except (TypeError, ValueError):
            sessions_int = 0
        return {
            "reachable": True,
            "url": clean_url,
            "status_code": 200,
            "model": model,
            "active_sessions": sessions_int,
            "license_notice": license_notice_for_backend(model),
            "error": "",
        }
    except Exception as exc:
        return {
            "reachable": False,
            "url": clean_url,
            "status_code": 0,
            "model": "",
            "active_sessions": 0,
            "license_notice": None,
            "error": str(exc).strip() or type(exc).__name__,
        }
    finally:
        if owns_client:
            http.close()


def resolve_effective_lipsync(
    requested_backend: str | None,
    *,
    explicit_env: bool = False,
    gpu_info: dict[str, Any],
    worker_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Determine runtime mode badge & effective backend with strict honesty rules."""
    req = str(requested_backend or "mock").strip() or "mock"
    worker = worker_info or {"reachable": False, "model": "", "error": "not probed"}

    if explicit_env and req.lower() != "auto":
        if req == "mock":
            return {
                "mode": "mock",
                "effective_backend": "mock",
                "badge_zh": "演练模式 Mock（显式指定）",
                "badge_en": "Mock Rehearsal (explicit)",
                "reason": "LIPSYNC_BACKEND=mock set explicitly",
                "license_notice": None,
            }
        return {
            "mode": "gpu" if (gpu_info.get("available") and worker.get("reachable")) else "mock",
            "effective_backend": req,
            "badge_zh": f"GPU 真口型（{req}）" if worker.get("reachable") else f"演练模式 Mock（Worker 未连接：{req}）",
            "badge_en": f"GPU Lip-Sync ({req})" if worker.get("reachable") else f"Mock Rehearsal (Worker offline: {req})",
            "reason": "" if worker.get("reachable") else str(worker.get("error") or "worker unreachable"),
            "license_notice": license_notice_for_backend(req),
        }

    # Auto-detect path
    if not gpu_info.get("available"):
        reason = str(gpu_info.get("reason") or "no available NVIDIA GPU")
        return {
            "mode": "mock",
            "effective_backend": "mock",
            "badge_zh": "演练模式 Mock（未检测到可用 GPU）",
            "badge_en": "Mock Rehearsal (No NVIDIA GPU detected)",
            "reason": reason,
            "license_notice": None,
        }

    if not worker.get("reachable"):
        detail = str(worker.get("error") or "").strip()
        reason = f"LiveTalking worker unreachable ({detail})" if detail else "LiveTalking worker unreachable"
        return {
            "mode": "mock",
            "effective_backend": "mock",
            "badge_zh": "演练模式 Mock（Worker 未连接）",
            "badge_en": "Mock Rehearsal (Worker unreachable)",
            "reason": reason,
            "license_notice": None,
        }

    detected_model = str(worker.get("model") or "musetalk-1.5").strip() or "musetalk-1.5"
    return {
        "mode": "gpu",
        "effective_backend": detected_model,
        "badge_zh": f"GPU 真口型（{detected_model}）",
        "badge_en": f"GPU Lip-Sync ({detected_model})",
        "reason": "",
        "license_notice": license_notice_for_backend(detected_model),
    }
