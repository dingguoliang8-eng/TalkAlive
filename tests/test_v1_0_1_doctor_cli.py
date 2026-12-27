"""TDD tests for TalkAlive v1.0.1 `talkalive doctor` CLI."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import httpx
import pytest

from runtime.db.store import StudioStore

REPO_ROOT = Path(__file__).resolve().parent.parent


def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in (
        "TALKALIVE_CONFIG",
        "TALKALIVE_START_MODE",
        "TALKALIVE_HOST",
        "TALKALIVE_PORT",
        "TALKALIVE_ADMIN_TOKEN",
        "TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC",
        "TALKALIVE_DB_PATH",
        "TALKALIVE_TURN_URLS",
        "TALKALIVE_TURN_USERNAME",
        "TALKALIVE_TURN_CREDENTIAL",
        "TALKALIVE_ICE_SERVERS_JSON",
        "TALKALIVE_WORKER_TOKEN",
        "OPENAI_API_KEY",
        "LIPSYNC_BACKEND",
        "LIVETALKING_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "doctor_test.db"))


def test_pyproject_registers_talkalive_console_script() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = pyproject.get("project", {}).get("scripts", {})
    assert scripts.get("talkalive") == "runtime.cli:main"


def test_doctor_cli_invalid_args_return_exit_code_2() -> None:
    from runtime.cli import main

    assert main([]) == 2
    assert main(["unknown-cmd"]) == 2
    assert main(["doctor", "--timeout", "0"]) == 2
    assert main(["doctor", "--timeout", "-3"]) == 2
    assert main(["doctor", "--bogus-flag"]) == 2


def test_doctor_offline_json_passes_and_skips_network_without_mutating_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from runtime.cli import main

    _clean_env(monkeypatch, tmp_path)
    db_file = tmp_path / "doctor_test.db"

    rc = main(["doctor", "--offline", "--json", "--config", str(REPO_ROOT / "config" / "talkalive.example.yaml")])
    assert rc == 0
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["ok"] is True
    assert payload["offline"] is True
    checks = {c["id"]: c for c in payload["checks"]}

    for required_id in (
        "python_version",
        "config_and_listen_guard",
        "sqlite_integrity_and_migrations",
        "providers_offline_contract",
        "accelerator_and_ffmpeg",
        "avatar_manifests",
        "public_turn_readiness",
    ):
        assert required_id in checks, f"Missing offline check {required_id}"
        assert checks[required_id]["status"] in {"pass", "warn"}, checks[required_id]

    assert checks["worker_health_and_avatars"]["status"] == "skip"
    assert checks["ice_stun_turn_connectivity"]["status"] == "skip"
    assert not db_file.exists(), "doctor --offline must not create or mutate an uninitialized DB"


def test_doctor_blocking_failures_return_exit_code_1(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from runtime.cli import main

    _clean_env(monkeypatch, tmp_path)

    # 1. Public non-loopback host without TALKALIVE_ADMIN_TOKEN -> blocking fail (rc=1)
    monkeypatch.setenv("TALKALIVE_HOST", "0.0.0.0")
    rc1 = main(["doctor", "--offline", "--json", "--config", str(REPO_ROOT / "config" / "talkalive.example.yaml")])
    assert rc1 == 1
    p1 = json.loads(capsys.readouterr().out)
    checks1 = {c["id"]: c for c in p1["checks"]}
    assert checks1["config_and_listen_guard"]["status"] == "fail"

    # 2. Missing explicit --config file -> blocking fail (rc=1)
    monkeypatch.delenv("TALKALIVE_HOST", raising=False)
    rc2 = main(["doctor", "--offline", "--json", "--config", str(tmp_path / "nonexistent.yaml")])
    assert rc2 == 1
    p2 = json.loads(capsys.readouterr().out)
    checks2 = {c["id"]: c for c in p2["checks"]}
    assert checks2["config_and_listen_guard"]["status"] == "fail"

    # 3. Tampered migration checksum in existing SQLite DB -> blocking fail (rc=1)
    db_path = tmp_path / "tampered.db"
    store = StudioStore(db_path)
    store.initialize()
    store.close()
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE schema_migrations SET sha256 = '0000badchecksum' WHERE version = 1")
    conn.commit()
    conn.close()

    monkeypatch.setenv("TALKALIVE_DB_PATH", str(db_path))
    rc3 = main(["doctor", "--offline", "--json", "--config", str(REPO_ROOT / "config" / "talkalive.example.yaml")])
    assert rc3 == 1
    p3 = json.loads(capsys.readouterr().out)
    checks3 = {c["id"]: c for c in p3["checks"]}
    assert checks3["sqlite_integrity_and_migrations"]["status"] == "fail"


def test_doctor_public_turn_warning_and_zero_secret_redaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from runtime.cli import main

    _clean_env(monkeypatch, tmp_path)
    admin_secret = "admin-tok-never-print-987654"
    openai_secret = "sk-never-print-abcdef123456"
    turn_secret = "turn-cred-never-print-445566"

    monkeypatch.setenv("TALKALIVE_HOST", "0.0.0.0")
    monkeypatch.setenv("TALKALIVE_ADMIN_TOKEN", admin_secret)
    monkeypatch.setenv("OPENAI_API_KEY", openai_secret)

    # Public host without TURN -> warn (non-blocking, rc=0)
    rc_warn = main(["doctor", "--offline", "--json", "--config", str(REPO_ROOT / "config" / "talkalive.example.yaml")])
    out_warn = capsys.readouterr()
    assert rc_warn == 0
    payload_warn = json.loads(out_warn.out)
    checks_warn = {c["id"]: c for c in payload_warn["checks"]}
    assert checks_warn["public_turn_readiness"]["status"] == "warn"
    for secret in (admin_secret, openai_secret):
        assert secret not in out_warn.out
        assert secret not in out_warn.err

    # Add TURN credentials -> pass AND zero secret leakage in both JSON and text output
    monkeypatch.setenv("TALKALIVE_TURN_URLS", "turns:turn.example.com:443?transport=tcp")
    monkeypatch.setenv("TALKALIVE_TURN_USERNAME", "ta-turn-user")
    monkeypatch.setenv("TALKALIVE_TURN_CREDENTIAL", turn_secret)

    rc_json = main(["doctor", "--offline", "--json", "--config", str(REPO_ROOT / "config" / "talkalive.example.yaml")])
    out_json = capsys.readouterr()
    assert rc_json == 0
    payload_ok = json.loads(out_json.out)
    checks_ok = {c["id"]: c for c in payload_ok["checks"]}
    assert checks_ok["public_turn_readiness"]["status"] == "pass"
    for secret in (admin_secret, openai_secret, turn_secret):
        assert secret not in out_json.out
        assert secret not in out_json.err

    rc_txt = main(["doctor", "--offline", "--config", str(REPO_ROOT / "config" / "talkalive.example.yaml")])
    out_txt = capsys.readouterr()
    assert rc_txt == 0
    for secret in (admin_secret, openai_secret, turn_secret):
        assert secret not in out_txt.out
        assert secret not in out_txt.err


def test_doctor_online_worker_and_ice_probes_pass_and_fail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import runtime.cli as cli_mod

    _clean_env(monkeypatch, tmp_path)
    monkeypatch.setenv("LIPSYNC_BACKEND", "musetalk-1.5")
    monkeypatch.setenv("LIVETALKING_URL", "http://127.0.0.1:8010")
    monkeypatch.setenv("TALKALIVE_TURN_URLS", "turns:turn.example.com:443?transport=tcp")
    monkeypatch.setenv("TALKALIVE_TURN_USERNAME", "u")
    monkeypatch.setenv("TALKALIVE_TURN_CREDENTIAL", "p-secret-online")

    # 1. Reachable worker + reachable STUN/TURN -> rc=0
    def _ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"code": 0, "data": {"model": "musetalk", "sessions": 0}})
        if request.url.path == "/api/avatars":
            return httpx.Response(200, json={"code": 0, "data": {"avatars": [{"avatar_id": "demo_idle"}]}})
        return httpx.Response(404)

    ok_client = httpx.Client(transport=httpx.MockTransport(_ok_handler))
    try:
        report_ok = cli_mod.run_doctor(
            config_path=REPO_ROOT / "config" / "talkalive.example.yaml",
            offline=False,
            timeout_s=2.0,
            http_client=ok_client,
            ice_prober=lambda urls, timeout_s: [
                {"url": u, "kind": "turn" if u.startswith(("turn:", "turns:")) else "stun", "reachable": True, "latency_ms": 12.0, "error": ""}
                for u in urls
            ],
        )
    finally:
        ok_client.close()

    assert report_ok["ok"] is True
    assert report_ok["exit_code"] == 0
    c_ok = {c["id"]: c for c in report_ok["checks"]}
    assert c_ok["worker_health_and_avatars"]["status"] == "pass"
    assert c_ok["ice_stun_turn_connectivity"]["status"] == "pass"
    assert "p-secret-online" not in json.dumps(report_ok)

    # 2. Unreachable worker + unreachable TURN -> blocking failures (exit_code=1)
    def _fail_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    fail_client = httpx.Client(transport=httpx.MockTransport(_fail_handler))
    try:
        report_fail = cli_mod.run_doctor(
            config_path=REPO_ROOT / "config" / "talkalive.example.yaml",
            offline=False,
            timeout_s=2.0,
            http_client=fail_client,
            ice_prober=lambda urls, timeout_s: [
                {"url": u, "kind": "turn" if u.startswith(("turn:", "turns:")) else "stun", "reachable": False, "latency_ms": None, "error": "timeout"}
                for u in urls
            ],
        )
    finally:
        fail_client.close()

    assert report_fail["ok"] is False
    assert report_fail["exit_code"] == 1
    c_fail = {c["id"]: c for c in report_fail["checks"]}
    assert c_fail["worker_health_and_avatars"]["status"] == "fail"
    assert c_fail["ice_stun_turn_connectivity"]["status"] == "fail"


def test_python_m_runtime_cli_doctor_subprocess(tmp_path: Path) -> None:
    env = {
        **{k: v for k, v in __import__("os").environ.items() if not k.startswith("TALKALIVE_")},
        "PYTHONPATH": str(REPO_ROOT),
        "TALKALIVE_DB_PATH": str(tmp_path / "sub_doc.db"),
    }
    proc = subprocess.run(
        [sys.executable, "-m", "runtime.cli", "doctor", "--offline", "--json"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["ok"] is True
    assert data["offline"] is True
