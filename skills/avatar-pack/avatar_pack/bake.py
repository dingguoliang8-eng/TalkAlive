from __future__ import annotations

import json
import os
import shlex
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .errors import InputError, RuntimeFailure
from .media import sha256_file
from .spec import STATE_ORDER, SUPPORTED_ENGINES

ENGINE_COMPLIANCE_NOTICES = {
    "musetalk": (
        "MuseTalk 1.5 code is MIT-licensed; verify upstream HDTF and face-parsing "
        "(CelebAMask-HQ) data restrictions before commercial deployment."
    ),
    "quicktalk": (
        "NON-COMMERCIAL / RESEARCH ONLY: QuickTalk weights have no explicit commercial "
        "license and baking relies on non-commercial InsightFace. Requires ENABLE_QUICKTALK=1."
    ),
    "wav2lip": (
        "NON-COMMERCIAL / RESEARCH ONLY: Wav2Lip-256/384 weights are restricted by the "
        "LRS2 dataset non-commercial license."
    ),
}


def validate_bake_gates(
    pack_dir: Path,
    *,
    avatar_id: str,
    engine: str,
    states: list[str] | None = None,
) -> dict[str, Any]:
    """Enforce mandatory pre-bake QA, adapter, engine-routing, and SHA-256 integrity gates."""
    if engine not in SUPPORTED_ENGINES:
        raise InputError(f"unsupported bake engine: {engine!r} (choose from {SUPPORTED_ENGINES})")

    selected = list(states) if states else list(STATE_ORDER)
    unknown = [s for s in selected if s not in STATE_ORDER]
    if unknown:
        raise InputError(f"unknown bake states: {unknown}")

    qa_path = pack_dir / "qa" / "qa_report.json"
    adapter_path = pack_dir / "qa" / "adapter_report.json"
    if not qa_path.is_file():
        raise InputError(f"QA report missing; refusing to bake: {qa_path}")
    if not adapter_path.is_file():
        raise InputError(f"25fps adapter report missing; run verify-adapter first: {adapter_path}")

    try:
        qa = json.loads(qa_path.read_text(encoding="utf-8"))
        adapter = json.loads(adapter_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise InputError(f"cannot parse QA/adapter report: {exc}") from exc

    if qa.get("status") != "PASS":
        failed = ", ".join(qa.get("failed_states") or []) or "unknown"
        raise InputError(f"QA report status is {qa.get('status')!r}; refusing to bake (failed={failed})")
    if adapter.get("status") != "PASS":
        failed = ", ".join(adapter.get("failed_states") or []) or "unknown"
        raise InputError(
            f"adapter report status is {adapter.get('status')!r}; refusing to bake (failed={failed})"
        )

    adapter_engine = adapter.get("engine")
    if adapter_engine != engine:
        raise InputError(
            f"adapter was verified for engine={adapter_engine!r}, but bake requested engine={engine!r}; "
            "re-run export-adapter and verify-adapter with matching --engine"
        )

    fragment_info = adapter.get("fragment") or {}
    fragment_model = fragment_info.get("worker_model")
    if fragment_model != engine:
        raise InputError(
            f"avatar_emotions.fragment.json routes to worker_model={fragment_model!r}, not {engine!r}"
        )

    fragment_path = pack_dir / "adapters" / "livetalking" / "avatar_emotions.fragment.json"
    if not fragment_path.is_file():
        raise InputError(f"missing emotion fragment file: {fragment_path}")
    expected_frag_sha = fragment_info.get("sha256")
    actual_frag_sha = sha256_file(fragment_path)
    if not expected_frag_sha or actual_frag_sha != expected_frag_sha:
        raise InputError(
            "avatar_emotions.fragment.json sha256 mismatch (file tampered or stale); refusing to bake"
        )
    live_fragment = json.loads(fragment_path.read_text(encoding="utf-8"))
    live_profile = (live_fragment.get("profiles") or {}).get(f"{avatar_id}_v1") or {}
    if live_profile.get("worker_model") != engine:
        raise InputError(
            f"live fragment worker_model={live_profile.get('worker_model')!r} != {engine!r}"
        )

    # Verify SHA-256 of every master clip and 25fps adapter clip against recorded QA reports
    clips_25fps: dict[str, Path] = {}
    clip_hashes: dict[str, str] = {}
    for state in selected:
        qa_state = (qa.get("states") or {}).get(state) or {}
        expected_master_sha = qa_state.get("sha256")
        master_clip = pack_dir / "clips" / f"{avatar_id}_{state}.mp4"
        if not master_clip.is_file():
            master_clip = pack_dir / "clips" / f"{state}.mp4"
        if not master_clip.is_file():
            raise InputError(f"master clip missing for state={state}: {master_clip}")
        actual_master_sha = sha256_file(master_clip)
        if not expected_master_sha or actual_master_sha != expected_master_sha:
            raise InputError(
                f"master clip sha256 mismatch for state={state} "
                f"(expected={expected_master_sha}, actual={actual_master_sha}); refusing to bake"
            )

        adapter_state = (adapter.get("states") or {}).get(state) or {}
        expected_adapter_sha = adapter_state.get("sha256")
        clip_25 = pack_dir / "adapters" / "livetalking" / "clips_25fps" / f"{avatar_id}_{state}.mp4"
        if not clip_25.is_file():
            raise InputError(f"25fps adapter clip missing for state={state}: {clip_25}")
        actual_adapter_sha = sha256_file(clip_25)
        if not expected_adapter_sha or actual_adapter_sha != expected_adapter_sha:
            raise InputError(
                f"25fps adapter clip sha256 mismatch for state={state} "
                f"(expected={expected_adapter_sha}, actual={actual_adapter_sha}); refusing to bake"
            )
        clips_25fps[state] = clip_25
        clip_hashes[state] = actual_adapter_sha

    return {
        "qa_report": str(qa_path),
        "adapter_report": str(adapter_path),
        "selected_states": selected,
        "clips_25fps": {k: str(v) for k, v in clips_25fps.items()},
        "clip_hashes": clip_hashes,
        "fragment_sha256": actual_frag_sha,
    }


def bake_pack(
    pack_dir: str | Path,
    *,
    avatar_id: str,
    engine: str = "musetalk",
    states: list[str] | None = None,
    worker_root: str | Path = "backends/livetalking",
    python: str = "python3",
    host: str | None = None,
    gpu: str = "0",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Validate all QA/adapter/SHA-256 gates and prepare or execute engine baking."""
    pack_dir = Path(pack_dir).expanduser().resolve()
    worker_root_path = Path(worker_root).expanduser()

    # Hard gate ALWAYS runs first — including in --dry-run!
    gate = validate_bake_gates(pack_dir, avatar_id=avatar_id, engine=engine, states=states)
    selected = gate["selected_states"]

    if engine == "quicktalk":
        qt_enabled = os.environ.get("ENABLE_QUICKTALK", "0").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        if not dry_run and not qt_enabled:
            raise InputError(
                "QuickTalk baking is disabled by default (non-commercial / research only). "
                "Set ENABLE_QUICKTALK=1 to explicitly opt in."
            )

    out_avatars_dir = worker_root_path / "data" / "avatars"
    commands: list[dict[str, Any]] = []
    for state in selected:
        clip_path = gate["clips_25fps"][state]
        target_id = f"{avatar_id}_{state}"
        commands.append(
            {
                "state": state,
                "avatar_id": target_id,
                "input_clip": clip_path,
                "source_sha256": gate["clip_hashes"][state],
                "output_dir": str(out_avatars_dir / target_id),
            }
        )

    plan: dict[str, Any] = {
        "schema_version": "1.0",
        "status": "DRY_RUN" if dry_run else "READY",
        "engine": engine,
        "avatar_id": avatar_id,
        "pack_dir": str(pack_dir),
        "worker_root": str(worker_root_path),
        "host": host,
        "gpu": gpu,
        "compliance_notice": ENGINE_COMPLIANCE_NOTICES[engine],
        "gates_passed": True,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "states": commands,
    }

    if dry_run:
        return plan

    if host:
        # Optional remote SSH preflight only when user explicitly supplies --host
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, "echo ok"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeFailure(
                f"SSH preflight to {shlex.quote(host)} failed: {proc.stderr.strip()[:400]}"
            )
        raise RuntimeFailure(
            "Remote GPU bake requires running the target engine baker script on the GPU host "
            "after copying adapters/livetalking/clips_25fps/ (see skills/avatar-pack/SKILL.md)."
        )

    # Local GPU worker preflight
    if not worker_root_path.is_dir():
        raise InputError(f"worker_root directory not found: {worker_root_path}")
    probe = subprocess.run(
        [python, "-c", "import torch; print(torch.cuda.is_available())"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if probe.returncode != 0 or probe.stdout.strip() != "True":
        raise RuntimeFailure(
            f"Local CUDA GPU unavailable under {python}; run with --dry-run on CPU hosts "
            "or execute on a CUDA GPU machine with weights downloaded via scripts/download_weights.py."
        )

    report_path = pack_dir / "qa" / "bake_report.json"
    plan["status"] = "READY_FOR_GPU_BAKER"
    report_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    plan["bake_report"] = str(report_path)
    return plan
