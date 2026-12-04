from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path
from typing import Any

from .errors import InputError, RuntimeFailure
from .spec import STATE_ORDER

_PREFIX_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_PLACEHOLDER_RE = re.compile(r"\{(input|output|state|anchor)\}")


def _validate_prefix(prefix: str | None) -> str | None:
    if prefix is None:
        return None
    if not _PREFIX_RE.fullmatch(prefix):
        raise InputError(f"invalid --prefix {prefix!r}: only [A-Za-z0-9_-]+ is allowed")
    return prefix


def _find_input_clip(input_dir: Path, state: str, prefix: str | None = None) -> Path | None:
    candidates: list[Path] = []
    if prefix:
        candidates.append(input_dir / f"{prefix}_{state}.mp4")
    candidates.extend([input_dir / f"{state}.mp4", input_dir / f"{state}.MP4"])
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def render_restyle_command(
    cmd_template: str,
    *,
    input_path: Path,
    output_path: Path,
    state: str,
    anchor_path: Path | None = None,
) -> str:
    """Format a neutral external restyle shell template with safe POSIX quoting.

    Replaces only `{input}`, `{output}`, `{state}`, and `{anchor}` so shell syntax
    like `awk '{print $1}'` or `${VAR}` never raises KeyError.
    """
    if not cmd_template or not cmd_template.strip():
        raise InputError("--cmd template must not be empty")
    if "{input}" not in cmd_template or "{output}" not in cmd_template:
        raise InputError("--cmd template must contain both {input} and {output} placeholders")
    if "{anchor}" in cmd_template and anchor_path is None:
        raise InputError("--cmd template references {anchor} but --anchor was not provided")
    replacements = {
        "input": shlex.quote(str(input_path)),
        "output": shlex.quote(str(output_path)),
        "state": shlex.quote(state),
        "anchor": shlex.quote(str(anchor_path)) if anchor_path is not None else "",
    }
    return _PLACEHOLDER_RE.sub(lambda match: replacements[match.group(1)], cmd_template)


def run_restyle_command(
    input_dir: str | Path,
    output_dir: str | Path,
    cmd_template: str,
    *,
    anchor_path: str | Path | None = None,
    prefix: str | None = None,
    states: list[str] | None = None,
    force: bool = False,
    dry_run: bool = False,
    timeout_seconds: int = 600,
) -> dict[str, Any]:
    """Run a user-supplied external V2V/restyle command over state clips.

    Keeps avatar-pack provider-agnostic: no third-party SDKs, accounts, or
    hardcoded vendor CLIs are bundled. Any local script or CLI that accepts
    `{input}` and produces `{output}` can be plugged in via `--cmd`.
    """
    in_dir = Path(input_dir).expanduser().resolve()
    out_dir = Path(output_dir).expanduser().resolve()
    if not in_dir.is_dir():
        raise InputError(f"input_dir does not exist: {in_dir}")
    prefix = _validate_prefix(prefix)
    anchor = Path(anchor_path).expanduser().resolve() if anchor_path else None
    if anchor is not None and not anchor.is_file():
        raise InputError(f"anchor file not found: {anchor}")

    selected = states or list(STATE_ORDER)
    unknown = [s for s in selected if s not in STATE_ORDER]
    if unknown:
        raise InputError(f"unknown states: {unknown}")

    if not dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)

    results: dict[str, Any] = {}
    matched = 0
    for state in selected:
        src = _find_input_clip(in_dir, state, prefix)
        if src is None:
            results[state] = {"status": "MISSING_INPUT"}
            continue
        matched += 1
        dst_name = f"{prefix}_{state}.mp4" if prefix else f"{state}.mp4"
        dst = (out_dir / dst_name).resolve()
        if not dst.is_relative_to(out_dir):
            raise InputError(f"output path escapes output_dir: {dst}")
        if src.resolve() == dst:
            raise InputError(
                f"refusing to overwrite source clip in place ({dst}); choose a separate --output-dir"
            )
        cmd = render_restyle_command(
            cmd_template,
            input_path=src,
            output_path=dst,
            state=state,
            anchor_path=anchor,
        )
        if dry_run:
            results[state] = {
                "status": "DRY_RUN",
                "input": str(src),
                "output": str(dst),
                "command": cmd,
            }
            continue
        if not force and dst.is_file() and dst.stat().st_size > 0:
            results[state] = {"status": "CACHED", "input": str(src), "output": str(dst)}
            continue

        proc = subprocess.run(
            cmd,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        if proc.returncode != 0 or not dst.is_file() or dst.stat().st_size == 0:
            raise RuntimeFailure(
                f"restyle command failed for state={state} (rc={proc.returncode}): "
                f"{(proc.stderr or proc.stdout).strip()[:600]}",
                details={"state": state, "command": cmd, "returncode": proc.returncode},
            )
        results[state] = {
            "status": "PASS",
            "input": str(src),
            "output": str(dst),
            "command": cmd,
        }

    if matched == 0:
        raise InputError(f"no matching state clips found in {in_dir}")

    return {
        "status": "DRY_RUN" if dry_run else "PASS",
        "input_dir": str(in_dir),
        "output_dir": str(out_dir),
        "matched_states": matched,
        "states": results,
    }
