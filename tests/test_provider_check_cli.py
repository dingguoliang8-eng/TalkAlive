"""Tests for the dev-only `python -m runtime.providers.check` plugin validator CLI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_cli(*args: str, extra_pythonpath: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    pp_parts = [str(REPO_ROOT)]
    if extra_pythonpath is not None:
        pp_parts.insert(0, str(extra_pythonpath))
    if env.get("PYTHONPATH"):
        pp_parts.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(pp_parts)
    return subprocess.run(
        [sys.executable, "-m", "runtime.providers.check", *args],
        cwd=str(REPO_ROOT),
        env=env,
        text=True,
        capture_output=True,
        timeout=20,
    )


def _write_sample_module(tmp_path: Path, probe_marker: Path | None = None) -> Path:
    marker_repr = repr(str(probe_marker)) if probe_marker is not None else "None"
    mod_path = tmp_path / "sample_providers.py"
    mod_path.write_text(
        f"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from runtime.contracts import LLMEvent
from runtime.providers.base import ConfigField, ProbeResult
from runtime.providers.llm.base import BaseLLMProvider


class GoodLLM(BaseLLMProvider):
    provider_id = "good_llm"
    display_name = "Good LLM"
    protocol = "custom-sse"
    mode = "local"
    config_schema = (
        ConfigField(key="base_url", label="Base URL", field_type="url", default="http://127.0.0.1:8000/v1", required=True),
        ConfigField(key="model", label="Model", field_type="text", default="demo-model"),
        ConfigField(key="api_key", label="API Key", field_type="password", default="", secret=True),
        ConfigField(
            key="tier",
            label="Tier",
            field_type="select",
            default="fast",
            options=({{"value": "fast", "label": "Fast"}}, {{"value": "pro", "label": "Pro"}}),
        ),
    )

    def __init__(self, *, base_url: str = "", model: str = "demo-model", api_key: str = "", tier: str = "fast") -> None:
        self.base_url = base_url
        self.model = model
        self.api_key = api_key
        self.tier = tier

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        deadline: float | None = None,
        *,
        request_id: str | None = None,
    ) -> AsyncIterator[LLMEvent]:
        yield LLMEvent(kind="delta", text="hi")
        yield LLMEvent(kind="completed")

    async def probe(self) -> ProbeResult:
        marker = {marker_repr}
        if marker is not None:
            Path(marker).write_text("probed", encoding="utf-8")
        return ProbeResult(
            ok=True,
            message=f"Connected with {{self.api_key}} Bearer bearer-leak-9999 and sk-live-secret-abcdef12",
            details={{"api_key": self.api_key or "fallback-secret-123", "token": "tok-xyz-7890", "model": self.model}},
        )


class FailingProbeLLM(GoodLLM):
    provider_id = "failing_probe_llm"

    async def probe(self) -> ProbeResult:
        return ProbeResult(ok=False, message="upstream 503 with sk-fail-secret-98765432")


class SlowProbeLLM(GoodLLM):
    provider_id = "slow_probe_llm"

    async def probe(self) -> ProbeResult:
        await asyncio.sleep(5.0)
        return ProbeResult(ok=True, message="late")


class NotAnABC:
    provider_id = "not_abc"
    slot = "llm"
    protocol = "custom"
    mode = "local"


class MissingMetaLLM(GoodLLM):
    provider_id = ""
    protocol = ""
    mode = "galactic"


class BadDescribeLLM(GoodLLM):
    provider_id = "bad_describe"

    @classmethod
    def describe(cls) -> dict[str, Any]:
        return {{"bad": object()}}


class DupSchemaKeyLLM(GoodLLM):
    provider_id = "dup_key"
    config_schema = (
        ConfigField(key="base_url", label="URL 1", field_type="url"),
        ConfigField(key="base_url", label="URL 2", field_type="url"),
    )


class BadSelectOptionsLLM(GoodLLM):
    provider_id = "bad_select"
    config_schema = (
        ConfigField(key="tier", label="Tier", field_type="select", options=()),
    )


class UnmaskedSecretLLM(GoodLLM):
    provider_id = "unmasked_secret"
    config_schema = (
        ConfigField(key="api_key", label="API Key", field_type="text", secret=False),
    )


class BadPasswordFlagLLM(GoodLLM):
    provider_id = "bad_password"
    config_schema = (
        ConfigField(key="custom_pw", label="Pass", field_type="password", secret=False),
    )


class BadSignatureLLM(GoodLLM):
    provider_id = "bad_sig"

    async def stream(self) -> AsyncIterator[LLMEvent]:  # type: ignore[override]
        yield LLMEvent(kind="completed")


class RequiredArgCtorLLM(GoodLLM):
    provider_id = "req_ctor"

    def __init__(self, required_missing: str) -> None:
        self.required_missing = required_missing
""",
        encoding="utf-8",
    )
    return mod_path


def test_cli_all_builtin_providers_pass():
    proc = _run_cli("--all")
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    for slot in ("asr", "llm", "tts", "lipsync", "knowledge", "tools"):
        assert f"{slot}:" in proc.stdout

    proc_json = _run_cli("--all", "--smoke", "--json")
    assert proc_json.returncode == 0, f"stdout={proc_json.stdout}\nstderr={proc_json.stderr}"
    report = json.loads(proc_json.stdout)
    assert report["ok"] is True
    assert report["failed"] == 0
    assert report["total"] >= 16
    assert {item["slot"] for item in report["results"]} == {
        "asr",
        "llm",
        "tts",
        "lipsync",
        "knowledge",
        "tools",
    }
    assert all(item["ok"] is True for item in report["results"])


@pytest.mark.parametrize(
    "target,extra",
    [
        ("llm:openai_compat", ["--smoke", "--json"]),
        ("tts:off", ["--smoke", "--json"]),
        ("asr:off", ["--smoke", "--json"]),
        ("lipsync:mock", ["--smoke", "--json"]),
        ("knowledge:local_docs", ["--smoke", "--json"]),
        ("tools:off", ["--smoke", "--json"]),
    ],
)
def test_cli_single_builtin_slot_provider_id(target: str, extra: list[str]):
    proc = _run_cli(target, *extra)
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    report = json.loads(proc.stdout)
    assert report["ok"] is True
    assert len(report["results"]) == 1
    assert report["results"][0]["target"] == target


def test_cli_custom_valid_provider_with_config_and_config_file(tmp_path: Path):
    _write_sample_module(tmp_path)

    # Inline --config with explicit --slot
    proc = _run_cli(
        "sample_providers:GoodLLM",
        "--slot",
        "llm",
        "--config",
        json.dumps({"base_url": "http://127.0.0.1:8000/v1", "model": "qwen2.5"}),
        "--smoke",
        "--json",
        extra_pythonpath=tmp_path,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    report = json.loads(proc.stdout)
    assert report["ok"] is True
    assert report["results"][0]["slot"] == "llm"
    assert report["results"][0]["provider_id"] == "good_llm"

    # --config-file with auto-inferred slot
    cfg_file = tmp_path / "cfg.json"
    cfg_file.write_text(json.dumps({"base_url": "http://127.0.0.1:9000/v1", "model": "m2"}), encoding="utf-8")
    proc_file = _run_cli(
        "sample_providers:GoodLLM",
        "--config-file",
        str(cfg_file),
        "--json",
        extra_pythonpath=tmp_path,
    )
    assert proc_file.returncode == 0, f"stdout={proc_file.stdout}\nstderr={proc_file.stderr}"
    assert json.loads(proc_file.stdout)["ok"] is True


@pytest.mark.parametrize(
    "cls_name,expected_fragment,extra_args",
    [
        ("NotAnABC", "inheritance", ["--slot", "llm"]),
        ("MissingMetaLLM", "metadata", []),
        ("BadDescribeLLM", "describe", []),
        ("DupSchemaKeyLLM", "duplicate", []),
        ("BadSelectOptionsLLM", "options", []),
        ("UnmaskedSecretLLM", "secret", []),
        ("BadPasswordFlagLLM", "secret", []),
        ("BadSignatureLLM", "signature", []),
        ("RequiredArgCtorLLM", "TypeError", []),
        ("GoodLLM", "TypeError", ["--config", json.dumps({"nonexistent_arg": 123})]),
    ],
)
def test_cli_broken_providers_exit_code_1(
    tmp_path: Path,
    cls_name: str,
    expected_fragment: str,
    extra_args: list[str],
):
    _write_sample_module(tmp_path)
    proc = _run_cli(
        f"sample_providers:{cls_name}",
        *extra_args,
        "--json",
        extra_pythonpath=tmp_path,
    )
    assert proc.returncode == 1, f"expected 1 for {cls_name}, got {proc.returncode}: {proc.stdout}\n{proc.stderr}"
    report = json.loads(proc.stdout)
    assert report["ok"] is False
    assert report["failed"] == 1
    combined = json.dumps(report, ensure_ascii=False).lower()
    assert expected_fragment.lower() in combined, f"Expected {expected_fragment!r} in {combined}"


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["not_a_target"],
        ["--all", "llm:openai_compat"],
        ["no_such_pkg_xyz.mod:Cls"],
        ["llm:no_such_provider_xyz"],
        ["llm:openai_compat", "--config", "{bad-json"],
        ["llm:openai_compat", "--config", "[]"],
        ["llm:openai_compat", "--config", "{}", "--config-file", "/tmp/x.json"],
    ],
)
def test_cli_usage_and_import_errors_exit_code_2(args: list[str]):
    proc = _run_cli(*args)
    assert proc.returncode == 2, f"expected 2 for {args}, got {proc.returncode}: stdout={proc.stdout} stderr={proc.stderr}"


def test_cli_probe_opt_in_failure_timeout_and_secret_redaction(tmp_path: Path):
    marker = tmp_path / "probed.txt"
    _write_sample_module(tmp_path, probe_marker=marker)
    secret_val = "sk-super-secret-value-4242"

    # Default (no --probe): must NOT invoke probe()
    proc_no_probe = _run_cli(
        "sample_providers:GoodLLM",
        "--config",
        json.dumps({"base_url": "http://127.0.0.1:8000/v1", "api_key": secret_val}),
        "--json",
        extra_pythonpath=tmp_path,
    )
    assert proc_no_probe.returncode == 0
    assert not marker.exists()

    # With --probe: invokes probe(), exit 0, and redacts EVERY secret across stdout/stderr
    proc_probe = _run_cli(
        "sample_providers:GoodLLM",
        "--config",
        json.dumps({"base_url": "http://127.0.0.1:8000/v1", "api_key": secret_val}),
        "--probe",
        "--json",
        extra_pythonpath=tmp_path,
    )
    assert proc_probe.returncode == 0, f"stdout={proc_probe.stdout}\nstderr={proc_probe.stderr}"
    assert marker.exists()
    combined = proc_probe.stdout + proc_probe.stderr
    for leaked in (secret_val, "bearer-leak-9999", "sk-live-secret-abcdef12", "tok-xyz-7890", "fallback-secret-123"):
        assert leaked not in combined, f"Secret leaked in output: {leaked!r}\n{combined}"
    report = json.loads(proc_probe.stdout)
    assert report["ok"] is True

    # Failing probe returns exit 1 and still redacts secret-like tokens
    proc_fail = _run_cli(
        "sample_providers:FailingProbeLLM",
        "--probe",
        "--json",
        extra_pythonpath=tmp_path,
    )
    assert proc_fail.returncode == 1
    assert "sk-fail-secret-98765432" not in (proc_fail.stdout + proc_fail.stderr)

    # Probe timeout returns exit 1
    proc_timeout = _run_cli(
        "sample_providers:SlowProbeLLM",
        "--probe",
        "--timeout",
        "0.05",
        "--json",
        extra_pythonpath=tmp_path,
    )
    assert proc_timeout.returncode == 1
    assert "timeout" in proc_timeout.stdout.lower()
