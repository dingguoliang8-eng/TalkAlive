"""Lightweight NVIDIA GPU auto-detection and inference Worker health probe."""

from __future__ import annotations

import platform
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


def detect_local_accelerator(
    *,
    timeout_s: float = 2.0,
    runner: Callable[..., Any] = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
    system_name: str | None = None,
    machine: str | None = None,
    nvidia_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Detect local compute accelerator (NVIDIA CUDA or Apple Silicon MPS), timeout <= 2s."""
    nv = (
        dict(nvidia_info)
        if nvidia_info is not None
        else detect_nvidia_gpu(timeout_s=timeout_s, runner=runner, which=which)
    )
    if nv.get("available"):
        return {**nv, "backend": "cuda"}

    sys_name = system_name if system_name is not None else platform.system()
    arch = machine if machine is not None else platform.machine()
    if sys_name == "Darwin" and arch.lower() in {"arm64", "aarch64"}:
        brand = ""
        sysctl_path = which("sysctl")
        if sysctl_path:
            try:
                proc = runner(
                    [sysctl_path, "-n", "machdep.cpu.brand_string"],
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    check=False,
                )
                if proc.returncode == 0:
                    brand = (proc.stdout or "").strip().splitlines()[0].strip() if (proc.stdout or "").strip() else ""
            except (subprocess.TimeoutExpired, OSError):
                brand = ""
        mem_mb = 0
        if sysctl_path:
            try:
                proc_mem = runner(
                    [sysctl_path, "-n", "hw.memsize"],
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    check=False,
                )
                if proc_mem.returncode == 0 and (proc_mem.stdout or "").strip().isdigit():
                    mem_mb = int(proc_mem.stdout.strip()) // (1024 * 1024)
            except (subprocess.TimeoutExpired, OSError, ValueError):
                mem_mb = 0
        return {
            "available": True,
            "backend": "mps",
            "count": 1,
            "name": brand or "Apple Silicon (MPS)",
            "driver_version": "Metal",
            "memory_total_mb": mem_mb,
            "reason": "",
        }

    rocm_path = which("rocm-smi")
    if rocm_path:
        try:
            proc = runner(
                [rocm_path, "--showproductname"],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
            if proc.returncode == 0:
                card_name = "AMD GPU (ROCm)"
                for line in (proc.stdout or "").splitlines():
                    if "card series" in line.lower() or "product name" in line.lower():
                        parts = line.split(":", 1)
                        if len(parts) == 2 and parts[1].strip():
                            card_name = parts[1].strip()
                            break
                return {
                    "available": True,
                    "backend": "rocm",
                    "count": 1,
                    "name": card_name,
                    "driver_version": "ROCm",
                    "memory_total_mb": 0,
                    "reason": "",
                }
        except (subprocess.TimeoutExpired, OSError):
            pass

    return {
        **nv,
        "backend": "cpu",
        "reason": "no GPU accelerator detected (checked CUDA / MPS / ROCm)",
    }


def probe_worker_health(
    base_url: str,
    *,
    timeout_s: float = 2.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Probe a GPU Worker `/health` endpoint with graceful fallback."""
    clean_url = (base_url or "").strip().rstrip("/")
    if not clean_url:
        return {
            "reachable": False,
            "url": "",
            "status_code": 0,
            "model": "",
            "active_sessions": 0,
            "license_notice": None,
            "error": "GPU Worker URL not configured",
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
            raw_json = resp.json() if resp.content else {}
        except ValueError:
            raw_json = {}
        data = raw_json.get("data") if isinstance(raw_json, dict) and isinstance(raw_json.get("data"), dict) else (raw_json if isinstance(raw_json, dict) else {})
        model = str(data.get("model") or data.get("backend") or "")
        default_avatar = str(data.get("default_avatar") or "")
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
            "default_avatar": default_avatar,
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
            "mode": "gpu" if worker.get("reachable") else "mock",
            "effective_backend": req,
            "badge_zh": f"GPU 真口型（{req}）" if worker.get("reachable") else f"演练模式 Mock（Worker 未连接：{req}）",
            "badge_en": f"GPU Lip-Sync ({req})" if worker.get("reachable") else f"Mock Rehearsal (Worker offline: {req})",
            "reason": "" if worker.get("reachable") else str(worker.get("error") or "worker unreachable"),
            "license_notice": license_notice_for_backend(req),
        }

    # Auto-detect path: if a local MPS or remote GPU worker is already reachable, honor it
    if worker.get("reachable"):
        fallback_model = req if req.lower() != "auto" else "musetalk-1.5"
        detected_model = str(worker.get("model") or fallback_model).strip() or fallback_model
        return {
            "mode": "gpu",
            "effective_backend": detected_model,
            "badge_zh": f"GPU 真口型（{detected_model}）",
            "badge_en": f"GPU Lip-Sync ({detected_model})",
            "reason": "",
            "license_notice": license_notice_for_backend(detected_model),
        }

    if not gpu_info.get("available"):
        reason = str(gpu_info.get("reason") or "no GPU accelerator detected")
        return {
            "mode": "mock",
            "effective_backend": "mock",
            "badge_zh": "演练模式 Mock（未检测到可用 GPU）",
            "badge_en": "Mock Rehearsal (No GPU accelerator detected)",
            "reason": reason,
            "license_notice": None,
        }

    if not worker.get("reachable"):
        detail = str(worker.get("error") or "").strip()
        reason = f"GPU Worker unreachable ({detail})" if detail else "GPU Worker unreachable"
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
