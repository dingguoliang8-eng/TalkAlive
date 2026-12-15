from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .adapter import export_adapter, verify_adapter
from .anchor import extract_common_anchor, normalize_anchor_image, synth_idle
from .errors import InputError, QAFailure
from .manifest import build_manifest
from .media import normalize_video
from .precheck import precheck_anchor, precheck_photo
from .prompts import (
    anchor_prompt,
    build_anchor_prompt_plan,
    load_prompts,
    state_image_prompt,
    state_video_prompt,
)
from .providers import LocalImportProvider, create_provider
from .seamlock import DEFAULT_BLEND_FRAMES, seamlock_clip
from .spec import ACTION_STATES, SYNTH_IDLE_FALLBACK_WARNING, ProjectSpec, STATE_ORDER
from .verify import verify_pack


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

    @property
    def anchor_confirmation_path(self) -> Path:
        return self.state_dir / "anchor_confirmed.json"

    def is_anchor_confirmed(self) -> bool:
        if not self.anchor_confirmation_path.is_file():
            return False
        try:
            data = json.loads(self.anchor_confirmation_path.read_text(encoding="utf-8"))
            return bool(data.get("confirmed"))
        except Exception:
            return False

    def confirm_anchor(self, *, note: str = "") -> dict[str, Any]:
        self.ensure_dirs()
        payload = {
            "confirmed": True,
            "anchor": str(self.anchors / "anchor.png"),
            "note": note,
        }
        self._save_state("anchor_confirmed", payload)
        return payload

    def anchor_plan(self) -> dict[str, Any]:
        return build_anchor_prompt_plan(
            self.prompts,
            anchor_mode=self.spec.anchor_mode,
            source_photo=self.spec.source_photo,
            background_image=self.spec.resolved_background_image,
            anchor_image=self.spec.provider.anchor_image,
            framing=self.spec.framing,
            width=self.spec.width,
            height=self.spec.height,
        )

    def stage_anchor(
        self,
        *,
        force: bool = False,
        dry_run: bool = False,
        skip_cv: bool = True,
        confirm_anchor: bool = False,
    ) -> dict[str, Any]:
        """Step 0: prepare the standard 9:16 portrait anchor via upload or template-based generation."""
        self.ensure_dirs()
        plan = self.anchor_plan()
        resolved_mode = plan["anchor_mode"]
        bg = self.spec.resolved_background_image
        bg_mode = plan["background_mode"]
        anchor_out = self.anchors / "anchor.png"

        if dry_run:
            return {
                "status": "DRY_RUN",
                "provider": self.provider.name,
                "anchor": str(anchor_out),
                **plan,
            }

        source_precheck: dict[str, Any] | None = None
        if resolved_mode == "upload":
            src = self.spec.provider.anchor_image or self.spec.source_photo
            if src is None:
                raise InputError(
                    "anchor_mode='upload' requires provider.anchor_image (or source_photo) to be set"
                )
            src_path = Path(src)
            if not src_path.is_file():
                raise InputError(f"uploaded anchor image not found: {src_path}")
            source_precheck = precheck_photo(src_path, skip_cv=skip_cv)
            if source_precheck.get("status") == "FAIL":
                raise QAFailure("uploaded anchor image failed precheck", details=source_precheck)
            if force or not anchor_out.is_file():
                normalize_anchor_image(
                    src_path,
                    anchor_out,
                    width=self.spec.width,
                    height=self.spec.height,
                )
                step_result: dict[str, Any] = {
                    "ok": True,
                    "mode": "upload",
                    "source": str(src_path),
                    "path": str(anchor_out),
                }
            else:
                step_result = {"ok": True, "mode": "upload", "cached": True, "path": str(anchor_out)}
        else:
            if self.spec.source_photo is not None and not Path(self.spec.source_photo).is_file():
                raise InputError(f"source_photo not found: {self.spec.source_photo}")
            if bg is not None and not Path(bg).is_file():
                raise InputError(f"background_image not found: {bg}")
            if self.spec.source_photo is None and not isinstance(self.provider, LocalImportProvider):
                raise InputError("anchor_mode='generate' requires source_photo to be set")
            refs = [p for p in (self.spec.source_photo, bg) if p is not None]
            if force or not anchor_out.is_file():
                step_result = self.provider.generate_image(
                    plan["positive_prompt"],
                    refs,
                    anchor_out,
                    state="anchor",
                    background_mode=bg_mode,
                )
            else:
                step_result = {
                    "ok": True,
                    "mode": "generate",
                    "cached": True,
                    "path": str(anchor_out),
                }

        anchor_precheck = precheck_anchor(
            anchor_out,
            skip_cv=skip_cv,
            expected_width=self.spec.width,
            expected_height=self.spec.height,
        )
        if anchor_precheck.get("status") == "FAIL":
            raise QAFailure("anchor image failed precheck", details=anchor_precheck)

        if confirm_anchor:
            self.confirm_anchor()
        confirmed = self.is_anchor_confirmed()
        review_required = bool(self.spec.review)
        status = "AWAITING_ANCHOR_REVIEW" if (review_required and not confirmed) else "PASS"

        report: dict[str, Any] = {
            "status": status,
            "provider": self.provider.name,
            "anchor": str(anchor_out),
            "anchor_mode": resolved_mode,
            "requested_anchor_mode": self.spec.anchor_mode,
            "background_mode": bg_mode,
            "reference_order": plan["reference_order"],
            "reference_images": plan["reference_images"],
            "positive_prompt": plan["positive_prompt"],
            "negative_constraints": plan["negative_constraints"],
            "source_precheck": source_precheck,
            "precheck": anchor_precheck,
            "review_gate": {
                "required": review_required,
                "confirmed": confirmed,
                "message": plan["review_gate"],
            },
            "result": step_result,
        }
        self._save_state("anchor_report", report)
        return report

    def stage_images(
        self,
        *,
        force: bool = False,
        only_states: list[str] | None = None,
        dry_run: bool = False,
        skip_cv: bool = True,
        confirm_anchor: bool = False,
    ) -> dict[str, Any]:
        self.ensure_dirs()
        selected = only_states or list(STATE_ORDER)
        unknown = [s for s in selected if s not in STATE_ORDER]
        if unknown:
            raise InputError(f"unknown states: {unknown}")

        anchor_out = self.anchors / "anchor.png"
        anchor_step0 = self.stage_anchor(
            force=force,
            dry_run=dry_run,
            skip_cv=skip_cv,
            confirm_anchor=confirm_anchor,
        )
        if dry_run:
            return {
                "status": "DRY_RUN",
                "provider": self.provider.name,
                "anchor": str(anchor_out),
                "anchor_mode": anchor_step0["anchor_mode"],
                "background_mode": anchor_step0["background_mode"],
                "reference_order": anchor_step0["reference_order"],
                "states": selected,
            }

        results: dict[str, Any] = {"anchor": anchor_step0["result"]}
        if anchor_step0["status"] == "AWAITING_ANCHOR_REVIEW":
            report = {
                "status": "AWAITING_ANCHOR_REVIEW",
                "provider": self.provider.name,
                "anchor_mode": anchor_step0["anchor_mode"],
                "background_mode": anchor_step0["background_mode"],
                "anchor_step0": anchor_step0,
                "images": results,
            }
            self._save_state("images_report", report)
            return report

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

        report = {
            "status": "PASS",
            "provider": self.provider.name,
            "anchor_mode": anchor_step0["anchor_mode"],
            "background_mode": anchor_step0["background_mode"],
            "anchor_step0": anchor_step0,
            "images": results,
        }
        self._save_state("images_report", report)
        return report

    def stage_videos(
        self,
        *,
        force: bool = False,
        only_states: list[str] | None = None,
        dry_run: bool = False,
        confirm_anchor: bool = False,
    ) -> dict[str, Any]:
        self.ensure_dirs()
        if only_states is not None:
            target_states = list(only_states)
        elif isinstance(self.provider, LocalImportProvider):
            if self.spec.provider.use_imported_idle and self.provider.find_local_video("idle") is not None:
                target_states = list(STATE_ORDER)
            else:
                target_states = list(ACTION_STATES)
        else:
            # Prefer generating a real dynamic idle clip by default for cloud/API providers.
            target_states = list(STATE_ORDER) if self.spec.provider.use_imported_idle else list(ACTION_STATES)
        unknown = [s for s in target_states if s not in STATE_ORDER]
        if unknown:
            raise InputError(f"unknown states: {unknown}")

        anchor_img = self.anchors / "anchor.png"
        if dry_run:
            return {
                "status": "DRY_RUN",
                "provider": self.provider.name,
                "states": target_states,
                "anchor_review_required": bool(self.spec.review),
                "anchor_confirmed": self.is_anchor_confirmed() or confirm_anchor,
            }

        if confirm_anchor:
            self.confirm_anchor()
        if self.spec.review and not self.is_anchor_confirmed():
            raise QAFailure(
                "Anchor facial review confirmation is required before 9-state video generation. "
                "Inspect anchors/anchor.png and confirm with `--confirm-anchor` (or `pipeline.confirm_anchor()`).",
                details={"anchor": str(anchor_img), "review_required": True, "confirmed": False},
            )

        results: dict[str, Any] = {}
        for state in target_states:
            out_path = self.raw_dir / f"{state}.mp4"
            if not force and out_path.is_file():
                results[state] = {"ok": True, "cached": True, "path": str(out_path)}
                continue
            results[state] = self.provider.generate_video(
                state_video_prompt(self.prompts, state),
                anchor_img,
                None if (
                    self.spec.provider.kind == "minimax_h3"
                    and self.spec.provider.reference_mode == "reference_image"
                ) else anchor_img,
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
            if state == "idle" and not self.spec.provider.use_imported_idle:
                continue
            if self._find_raw_clip(state) is None and self.provider.find_local_video(state) is not None:
                raw_path = self.raw_dir / f"{state}.mp4"
                self.provider.generate_video("", Path(), None, raw_path, state=state)

    def stage_build(
        self,
        *,
        reuse_anchor: str | Path | None = None,
        make_demo: bool = True,
        engine: str | None = None,
        width: int | None = None,
        height: int | None = None,
        adapter_frames: int | None = None,
        blend_frames: int = DEFAULT_BLEND_FRAMES,
        preset: str = "medium",
    ) -> dict[str, Any]:
        self.ensure_dirs()
        self._stage_raw_inputs_if_local()

        char_id = self.spec.character_id
        master_frames = self.spec.frames
        target_engine = engine or self.spec.bake.engine
        target_width = width if width is not None else self.spec.width
        target_height = height if height is not None else self.spec.height
        target_adapter_frames = (
            adapter_frames if adapter_frames is not None else self.spec.resolved_adapter_frames
        )

        # 1. Normalize 8 action clips (plus real dynamic idle when provided)
        for state in ACTION_STATES:
            raw_clip = self._find_raw_clip(state)
            if raw_clip is None:
                raise InputError(f"missing raw action video for state={state}: {self.raw_dir / f'{state}.mp4'}")
            normalize_video(
                raw_clip,
                self.normalized_dir / f"{state}.mp4",
                frames=master_frames,
                fps=24,
                width=target_width,
                height=target_height,
                preset=preset,
            )

        raw_idle = self._find_raw_clip("idle") if self.spec.provider.use_imported_idle else None
        use_dynamic_idle = raw_idle is not None
        idle_source = "raw_dynamic" if use_dynamic_idle else "synth_idle_fallback"
        build_warnings: list[str] = [] if use_dynamic_idle else [SYNTH_IDLE_FALLBACK_WARNING]
        if use_dynamic_idle and raw_idle is not None:
            normalize_video(
                raw_idle,
                self.normalized_dir / "idle.mp4",
                frames=master_frames,
                fps=24,
                width=target_width,
                height=target_height,
                preset=preset,
            )

        # 2. Freeze common_anchor.png (start=end I2V anchor image or median composite)
        common_anchor = self.anchors / "common_anchor.png"
        if reuse_anchor:
            normalize_anchor_image(reuse_anchor, common_anchor, width=target_width, height=target_height)
            anchor_method = "reused"
            anchor_report: dict[str, Any] = {
                "status": "PASS",
                "method": anchor_method,
                "anchor": str(common_anchor),
            }
        elif self.spec.provider.anchor_image is not None:
            normalize_anchor_image(
                self.spec.provider.anchor_image,
                common_anchor,
                width=target_width,
                height=target_height,
            )
            anchor_method = "explicit_anchor"
            anchor_report = {
                "status": "PASS",
                "method": anchor_method,
                "anchor": str(common_anchor),
            }
        else:
            anchor_method = "median_composite"
            anchor_report = extract_common_anchor(
                self.normalized_dir,
                common_anchor,
                states=ACTION_STATES,
                report_out=self.qa_dir / "anchor_report.json",
                skip_face_check=True,
            )

        # 3. Prefer real dynamic idle video; fall back to synth_idle only when no raw idle exists
        idle_out = self.clips_dir / f"{char_id}_idle.mp4"
        if use_dynamic_idle:
            seamlock_clip(
                self.normalized_dir / "idle.mp4",
                common_anchor,
                idle_out,
                blend_frames=blend_frames,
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
                skip_face_check=True,
            )

        # 4. Seam-lock all 8 action clips to common_anchor.png
        for state in ACTION_STATES:
            seamlock_clip(
                self.normalized_dir / f"{state}.mp4",
                common_anchor,
                self.clips_dir / f"{char_id}_{state}.mp4",
                blend_frames=blend_frames,
                preset=preset,
                fps=24,
            )

        # 5. Deterministic ffprobe spec + lossless splice keyframe verification
        qa_report = verify_pack(
            self.pack_dir,
            anchor_path=common_anchor,
            prefix=char_id,
            frames=master_frames,
            width=target_width,
            height=target_height,
            make_demo=make_demo,
            idle_source=idle_source,
            warnings=build_warnings,
        )

        # 6. Export & verify 25fps LiveTalking adapter (auto-computed integer frames, e.g. 96->100, 73->76)
        adapter_manifest = export_adapter(
            self.pack_dir,
            self.adapter_dir,
            avatar_id=char_id,
            worker_model=target_engine,
            anchor_path=common_anchor,
            prefix=char_id,
            frames_count=target_adapter_frames,
            preset=preset,
        )
        adapter_verify = verify_adapter(
            self.pack_dir,
            avatar_id=char_id,
            engine=target_engine,
            anchor_path=common_anchor,
            frames=target_adapter_frames,
            width=target_width,
            height=target_height,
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
            "idle_source": idle_source,
            "warnings": build_warnings,
            "anchor": anchor_report,
            "qa": str(self.qa_dir / "qa_report.json"),
            "qa_status": qa_report.get("status"),
            "failed_states": qa_report.get("failed_states", []),
            "splice_preview": qa_report.get("splice_preview"),
            "visual_review_targets": qa_report.get("visual_review_targets"),
            "manifest": str(self.pack_dir / "manifest.json"),
            "adapter": str(self.adapter_dir),
            "adapter_verify": adapter_verify.get("status"),
            "adapter_report": str(self.qa_dir / "adapter_report.json"),
            "qa_summary": qa_report.get("summary"),
            "manifest_summary": manifest.get("qa_summary"),
        }
        self._save_state("build_report", result)
        if qa_report.get("status") != "PASS":
            raise QAFailure("pack spec verification failed", details=qa_report)
        if adapter_verify.get("status") != "PASS":
            raise QAFailure("25fps adapter verification failed", details=adapter_verify)
        return result

    def stage_rebuild(
        self,
        *,
        only_states: list[str],
        engine: str | None = None,
        width: int | None = None,
        height: int | None = None,
        adapter_frames: int | None = None,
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
        target_width = width if width is not None else self.spec.width
        target_height = height if height is not None else self.spec.height
        target_adapter_frames = (
            adapter_frames if adapter_frames is not None else self.spec.resolved_adapter_frames
        )
        self._stage_raw_inputs_if_local()
        for state in only_states:
            raw_clip = (
                self._find_raw_clip(state)
                if (state != "idle" or self.spec.provider.use_imported_idle)
                else None
            )
            if state == "idle" and raw_clip is None:
                synth_idle(
                    common_anchor,
                    self.clips_dir / f"{char_id}_idle.mp4",
                    frames=self.spec.frames,
                    fps=24,
                    preset=preset,
                    skip_face_check=True,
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
                    width=target_width,
                    height=target_height,
                    preset=preset,
                )
                seamlock_clip(
                    norm,
                    common_anchor,
                    self.clips_dir / f"{char_id}_{state}.mp4",
                    blend_frames=blend_frames,
                    preset=preset,
                    fps=24,
                )

        target_engine = engine or self.spec.bake.engine
        use_dynamic_idle = (
            self.spec.provider.use_imported_idle and self._find_raw_clip("idle") is not None
        )
        idle_source = "raw_dynamic" if use_dynamic_idle else "synth_idle_fallback"
        rebuild_warnings: list[str] = [] if use_dynamic_idle else [SYNTH_IDLE_FALLBACK_WARNING]
        qa_report = verify_pack(
            self.pack_dir,
            anchor_path=common_anchor,
            prefix=char_id,
            frames=self.spec.frames,
            width=target_width,
            height=target_height,
            idle_source=idle_source,
            warnings=rebuild_warnings,
        )
        adapter_manifest = export_adapter(
            self.pack_dir,
            self.adapter_dir,
            avatar_id=char_id,
            worker_model=target_engine,
            anchor_path=common_anchor,
            prefix=char_id,
            frames_count=target_adapter_frames,
            preset=preset,
        )
        adapter_verify = verify_adapter(
            self.pack_dir,
            avatar_id=char_id,
            engine=target_engine,
            anchor_path=common_anchor,
            frames=target_adapter_frames,
            width=target_width,
            height=target_height,
            preset=preset,
        )
        build_manifest(
            self.pack_dir,
            character_id=char_id,
            qa_report=qa_report,
            adapter_report=adapter_manifest,
            adapter_verify=adapter_verify,
            provider_kind=self.provider.name,
            idle_source="raw_dynamic_idle" if use_dynamic_idle else "procedural_idle",
            seam_lock_frames=blend_frames,
            anchor_method="reused",
        )
        if qa_report.get("status") != "PASS" or adapter_verify.get("status") != "PASS":
            raise QAFailure("rebuild QA failed", details={"qa": qa_report, "adapter": adapter_verify})
        return {
            "status": "PASS",
            "rebuilt_states": only_states,
            "idle_source": idle_source,
            "warnings": rebuild_warnings,
            "qa_status": qa_report["status"],
            "splice_preview": qa_report.get("splice_preview"),
            "adapter_verify": adapter_verify["status"],
        }

    def doctor(self) -> dict[str, Any]:
        checks: dict[str, Any] = {
            "ffmpeg": shutil.which("ffmpeg"),
            "ffprobe": shutil.which("ffprobe"),
            "provider": self.provider.doctor(),
            "spec": {
                "character_id": self.spec.character_id,
                "provider_kind": self.spec.provider.kind,
                "anchor_mode": self.spec.anchor_mode,
                "resolved_anchor_mode": self.spec.resolved_anchor_mode,
                "background_image": str(self.spec.resolved_background_image)
                if self.spec.resolved_background_image is not None
                else None,
                "background_mode": "custom_background"
                if self.spec.resolved_background_image is not None
                else "default_studio",
                "width": self.spec.width,
                "height": self.spec.height,
                "frames": self.spec.frames,
                "adapter_frames": self.spec.resolved_adapter_frames,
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
