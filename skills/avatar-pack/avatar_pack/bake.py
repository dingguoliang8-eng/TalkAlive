from __future__ import annotations

import json
import os
import pickle
import shlex
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .errors import InputError, RuntimeFailure
from .media import sha256_file
from .scenes import scene_state_order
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


def _resolve_bake_allowed_states(
    pack_dir: Path,
    *,
    qa: dict[str, Any],
    adapter: dict[str, Any],
) -> list[str]:
    adapter_order = adapter.get("state_order")
    if isinstance(adapter_order, list) and adapter_order and all(isinstance(s, str) and s for s in adapter_order):
        return list(adapter_order)
    manifest_path = pack_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(manifest, dict):
                raw_states = manifest.get("states")
                if isinstance(raw_states, list) and raw_states:
                    ids = [
                        str(item["state_id"])
                        for item in raw_states
                        if isinstance(item, dict) and item.get("state_id")
                    ]
                    if ids:
                        return ids
                scene_id = manifest.get("scene_preset")
                if isinstance(scene_id, str) and scene_id.strip():
                    return scene_state_order(scene_id)
        except Exception:
            pass
    qa_states = qa.get("states")
    if isinstance(qa_states, dict) and qa_states:
        return [str(k) for k in qa_states.keys()]
    return list(STATE_ORDER)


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

    allowed_states = _resolve_bake_allowed_states(pack_dir, qa=qa, adapter=adapter)
    selected = list(states) if states else list(allowed_states)
    unknown = [s for s in selected if s not in allowed_states]
    if unknown:
        raise InputError(f"unknown bake states: {unknown}")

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

    raw_media_frames = (adapter.get("media_spec") or {}).get("frame_count")
    default_expected = int(raw_media_frames) if isinstance(raw_media_frames, int) and raw_media_frames >= 2 else 100
    state_expected_frames = {
        s: int(((adapter.get("states") or {}).get(s) or {}).get("frame_count") or default_expected)
        for s in selected
    }
    return {
        "qa_report": str(qa_path),
        "adapter_report": str(adapter_path),
        "selected_states": selected,
        "expected_frames": raw_media_frames if isinstance(raw_media_frames, int) else None,
        "state_expected_frames": state_expected_frames,
        "clips_25fps": {k: str(v) for k, v in clips_25fps.items()},
        "clip_hashes": clip_hashes,
        "fragment_sha256": actual_frag_sha,
    }


def verify_baked_avatar(
    avatar_dir: Path,
    *,
    engine: str,
    expected_frames: int,
) -> dict[str, Any]:
    """Verify baked engine artifacts exist and match the expected frame count."""
    if not avatar_dir.is_dir():
        raise RuntimeFailure(f"Baked avatar directory missing: {avatar_dir}")

    full_imgs = sorted((avatar_dir / "full_imgs").glob("*.png"))
    if len(full_imgs) != expected_frames:
        raise RuntimeFailure(
            f"{avatar_dir.name}: full_imgs count={len(full_imgs)} != expected {expected_frames}"
        )

    info_path = avatar_dir / "avator_info.json"
    if not info_path.is_file():
        raise RuntimeFailure(f"{avatar_dir.name}: missing avator_info.json")

    checks: dict[str, Any] = {
        "full_imgs": len(full_imgs),
        "avator_info": True,
    }

    if engine == "musetalk":
        masks = sorted((avatar_dir / "mask").glob("*.png"))
        coords_path = avatar_dir / "coords.pkl"
        mask_coords_path = avatar_dir / "mask_coords.pkl"
        latents_path = avatar_dir / "latents.pt"
        for req in (coords_path, mask_coords_path, latents_path):
            if not req.is_file() or req.stat().st_size == 0:
                raise RuntimeFailure(f"{avatar_dir.name}: missing or empty MuseTalk artifact {req.name}")
        with open(coords_path, "rb") as fh:
            coords = pickle.load(fh)
        with open(mask_coords_path, "rb") as fh:
            mask_coords = pickle.load(fh)
        if len(masks) != expected_frames or len(coords) != expected_frames or len(mask_coords) != expected_frames:
            raise RuntimeFailure(
                f"{avatar_dir.name}: MuseTalk count mismatch masks={len(masks)} "
                f"coords={len(coords)} mask_coords={len(mask_coords)} expected={expected_frames}"
            )
        checks.update(
            {
                "mask": len(masks),
                "coords": len(coords),
                "mask_coords": len(mask_coords),
                "latents_bytes": latents_path.stat().st_size,
            }
        )
    elif engine == "wav2lip":
        face_imgs = sorted((avatar_dir / "face_imgs").glob("*.png"))
        coords_path = avatar_dir / "coords.pkl"
        if not coords_path.is_file() or coords_path.stat().st_size == 0:
            raise RuntimeFailure(f"{avatar_dir.name}: missing or empty coords.pkl")
        with open(coords_path, "rb") as fh:
            coords = pickle.load(fh)
        if len(face_imgs) != expected_frames or len(coords) != expected_frames:
            raise RuntimeFailure(
                f"{avatar_dir.name}: Wav2Lip count mismatch face_imgs={len(face_imgs)} "
                f"coords={len(coords)} expected={expected_frames}"
            )
        checks.update({"face_imgs": len(face_imgs), "coords": len(coords)})
    elif engine == "quicktalk":
        bundle_path = avatar_dir / "quicktalk_bundle.pt"
        if not bundle_path.is_file() or bundle_path.stat().st_size == 0:
            raise RuntimeFailure(f"{avatar_dir.name}: missing or empty quicktalk_bundle.pt")
        checks.update({"quicktalk_bundle_bytes": bundle_path.stat().st_size})

    checks["status"] = "PASS"
    return checks


def _build_baker_command(
    *,
    python: str,
    baker_script: Path,
    engine: str,
    clip_path: str,
    target_id: str,
    output_dir: Path,
    models_dir: Path,
    gpu: str,
    expected_frames: int,
    wav2lip_size: int | None = None,
) -> list[str]:
    baker_engine = engine
    if engine == "wav2lip" and wav2lip_size in (256, 384):
        baker_engine = f"wav2lip-{wav2lip_size}"
    cmd = [
        python,
        str(baker_script),
        "--engine",
        baker_engine,
        "--video",
        clip_path,
        "--avatar-id",
        target_id,
        "--output-dir",
        str(output_dir),
        "--models-dir",
        str(models_dir),
        "--gpu",
        str(gpu),
        "--expected-frames",
        str(expected_frames),
    ]
    return cmd


def bake_pack(
    pack_dir: str | Path,
    *,
    avatar_id: str,
    engine: str = "musetalk",
    states: list[str] | None = None,
    worker_root: str | Path = "backends/livetalking",
    models_dir: str | Path | None = None,
    output_dir: str | Path | None = None,
    wav2lip_size: int | None = None,
    python: str = "python3",
    host: str | None = None,
    gpu: str = "0",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Validate all QA/adapter/SHA-256 gates and plan or execute real GPU engine baking."""
    pack_dir = Path(pack_dir).expanduser().resolve()
    worker_root_path = Path(worker_root).expanduser()
    resolved_models_dir = (
        Path(models_dir).expanduser() if models_dir is not None else worker_root_path / "models"
    )
    resolved_output_dir = (
        Path(output_dir).expanduser() if output_dir is not None else worker_root_path / "data" / "avatars"
    )
    baker_script = worker_root_path / "tools" / "bake_avatar.py"

    # Hard gate ALWAYS runs first — including in --dry-run!
    gate = validate_bake_gates(pack_dir, avatar_id=avatar_id, engine=engine, states=states)
    selected = gate["selected_states"]
    expected_frames = gate["expected_frames"]
    state_expected_frames = gate["state_expected_frames"]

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

    commands: list[dict[str, Any]] = []
    for state in selected:
        clip_path = gate["clips_25fps"][state]
        target_id = f"{avatar_id}_{state}"
        cmd = _build_baker_command(
            python=python,
            baker_script=baker_script,
            engine=engine,
            clip_path=clip_path,
            target_id=target_id,
            output_dir=resolved_output_dir,
            models_dir=resolved_models_dir,
            gpu=gpu,
            expected_frames=state_expected_frames[state],
            wav2lip_size=wav2lip_size,
        )
        commands.append(
            {
                "state": state,
                "avatar_id": target_id,
                "input_clip": clip_path,
                "source_sha256": gate["clip_hashes"][state],
                "output_dir": str(resolved_output_dir / target_id),
                "command": cmd,
            }
        )

    plan: dict[str, Any] = {
        "schema_version": "1.0",
        "status": "DRY_RUN" if dry_run else "RUNNING",
        "engine": engine,
        "avatar_id": avatar_id,
        "pack_dir": str(pack_dir),
        "worker_root": str(worker_root_path),
        "models_dir": str(resolved_models_dir),
        "output_dir": str(resolved_output_dir),
        "baker_script": str(baker_script),
        "expected_frames": expected_frames,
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
            "Remote GPU bake requires copying adapters/livetalking/clips_25fps/ to the GPU host "
            "and running backends/livetalking/tools/bake_avatar.py (see skills/avatar-pack/SKILL.md)."
        )

    # Local GPU worker preflight
    if not worker_root_path.is_dir():
        raise InputError(f"worker_root directory not found: {worker_root_path}")
    if not baker_script.is_file():
        raise InputError(f"GPU baker script not found: {baker_script}")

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

    resolved_output_dir.mkdir(parents=True, exist_ok=True)
    run_env = os.environ.copy()
    run_env["CUDA_VISIBLE_DEVICES"] = str(gpu)

    qc_summary: dict[str, Any] = {}
    for entry in commands:
        state = entry["state"]
        target_id = entry["avatar_id"]
        proc = subprocess.run(
            entry["command"],
            cwd=str(worker_root_path),
            env=run_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            plan["status"] = "FAIL"
            plan["failed_state"] = state
            plan["error"] = (
                f"bake_avatar.py failed for {target_id} (exit {proc.returncode}): "
                f"{(proc.stderr or proc.stdout).strip()[-800:]}"
            )
            raise RuntimeFailure(plan["error"], details=plan)

        checks = verify_baked_avatar(
            resolved_output_dir / target_id,
            engine=engine,
            expected_frames=state_expected_frames[state],
        )
        entry["qc"] = checks
        qc_summary[target_id] = checks

    plan["status"] = "PASS"
    plan["baked_at"] = datetime.now(timezone.utc).isoformat()
    plan["bake_qc"] = qc_summary

    report_path = pack_dir / "qa" / "bake_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    plan["bake_report"] = str(report_path)
    return plan
