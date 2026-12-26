from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .adapter import export_adapter, verify_adapter
from .anchor import (
    align_anchor_to_video_domain,
    check_green_screen_corners,
    extract_common_anchor,
    normalize_anchor_image,
    normalize_fullbody_framing,
    postprocess_hologram_anchor,
    synth_idle,
)
from .dashscope_anchor import render_studio_relight_backdrop
from .errors import InputError, QAFailure
from .jobs import JobLedger
from .manifest import build_manifest, write_sha256sums
from .talkalive_bundle import export_talkalive_bundle
from .media import (
    check_video_background_stability,
    check_video_mouth_closure,
    check_video_tail_convergence,
    normalize_fps_value,
    normalize_video,
    resolve_auto_edge_trim,
    sha256_file,
    strip_audio_inplace,
    video_info,
)
from .precheck import precheck_anchor, precheck_photo, precheck_source_photo
from .presets import PRESET_REGISTRY
from .prompts import (
    anchor_prompt,
    build_anchor_prompt_plan,
    compile_video_prompt,
    load_prompts,
    state_image_prompt,
    state_video_prompt,
)
from .providers import LocalImportProvider, create_provider
from .scenes import (
    resolve_standard_template,
    scene_emotion_routing,
    scene_splice_sequence,
)
from .seamlock import DEFAULT_BLEND_FRAMES, seamlock_clip
from .spec import ACTION_STATES, SYNTH_IDLE_FALLBACK_WARNING, ProjectSpec, ProviderConfig, STATE_ORDER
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
        self.state_order = list(spec.states)
        self.action_states = [s for s in self.state_order if s != "idle"]
        self.prompts = load_prompts(scene_preset=spec.scene_preset)
        self.provider = create_provider(spec)
        self._image_provider = (
            create_provider(spec, config_override=spec.image_provider)
            if spec.image_provider is not None
            else None
        )
        self._video_provider = (
            create_provider(spec, config_override=spec.video_provider)
            if spec.video_provider is not None
            else None
        )
        self.jobs_ledger = JobLedger(self.state_dir / "jobs.json")

    @property
    def image_provider(self):
        return self._image_provider if self._image_provider is not None else self.provider

    @property
    def video_provider(self):
        return self._video_provider if self._video_provider is not None else self.provider

    def _unit_cost_usd(self, cfg: ProviderConfig, *, stage: str) -> float:
        override = (
            cfg.estimated_cost_usd_per_image
            if stage == "image"
            else cfg.estimated_cost_usd_per_video
        )
        if stage == "image" and self.spec.uses_dashscope_anchor:
            if override is None:
                return 0.10  # Conservative one-edit estimate including an optional second reference.
            if override <= 0:
                raise InputError("DashScope image cost must be positive")
        if override is not None:
            if self.spec.agent_goal and (not math.isfinite(override) or override < 0):
                raise InputError("Agent unit costs must be finite and nonnegative")
            return max(0.0, float(override))
        preset_meta = PRESET_REGISTRY.get(cfg.kind) or {}
        key = "estimated_cost_usd_per_image" if stage == "image" else "estimated_cost_usd_per_video"
        return max(0.0, float(preset_meta.get(key, 0.0)))

    def _budget_limit(self, override: float | None) -> float | None:
        if not self.spec.agent_goal:
            return override if override is not None else self.spec.max_cost_usd
        limits = [v for v in (override, self.spec.max_cost_usd) if v is not None]
        if any(not math.isfinite(v) or v < 0 for v in limits):
            raise InputError("An agent budget must be a finite nonnegative amount")
        return min(limits, default=0.0)

    def _check_budget(self, estimated_cost: float, max_cost_usd: float | None, *, stage: str) -> None:
        limit = self._budget_limit(max_cost_usd)
        if self.spec.agent_goal:
            cfg = (self.spec.effective_video_provider_config if stage == "videos"
                   else self.spec.effective_image_provider_config)
            if cfg.kind == "google_gflow" and (cfg.max_credits or 0) <= 0:
                raise InputError("Google Flow requires explicit positive max_credits in the agent brief")
        if limit is not None and estimated_cost > float(limit) + 1e-9:
            raise InputError(
                f"budget hard gate triggered for {stage}: estimated ${estimated_cost:.2f} "
                f"exceeds --max-cost-usd=${float(limit):.2f}",
                details={
                    "stage": stage,
                    "estimated_cost_usd": round(estimated_cost, 4),
                    "max_cost_usd": float(limit),
                },
            )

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
        return precheck_photo(
            self.spec.source_photo,
            skip_cv=skip_cv,
            avatar_style=self.spec.avatar_style,
        )

    @property
    def anchor_confirmation_path(self) -> Path:
        return self.state_dir / "anchor_confirmed.json"

    def _agent_brief_hash(self) -> str:
        """Bind the effective spec and templates without writing provider settings to disk."""
        spec = self.spec
        source = spec.effective_image_provider_config.anchor_image or spec.provider.anchor_image or spec.source_photo
        plan = self.anchor_plan()
        inputs: list[Path | None] = [source, spec.resolved_background_image]
        if plan.get("use_standard_template") and plan.get("standard_template_path"):
            inputs.append(Path(plan["standard_template_path"]))
        try:
            payload = [spec.model_dump(mode="json"), self.prompts, plan, [sha256_file(p) for p in inputs if p]]
        except OSError as exc:
            raise QAFailure("Agent input unavailable. Review the brief again.") from exc
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def _agent_review(self, *, sample: bool = False) -> dict[str, str]:
        """Validate artifacts against the existing step reports before accepting the next approval."""
        name = "videos_report" if sample else "anchor_report"
        try:
            saved = json.loads((self.state_dir / f"{name}.json").read_text(encoding="utf-8"))
            review = {"brief": self._agent_brief_hash(), "anchor": sha256_file(self.anchors / "anchor.png")}
            if sample:
                review["welcome"] = sha256_file(self.raw_dir / "welcome.mp4")
            if isinstance(saved, dict) and saved.get("agent_review") == review:
                return review
        except (OSError, ValueError):
            pass
        raise QAFailure(f"Missing or changed {name} inputs or output. Review the current files before continuing.")

    def is_anchor_confirmed(self) -> bool:
        if not self.anchor_confirmation_path.is_file():
            return False
        try:
            data = json.loads(self.anchor_confirmation_path.read_text(encoding="utf-8"))
            return bool(data.get("confirmed")) and (
                not self.spec.agent_goal or data.get("agent_review") == self._agent_review()
            )
        except Exception:
            return False

    def confirm_anchor(self, *, note: str = "") -> dict[str, Any]:
        self.ensure_dirs()
        payload = {
            "confirmed": True,
            "anchor": str(self.anchors / "anchor.png"),
            "note": note,
        }
        if self.spec.agent_goal:
            payload["agent_review"] = self._agent_review()
        self._save_state("anchor_confirmed", payload)
        return payload

    def anchor_plan(self) -> dict[str, Any]:
        img_cfg = self.spec.effective_image_provider_config
        return build_anchor_prompt_plan(
            self.prompts,
            anchor_mode=self.spec.anchor_mode,
            source_photo=self.spec.source_photo,
            background_image=self.spec.resolved_background_image,
            anchor_image=self.spec.provider.anchor_image,
            framing=self.spec.framing,
            dashscope_finish=self.spec.portrait_finish if self.spec.uses_dashscope_anchor else None,
            background_preset=self.spec.background_preset,
            scene_preset=self.spec.scene_preset,
            anchor_pose=self.spec.anchor_pose,
            use_standard_template=self.spec.use_standard_template,
            provider_kind=img_cfg.kind,
            image_model=img_cfg.image_model if img_cfg.kind == "aliyun_dashscope" else None,
            use_relight_backdrop=self.spec.use_relight_backdrop,
            width=self.spec.width,
            height=self.spec.height,
            avatar_style=self.spec.avatar_style,
            casting_archetype=self.spec.casting_archetype,
            casting_pose=self.spec.casting_pose,
            casting_pose_description=self.spec.casting_pose_description,
            casting_subject=self.spec.casting_subject,
            casting_background=self.spec.casting_background,
            casting_framing_ratios=self.spec.casting_framing_ratios,
        )

    def _postprocess_cast_anchor(self, target: Path, *, step_result: dict[str, Any], bg_preset: str) -> dict[str, Any]:
        """Deterministically align framing and clean #000000 backdrops for zero-photo cast anchors."""
        hr, fr, br = self.spec.casting_framing_ratios or (0.04, 0.92, 0.04)
        if bg_preset in {"hologram_pure_black", "hologram_dark"} or (
            bg_preset == "studio_white" and self.spec.framing == "full_body"
        ):
            if "postprocess" in step_result:
                return step_result["postprocess"]
            master_path = target.with_name(f"{target.stem}_master.png")
            if not master_path.is_file():
                shutil.copy2(target, master_path)
            return postprocess_hologram_anchor(
                master_path,
                target,
                framing=self.spec.framing,
                background_preset=bg_preset,
                width=self.spec.width,
                height=self.spec.height,
                target_fullbody_height_ratio=fr,
                avatar_style=self.spec.avatar_style,
            )
        if self.spec.framing == "full_body":
            return normalize_fullbody_framing(
                target,
                target,
                width=self.spec.width,
                height=self.spec.height,
                headroom_ratio=hr,
                target_fill_ratio=fr,
                footroom_ratio=br,
            )
        return {"aligned": False, "reason": "non_full_body_cast"}

    @staticmethod
    def _build_candidate_grid(candidate_paths: list[Path], grid_path: Path) -> Path | None:
        import cv2
        import numpy as np

        imgs = []
        for p in candidate_paths:
            im = cv2.imread(str(p), cv2.IMREAD_COLOR)
            if im is not None:
                imgs.append(cv2.resize(im, (540, 960), interpolation=cv2.INTER_AREA))
        if not imgs:
            return None
        if len(imgs) <= 2:
            grid = np.hstack(imgs)
        else:
            while len(imgs) < 4:
                imgs.append(np.zeros_like(imgs[0]))
            top = np.hstack(imgs[:2])
            bot = np.hstack(imgs[2:4])
            grid = np.vstack([top, bot])
        grid_path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(grid_path), grid, [cv2.IMWRITE_JPEG_QUALITY, 92])
        return grid_path

    def stage_anchor(
        self,
        *,
        force: bool = False,
        dry_run: bool = False,
        skip_cv: bool = True,
        confirm_brief: bool = False,
        confirm_anchor: bool = False,
        max_cost_usd: float | None = None,
        candidates: int = 1,
    ) -> dict[str, Any]:
        """Step 0: prepare the standard 9:16 portrait anchor via upload, template edit, or zero-photo cast."""
        if candidates < 1 or candidates > 4:
            raise InputError("candidates must be between 1 and 4")
        self.ensure_dirs()
        plan = self.anchor_plan()
        resolved_mode = plan["anchor_mode"]
        if candidates > 1 and resolved_mode != "cast":
            raise InputError("--candidates > 1 is only supported in anchor_mode='cast'")
        bg = self.spec.resolved_background_image
        bg_mode = plan["background_mode"]
        anchor_out = self.anchors / "anchor.png"
        img_provider = self.image_provider
        img_cfg = self.spec.effective_image_provider_config
        needs_generate = (
            (resolved_mode == "cast" and candidates > 1)
            or (resolved_mode in {"generate", "cast"} and (force or not anchor_out.is_file()))
        )
        planned_calls = (candidates if resolved_mode == "cast" else 1) if needs_generate else 0
        est_cost = self._unit_cost_usd(img_cfg, stage="image") * planned_calls
        eff_limit = self._budget_limit(max_cost_usd)
        budget_ok = eff_limit is None or est_cost <= float(eff_limit) + 1e-9

        if dry_run:
            return {
                "status": "DRY_RUN",
                "provider": img_provider.name,
                "image_model": img_cfg.image_model,
                "anchor": str(anchor_out),
                "candidates": candidates,
                "planned_image_calls": planned_calls,
                "estimated_cost_usd": round(est_cost, 4),
                "max_cost_usd": eff_limit,
                "budget_ok": budget_ok,
                **plan,
            }

        if confirm_brief and not self.spec.agent_goal:
            raise InputError("--confirm-brief requires agent_goal in the project spec")
        resuming_dashscope_anchor = False
        if self.spec.agent_goal:
            if not confirm_brief or confirm_anchor:
                raise QAFailure("Wait for the user's brief approval. Run images --confirm-brief alone.")
            brief_hash = self._agent_brief_hash()
            if self.spec.uses_dashscope_anchor and not force:
                attempt_file = self.state_dir / "anchor_attempt.json"
                if (
                    attempt_file.is_file()
                    and not any(self.anchors.iterdir())
                    and not any(self.raw_dir.iterdir())
                    and self.jobs_ledger.get_resumable_id("image:anchor", provider=img_provider.name)
                ):
                    try:
                        saved_attempt = json.loads(attempt_file.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        saved_attempt = {}
                    if isinstance(saved_attempt, dict) and saved_attempt.get("brief") == brief_hash:
                        resuming_dashscope_anchor = True
            if not resuming_dashscope_anchor and any(any(path.iterdir()) for path in (self.anchors, self.raw_dir, self.state_dir)):
                raise QAFailure("Agent outputs already exist. Resume at review or use a new output directory.")

        source_precheck: dict[str, Any] | None = None
        if resolved_mode == "upload":
            src = img_cfg.anchor_image or self.spec.provider.anchor_image or self.spec.source_photo
            if src is None:
                raise InputError(
                    "anchor_mode='upload' requires provider.anchor_image (or source_photo) to be set"
                )
            src_path = Path(src)
            if not src_path.is_file():
                raise InputError(f"uploaded anchor image not found: {src_path}")
            source_precheck = precheck_photo(
                src_path,
                skip_cv=skip_cv,
                avatar_style=self.spec.avatar_style,
            )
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
        elif resolved_mode == "cast":
            cast_bg_key = plan.get("casting_background") or plan["background_preset"]
            if candidates > 1:
                self._check_budget(est_cost, max_cost_usd, stage="anchor_candidates")
                cand_dir = self.anchors / "candidates"
                cand_dir.mkdir(parents=True, exist_ok=True)
                cand_paths: list[Path] = []
                cand_results: list[dict[str, Any]] = []
                gs_qc_list: list[dict[str, Any]] = []
                gs_warnings: list[str] = []
                for idx in range(1, candidates + 1):
                    cand_path = cand_dir / f"cand_{idx}.png"
                    if force or not cand_path.is_file():
                        res = img_provider.generate_image(
                            plan["positive_prompt"],
                            [],
                            cand_path,
                            state="anchor",
                            background_mode="default_studio",
                            framing=self.spec.framing,
                            background_preset=cast_bg_key,
                            use_standard_template=False,
                            zero_ref=True,
                            avatar_style=self.spec.avatar_style,
                            force=force,
                            jobs_ledger=self.jobs_ledger,
                            job_key=f"image:anchor_cand_{idx}",
                            negative_prompt="; ".join(plan["negative_constraints"]),
                            width=self.spec.width,
                            height=self.spec.height,
                        )
                        pp_meta = self._postprocess_cast_anchor(cand_path, step_result=res, bg_preset=cast_bg_key)
                        res = {**res, "postprocess": pp_meta}
                    else:
                        res = {"ok": True, "mode": "cast", "cached": True, "path": str(cand_path)}
                    if cast_bg_key == "green_screen" and cand_path.is_file():
                        gs_qc = check_green_screen_corners(cand_path)
                        res = {**res, "green_screen_qc": gs_qc}
                        gs_qc_list.append({"candidate": str(cand_path), **gs_qc})
                        for w in gs_qc.get("warnings") or []:
                            gs_warnings.append(f"{cand_path.name}: {w}")
                        if gs_qc.get("warning"):
                            gs_warnings.append(f"{cand_path.name}: {gs_qc['warning']}")
                    cand_paths.append(cand_path)
                    cand_results.append(res)
                grid_path = self._build_candidate_grid(cand_paths, cand_dir / "grid.jpg")
                report: dict[str, Any] = {
                    "status": "AWAITING_ANCHOR_REVIEW",
                    "provider": img_provider.name,
                    "anchor": str(anchor_out),
                    "anchor_mode": "cast",
                    "requested_anchor_mode": self.spec.anchor_mode,
                    "background_mode": bg_mode,
                    "background_preset": cast_bg_key,
                    "reference_order": [],
                    "reference_images": [],
                    "positive_prompt": plan["positive_prompt"],
                    "negative_constraints": plan["negative_constraints"],
                    "candidates": [str(p) for p in cand_paths],
                    "candidate_grid": str(grid_path) if grid_path else None,
                    "source_precheck": None,
                    "review_gate": {
                        "required": True,
                        "confirmed": False,
                        "message": "Select one candidate from candidates/grid.jpg, copy it to anchors/anchor.png, then confirm before video generation.",
                    },
                    "result": {"ok": True, "mode": "cast", "candidates": cand_results},
                }
                if cast_bg_key == "green_screen":
                    report["green_screen_qc"] = {"candidates": gs_qc_list}
                if gs_warnings:
                    report["warnings"] = gs_warnings
                self._save_state("anchor_report", report)
                return report

            if force or not anchor_out.is_file():
                if not resuming_dashscope_anchor:
                    self._check_budget(est_cost, max_cost_usd, stage="anchor")
                step_result = img_provider.generate_image(
                    plan["positive_prompt"],
                    [],
                    anchor_out,
                    state="anchor",
                    background_mode="default_studio",
                    framing=self.spec.framing,
                    background_preset=cast_bg_key,
                    use_standard_template=False,
                    zero_ref=True,
                    avatar_style=self.spec.avatar_style,
                    force=force,
                    jobs_ledger=self.jobs_ledger,
                    job_key="image:anchor",
                    negative_prompt="; ".join(plan["negative_constraints"]),
                    width=self.spec.width,
                    height=self.spec.height,
                )
                pp_meta = self._postprocess_cast_anchor(anchor_out, step_result=step_result, bg_preset=cast_bg_key)
                step_result = {**step_result, "postprocess": pp_meta}
            else:
                step_result = {"ok": True, "mode": "cast", "cached": True, "path": str(anchor_out)}
        else:
            if self.spec.source_photo is not None and not Path(self.spec.source_photo).is_file():
                raise InputError(f"source_photo not found: {self.spec.source_photo}")
            if bg is not None and not Path(bg).is_file():
                raise InputError(f"background_image not found: {bg}")
            if self.spec.source_photo is None and not isinstance(img_provider, LocalImportProvider):
                raise InputError("anchor_mode='generate' requires source_photo to be set")

            refs: list[Path] = []
            for ref_item in plan.get("reference_images") or []:
                role = ref_item.get("role")
                if role == "source_photo":
                    if self.spec.source_photo is not None:
                        refs.append(Path(self.spec.source_photo))
                elif role == "standard_template":
                    refs.append(
                        resolve_standard_template(
                            plan.get("scene_preset") or self.spec.scene_preset,
                            framing=self.spec.framing,
                            anchor_pose=plan.get("anchor_pose") or self.spec.anchor_pose,
                            background_preset=None if bg is not None else plan.get("background_preset"),
                        )
                    )
                elif role == "background_image":
                    if bg is not None:
                        refs.append(Path(bg))
                elif role == "studio_relight_backdrop":
                    relight_bg = render_studio_relight_backdrop(
                        plan["background_preset"],
                        self.work_dir / f"relight_backdrop_{plan['background_preset']}.png",
                    )
                    refs.append(relight_bg)

            if self.spec.uses_dashscope_anchor:
                source_precheck = precheck_source_photo(
                    refs[0],
                    skip_cv=skip_cv,
                    avatar_style=self.spec.avatar_style,
                )
                if source_precheck["status"] == "FAIL":
                    raise QAFailure("Source photo failed precheck. Replace it before submitting.", details=source_precheck)
            if force or not anchor_out.is_file():
                if not resuming_dashscope_anchor:
                    self._check_budget(est_cost, max_cost_usd, stage="anchor")
                if self.spec.uses_dashscope_anchor and not resuming_dashscope_anchor:
                    # Leave the marker after a timeout. A paid POST may already have succeeded.
                    try:
                        with (self.state_dir / "anchor_attempt.json").open("x", encoding="utf-8") as attempt:
                            json.dump({"brief": brief_hash}, attempt)
                    except FileExistsError:
                        raise QAFailure("Another anchor attempt already exists. Check its status.") from None
                extra_img_kwargs: dict[str, Any] = {
                    "framing": self.spec.framing,
                    "background_preset": plan["background_preset"],
                    "use_standard_template": bool(plan.get("use_standard_template")),
                    "avatar_style": self.spec.avatar_style,
                    "force": force,
                }
                # Always thread the ledger so every provider call is recorded in state/jobs.json
                # (duplicate-charge guard), not only the DashScope guided-anchor flow.
                extra_img_kwargs.update({"jobs_ledger": self.jobs_ledger, "job_key": "image:anchor"})
                if self.spec.uses_dashscope_anchor:
                    extra_img_kwargs["qwen_anchor"] = True
                step_result = img_provider.generate_image(
                    plan["positive_prompt"],
                    refs,
                    anchor_out,
                    state="anchor",
                    background_mode=bg_mode,
                    **extra_img_kwargs,
                    negative_prompt="; ".join(plan["negative_constraints"]),
                    width=self.spec.width,
                    height=self.spec.height,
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
            avatar_style=self.spec.avatar_style,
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
            "provider": img_provider.name,
            "anchor": str(anchor_out),
            "anchor_mode": resolved_mode,
            "requested_anchor_mode": self.spec.anchor_mode,
            "background_mode": bg_mode,
            "background_preset": plan["background_preset"],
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
        effective_bg_key = plan.get("casting_background") or plan["background_preset"]
        if effective_bg_key == "green_screen" and anchor_out.is_file():
            gs_qc = check_green_screen_corners(anchor_out)
            report["green_screen_qc"] = gs_qc
            gs_warns = list(gs_qc.get("warnings") or [])
            if gs_qc.get("warning"):
                gs_warns.append(str(gs_qc["warning"]))
            if gs_warns:
                report.setdefault("warnings", []).extend(gs_warns)
        if self.spec.agent_goal:
            report["agent_review"] = {"brief": brief_hash, "anchor": sha256_file(anchor_out)}
            if self.spec.uses_dashscope_anchor:
                report["generation_parameters"] = plan["generation_parameters"]
                report["portrait_finish"] = plan["portrait_finish"]
        self._save_state("anchor_report", report)
        return report

    def stage_images(
        self,
        *,
        force: bool = False,
        only_states: list[str] | None = None,
        dry_run: bool = False,
        skip_cv: bool = True,
        confirm_brief: bool = False,
        confirm_anchor: bool = False,
        anchor_only: bool = True,
        generate_state_images: bool = False,
        max_cost_usd: float | None = None,
        candidates: int = 1,
    ) -> dict[str, Any]:
        """Step 0: generate/prepare anchors/anchor.png only by default (prevents 9x image billing).

        Pass `generate_state_images=True` (or `anchor_only=False`) to also generate per-state keyframes.
        """
        self.ensure_dirs()
        selected = only_states or list(self.state_order)
        unknown = [s for s in selected if s not in self.state_order]
        if unknown:
            raise InputError(f"unknown states: {unknown}")

        effective_anchor_only = False if generate_state_images else bool(anchor_only)
        if self.spec.agent_goal and not effective_anchor_only:
            raise InputError("Agent images is limited to one anchor. Omit --generate-state-images.")
        img_provider = self.image_provider
        img_cfg = self.spec.effective_image_provider_config
        anchor_out = self.anchors / "anchor.png"

        anchor_step0 = self.stage_anchor(
            force=force,
            dry_run=dry_run,
            skip_cv=skip_cv,
            confirm_brief=confirm_brief,
            confirm_anchor=confirm_anchor,
            max_cost_usd=max_cost_usd,
            candidates=candidates,
        )
        if dry_run:
            unit_img = self._unit_cost_usd(img_cfg, stage="image")
            planned_state_calls = (
                0
                if effective_anchor_only
                else sum(1 for st in selected if force or not (self.states_dir / f"{st}.png").is_file())
            )
            anchor_cost = float(anchor_step0.get("estimated_cost_usd") or 0.0)
            total_est = anchor_cost + planned_state_calls * unit_img
            eff_limit = self._budget_limit(max_cost_usd)
            anchor_calls = int(
                anchor_step0.get(
                    "planned_image_calls",
                    candidates if anchor_step0["anchor_mode"] == "cast" else (1 if anchor_step0["anchor_mode"] == "generate" else 0),
                )
            )
            return {
                "status": "DRY_RUN",
                "provider": img_provider.name,
                "image_model": img_cfg.image_model,
                "anchor": str(anchor_out),
                "anchor_only": effective_anchor_only,
                **({"generation_parameters": anchor_step0["generation_parameters"]}
                   if "generation_parameters" in anchor_step0 else {}),
                "anchor_mode": anchor_step0["anchor_mode"],
                "background_mode": anchor_step0["background_mode"],
                "reference_order": anchor_step0["reference_order"],
                "states": [] if effective_anchor_only else selected,
                "planned_image_calls": anchor_calls + planned_state_calls,
                "estimated_cost_usd": round(total_est, 4),
                "max_cost_usd": eff_limit,
                "budget_ok": eff_limit is None or total_est <= float(eff_limit) + 1e-9,
            }

        results: dict[str, Any] = {"anchor": anchor_step0["result"]}
        if effective_anchor_only or anchor_step0["status"] == "AWAITING_ANCHOR_REVIEW":
            report = {
                "status": anchor_step0["status"],
                "provider": img_provider.name,
                "anchor_only": effective_anchor_only,
                "anchor_mode": anchor_step0["anchor_mode"],
                "background_mode": anchor_step0["background_mode"],
                "anchor_step0": anchor_step0,
                "images": results,
            }
            self._save_state("images_report", report)
            return report

        pending_states = [s for s in selected if force or not (self.states_dir / f"{s}.png").is_file()]
        est_state_cost = len(pending_states) * self._unit_cost_usd(img_cfg, stage="image")
        self._check_budget(est_state_cost, max_cost_usd, stage="state_images")

        for state in selected:
            out_path = self.states_dir / f"{state}.png"
            if not force and out_path.is_file():
                results[state] = {"ok": True, "cached": True, "path": str(out_path)}
                continue
            results[state] = img_provider.generate_image(
                state_image_prompt(self.prompts, state),
                [anchor_out],
                out_path,
                state=state,
                width=self.spec.width,
                height=self.spec.height,
                jobs_ledger=self.jobs_ledger,
                job_key=f"image:{state}",
                force=force,
            )

        report = {
            "status": "PASS",
            "provider": img_provider.name,
            "anchor_only": False,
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
        confirm_sample: bool = False,
        max_cost_usd: float | None = None,
    ) -> dict[str, Any]:
        self.ensure_dirs()
        vid_provider = self.video_provider
        vid_cfg = self.spec.effective_video_provider_config

        # P0 pre-flight guard: block invalid video auth (e.g. VERTEX_API_KEY Express Mode)
        # even during --dry-run so users never get a surprise failure mid-batch.
        if hasattr(vid_provider, "check_video_preflight"):
            vid_provider.check_video_preflight()

        if only_states is not None:
            target_states = list(only_states)
        elif isinstance(vid_provider, LocalImportProvider):
            if vid_cfg.use_imported_idle and vid_provider.find_local_video("idle") is not None:
                target_states = list(self.state_order)
            else:
                target_states = list(self.action_states)
        else:
            # Prefer generating a real dynamic idle clip by default for cloud/API providers.
            target_states = list(self.state_order) if vid_cfg.use_imported_idle else list(self.action_states)
        unknown = [s for s in target_states if s not in self.state_order]
        if unknown:
            raise InputError(f"unknown states: {unknown}")

        goal = self.spec.agent_goal
        if confirm_sample and goal != "pack":
            raise InputError("--confirm-sample requires agent_goal=pack")
        if goal:
            if goal == "anchor":
                raise InputError("agent_goal=anchor does not authorize video generation")
            if confirm_sample and only_states is None:
                target_states = [s for s in target_states if s != "welcome"]
            if goal == "sample" and dry_run and only_states is None:
                target_states = ["welcome"]
            if not dry_run:
                if not target_states or len(set(target_states)) != len(target_states):
                    raise InputError("Choose a non-empty set of distinct states")
                if force and (
                    not confirm_sample or len(target_states) != 1
                    or not (self.raw_dir / f"{target_states[0]}.mp4").is_file()
                    or self.jobs_ledger.get_resumable_id(f"video:{target_states[0]}")
                ):
                    raise InputError("--force is limited to one approved repair after sample review")
                if confirm_sample:
                    if confirm_anchor or "welcome" in target_states:
                        raise InputError("Review the sample separately. Omit --confirm-anchor and welcome.")
                    review = self._agent_review(sample=True)
                else:
                    if not confirm_anchor or target_states != ["welcome"]:
                        raise QAFailure("Run --only-states welcome --confirm-anchor, then review before --confirm-sample.")
                    if (self.raw_dir / "welcome.mp4").exists() or (self.state_dir / "videos_report.json").exists():
                        raise QAFailure("A sample already exists. Review it before continuing.")
                    review = self._agent_review()

        anchor_img = self.anchors / "anchor.png"
        pending_billable_states: list[str] = []
        resumable_states: list[str] = []
        for state in target_states:
            out_path = self.raw_dir / f"{state}.mp4"
            if not force and out_path.is_file():
                continue
            if not force and self.jobs_ledger.get_resumable_id(
                f"video:{state}", provider=vid_provider.name
            ):
                resumable_states.append(state)
                continue
            pending_billable_states.append(state)

        unit_vid_cost = self._unit_cost_usd(vid_cfg, stage="video")
        est_cost = len(pending_billable_states) * unit_vid_cost
        eff_limit = self._budget_limit(max_cost_usd)
        budget_ok = eff_limit is None or est_cost <= float(eff_limit) + 1e-9

        if dry_run:
            return {
                "status": "DRY_RUN",
                "provider": vid_provider.name,
                "video_model": vid_cfg.video_model,
                "duration": vid_cfg.duration,
                "frames": self.spec.frames,
                "adapter_frames": self.spec.resolved_adapter_frames,
                "states": target_states,
                "pending_billable_states": pending_billable_states,
                "resumable_states": resumable_states,
                "jobs_ledger": str(self.jobs_ledger.path),
                "estimated_cost_usd": round(est_cost, 4),
                "max_cost_usd": eff_limit,
                "budget_ok": budget_ok,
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

        self._check_budget(est_cost, max_cost_usd, stage="videos")

        resolution_str = f"{self.spec.width}x{self.spec.height}"
        has_custom_bg = self.spec.resolved_background_image is not None
        bg_preset = self.spec.effective_background_preset
        results: dict[str, Any] = {}
        background_checks: dict[str, Any] = {}
        mouth_closure_checks: dict[str, Any] = {}
        tail_convergence_checks: dict[str, Any] = {}
        background_warnings: list[str] = []
        mouth_closure_warnings: list[str] = []
        for state in target_states:
            out_path = self.raw_dir / f"{state}.mp4"
            job_key = f"video:{state}"
            if not force and out_path.is_file():
                bg_check = check_video_background_stability(
                    out_path,
                    background_preset=bg_preset,
                    has_custom_background=has_custom_bg,
                )
                mouth_check = check_video_mouth_closure(
                    out_path,
                    avatar_style=self.spec.avatar_style,
                    lip_mode=self.spec.effective_lip_mode,
                )
                tail_check = check_video_tail_convergence(out_path)
                background_checks[state] = bg_check
                mouth_closure_checks[state] = mouth_check
                tail_convergence_checks[state] = tail_check
                if bg_check.get("status") == "FAIL":
                    background_warnings.append(
                        f"[BACKGROUND_JUMP_FAIL] state={state}: max_corner_jump={bg_check.get('max_corner_jump')}, "
                        f"mid_max_channel_mean={bg_check.get('mid_max_channel_mean')} "
                        f"(preset={bg_preset}) — 检测到首帧与中段背景发生跳变/闪变，请先排查样片背景锁，切勿盲目继续跑剩余 8 态！"
                    )
                if mouth_check.get("status") == "FAIL":
                    mouth_closure_warnings.append(
                        f"[MOUTH_OPEN_FAIL] state={state}: max_dark_cavity_ratio={mouth_check.get('max_dark_cavity_ratio')}, "
                        f"p90_dark_cavity_ratio={mouth_check.get('p90_dark_cavity_ratio')}, peak_frame={mouth_check.get('peak_frame')} "
                        f"— 检测到张嘴/说话动作，请勿直接入包，需调整提示词或重生成该态！"
                    )
                results[state] = {
                    "ok": True,
                    "cached": True,
                    "path": str(out_path),
                    "background_check": bg_check,
                    "mouth_closure": mouth_check,
                    "tail_convergence": tail_check,
                }
                continue
            if force:
                self.jobs_ledger.clear(job_key)
            pos_prompt, neg_prompt = compile_video_prompt(
                self.prompts,
                state,
                duration_s=vid_cfg.duration,
                resolution=resolution_str,
                provider_kind=vid_provider.name,
                background_preset=bg_preset,
                has_custom_background=has_custom_bg,
                avatar_style=self.spec.avatar_style,
                lip_mode=self.spec.lip_mode,
            )
            res = vid_provider.generate_video(
                pos_prompt,
                anchor_img,
                None
                if (vid_cfg.kind == "minimax_h3" and vid_cfg.reference_mode == "reference_image")
                else anchor_img,
                out_path,
                state=state,
                negative_prompt=neg_prompt,
                jobs_ledger=self.jobs_ledger,
                job_key=job_key,
                force=force,
            )
            # Losslessly strip any audio stream from raw/<state>.mp4 (-an -c:v copy)
            # so every base avatar clip is 100% silent regardless of upstream provider.
            if out_path.is_file() and out_path.stat().st_size >= 256:
                stripped = strip_audio_inplace(out_path)
                if isinstance(res, dict):
                    res["audio_stripped"] = stripped
            bg_check = check_video_background_stability(
                out_path,
                background_preset=bg_preset,
                has_custom_background=has_custom_bg,
            )
            mouth_check = check_video_mouth_closure(
                out_path,
                avatar_style=self.spec.avatar_style,
                lip_mode=self.spec.effective_lip_mode,
            )
            tail_check = check_video_tail_convergence(out_path)
            background_checks[state] = bg_check
            mouth_closure_checks[state] = mouth_check
            tail_convergence_checks[state] = tail_check
            if isinstance(res, dict):
                res["background_check"] = bg_check
                res["mouth_closure"] = mouth_check
                res["tail_convergence"] = tail_check
            if bg_check.get("status") == "FAIL":
                background_warnings.append(
                    f"[BACKGROUND_JUMP_FAIL] state={state}: max_corner_jump={bg_check.get('max_corner_jump')}, "
                    f"mid_max_channel_mean={bg_check.get('mid_max_channel_mean')} "
                    f"(preset={bg_preset}) — 检测到首帧与中段背景发生跳变/闪变，请先排查样片背景锁，切勿盲目继续跑剩余 8 态！"
                )
            if mouth_check.get("status") == "FAIL":
                mouth_closure_warnings.append(
                    f"[MOUTH_OPEN_FAIL] state={state}: max_dark_cavity_ratio={mouth_check.get('max_dark_cavity_ratio')}, "
                    f"p90_dark_cavity_ratio={mouth_check.get('p90_dark_cavity_ratio')}, peak_frame={mouth_check.get('peak_frame')} "
                    f"— 检测到张嘴/说话动作，请勿直接入包，需调整提示词或重生成该态！"
                )
            results[state] = res

        report: dict[str, Any] = {
            "status": "PASS",
            "provider": vid_provider.name,
            "videos": results,
            "background_checks": background_checks,
            "mouth_closure_checks": mouth_closure_checks,
            "tail_convergence_checks": tail_convergence_checks,
        }
        all_warnings = [*background_warnings, *mouth_closure_warnings]
        if background_warnings:
            report["background_warnings"] = background_warnings
        if mouth_closure_warnings:
            report["mouth_closure_warnings"] = mouth_closure_warnings
        if all_warnings:
            report["warnings"] = all_warnings
        if goal:
            if not confirm_sample:
                sample = self.raw_dir / "welcome.mp4"
                if not sample.is_file() or not sample.stat().st_size:
                    raise QAFailure("Missing welcome sample. Stop for review.")
                review["welcome"] = sha256_file(sample)
                report["status"] = "AWAITING_SAMPLE_REVIEW"
            report["agent_review"] = review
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
        for state in self.state_order:
            if state == "idle" and not self.spec.provider.use_imported_idle:
                continue
            if self._find_raw_clip(state) is None and self.provider.find_local_video(state) is not None:
                raw_path = self.raw_dir / f"{state}.mp4"
                self.provider.generate_video("", Path(), None, raw_path, state=state)

    def _resolve_clip_trim(
        self,
        raw_clip: Path,
        *,
        video_model: str | None,
        trim_start: int | None,
        trim_end: int | None,
        auto_edge_trim: bool,
    ) -> tuple[int, int]:
        if trim_start is not None or trim_end is not None:
            return (int(trim_start or 0), int(trim_end or 0))
        if auto_edge_trim and video_model == "wan2.7-i2v":
            return resolve_auto_edge_trim(
                video_info(raw_clip).nb_frames,
                video_model=video_model,
                auto_edge_trim=True,
            )
        return 0, 0

    def stage_build(
        self,
        *,
        reuse_anchor: str | Path | None = None,
        make_demo: bool = True,
        engine: str | None = None,
        width: int | None = None,
        height: int | None = None,
        adapter_frames: int | None = None,
        blend_frames: int | None = None,
        preset: str = "medium",
        skip_adapter: bool | None = None,
        trim_start: int | None = None,
        trim_end: int | None = None,
        auto_edge_trim: bool = True,
        export_talkalive_zip: bool = True,
    ) -> dict[str, Any]:
        self.ensure_dirs()
        self._stage_raw_inputs_if_local()

        resolved_blend_frames = int(self.spec.seam_lock_frames if blend_frames is None else blend_frames)
        char_id = self.spec.character_id
        master_fps = self.spec.fps
        master_frames = self.spec.frames
        target_engine = engine or self.spec.bake.engine
        target_width = width if width is not None else self.spec.width
        target_height = height if height is not None else self.spec.height
        target_adapter_frames = (
            adapter_frames if adapter_frames is not None else self.spec.resolved_adapter_frames
        )
        should_skip_adapter = (
            skip_adapter if skip_adapter is not None else (not self.spec.lip_sync_required)
        )
        video_model = self.spec.effective_video_provider_config.video_model

        raw_idle = self._find_raw_clip("idle") if self.spec.provider.use_imported_idle else None
        resolved_master_fps: int | float
        if master_fps is not None:
            resolved_master_fps = master_fps
        else:
            first_action = self.action_states[0] if self.action_states else self.state_order[0]
            probe_src = raw_idle or self._find_raw_clip(first_action)
            if probe_src is not None:
                pinfo = video_info(probe_src)
                resolved_master_fps = normalize_fps_value(pinfo.fps_num, pinfo.fps_den, default=24)
            else:
                resolved_master_fps = 30 if self.spec.avatar_style == "stylized_3d" else 24

        # 1. Normalize action clips (plus real dynamic idle when provided)
        for state in self.action_states:
            raw_clip = self._find_raw_clip(state)
            if raw_clip is None:
                raise InputError(f"missing raw action video for state={state}: {self.raw_dir / f'{state}.mp4'}")
            t_start, t_end = self._resolve_clip_trim(
                raw_clip,
                video_model=video_model,
                trim_start=trim_start,
                trim_end=trim_end,
                auto_edge_trim=auto_edge_trim,
            )
            normalize_video(
                raw_clip,
                self.normalized_dir / f"{state}.mp4",
                frames=master_frames,
                fps=resolved_master_fps,
                width=target_width,
                height=target_height,
                trim_start=t_start,
                trim_end=t_end,
                preset=preset,
            )

        use_dynamic_idle = raw_idle is not None
        idle_source = "raw_dynamic" if use_dynamic_idle else "synth_idle_fallback"
        build_warnings: list[str] = [] if use_dynamic_idle else [SYNTH_IDLE_FALLBACK_WARNING]
        if use_dynamic_idle and raw_idle is not None:
            t_start, t_end = self._resolve_clip_trim(
                raw_idle,
                video_model=video_model,
                trim_start=trim_start,
                trim_end=trim_end,
                auto_edge_trim=auto_edge_trim,
            )
            normalize_video(
                raw_idle,
                self.normalized_dir / "idle.mp4",
                frames=master_frames,
                fps=resolved_master_fps,
                width=target_width,
                height=target_height,
                trim_start=t_start,
                trim_end=t_end,
                preset=preset,
            )

        # 2. Freeze common_anchor.png (explicit reuse -> provider.anchor_image -> anchors/anchor.png -> median)
        common_anchor = self.anchors / "common_anchor.png"
        stage0_anchor = self.anchors / "anchor.png"
        explicit_anchor = (
            self.spec.provider.anchor_image
            or self.spec.effective_image_provider_config.anchor_image
        )
        if reuse_anchor:
            normalize_anchor_image(reuse_anchor, common_anchor, width=target_width, height=target_height)
            anchor_method = "reused"
            anchor_report: dict[str, Any] = {
                "status": "PASS",
                "method": anchor_method,
                "anchor": str(common_anchor),
            }
        elif explicit_anchor is not None:
            normalize_anchor_image(
                explicit_anchor,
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
        elif stage0_anchor.is_file():
            normalize_anchor_image(
                stage0_anchor,
                common_anchor,
                width=target_width,
                height=target_height,
            )
            anchor_method = "stage0_anchor"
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
                states=self.action_states,
                report_out=self.qa_dir / "anchor_report.json",
                skip_face_check=True,
            )

        if anchor_method in {"explicit_anchor", "stage0_anchor"}:
            norm_clips = [self.normalized_dir / f"{s}.mp4" for s in self.action_states]
            if use_dynamic_idle:
                norm_clips.insert(0, self.normalized_dir / "idle.mp4")
            anchor_report["video_domain_alignment"] = align_anchor_to_video_domain(
                common_anchor, norm_clips
            )

        # 3. Prefer real dynamic idle video; fall back to synth_idle only when no raw idle exists
        idle_out = self.clips_dir / f"{char_id}_idle.mp4"
        if use_dynamic_idle:
            seamlock_clip(
                self.normalized_dir / "idle.mp4",
                common_anchor,
                idle_out,
                blend_frames=resolved_blend_frames,
                preset=preset,
                fps=resolved_master_fps,
            )
        else:
            synth_frames = master_frames
            if synth_frames is None:
                first_action = self.action_states[0] if self.action_states else self.state_order[0]
                first_norm = self.normalized_dir / f"{first_action}.mp4"
                if first_norm.is_file():
                    synth_frames = max(2, video_info(first_norm).nb_frames)
                else:
                    dur = max(1, int(self.spec.effective_video_provider_config.duration or 4))
                    synth_frames = max(2, int(round(dur * float(resolved_master_fps))))
            synth_idle(
                common_anchor,
                idle_out,
                frames=synth_frames,
                fps=resolved_master_fps,
                preset=preset,
                skip_face_check=True,
            )

        # 4. Seam-lock all action clips to common_anchor.png
        for state in self.action_states:
            seamlock_clip(
                self.normalized_dir / f"{state}.mp4",
                common_anchor,
                self.clips_dir / f"{char_id}_{state}.mp4",
                blend_frames=resolved_blend_frames,
                preset=preset,
                fps=resolved_master_fps,
            )

        # 5. Deterministic ffprobe spec + lossless splice keyframe verification
        try:
            resolved_routing = scene_emotion_routing(self.spec.scene_preset)
            resolved_splice = scene_splice_sequence(self.spec.scene_preset)
        except InputError:
            resolved_routing = None
            resolved_splice = None

        qa_report = verify_pack(
            self.pack_dir,
            anchor_path=common_anchor,
            prefix=char_id,
            frames=master_frames,
            width=target_width,
            height=target_height,
            fps=resolved_master_fps,
            make_demo=make_demo,
            idle_source=idle_source,
            warnings=build_warnings,
            avatar_style=self.spec.avatar_style,
            lip_mode=self.spec.effective_lip_mode,
            prefer_manifest_counts=False,
            scene_preset=self.spec.scene_preset,
            states_order=self.state_order,
            splice_sequence=resolved_splice,
        )

        # 6. Export & verify 25fps LiveTalking adapter (skipped by default when lip_sync_required is False)
        if should_skip_adapter:
            adapter_manifest = None
            adapter_verify = None
            adapter_ok = True
            adapter_status = "SKIPPED"
        else:
            adapter_manifest = export_adapter(
                self.pack_dir,
                self.adapter_dir,
                avatar_id=char_id,
                worker_model=target_engine,
                anchor_path=common_anchor,
                prefix=char_id,
                frames_count=target_adapter_frames,
                preset=preset,
                scene_preset=self.spec.scene_preset,
                states_order=self.state_order,
                emotion_routing=resolved_routing,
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
                scene_preset=self.spec.scene_preset,
                states_order=self.state_order,
                emotion_routing=resolved_routing,
                splice_sequence=resolved_splice,
            )
            adapter_ok = adapter_verify.get("status") == "PASS"
            adapter_status = adapter_verify.get("status")

        # 7. Write authoritative manifest.json
        manifest = build_manifest(
            self.pack_dir,
            character_id=char_id,
            qa_report=qa_report,
            adapter_report=adapter_manifest,
            adapter_verify=adapter_verify,
            provider_kind=self.provider.name,
            idle_source="raw_dynamic_idle" if use_dynamic_idle else "procedural_idle",
            seam_lock_frames=resolved_blend_frames,
            anchor_method=anchor_method,
            avatar_style=self.spec.avatar_style,
            lip_mode=self.spec.effective_lip_mode,
            lip_sync_required=self.spec.lip_sync_required,
            scene_preset=self.spec.scene_preset,
            states_order=self.state_order,
            emotion_routing=resolved_routing,
            background_preset=self.spec.effective_background_preset,
            display_name=self.spec.display_name,
        )

        # 8. Export flat zero-config TalkAlive Studio import bundle (.zip) and write SHA256SUMS
        zip_meta: dict[str, Any] | None = None
        sums_path: Path | None = None
        if qa_report.get("status") == "PASS" and adapter_ok:
            sum_files: list[str] = ["manifest.json", "anchors/common_anchor.png"]
            for st in self.state_order:
                c_rel = f"clips/{char_id}_{st}.mp4"
                if (self.pack_dir / c_rel).is_file():
                    sum_files.append(c_rel)
            if not should_skip_adapter:
                for st in self.state_order:
                    a_rel = f"adapters/livetalking/clips_25fps/{char_id}_{st}.mp4"
                    if (self.pack_dir / a_rel).is_file():
                        sum_files.append(a_rel)
                for extra_rel in (
                    "adapters/livetalking/avatar_emotions.fragment.json",
                    "adapters/livetalking/adapter_manifest.json",
                ):
                    if (self.pack_dir / extra_rel).is_file():
                        sum_files.append(extra_rel)
            if export_talkalive_zip:
                bundle = export_talkalive_bundle(
                    self.pack_dir,
                    avatar_id=char_id,
                    display_name=self.spec.display_name,
                    background_preset=self.spec.effective_background_preset,
                )
                zip_meta = {
                    "path": bundle["zip_name"],
                    "sha256": bundle["sha256"],
                    "bytes": bundle["zip_bytes"],
                    "prebuilt_25fps_cfr": bundle["prebuilt_25fps_cfr"],
                    "state_count": bundle["state_count"],
                }
                manifest["talkalive_import_zip"] = zip_meta
                (self.pack_dir / "manifest.json").write_text(
                    json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
                )
                sum_files.append(bundle["zip_name"])
            sums_path = write_sha256sums(self.pack_dir, filenames=sum_files, include_manifest=True)

        result = {
            "status": "PASS"
            if qa_report.get("status") == "PASS" and adapter_ok
            else "FAIL",
            "pack_dir": str(self.pack_dir),
            "avatar_style": self.spec.avatar_style,
            "lip_mode": self.spec.effective_lip_mode,
            "lip_sync_required": self.spec.lip_sync_required,
            "fps": resolved_master_fps,
            "frames": master_frames,
            "idle_source": idle_source,
            "warnings": build_warnings,
            "anchor": anchor_report,
            "qa": str(self.qa_dir / "qa_report.json"),
            "qa_status": qa_report.get("status"),
            "failed_states": qa_report.get("failed_states", []),
            "splice_preview": qa_report.get("splice_preview"),
            "visual_review_targets": qa_report.get("visual_review_targets"),
            "manifest": str(self.pack_dir / "manifest.json"),
            "adapter": str(self.adapter_dir) if not should_skip_adapter else None,
            "adapter_skipped": should_skip_adapter,
            "adapter_verify": adapter_status,
            "adapter_report": str(self.qa_dir / "adapter_report.json") if not should_skip_adapter else None,
            "talkalive_import_zip": zip_meta,
            "sha256sums": str(sums_path) if sums_path is not None else None,
            "qa_summary": qa_report.get("summary"),
            "manifest_summary": manifest.get("qa_summary"),
        }
        self._save_state("build_report", result)
        if qa_report.get("status") != "PASS":
            raise QAFailure("pack spec verification failed", details=qa_report)
        if not adapter_ok:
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
        blend_frames: int | None = None,
        preset: str = "medium",
        trim_start: int | None = None,
        trim_end: int | None = None,
        auto_edge_trim: bool = True,
        export_talkalive_zip: bool = True,
    ) -> dict[str, Any]:
        """Rebuild specific state clips while strictly reusing frozen common_anchor.png."""
        resolved_blend_frames = int(self.spec.seam_lock_frames if blend_frames is None else blend_frames)
        common_anchor = self.anchors / "common_anchor.png"
        if not common_anchor.is_file():
            raise InputError(f"cannot rebuild without frozen common anchor: {common_anchor}")
        unknown = [s for s in only_states if s not in self.state_order]
        if unknown:
            raise InputError(f"unknown states: {unknown}")

        char_id = self.spec.character_id
        master_fps = self.spec.fps
        target_width = width if width is not None else self.spec.width
        target_height = height if height is not None else self.spec.height
        target_adapter_frames = (
            adapter_frames if adapter_frames is not None else self.spec.resolved_adapter_frames
        )
        should_skip_adapter = not self.spec.lip_sync_required
        video_model = self.spec.effective_video_provider_config.video_model
        self._stage_raw_inputs_if_local()

        resolved_master_fps: int | float
        if master_fps is not None:
            resolved_master_fps = master_fps
        else:
            probe_src = None
            for st in self.state_order:
                existing = self.clips_dir / f"{char_id}_{st}.mp4"
                if existing.is_file():
                    probe_src = existing
                    break
            if probe_src is None:
                for st in only_states:
                    probe_src = self._find_raw_clip(st)
                    if probe_src is not None:
                        break
            if probe_src is not None:
                pinfo = video_info(probe_src)
                resolved_master_fps = normalize_fps_value(pinfo.fps_num, pinfo.fps_den, default=24)
            else:
                resolved_master_fps = 30 if self.spec.avatar_style == "stylized_3d" else 24

        for state in only_states:
            raw_clip = (
                self._find_raw_clip(state)
                if (state != "idle" or self.spec.provider.use_imported_idle)
                else None
            )
            if state == "idle" and raw_clip is None:
                synth_frames = self.spec.frames
                if synth_frames is None:
                    existing_idle = self.clips_dir / f"{char_id}_idle.mp4"
                    if existing_idle.is_file():
                        synth_frames = max(2, video_info(existing_idle).nb_frames)
                    else:
                        dur = max(1, int(self.spec.effective_video_provider_config.duration or 4))
                        synth_frames = max(2, int(round(dur * float(resolved_master_fps))))
                synth_idle(
                    common_anchor,
                    self.clips_dir / f"{char_id}_idle.mp4",
                    frames=synth_frames,
                    fps=resolved_master_fps,
                    preset=preset,
                    skip_face_check=True,
                )
            else:
                if raw_clip is None:
                    raise InputError(
                        f"missing raw video for rebuild state={state}: {self.raw_dir / f'{state}.mp4'}"
                    )
                norm = self.normalized_dir / f"{state}.mp4"
                t_start, t_end = self._resolve_clip_trim(
                    raw_clip,
                    video_model=video_model,
                    trim_start=trim_start,
                    trim_end=trim_end,
                    auto_edge_trim=auto_edge_trim,
                )
                normalize_video(
                    raw_clip,
                    norm,
                    frames=self.spec.frames,
                    fps=resolved_master_fps,
                    width=target_width,
                    height=target_height,
                    trim_start=t_start,
                    trim_end=t_end,
                    preset=preset,
                )
                seamlock_clip(
                    norm,
                    common_anchor,
                    self.clips_dir / f"{char_id}_{state}.mp4",
                    blend_frames=resolved_blend_frames,
                    preset=preset,
                    fps=resolved_master_fps,
                )

        target_engine = engine or self.spec.bake.engine
        use_dynamic_idle = (
            self.spec.provider.use_imported_idle and self._find_raw_clip("idle") is not None
        )
        idle_source = "raw_dynamic" if use_dynamic_idle else "synth_idle_fallback"
        rebuild_warnings: list[str] = [] if use_dynamic_idle else [SYNTH_IDLE_FALLBACK_WARNING]
        try:
            resolved_routing = scene_emotion_routing(self.spec.scene_preset)
            resolved_splice = scene_splice_sequence(self.spec.scene_preset)
        except InputError:
            resolved_routing = None
            resolved_splice = None
        qa_report = verify_pack(
            self.pack_dir,
            anchor_path=common_anchor,
            prefix=char_id,
            frames=self.spec.frames,
            width=target_width,
            height=target_height,
            fps=resolved_master_fps,
            idle_source=idle_source,
            warnings=rebuild_warnings,
            avatar_style=self.spec.avatar_style,
            lip_mode=self.spec.effective_lip_mode,
            prefer_manifest_counts=False,
            scene_preset=self.spec.scene_preset,
            states_order=self.state_order,
            splice_sequence=resolved_splice,
        )
        if should_skip_adapter:
            adapter_manifest = None
            adapter_verify = None
            adapter_ok = True
            adapter_status = "SKIPPED"
        else:
            adapter_manifest = export_adapter(
                self.pack_dir,
                self.adapter_dir,
                avatar_id=char_id,
                worker_model=target_engine,
                anchor_path=common_anchor,
                prefix=char_id,
                frames_count=target_adapter_frames,
                preset=preset,
                scene_preset=self.spec.scene_preset,
                states_order=self.state_order,
                emotion_routing=resolved_routing,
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
                scene_preset=self.spec.scene_preset,
                states_order=self.state_order,
                emotion_routing=resolved_routing,
                splice_sequence=resolved_splice,
            )
            adapter_ok = adapter_verify.get("status") == "PASS"
            adapter_status = adapter_verify["status"]
        manifest = build_manifest(
            self.pack_dir,
            character_id=char_id,
            qa_report=qa_report,
            adapter_report=adapter_manifest,
            adapter_verify=adapter_verify,
            provider_kind=self.provider.name,
            idle_source="raw_dynamic_idle" if use_dynamic_idle else "procedural_idle",
            seam_lock_frames=resolved_blend_frames,
            anchor_method="reused",
            avatar_style=self.spec.avatar_style,
            lip_mode=self.spec.effective_lip_mode,
            lip_sync_required=self.spec.lip_sync_required,
            scene_preset=self.spec.scene_preset,
            states_order=self.state_order,
            emotion_routing=resolved_routing,
            background_preset=self.spec.effective_background_preset,
            display_name=self.spec.display_name,
        )
        if qa_report.get("status") != "PASS" or not adapter_ok:
            raise QAFailure("rebuild QA failed", details={"qa": qa_report, "adapter": adapter_verify})
        sum_files = ["manifest.json", "anchors/common_anchor.png"]
        for st in self.state_order:
            c_rel = f"clips/{char_id}_{st}.mp4"
            if (self.pack_dir / c_rel).is_file():
                sum_files.append(c_rel)
        if not should_skip_adapter:
            for st in self.state_order:
                a_rel = f"adapters/livetalking/clips_25fps/{char_id}_{st}.mp4"
                if (self.pack_dir / a_rel).is_file():
                    sum_files.append(a_rel)
            for extra_rel in (
                "adapters/livetalking/avatar_emotions.fragment.json",
                "adapters/livetalking/adapter_manifest.json",
            ):
                if (self.pack_dir / extra_rel).is_file():
                    sum_files.append(extra_rel)
        zip_meta: dict[str, Any] | None = None
        if export_talkalive_zip:
            bundle = export_talkalive_bundle(
                self.pack_dir,
                avatar_id=char_id,
                display_name=self.spec.display_name,
                background_preset=self.spec.effective_background_preset,
            )
            zip_meta = {
                "path": bundle["zip_name"],
                "sha256": bundle["sha256"],
                "bytes": bundle["zip_bytes"],
                "prebuilt_25fps_cfr": bundle["prebuilt_25fps_cfr"],
                "state_count": bundle["state_count"],
            }
            manifest["talkalive_import_zip"] = zip_meta
            (self.pack_dir / "manifest.json").write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            sum_files.append(bundle["zip_name"])
        sums_path = write_sha256sums(self.pack_dir, filenames=sum_files, include_manifest=True)
        return {
            "status": "PASS",
            "rebuilt_states": only_states,
            "idle_source": idle_source,
            "warnings": rebuild_warnings,
            "qa_status": qa_report["status"],
            "splice_preview": qa_report.get("splice_preview"),
            "adapter_verify": adapter_status,
            "talkalive_import_zip": zip_meta,
            "sha256sums": str(sums_path),
        }

    def doctor(self) -> dict[str, Any]:
        primary_doc = self.provider.doctor()
        img_doc = self.image_provider.doctor() if self._image_provider is not None else primary_doc
        vid_doc = self.video_provider.doctor() if self._video_provider is not None else primary_doc

        img_ok = bool(img_doc.get("image_ready", img_doc.get("ok")))
        vid_ok = bool(vid_doc.get("video_ready", vid_doc.get("ok")))
        provider_ok = (
            bool(primary_doc.get("ok"))
            if (self._image_provider is None and self._video_provider is None)
            else (img_ok and vid_ok)
        )

        eff_vid_cfg = self.spec.effective_video_provider_config
        checks: dict[str, Any] = {
            "ffmpeg": shutil.which("ffmpeg"),
            "ffprobe": shutil.which("ffprobe"),
            "provider": primary_doc,
            "spec": {
                "character_id": self.spec.character_id,
                "preset": self.spec.preset,
                "provider_kind": self.spec.provider.kind,
                "image_provider_kind": self.spec.effective_image_provider_config.kind,
                "video_provider_kind": eff_vid_cfg.kind,
                "video_model": eff_vid_cfg.video_model,
                "duration": eff_vid_cfg.duration,
                "review": self.spec.review,
                "anchor_mode": self.spec.anchor_mode,
                "resolved_anchor_mode": self.spec.resolved_anchor_mode,
                "background_image": str(self.spec.resolved_background_image)
                if self.spec.resolved_background_image is not None
                else None,
                "background_mode": "custom_background"
                if self.spec.resolved_background_image is not None
                else "default_studio",
                "background_preset": "custom_background"
                if self.spec.resolved_background_image is not None
                else self.spec.background_preset,
                "width": self.spec.width,
                "height": self.spec.height,
                "frames": self.spec.frames,
                "adapter_frames": self.spec.resolved_adapter_frames,
                "pack_dir": str(self.pack_dir),
            },
        }
        if self._image_provider is not None:
            checks["image_provider"] = img_doc
        if self._video_provider is not None:
            checks["video_provider"] = vid_doc
        try:
            target = self.pack_dir.parent if self.pack_dir.parent.exists() else Path.cwd()
            usage = shutil.disk_usage(target)
            checks["disk"] = {
                "free_gb": round(usage.free / (1024**3), 1),
                "total_gb": round(usage.total / (1024**3), 1),
            }
        except Exception as exc:
            checks["disk"] = {"error": str(exc)}

        ok = bool(checks["ffmpeg"]) and bool(checks["ffprobe"]) and provider_ok
        return {"ok": ok, "checks": checks}
