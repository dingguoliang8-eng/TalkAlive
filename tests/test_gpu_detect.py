"""Unit tests for runtime/gpu_detect.py (NVIDIA auto-detect, worker probe, fallback rules)."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import httpx

from runtime.gpu_detect import (
    detect_local_accelerator,
    detect_nvidia_gpu,
    license_notice_for_backend,
    probe_worker_health,
    resolve_effective_lipsync,
)


def test_detect_nvidia_gpu_available() -> None:
    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout="NVIDIA GeForce RTX 4090, 560.35.03, 24564\n",
            stderr="",
        )

    info = detect_nvidia_gpu(runner=fake_run, which=lambda _name: "/usr/bin/nvidia-smi")
    assert info["available"] is True
    assert info["name"] == "NVIDIA GeForce RTX 4090"
    assert info["driver_version"] == "560.35.03"
    assert info["memory_total_mb"] == 24564
    assert info["count"] == 1


def test_detect_nvidia_gpu_missing_or_timeout() -> None:
    missing = detect_nvidia_gpu(which=lambda _name: None)
    assert missing["available"] is False
    assert "nvidia-smi" in missing["reason"].lower()

    def timeout_run(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="nvidia-smi", timeout=2.0)

    timed_out = detect_nvidia_gpu(runner=timeout_run, which=lambda _name: "/usr/bin/nvidia-smi")
    assert timed_out["available"] is False
    assert "timeout" in timed_out["reason"].lower()

    def fail_run(*_args, **_kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="no devices")

    failed = detect_nvidia_gpu(runner=fail_run, which=lambda _name: "/usr/bin/nvidia-smi")
    assert failed["available"] is False


def test_probe_worker_health_and_license_notices() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"ok": True, "model": "wav2lip-256", "sessions": 2})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        res = probe_worker_health("http://127.0.0.1:8010", client=client)
        assert res["reachable"] is True
        assert res["model"] == "wav2lip-256"
        assert res["active_sessions"] == 2
        assert res["license_notice"] is not None
        assert "non-commercial" in res["license_notice"].lower() or "lrs2" in res["license_notice"].lower()

    def dead_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with httpx.Client(transport=httpx.MockTransport(dead_handler)) as client:
        dead = probe_worker_health("http://127.0.0.1:8010", client=client)
        assert dead["reachable"] is False
        assert dead["error"]

    # Wrapped {"code": 0, "msg": "ok", "data": {...}} response from real worker /health
    def wrapped_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "msg": "ok",
                    "data": {
                        "status": "ok",
                        "model": "musetalk",
                        "default_avatar": "boss_idle_r3a",
                        "active_sessions": 3,
                    },
                },
            )
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(wrapped_handler)) as client:
        wrapped = probe_worker_health("http://127.0.0.1:8010", client=client)
        assert wrapped["reachable"] is True
        assert wrapped["model"] == "musetalk"
        assert wrapped["active_sessions"] == 3
        assert wrapped["default_avatar"] == "boss_idle_r3a"

    assert license_notice_for_backend("musetalk-1.5") is None
    assert license_notice_for_backend("mock") is None
    assert license_notice_for_backend("quicktalk") is not None
    assert license_notice_for_backend("wav2lip-384") is not None


def test_resolve_effective_lipsync_priority_and_honest_mock_fallback() -> None:
    gpu_on = {"available": True, "name": "RTX 4090"}
    gpu_off = {"available": False, "name": "", "reason": "nvidia-smi not found"}
    worker_on = {"reachable": True, "model": "musetalk-1.5"}
    worker_off = {"reachable": False, "error": "connection refused"}

    # Explicit mock always stays mock
    r_explicit_mock = resolve_effective_lipsync(
        "mock", explicit_env=True, gpu_info=gpu_on, worker_info=worker_on
    )
    assert r_explicit_mock["effective_backend"] == "mock"
    assert r_explicit_mock["mode"] == "mock"

    # Auto mode without GPU -> honest mock fallback
    r_no_gpu = resolve_effective_lipsync(
        "auto", explicit_env=False, gpu_info=gpu_off, worker_info=worker_off
    )
    assert r_no_gpu["effective_backend"] == "mock"
    assert r_no_gpu["mode"] == "mock"
    assert "mock" in r_no_gpu["badge_zh"].lower() or "演练" in r_no_gpu["badge_zh"]

    # Auto mode with GPU + unreachable worker -> honest mock fallback
    r_no_worker = resolve_effective_lipsync(
        "auto", explicit_env=False, gpu_info=gpu_on, worker_info=worker_off
    )
    assert r_no_worker["effective_backend"] == "mock"
    assert r_no_worker["mode"] == "mock"
    assert "worker" in r_no_worker["reason"].lower()

    # Auto mode with GPU + reachable worker -> GPU live mode
    r_gpu = resolve_effective_lipsync(
        "auto", explicit_env=False, gpu_info=gpu_on, worker_info=worker_on
    )
    assert r_gpu["effective_backend"] == "musetalk-1.5"
    assert r_gpu["mode"] == "gpu"
    assert "GPU" in r_gpu["badge_zh"]

    # Non-mock YAML baseline (e.g. talkalive.gpu.yaml) with no nvidia-smi (Apple MPS / remote worker)
    r_remote_ok = resolve_effective_lipsync(
        "musetalk-1.5", explicit_env=False, gpu_info=gpu_off, worker_info=worker_on
    )
    assert r_remote_ok["mode"] == "gpu"
    assert r_remote_ok["effective_backend"] == "musetalk-1.5"

    # Non-mock YAML baseline with empty model field in /health keeps requested backend
    r_remote_empty_model = resolve_effective_lipsync(
        "wav2lip-384",
        explicit_env=False,
        gpu_info=gpu_off,
        worker_info={"reachable": True, "model": ""},
    )
    assert r_remote_empty_model["mode"] == "gpu"
    assert r_remote_empty_model["effective_backend"] == "wav2lip-384"

    # Non-mock YAML baseline with no nvidia-smi AND offline worker -> honest mock fallback
    r_remote_down = resolve_effective_lipsync(
        "musetalk-1.5", explicit_env=False, gpu_info=gpu_off, worker_info=worker_off
    )
    assert r_remote_down["mode"] == "mock"
    assert r_remote_down["effective_backend"] == "mock"


def test_detect_local_accelerator_cuda_mps_and_cpu() -> None:
    def cuda_run(*_args, **_kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout="NVIDIA GeForce RTX 4090, 560.35.03, 24564\n",
            stderr="",
        )

    cuda = detect_local_accelerator(
        runner=cuda_run, which=lambda _name: "/usr/bin/nvidia-smi", system_name="Linux"
    )
    assert cuda["available"] is True
    assert cuda["backend"] == "cuda"
    assert cuda["name"] == "NVIDIA GeForce RTX 4090"

    def mps_run(cmd, *_args, **_kwargs):
        if "sysctl" in cmd[0]:
            return SimpleNamespace(returncode=0, stdout="Apple M4 Max\n", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    mps = detect_local_accelerator(
        runner=mps_run,
        which=lambda name: "/usr/sbin/sysctl" if name == "sysctl" else None,
        system_name="Darwin",
        machine="arm64",
    )
    assert mps["available"] is True
    assert mps["backend"] == "mps"
    assert "Apple M4 Max" in mps["name"]

    cpu = detect_local_accelerator(
        which=lambda _name: None,
        system_name="Linux",
        machine="x86_64",
    )
    assert cpu["available"] is False
    assert cpu["backend"] == "cpu"
