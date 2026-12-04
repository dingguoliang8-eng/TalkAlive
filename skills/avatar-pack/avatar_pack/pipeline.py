from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .adapter import export_adapter, verify_adapter
from .anchor import (
    extract_canonical_anchor,
    extract_common_anchor,
    normalize_anchor_image,
    synth_idle,
)
from .errors import InputError, QAFailure
from .manifest import build_manifest
from .media import normalize_video
from .precheck import precheck_photo
from .prompts import anchor_prompt, load_prompts, state_image_prompt, state_video_prompt
from .providers import LocalImportProvider, create_provider
from .seamlock import DEFAULT_BLEND_FRAMES, seamlock_clip
from .spec import ACTION_STATES, ProjectSpec, STATE_ORDER
from .verify import verify_pack
from .vision import is_mediapipe_available


def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class Pipeline:
    def __init__(self, spec: ProjectSpec, output_dir: str | Path | None = None):
        self.spec = spec
        self.pack_dir = Path(output_dir).expanduser().resolve() if output_dir else spec.pack_dir.resolve()
        self.anchors = self.pack_dir / "anchors"
        self.states_dir = self.pack_dir / "states"
        self.raw_dir = self.pack_dir / "raw"
        self.work_dir = self.pack_dir / "work"
        self.normalized_dir = self.work_dir / "normalized"
        self.clips_dir = self.pack_dir / "clips"
        self.qa_dir = self.pack_dir / "qa"
        self.adapter_dir = self.pack_dir / "adapters" / "livetalking"
        self.state_dir = self.pack_dir / "state"
        self.prompts = load_prompts()
        self.provider = create_provider(spec)

    def ensure_dirs(self) -> None:
        for path in (
            self.anchors,
            self.states_dir,
            self.raw_dir,
            self.work_dir,
            self.normalized_dir,
            self.clips_dir,
            self.qa_dir,
            self.adapter_dir,
            self.state_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)

    def _save_state(self, name: str, payload: dict[str, Any]) -> None:
        _atomic_json(
            self.state_dir / f"{name}.json",
            {"updated_at": datetime.now(timezone.utc).isoformat(), **payload},
        )

    def precheck(self, *, skip_cv: bool = False) -> dict[str, Any]:
        if self.spec.source_photo is None:
            return {"status": "SKIPPED", "reason": "source_photo not specified"}
        return precheck_photo(self.spec.source_photo, skip_cv=skip_cv)

    def stage_images(
        self,
        *,
        force: bool = False,
        only_states: list[str] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        self.ensure_dirs()
        selected = only_states or list(STATE_ORDER)
        unknown = [s for s in selected if s not in STATE_ORDER]
        if unknown:
            raise InputError(f"unknown states: {unknown}")

        anchor_out = self.anchors / "anchor.png"
        refs = [p for p in (self.spec.source_photo, self.spec.stage_background) if p is not None]
        if dry_run:
            return {
                "status": "DRY_RUN",
                "provider": self.provider.name,
                "anchor": str(anchor_out),
                "states": selected,
            }

        results: dict[str, Any] = {}
        if force or not anchor_out.is_file():
            results["anchor"] = self.provider.generate_image(
                anchor_prompt(self.prompts),
                refs,
                anchor_out,
                state="anchor",
            )
        else:
            results["anchor"] = {"ok": True, "cached": True, "path": str(anchor_out)}

        for state in selected:
            out_path = self.states_dir / f"{state}.png"
            if not force and out_path.is_file():
                results[state] = {"ok": True, "cached": True, "path": str(out_path)}
                continue
            results[state] = self.provider.generate_image(
                state_image_prompt(self.prompts, state),
                [anchor_out],
                out_path,
                state=state,
            )

        report = {"status": "PASS", "provider": self.provider.name, "images": results}
        self._save_state("images_report", report)
        return report

    def stage_videos(
        self,
        *,
        force: bool = False,
        only_states: list[str] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        self.ensure_dirs()
        target_states = only_states or list(ACTION_STATES)
        if (
            only_states is None
            and isinstance(self.provider, LocalImportProvider)
            and self.provider.find_local_video("idle") is not None
        ):
            target_states = list(STATE_ORDER)
        unknown = [s for s in target_states if s not in STATE_ORDER]
        if unknown:
            raise InputError(f"unknown states: {unknown}")

        anchor_img = self.anchors / "anchor.png"
        if dry_run:
            return {
                "status": "DRY_RUN",
                "provider": self.provider.name,
                "states": target_states,
            }

        results: dict[str, Any] = {}
        for state in target_states:
            out_path = self.raw_dir / f"{state}.mp4"
            if not force and out_path.is_file():
                results[state] = {"ok": True, "cached": True, "path": str(out_path)}
                continue
            results[state] = self.provider.generate_video(
                state_video_prompt(self.prompts, state),
                anchor_img,
                anchor_img,
                out_path,
                state=state,
            )

        report = {"status": "PASS", "provider": self.provider.name, "videos": results}
        self._save_state("videos_report", report)
        return report

    def _find_raw_clip(self, state: str) -> Path | None:
        char_id = self.spec.character_id
        for name in (f"{char_id}_{state}.mp4", f"{state}.mp4"):
            candidate = self.raw_dir / name
            if candidate.is_file():
                return candidate
        return None

    def _stage_raw_inputs_if_local(self) -> None:
        if not isinstance(self.provider, LocalImportProvider):
            return
        for state in STATE_ORDER:
            if self._find_raw_clip(state) is None and self.provider.find_local_video(state) is not None:
                raw_path = self.raw_dir / f"{state}.mp4"
                self.provider.generate_video("", Path(), None, raw_path, state=state)

    def stage_build(
        self,
        *,
        reuse_anchor: str | Path | None = None,
        anchor_mode: str | None = None,
        anchor_ref_state: str | None = None,
        align_geometry: bool = True,
        normalize_color: bool = True,
        per_frame_exposure: bool = True,
        lock_background: bool = False,
        matting_model: str | Path | None = None,
        face_lock: bool = False,
        face_id_model_root: str | Path | None = None,
        swapper_model: str | Path | None = None,
        skip_lipsync_cv: bool = False,
        skip_consistency: bool = False,
        allow_heuristic_face: bool = False,
        make_demo: bool = False,
        engine: str | None = None,
        width: int = 1080,
        height: int = 1920,
        adapter_frames: int = 100,
        blend_frames: int = DEFAULT_BLEND_FRAMES,
        preset: str = "medium",
    ) -> dict[str, Any]:
        self.ensure_dirs()
        self._stage_raw_inputs_if_local()

        char_id = self.spec.character_id
        master_frames = self.spec.frames
        target_engine = engine or self.spec.bake.engine

        # 1. Normalize 8 action clips (plus real dynamic idle when raw/*_idle.mp4 or raw/idle.mp4 exists)
        for state in ACTION_STATES:
            raw_clip = self._find_raw_clip(state)
            if raw_clip is None:
                raise InputError(f"missing raw action video for state={state}: {self.raw_dir / f'{state}.mp4'}")
            normalize_video(
                raw_clip,
                self.normalized_dir / f"{state}.mp4",
                frames=master_frames,
                fps=24,
                width=width,
                height=height,
                preset=preset,
            )

        raw_idle = self._find_raw_clip("idle")
        use_dynamic_idle = raw_idle is not None
        if use_dynamic_idle and raw_idle is not None:
            normalize_video(
                raw_idle,
                self.normalized_dir / "idle.mp4",
                frames=master_frames,
                fps=24,
                width=width,
                height=height,
                preset=preset,
            )

        # 2. Freeze common_anchor.png (prefer in-domain canonical_ref unless explicit/reused anchor requested)
        common_anchor = self.anchors / "common_anchor.png"
        effective_mode = anchor_mode or self.spec.provider.anchor_mode
        ref_state = anchor_ref_state or self.spec.provider.anchor_ref_state
        if reuse_anchor:
            normalize_anchor_image(reuse_anchor, common_anchor, width=width, height=height)
            anchor_method = "reused"
            anchor_report: dict[str, Any] = {
                "status": "PASS",
                "method": anchor_method,
                "anchor": str(common_anchor),
            }
        elif effective_mode == "explicit_anchor" or (
            effective_mode == "auto" and self.spec.provider.anchor_image is not None
        ):
            if self.spec.provider.anchor_image is None:
                raise InputError("anchor_mode='explicit_anchor' requires provider.anchor_image")
            normalize_anchor_image(
                self.spec.provider.anchor_image, common_anchor, width=width, height=height
            )
            anchor_method = "explicit_anchor"
            anchor_report = {
                "status": "PASS",
                "method": anchor_method,
                "anchor": str(common_anchor),
            }
        elif effective_mode == "median_composite":
            anchor_method = "median_composite"
            anchor_report = extract_common_anchor(
                self.normalized_dir,
                common_anchor,
                states=ACTION_STATES,
                report_out=self.qa_dir / "anchor_report.json",
                skip_face_check=skip_lipsync_cv,
            )
        else:
            # Default in-domain canonical anchor: extract frame 0 from idle (if dynamic) or first action clip
            chosen_state = ref_state or ("idle" if use_dynamic_idle else ACTION_STATES[0])
            ref_clip = self.normalized_dir / f"{chosen_state}.mp4"
            if not ref_clip.is_file():
                raise InputError(f"canonical anchor reference clip not found for state={chosen_state}: {ref_clip}")
            anchor_method = "canonical_ref"
            anchor_report = extract_canonical_anchor(
                ref_clip,
                common_anchor,
                frame_index=0,
                report_out=self.qa_dir / "anchor_report.json",
                skip_face_check=skip_lipsync_cv,
            )

        # 3. Prefer real dynamic idle video; fall back to synth_idle only when no raw idle exists
        idle_out = self.clips_dir / f"{char_id}_idle.mp4"
        if use_dynamic_idle:
            seamlock_clip(
                self.normalized_dir / "idle.mp4",
                common_anchor,
                idle_out,
                blend_frames=blend_frames,
                align_geometry=align_geometry,
                normalize_color=normalize_color,
                per_frame_exposure=per_frame_exposure,
                lock_background=lock_background,
                matting_model=matting_model,
                face_lock=face_lock,
                face_id_model_root=face_id_model_root,
                swapper_model=swapper_model,
                preset=preset,
                fps=24,
            )
        else:
            synth_idle(
                common_anchor,
                idle_out,
                frames=master_frames,
                fps=24,
                preset=preset,
                skip_face_check=skip_lipsync_cv,
            )

        # 4. Plan B post-process: geometry -> Face-ID lock -> per-frame exposure -> static BG lock -> seam-lock
        for state in ACTION_STATES:
            seamlock_clip(
                self.normalized_dir / f"{state}.mp4",
                common_anchor,
                self.clips_dir / f"{char_id}_{state}.mp4",
                blend_frames=blend_frames,
                align_geometry=align_geometry,
                normalize_color=normalize_color,
                per_frame_exposure=per_frame_exposure,
                lock_background=lock_background,
                matting_model=matting_model,
                face_lock=face_lock,
                face_id_model_root=face_id_model_root,
                swapper_model=swapper_model,
                preset=preset,
                fps=24,
            )

        # 5. Master pack QA verification (with real Face-ID & 1:1 audit sheet)
        qa_report = verify_pack(
            self.pack_dir,
            anchor_path=common_anchor,
            prefix=char_id,
            frames=master_frames,
            width=width,
            height=height,
            skip_lipsync_cv=skip_lipsync_cv,
            skip_consistency=skip_consistency,
            allow_heuristic_face=allow_heuristic_face,
            face_id_model_root=face_id_model_root,
            make_demo=make_demo,
            preset=preset,
        )

        # 6. Export & verify 25fps/100f LiveTalking adapter
        adapter_manifest = export_adapter(
            self.pack_dir,
            self.adapter_dir,
            avatar_id=char_id,
            worker_model=target_engine,
            anchor_path=common_anchor,
            prefix=char_id,
            frames_count=adapter_frames,
            preset=preset,
        )
        adapter_verify = verify_adapter(
            self.pack_dir,
            avatar_id=char_id,
            engine=target_engine,
            anchor_path=common_anchor,
            frames=adapter_frames,
            width=width,
            height=height,
            preset=preset,
        )

        # 7. Write authoritative manifest.json
        manifest = build_manifest(
            self.pack_dir,
            character_id=char_id,
            qa_report=qa_report,
            adapter_report=adapter_manifest,
            adapter_verify=adapter_verify,
            provider_kind=self.provider.name,
            idle_source="raw_dynamic_idle" if use_dynamic_idle else "procedural_idle",
            seam_lock_frames=blend_frames,
            anchor_method=anchor_method,
        )

        result = {
            "status": "PASS"
            if qa_report.get("status") == "PASS" and adapter_verify.get("status") == "PASS"
            else "FAIL",
            "pack_dir": str(self.pack_dir),
            "idle_source": "raw_dynamic" if use_dynamic_idle else "synth_idle",
            "anchor": anchor_report,
            "qa": str(self.qa_dir / "qa_report.json"),
            "qa_status": qa_report.get("status"),
            "failed_states": qa_report.get("failed_states", []),
            "manifest": str(self.pack_dir / "manifest.json"),
            "adapter": str(self.adapter_dir),
            "adapter_verify": adapter_verify.get("status"),
            "adapter_report": str(self.qa_dir / "adapter_report.json"),
            "qa_summary": qa_report.get("summary"),
            "manifest_summary": manifest.get("qa_summary"),
        }
        self._save_state("build_report", result)
        if qa_report.get("status") != "PASS":
            raise QAFailure("pack QA failed", details=qa_report)
        if adapter_verify.get("status") != "PASS":
            raise QAFailure("25fps adapter verification failed", details=adapter_verify)
        return result

    def stage_rebuild(
        self,
        *,
        only_states: list[str],
        align_geometry: bool = True,
        normalize_color: bool = True,
        per_frame_exposure: bool = True,
        lock_background: bool = False,
        matting_model: str | Path | None = None,
        face_lock: bool = False,
        face_id_model_root: str | Path | None = None,
        swapper_model: str | Path | None = None,
        skip_lipsync_cv: bool = False,
        skip_consistency: bool = False,
        allow_heuristic_face: bool = False,
        engine: str | None = None,
        width: int = 1080,
        height: int = 1920,
        adapter_frames: int = 100,
        blend_frames: int = DEFAULT_BLEND_FRAMES,
        preset: str = "medium",
    ) -> dict[str, Any]:
        """Rebuild specific state clips while strictly reusing frozen common_anchor.png."""
        common_anchor = self.anchors / "common_anchor.png"
        if not common_anchor.is_file():
            raise InputError(f"cannot rebuild without frozen common anchor: {common_anchor}")
        unknown = [s for s in only_states if s not in STATE_ORDER]
        if unknown:
            raise InputError(f"unknown states: {unknown}")

        char_id = self.spec.character_id
        self._stage_raw_inputs_if_local()
        for state in only_states:
            raw_clip = self._find_raw_clip(state)
            if state == "idle" and raw_clip is None:
                synth_idle(
                    common_anchor,
                    self.clips_dir / f"{char_id}_idle.mp4",
                    frames=self.spec.frames,
                    fps=24,
                    preset=preset,
                    skip_face_check=skip_lipsync_cv,
                )
            else:
                if raw_clip is None:
                    raise InputError(
                        f"missing raw video for rebuild state={state}: {self.raw_dir / f'{state}.mp4'}"
                    )
                norm = self.normalized_dir / f"{state}.mp4"
                normalize_video(
                    raw_clip,
                    norm,
                    frames=self.spec.frames,
                    fps=24,
                    width=width,
                    height=height,
                    preset=preset,
                )
                seamlock_clip(
                    norm,
                    common_anchor,
                    self.clips_dir / f"{char_id}_{state}.mp4",
                    blend_frames=blend_frames,
                    align_geometry=align_geometry,
                    normalize_color=normalize_color,
                    per_frame_exposure=per_frame_exposure,
                    lock_background=lock_background,
                    matting_model=matting_model,
                    face_lock=face_lock,
                    face_id_model_root=face_id_model_root,
                    swapper_model=swapper_model,
                    preset=preset,
                    fps=24,
                )

        target_engine = engine or self.spec.bake.engine
        qa_report = verify_pack(
            self.pack_dir,
            anchor_path=common_anchor,
            prefix=char_id,
            frames=self.spec.frames,
            width=width,
            height=height,
            skip_lipsync_cv=skip_lipsync_cv,
            skip_consistency=skip_consistency,
            allow_heuristic_face=allow_heuristic_face,
            face_id_model_root=face_id_model_root,
            preset=preset,
        )
        adapter_manifest = export_adapter(
            self.pack_dir,
            self.adapter_dir,
            avatar_id=char_id,
            worker_model=target_engine,
            anchor_path=common_anchor,
            prefix=char_id,
            frames_count=adapter_frames,
            preset=preset,
        )
        adapter_verify = verify_adapter(
            self.pack_dir,
            avatar_id=char_id,
            engine=target_engine,
            anchor_path=common_anchor,
            frames=adapter_frames,
            width=width,
            height=height,
            preset=preset,
        )
        build_manifest(
            self.pack_dir,
            character_id=char_id,
            qa_report=qa_report,
            adapter_report=adapter_manifest,
            adapter_verify=adapter_verify,
            provider_kind=self.provider.name,
            idle_source="raw_dynamic_idle" if self._find_raw_clip("idle") is not None else "procedural_idle",
            seam_lock_frames=blend_frames,
            anchor_method="reused",
        )
        if qa_report.get("status") != "PASS" or adapter_verify.get("status") != "PASS":
            raise QAFailure("rebuild QA failed", details={"qa": qa_report, "adapter": adapter_verify})
        return {
            "status": "PASS",
            "rebuilt_states": only_states,
            "qa_status": qa_report["status"],
            "adapter_verify": adapter_verify["status"],
        }

    def doctor(self) -> dict[str, Any]:
        from .align import resolve_matting_model_path
        from .face_id import check_face_id_models
        from .face_lock import resolve_swapper_model_path

        face_id_ok, face_id_dir, face_id_msg = check_face_id_models()
        swapper_path = resolve_swapper_model_path()
        matting_path = resolve_matting_model_path()
        checks: dict[str, Any] = {
            "ffmpeg": shutil.which("ffmpeg"),
            "ffprobe": shutil.which("ffprobe"),
            "provider": self.provider.doctor(),
            "mediapipe_optional": {"available": is_mediapipe_available()},
            "face_id_model": {
                "available": face_id_ok,
                "path": str(face_id_dir),
                "message": face_id_msg,
            },
            "face_lock_model": {
                "available": swapper_path.is_file(),
                "path": str(swapper_path),
            },
            "matting_model": {
                "available": matting_path.is_file(),
                "path": str(matting_path),
            },
            "spec": {
                "character_id": self.spec.character_id,
                "provider_kind": self.spec.provider.kind,
                "pack_dir": str(self.pack_dir),
            },
        }
        try:
            target = self.pack_dir.parent if self.pack_dir.parent.exists() else Path.cwd()
            usage = shutil.disk_usage(target)
            checks["disk"] = {
                "free_gb": round(usage.free / (1024**3), 1),
                "total_gb": round(usage.total / (1024**3), 1),
            }
        except Exception as exc:
            checks["disk"] = {"error": str(exc)}

        ok = bool(checks["ffmpeg"]) and bool(checks["ffprobe"]) and bool(checks["provider"].get("ok"))
        return {"ok": ok, "checks": checks}
