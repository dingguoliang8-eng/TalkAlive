"""Dev-only CLI validator for TalkAlive provider plugins.

SECURITY: This module performs dynamic ``importlib`` loading for local secondary
development checks only. It MUST NEVER be imported or exposed by any HTTP route.

Exit codes:
  0 - All checks passed
  1 - One or more contract, instantiation, smoke, or probe checks failed
  2 - CLI argument, JSON config, target lookup, or module import error
"""

from __future__ import annotations

import logging

import argparse
import asyncio
import importlib
import importlib.util
import inspect
import json
import re
import sys
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from runtime.config import load_config
from runtime.contracts import AudioChunk
from runtime.providers.asr.base import BaseASRProvider
from runtime.providers.base import BaseProvider, ConfigField, ProbeResult
from runtime.providers.bootstrap import build_registries
from runtime.providers.knowledge.base import BaseKnowledgeProvider
from runtime.providers.lipsync.base import BaseLipSyncProvider
from runtime.providers.llm.base import BaseLLMProvider
from runtime.providers.tools.base import BaseToolProvider
from runtime.providers.tts.base import BaseTTSProvider
from runtime.registry import RuntimeRegistries


logger = logging.getLogger(__name__)
EXIT_OK = 0
EXIT_CHECK_FAILED = 1
EXIT_USAGE_ERROR = 2

VALID_SLOTS: tuple[str, ...] = ("asr", "llm", "tts", "lipsync", "knowledge", "tools")
SLOT_ABCS: dict[str, type[BaseProvider]] = {
    "asr": BaseASRProvider,
    "llm": BaseLLMProvider,
    "tts": BaseTTSProvider,
    "lipsync": BaseLipSyncProvider,
    "knowledge": BaseKnowledgeProvider,
    "tools": BaseToolProvider,
}
VALID_MODES = frozenset({"local", "cloud", "hybrid"})
VALID_FIELD_TYPES = frozenset(
    {"text", "password", "url", "number", "integer", "select", "boolean", "textarea", "csv"}
)
_SECRET_KEY_RE = re.compile(
    r"(?:^|_)(?:api_key|secret|token|password|credential|private_key)$",
    re.IGNORECASE,
)
_SECRET_TEXT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "sk-***"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer ***"),
)


class _CLIUsageError(Exception):
    """Raised for invalid arguments, config JSON, unknown built-in ids, or import failures."""


@dataclass
class CheckItem:
    name: str
    status: str  # "pass" | "fail" | "skip"
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "status": self.status, "message": self.message}


@dataclass
class TargetReport:
    target: str
    slot: str
    provider_id: str
    checks: list[CheckItem] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(item.status != "fail" for item in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "slot": self.slot,
            "provider_id": self.provider_id,
            "ok": self.ok,
            "checks": [item.to_dict() for item in self.checks],
        }


def _is_sensitive_key(key: str, extra_secret_keys: set[str]) -> bool:
    clean = str(key or "").strip()
    if not clean:
        return False
    if clean in extra_secret_keys or clean.lower() in {k.lower() for k in extra_secret_keys}:
        return True
    return bool(_SECRET_KEY_RE.search(clean))


def _collect_secret_values(
    config: dict[str, Any] | None,
    inst: Any | None,
    extra_secret_keys: set[str],
) -> tuple[str, ...]:
    values: set[str] = set()
    if isinstance(config, dict):
        for k, v in config.items():
            if _is_sensitive_key(str(k), extra_secret_keys) and isinstance(v, str) and len(v.strip()) >= 4:
                values.add(v.strip())
    if inst is not None:
        for key in set(extra_secret_keys) | {"api_key", "secret", "token", "password", "private_key"}:
            val = getattr(inst, key, None)
            if isinstance(val, str) and len(val.strip()) >= 4:
                values.add(val.strip())
    return tuple(sorted(values, key=len, reverse=True))


def _redact_value(value: Any, *, secret_keys: set[str], secret_values: tuple[str, ...]) -> Any:
    if isinstance(value, str):
        out = value
        for secret in secret_values:
            out = out.replace(secret, "***")
        for pat, repl in _SECRET_TEXT_PATTERNS:
            out = pat.sub(repl, out)
        return out
    if isinstance(value, dict):
        redacted: dict[Any, Any] = {}
        for k, v in value.items():
            if _is_sensitive_key(str(k), secret_keys) and v not in (None, "", [], {}):
                redacted[k] = "***"
            else:
                redacted[k] = _redact_value(v, secret_keys=secret_keys, secret_values=secret_values)
        return redacted
    if isinstance(value, list):
        return [_redact_value(item, secret_keys=secret_keys, secret_values=secret_values) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item, secret_keys=secret_keys, secret_values=secret_values) for item in value)
    return value


def _check_inheritance(cls: Any, expected_slot: str) -> tuple[CheckItem, str]:
    if not inspect.isclass(cls):
        return CheckItem("inheritance", "fail", f"Target is not a class: {type(cls).__name__}"), expected_slot

    raw_slot = str(getattr(cls, "slot", "") or "").strip().lower()
    slot = expected_slot or raw_slot
    if not slot:
        return (
            CheckItem(
                "inheritance",
                "fail",
                "Unable to determine slot; declare class attribute `slot` or pass --slot",
            ),
            "",
        )
    if slot not in SLOT_ABCS:
        return (
            CheckItem("inheritance", "fail", f"Invalid slot {slot!r}; expected one of {list(VALID_SLOTS)}"),
            slot,
        )
    if not issubclass(cls, BaseProvider):
        return CheckItem("inheritance", "fail", f"{cls.__name__} must subclass BaseProvider"), slot
    slot_abc = SLOT_ABCS[slot]
    if not issubclass(cls, slot_abc):
        return (
            CheckItem("inheritance", "fail", f"{cls.__name__} must subclass {slot_abc.__name__} for slot '{slot}'"),
            slot,
        )
    if raw_slot and raw_slot != slot:
        return (
            CheckItem("inheritance", "fail", f"Class slot {raw_slot!r} does not match expected slot {slot!r}"),
            slot,
        )
    if inspect.isabstract(cls):
        missing = sorted(getattr(cls, "__abstractmethods__", ()))
        return (
            CheckItem("inheritance", "fail", f"Abstract methods not implemented: {', '.join(missing)}"),
            slot,
        )
    return CheckItem("inheritance", "pass", f"Subclass of {slot_abc.__name__} and BaseProvider"), slot


def _check_metadata(cls: Any, slot: str) -> tuple[CheckItem, str]:
    provider_id = getattr(cls, "provider_id", None)
    protocol = getattr(cls, "protocol", None)
    mode = getattr(cls, "mode", None)
    issues: list[str] = []

    if not slot or slot not in VALID_SLOTS:
        issues.append(f"invalid metadata slot={slot!r}")
    if not isinstance(provider_id, str) or not provider_id.strip():
        issues.append("missing non-empty metadata provider_id")
    if not isinstance(protocol, str) or not protocol.strip():
        issues.append("missing non-empty metadata protocol")
    if mode not in VALID_MODES:
        issues.append(f"invalid metadata mode={mode!r} (expected one of {sorted(VALID_MODES)})")

    describe = getattr(cls, "describe", None)
    if not callable(describe):
        issues.append("describe() is not callable")
    else:
        try:
            meta = describe()
            if not isinstance(meta, dict):
                issues.append(f"describe() must return dict, got {type(meta).__name__}")
            else:
                json.dumps(meta, ensure_ascii=False)
        except Exception as exc:
            issues.append(f"describe() is not JSON-serializable: {type(exc).__name__}: {exc}")

    pid_str = provider_id.strip() if isinstance(provider_id, str) else ""
    if issues:
        return CheckItem("metadata", "fail", "; ".join(issues)), pid_str
    return CheckItem("metadata", "pass", f"{slot}:{pid_str} ({protocol}, mode={mode})"), pid_str


def _check_config_schema(cls: Any) -> tuple[CheckItem, set[str]]:
    schema = getattr(cls, "config_schema", ())
    secret_keys: set[str] = set()
    if isinstance(schema, (str, bytes)) or not isinstance(schema, Iterable):
        return CheckItem("config_schema", "fail", "config_schema must be a tuple/list of ConfigField"), secret_keys

    seen_keys: set[str] = set()
    issues: list[str] = []
    fields = list(schema)
    for idx, field_obj in enumerate(fields):
        if not isinstance(field_obj, ConfigField):
            issues.append(f"entry[{idx}] is {type(field_obj).__name__}, expected ConfigField")
            continue
        key = field_obj.key
        if not isinstance(key, str) or not key.strip():
            issues.append(f"entry[{idx}] has empty key")
            continue
        clean_key = key.strip()
        if clean_key in seen_keys:
            issues.append(f"duplicate ConfigField key {clean_key!r}")
        seen_keys.add(clean_key)

        if field_obj.field_type not in VALID_FIELD_TYPES:
            issues.append(f"field {clean_key!r} has invalid field_type {field_obj.field_type!r}")
        if field_obj.field_type == "select":
            if not field_obj.options:
                issues.append(f"select field {clean_key!r} must define non-empty options")
            else:
                for opt_idx, opt in enumerate(field_obj.options):
                    if not isinstance(opt, dict) or not str(opt.get("value", "")).strip():
                        issues.append(
                            f"select field {clean_key!r} options[{opt_idx}] must be a dict with non-empty 'value'"
                        )
        if field_obj.secret:
            secret_keys.add(clean_key)
        elif field_obj.field_type == "password" or _SECRET_KEY_RE.search(clean_key):
            secret_keys.add(clean_key)
            issues.append(f"sensitive field {clean_key!r} must set secret=True")

    if issues:
        return CheckItem("config_schema", "fail", "; ".join(issues)), secret_keys
    return CheckItem("config_schema", "pass", f"{len(fields)} ConfigField entries valid"), secret_keys


def _signature_spec(slot: str) -> list[tuple[str, tuple[Any, ...], dict[str, Any], bool]]:
    if slot == "asr":
        return [("transcribe", (None,), {}, False)]
    if slot == "llm":
        return [
            ("stream", ([],), {"tools": None, "deadline": None, "request_id": "check-turn"}, False),
            ("interrupt", ("check-turn",), {}, True),
        ]
    if slot == "tts":
        return [("synthesize", ("hello", ""), {}, False)]
    if slot == "lipsync":
        return [("open_session", ("idle",), {}, True)]
    if slot == "knowledge":
        return [
            ("retrieve", ("hello",), {"top_k": 3}, False),
            ("aretrieve", ("hello",), {"top_k": 3}, True),
        ]
    if slot == "tools":
        return [
            ("schemas", (), {}, False),
            ("execute", ("noop", {}), {}, True),
        ]
    return []


def _check_signatures(cls: Any, slot: str) -> CheckItem:
    if slot not in VALID_SLOTS:
        return CheckItem("signature", "fail", f"Cannot check method signatures for invalid slot {slot!r}")
    issues: list[str] = []
    dummy = object()
    for method_name, pos_args, kw_args, must_be_coro in _signature_spec(slot):
        method = getattr(cls, method_name, None)
        if not callable(method):
            issues.append(f"missing callable method '{method_name}'")
            continue
        if must_be_coro and not inspect.iscoroutinefunction(method):
            issues.append(f"method '{method_name}' must be async def")
        try:
            sig = inspect.signature(method)
            sig.bind(dummy, *pos_args, **kw_args)
        except (TypeError, ValueError) as exc:
            issues.append(f"incompatible signature for '{method_name}': {exc}")
    if issues:
        return CheckItem("signature", "fail", "; ".join(issues))
    checked = ", ".join(name for name, *_ in _signature_spec(slot))
    return CheckItem("signature", "pass", f"Verified signatures: {checked}")


def _build_default_init_kwargs(cls: Any) -> dict[str, Any]:
    """Fill only required __init__ params without Python defaults from matching ConfigField defaults."""
    sig = inspect.signature(cls.__init__)
    defaults: dict[str, Any] = {}
    for field_obj in getattr(cls, "config_schema", ()):
        if isinstance(field_obj, ConfigField) and field_obj.default not in (None, ""):
            defaults[field_obj.key] = field_obj.default
    kwargs: dict[str, Any] = {}
    for param_name, param in sig.parameters.items():
        if param_name == "self":
            continue
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        if param.default is inspect.Parameter.empty and param_name in defaults:
            kwargs[param_name] = defaults[param_name]
    return kwargs


async def _empty_audio_stream() -> AsyncIterator[AudioChunk]:
    if False:  # pragma: no cover
        yield AudioChunk(data=b"")


async def _run_smoke(inst: BaseProvider, slot: str, provider_id: str) -> CheckItem:
    try:
        if slot == "llm":
            res = await inst.interrupt("check-turn")  # type: ignore[attr-defined]
            if not isinstance(res, int) or isinstance(res, bool):
                return CheckItem("smoke", "fail", f"interrupt() must return int, got {type(res).__name__}")
            return CheckItem("smoke", "pass", f"interrupt('check-turn') -> {res}")
        if slot == "tts" and provider_id == "off":
            async for _ in inst.synthesize("ping", ""):  # type: ignore[attr-defined]
                pass
            return CheckItem("smoke", "pass", "off TTS synthesize('ping') drained cleanly")
        if slot == "asr" and provider_id == "off":
            async for _ in inst.transcribe(_empty_audio_stream()):  # type: ignore[attr-defined]
                pass
            return CheckItem("smoke", "pass", "off ASR transcribe(empty) drained cleanly")
        if slot == "lipsync" and provider_id == "mock":
            sess = await inst.open_session("idle")  # type: ignore[attr-defined]
            try:
                await sess.set_avatar("idle", immediate=True)
                await sess.cancel()
            finally:
                await sess.close()
            return CheckItem("smoke", "pass", "mock LipSync open/set_avatar/cancel/close ok")
        if slot == "knowledge" and provider_id in {"off", "local_docs"}:
            hits = inst.retrieve("TalkAlive", top_k=1)  # type: ignore[attr-defined]
            if not isinstance(hits, list):
                return CheckItem("smoke", "fail", f"retrieve() must return list, got {type(hits).__name__}")
            return CheckItem("smoke", "pass", f"retrieve('TalkAlive', top_k=1) -> {len(hits)} hit(s)")
        if slot == "tools":
            schemas = inst.schemas()  # type: ignore[attr-defined]
            if not isinstance(schemas, list):
                return CheckItem("smoke", "fail", f"schemas() must return list, got {type(schemas).__name__}")
            if provider_id == "off":
                res = await inst.execute("noop", {})  # type: ignore[attr-defined]
                if getattr(res, "ok", None) is not False:
                    return CheckItem("smoke", "fail", "off Tools execute('noop') expected ok=False")
                return CheckItem("smoke", "pass", "off Tools schemas()=[] and execute('noop') ok=False")
            return CheckItem("smoke", "pass", f"schemas() -> {len(schemas)} tool(s)")
        return CheckItem(
            "smoke",
            "skip",
            "Skipped offline smoke for network provider (use --probe for live check)",
        )
    except Exception as exc:
        return CheckItem("smoke", "fail", f"{type(exc).__name__}: {exc}")


async def _run_probe(
    inst: BaseProvider,
    timeout_s: float,
    *,
    secret_keys: set[str],
    secret_values: tuple[str, ...],
) -> CheckItem:
    try:
        res = await asyncio.wait_for(inst.probe(), timeout=timeout_s)
    except TimeoutError:
        return CheckItem("probe", "fail", f"probe() timeout after {timeout_s:g}s")
    except Exception as exc:
        return CheckItem("probe", "fail", f"{type(exc).__name__}: {exc}")
    if not isinstance(res, ProbeResult):
        return CheckItem("probe", "fail", f"probe() must return ProbeResult, got {type(res).__name__}")
    redacted_msg = _redact_value(res.message, secret_keys=secret_keys, secret_values=secret_values)
    redacted_details = _redact_value(res.details, secret_keys=secret_keys, secret_values=secret_values)
    detail_suffix = (
        f" | details={json.dumps(redacted_details, ensure_ascii=False, default=str)}"
        if redacted_details
        else ""
    )
    msg = f"{redacted_msg}{detail_suffix}".strip() or ("ok" if res.ok else "probe failed")
    return CheckItem("probe", "pass" if res.ok else "fail", msg)


async def _validate_target(
    *,
    target: str,
    cls: Any,
    expected_slot: str,
    factory: Any | None,
    explicit_config: dict[str, Any] | None,
    smoke: bool,
    probe: bool,
    timeout_s: float,
) -> TargetReport:
    inherit_item, slot = _check_inheritance(cls, expected_slot)
    meta_item, provider_id = _check_metadata(cls, slot)
    schema_item, secret_keys = _check_config_schema(cls)
    sig_item = _check_signatures(cls, slot)

    report = TargetReport(
        target=target,
        slot=slot,
        provider_id=provider_id,
        checks=[inherit_item, meta_item, schema_item, sig_item],
    )

    inst: Any | None = None
    secret_values = _collect_secret_values(explicit_config, None, secret_keys)
    can_instantiate = inspect.isclass(cls) and not inspect.isabstract(cls)
    if can_instantiate:
        try:
            if factory is not None and explicit_config is None:
                inst = factory()
            elif explicit_config is not None:
                inst = cls(**explicit_config)
            else:
                init_kwargs = _build_default_init_kwargs(cls)
                inst = cls(**init_kwargs)
            secret_values = _collect_secret_values(explicit_config, inst, secret_keys)
            if slot in SLOT_ABCS and (not isinstance(inst, BaseProvider) or not isinstance(inst, SLOT_ABCS[slot])):
                report.checks.append(
                    CheckItem(
                        "instantiate",
                        "fail",
                        f"Instance type {type(inst).__name__} is not a {SLOT_ABCS[slot].__name__}",
                    )
                )
            else:
                report.checks.append(CheckItem("instantiate", "pass", f"Created {type(inst).__name__}"))
        except Exception as exc:
            report.checks.append(CheckItem("instantiate", "fail", f"{type(exc).__name__}: {exc}"))
    else:
        report.checks.append(CheckItem("instantiate", "fail", "Skipped instantiation due to invalid class"))

    try:
        if inst is not None and inherit_item.status == "pass" and sig_item.status == "pass":
            if smoke:
                report.checks.append(await _run_smoke(inst, slot, provider_id))
            if probe:
                report.checks.append(
                    await _run_probe(
                        inst,
                        timeout_s,
                        secret_keys=secret_keys,
                        secret_values=secret_values,
                    )
                )
    finally:
        if inst is not None:
            aclose = getattr(inst, "aclose", None)
            if callable(aclose):
                try:
                    maybe_coro = aclose()
                    if inspect.isawaitable(maybe_coro):
                        await maybe_coro
                except Exception as exc:
                    logger.debug("Ignored error during cleanup/optional op: %s", exc)

    # Redact any secret keys/values across all check messages before emitting anything.
    for item in report.checks:
        item.message = _redact_value(item.message, secret_keys=secret_keys, secret_values=secret_values)
    return report


def _load_config_arg(config_json: str | None, config_file: str | None) -> dict[str, Any] | None:
    if config_json is not None and config_file is not None:
        raise _CLIUsageError("Pass at most one of --config or --config-file")
    if config_json is not None:
        try:
            parsed = json.loads(config_json)
        except json.JSONDecodeError as exc:
            raise _CLIUsageError(f"Invalid --config JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise _CLIUsageError("--config JSON must decode to an object")
        return parsed
    if config_file is not None:
        path = Path(config_file)
        try:
            raw = path.read_text(encoding="utf-8")
            parsed = json.loads(raw)
        except (OSError, json.JSONDecodeError) as exc:
            raise _CLIUsageError(f"Failed to read --config-file {config_file!r}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise _CLIUsageError("--config-file JSON must decode to an object")
        return parsed
    return None


def _resolve_targets(
    args: argparse.Namespace,
    regs: RuntimeRegistries,
) -> list[tuple[str, Any, str, Any | None]]:
    if args.all and args.target:
        raise _CLIUsageError("Cannot combine --all with a positional target")
    if not args.all and not args.target:
        raise _CLIUsageError("Specify a target (module:Class or slot:provider_id) or pass --all")
    if args.slot and args.slot not in VALID_SLOTS:
        raise _CLIUsageError(f"Invalid --slot {args.slot!r}; expected one of {list(VALID_SLOTS)}")
    if args.timeout <= 0:
        raise _CLIUsageError("--timeout must be > 0")

    if args.all:
        targets: list[tuple[str, Any, str, Any | None]] = []
        for slot in VALID_SLOTS:
            reg = getattr(regs, slot)
            for pid in reg.names():
                cls = reg.get_provider_cls(pid)
                targets.append((f"{slot}:{pid}", cls, slot, lambda r=reg, p=pid: r.create(p)))
        return targets

    raw_target = str(args.target).strip()
    if ":" not in raw_target:
        raise _CLIUsageError(
            f"Invalid target {raw_target!r}; expected 'module.path:ClassName' or 'slot:provider_id'"
        )
    left, right = raw_target.split(":", 1)
    left = left.strip()
    right = right.strip()
    if not left or not right:
        raise _CLIUsageError(
            f"Invalid target {raw_target!r}; expected 'module.path:ClassName' or 'slot:provider_id'"
        )

    if left in VALID_SLOTS:
        reg = getattr(regs, left)
        if right in reg.names():
            cls = reg.get_provider_cls(right)
            return [(f"{left}:{right}", cls, args.slot or left, lambda r=reg, p=right: r.create(p))]
        if importlib.util.find_spec(left) is None:
            raise _CLIUsageError(f"Unknown built-in provider {right!r} for slot {left!r}")

    try:
        mod = importlib.import_module(left)
    except Exception as exc:
        raise _CLIUsageError(f"Failed to import module {left!r}: {type(exc).__name__}: {exc}") from exc
    if not hasattr(mod, right):
        raise _CLIUsageError(f"Module {left!r} has no attribute {right!r}")
    cls = getattr(mod, right)
    return [(raw_target, cls, args.slot or "", None)]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m runtime.providers.check",
        description="Dev-only CLI validator for TalkAlive provider plugins (zero-network by default).",
    )
    parser.add_argument(
        "target",
        nargs="?",
        help="Target plugin: 'my_pkg.my_mod:MyLLM' or built-in 'slot:provider_id' (e.g. llm:openai_compat).",
    )
    parser.add_argument("--all", action="store_true", help="Validate all built-in providers across all 6 slots.")
    parser.add_argument("--slot", choices=VALID_SLOTS, default=None, help="Explicit slot override for custom classes.")
    parser.add_argument("--config", default=None, help="Inline JSON object passed to provider constructor.")
    parser.add_argument("--config-file", default=None, help="Path to JSON file containing constructor kwargs.")
    parser.add_argument("--smoke", action="store_true", help="Run offline lightweight contract smoke checks.")
    parser.add_argument("--probe", action="store_true", help="Allow live network call to provider.probe().")
    parser.add_argument("--timeout", type=float, default=10.0, help="Timeout in seconds for --probe (default: 10).")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON report.")
    return parser


def _render_text(reports: list[TargetReport]) -> str:
    lines: list[str] = []
    for rep in reports:
        status = "PASS" if rep.ok else "FAIL"
        lines.append(f"[{status}] {rep.target} (slot={rep.slot or '?'}, id={rep.provider_id or '?'})")
        for item in rep.checks:
            tag = {"pass": "OK", "fail": "FAIL", "skip": "SKIP"}[item.status]
            lines.append(f"  - [{tag}] {item.name}: {item.message}")
    passed = sum(1 for r in reports if r.ok)
    failed = len(reports) - passed
    lines.append(f"Summary: {passed}/{len(reports)} passed, {failed} failed")
    return "\n".join(lines)


async def _run_async(args: argparse.Namespace) -> tuple[int, list[TargetReport]]:
    explicit_config = _load_config_arg(args.config, args.config_file)
    regs = build_registries(load_config())
    targets = _resolve_targets(args, regs)
    reports: list[TargetReport] = []
    for target, cls, expected_slot, factory in targets:
        rep = await _validate_target(
            target=target,
            cls=cls,
            expected_slot=expected_slot,
            factory=factory,
            explicit_config=explicit_config,
            smoke=args.smoke,
            probe=args.probe,
            timeout_s=args.timeout,
        )
        reports.append(rep)
    exit_code = EXIT_OK if all(r.ok for r in reports) else EXIT_CHECK_FAILED
    return exit_code, reports


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE_ERROR

    try:
        exit_code, reports = asyncio.run(_run_async(args))
    except _CLIUsageError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return EXIT_USAGE_ERROR

    if args.json:
        payload = {
            "ok": exit_code == EXIT_OK,
            "total": len(reports),
            "passed": sum(1 for r in reports if r.ok),
            "failed": sum(1 for r in reports if not r.ok),
            "results": [r.to_dict() for r in reports],
        }
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(_render_text(reports) + "\n")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
