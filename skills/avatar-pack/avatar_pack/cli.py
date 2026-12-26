from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

import click

from . import __version__
from .adapter import export_adapter, verify_adapter
from .bake import bake_pack
from .errors import AvatarPackError, InputError
from .mannequin import (
    DEFAULT_MANNEQUIN_FRAMES,
    DEFAULT_MANNEQUIN_HEIGHT,
    DEFAULT_MANNEQUIN_RAMP,
    DEFAULT_MANNEQUIN_WIDTH,
    lock_mannequin_clip,
    lock_mannequin_dir,
)
from .pipeline import Pipeline
from .precheck import precheck_anchor, precheck_photo, precheck_source_photo, precheck_state_image
from .presets import list_presets
from .prompts import build_anchor_prompt_plan, load_prompts
from .scene_pack import init_scene_pack, validate_scene_pack
from .scenes import (
    DEFAULT_ANCHOR_POSE,
    DEFAULT_SCENE_PRESET,
    SUPPORTED_ANCHOR_POSES,
    list_scene_presets,
    load_scene_preset,
    resolve_scene_ref,
)
from .spec import (
    BACKGROUND_PRESETS,
    DEFAULT_BACKGROUND_PRESET,
    ProjectSpec,
    SUPPORTED_ENGINES,
    load_spec,
)
from .talkalive_bundle import export_talkalive_bundle
from .verify import verify_pack


def _emit(payload: dict, exit_code: int = 0) -> None:
    for warning in payload.get("warnings") or []:
        click.echo(f"[avatar-pack][WARNING] {warning}", err=True)
    click.echo(json.dumps(payload, ensure_ascii=False))
    if exit_code:
        raise SystemExit(exit_code)


def _states(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [item.strip() for item in value.split(",") if item.strip()]


def _scene_default_background(scene_id: str) -> str:
    try:
        default = str(load_scene_preset(scene_id).get("default_background") or "")
    except AvatarPackError:
        return DEFAULT_BACKGROUND_PRESET
    return default if default in BACKGROUND_PRESETS else DEFAULT_BACKGROUND_PRESET


def _guard(fn):
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except AvatarPackError as exc:
            _emit({"status": "FAIL", "error": str(exc), "details": exc.details}, exc.exit_code)
        except SystemExit:
            raise
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            _emit({"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}, 4)

    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


def _scene_ref_callback(ctx: click.Context, param: click.Parameter, value: str | None) -> str | None:
    """Resolve `--scene-preset` (built-in id, ~/.talkalive/scenes id or scene-pack directory) to a scene id."""
    if value is None:
        return None
    try:
        return resolve_scene_ref(value)
    except AvatarPackError as exc:
        _emit({"status": "FAIL", "error": str(exc), "details": exc.details}, exc.exit_code)
        return None


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="avatar-pack")
def main() -> None:
    """TalkAlive 9-state 1080p start-end-locked I2V avatar pack toolchain."""


@main.command()
@click.argument("image", type=click.Path(exists=True, dir_okay=False))
@click.option("--mode", type=click.Choice(["source", "photo", "anchor", "state"]), default="photo")
@click.option("--state", default="idle", help="state id for --mode state")
@click.option("--skip-cv", is_flag=True, help="skip optional MediaPipe face/hand checks")
@click.option("--avatar-style", type=click.Choice(["realistic", "stylized_3d"]), default="realistic", help="avatar style (realistic | stylized_3d)")
@click.option("--json", "as_json", is_flag=True, help="emit machine-readable JSON (default output is already JSON)")
def precheck(image: str, mode: str, state: str, skip_cv: bool, avatar_style: str, as_json: bool) -> None:
    """Precheck a raw source photo (--mode source), 9:16 portrait photo, anchor image, or state keyframe."""
    _ = as_json

    @_guard
    def _run():
        if mode == "source":
            report = precheck_source_photo(image, skip_cv=skip_cv, avatar_style=avatar_style)
        elif mode == "photo":
            report = precheck_photo(image, skip_cv=skip_cv, avatar_style=avatar_style)
        elif mode == "anchor":
            report = precheck_anchor(image, skip_cv=skip_cv, avatar_style=avatar_style)
        else:
            report = precheck_state_image(image, state, skip_cv=skip_cv)
        _emit(report, 2 if report.get("status") == "FAIL" else 0)

    _run()


@main.command("anchor-prompt")
@click.option("--spec", "spec_path", default=None, type=click.Path(exists=True, dir_okay=False), help="optional project spec YAML/JSON")
@click.option("--source-photo", default=None, type=click.Path(dir_okay=False), help="raw portrait photo path (Image 1)")
@click.option("--background-image", default=None, type=click.Path(dir_okay=False), help="optional custom background image path")
@click.option("--anchor-image", default=None, type=click.Path(dir_okay=False), help="optional already-compliant 9:16 anchor image path")
@click.option("--framing", type=click.Choice(["half_body", "three_quarter", "full_body"]), default=None, help="target framing (default: half_body)")
@click.option("--portrait-finish", type=click.Choice(["natural", "showroom"]), default=None)
@click.option(
    "--background-preset",
    type=click.Choice(BACKGROUND_PRESETS),
    default=None,
    help=f"Step 0 background preset when no background_image is provided (default: {DEFAULT_BACKGROUND_PRESET})",
)
@click.option("--anchor-mode", type=click.Choice(["auto", "upload", "generate", "cast"]), default=None, help="Step 0 routing mode (auto | upload | generate | cast)")
@click.option("--casting-archetype", type=click.Choice(["showroom_female", "showroom_male", "livestream_female", "stylized_3d_adult"]), default=None, help="zero-photo cast archetype preset")
@click.option("--casting-pose", default=None, help="zero-photo cast pose preset (e.g. full_body_natural, three_quarter_natural, half_body_desk)")
@click.option("--casting-pose-description", default=None, help="custom 1-sentence pose override for cast mode")
@click.option("--casting-subject", default=None, help="custom 1-sentence subject description for cast mode")
@click.option("--casting-background", default=None, help="decoupled background key for cast mode (e.g. showroom_bright, studio_light, studio_white, green_screen, hologram_pure_black)")
@click.option("--casting-framing-ratios", default=None, help="headroom,fill,footroom ratios summing to 1.0 (e.g. 0.04,0.92,0.04)")
@click.option(
    "--scene-preset",
    default=None,
    callback=_scene_ref_callback,
    help=(
        f"scene preset: built-in id, id under ~/.talkalive/scenes (or $TALKALIVE_SCENES_DIR), "
        f"or a scene-pack/v1 directory path (default in spec: {DEFAULT_SCENE_PRESET})"
    ),
)
@click.option("--anchor-pose", type=click.Choice(SUPPORTED_ANCHOR_POSES), default=None, help=f"standing pose tier for scene preset (default: {DEFAULT_ANCHOR_POSE})")
@click.option(
    "--use-standard-template/--no-standard-template",
    "use_standard_template",
    default=None,
    help="mount built-in royalty-free scene standard_template.jpg as Image 2 for full_body generation",
)
@click.option(
    "--avatar-style",
    type=click.Choice(["realistic", "stylized_3d"]),
    default=None,
    help="avatar style (realistic | stylized_3d; defaults to spec or realistic)",
)
@click.option("--json", "as_json", is_flag=True, help="emit machine-readable JSON")
def anchor_prompt_cmd(
    spec_path: str | None,
    source_photo: str | None,
    background_image: str | None,
    anchor_image: str | None,
    framing: str | None,
    portrait_finish: str | None,
    background_preset: str | None,
    anchor_mode: str | None,
    scene_preset: str | None,
    anchor_pose: str | None,
    use_standard_template: bool | None,
    avatar_style: str | None,
    casting_archetype: str | None,
    casting_pose: str | None,
    casting_pose_description: str | None,
    casting_subject: str | None,
    casting_background: str | None,
    casting_framing_ratios: str | None,
    as_json: bool,
) -> None:
    """Emit deterministic Step 0 anchor-preparation routing, reference order, and fixed prompts."""

    @_guard
    def _run():
        spec = load_spec(spec_path) if spec_path else None
        prompts = load_prompts()

        resolved_source = source_photo if source_photo is not None else (str(spec.source_photo) if spec and spec.source_photo else None)
        resolved_bg = (
            background_image
            if background_image is not None
            else (str(spec.resolved_background_image) if spec and spec.resolved_background_image else None)
        )
        resolved_anchor_img = (
            anchor_image
            if anchor_image is not None
            else (str(spec.provider.anchor_image) if spec and spec.provider.anchor_image else None)
        )
        resolved_framing = framing or (spec.framing if spec else "half_body")
        resolved_requested_mode = anchor_mode or (spec.anchor_mode if spec else "auto")
        resolved_scene_preset = scene_preset or (spec.scene_preset if spec else DEFAULT_SCENE_PRESET)
        # Without --background-preset: a spec keeps its own value (that is what the pipeline uses);
        # standalone runs fall back to the scene's default_background (e.g. livestream_host -> studio_light).
        resolved_bg_preset = background_preset or (
            spec.background_preset if spec else _scene_default_background(resolved_scene_preset)
        )
        resolved_anchor_pose = anchor_pose or (spec.anchor_pose if spec else DEFAULT_ANCHOR_POSE)
        if use_standard_template is not None:
            resolved_use_tpl = use_standard_template
        elif spec is not None:
            resolved_use_tpl = spec.use_standard_template
        else:
            # Standalone CLI without --spec enables scene template when scene/pose options are explicitly passed.
            resolved_use_tpl = bool(scene_preset is not None or anchor_pose is not None)
        provider_kind = spec.effective_image_provider_config.kind if spec else None
        use_relight = spec.use_relight_backdrop if spec else None
        width = spec.width if spec else 1080
        height = spec.height if spec else 1920

        parsed_ratios: tuple[float, float, float] | None = spec.casting_framing_ratios if spec else None
        if casting_framing_ratios is not None:
            parts = [p.strip() for p in casting_framing_ratios.split(",") if p.strip()]
            if len(parts) != 3:
                raise InputError("--casting-framing-ratios must have 3 comma-separated floats summing to 1.0")
            try:
                parsed_ratios = (float(parts[0]), float(parts[1]), float(parts[2]))
            except ValueError:
                raise InputError("--casting-framing-ratios must contain numeric values") from None
        if portrait_finish and not (spec and spec.uses_dashscope_anchor):
            raise InputError("--portrait-finish requires the guided DashScope Qwen reference-edit spec")
        plan = build_anchor_prompt_plan(
            prompts,
            anchor_mode=resolved_requested_mode,  # type: ignore[arg-type]
            source_photo=resolved_source,
            background_image=resolved_bg,
            anchor_image=resolved_anchor_img,
            framing=resolved_framing,  # type: ignore[arg-type]
            dashscope_finish=(portrait_finish or spec.portrait_finish) if spec and spec.uses_dashscope_anchor else None,
            background_preset=resolved_bg_preset,  # type: ignore[arg-type]
            scene_preset=resolved_scene_preset,
            anchor_pose=resolved_anchor_pose,  # type: ignore[arg-type]
            use_standard_template=resolved_use_tpl,
            provider_kind=provider_kind,
            image_model=spec.effective_image_provider_config.image_model if spec and provider_kind == "aliyun_dashscope" else None,
            use_relight_backdrop=use_relight,
            width=width,
            height=height,
            avatar_style=(avatar_style or (spec.avatar_style if spec else "realistic")),  # type: ignore[arg-type]
            casting_archetype=casting_archetype or (spec.casting_archetype if spec else None),
            casting_pose=casting_pose or (spec.casting_pose if spec else None),
            casting_pose_description=casting_pose_description or (spec.casting_pose_description if spec else None),
            casting_subject=casting_subject or (spec.casting_subject if spec else None),
            casting_background=casting_background or (spec.casting_background if spec else None),
            casting_framing_ratios=parsed_ratios,
        )
        if as_json:
            _emit(plan, 0)
            return

        fspec = plan["framing_spec"]
        lines = [
            "=== TalkAlive Step 0: Anchor Preparation Plan ===",
            f"anchor_mode: {plan['anchor_mode']} (requested: {plan['requested_anchor_mode']})",
            *([f"scene_preset: {plan['scene_preset']} | anchor_pose: {plan['anchor_pose']} | use_standard_template: {plan['use_standard_template']}"]
              if plan.get("use_standard_template") else []),
            *([f"portrait_finish: {plan['portrait_finish']}", f"generation_parameters: {plan['generation_parameters']}"]
              if "generation_parameters" in plan else []),
            f"background_mode: {plan['background_mode']} (preset: {plan['background_preset']})",
            f"framing: {plan['framing']} ({plan['aspect_ratio']}, {width}x{height}) — {fspec['label']}",
            (
                f"framing_spec: height_coverage={fspec['height_coverage']}, "
                f"headroom={fspec['headroom_pct']}, "
                f"footroom={fspec['footroom_pct'] or 'n/a'}, "
                f"face_target={fspec['face_target_px']}"
            ),
            f"skip_generation: {plan['skip_generation']}",
            f"reference_order: {', '.join(plan['reference_order'])}",
            "reference_images:",
        ]
        for ref in plan["reference_images"]:
            lines.append(f"  - Image {ref['index']} ({ref['role']}): {ref['path'] or '<not specified>'}")
        lines.extend(
            [
                "",
                "positive_prompt:",
                plan["positive_prompt"],
                "",
                "negative_constraints:",
            ]
        )
        for item in plan["negative_constraints"]:
            lines.append(f"  - {item}")
        lines.extend(["", f"review_gate: {plan['review_gate']}"])
        click.echo("\n".join(lines))

    _run()


@main.command("scenes")
@click.option("--json", "as_json", is_flag=True, help="emit machine-readable JSON")
def scenes_cmd(as_json: bool) -> None:
    """List pluggable Step 0 scene preset packages and supported poses."""

    @_guard
    def _run():
        items = list_scene_presets()
        if as_json:
            _emit({"status": "PASS", "scenes": items}, 0)
            return
        lines = ["=== TalkAlive avatar-pack Scene Presets ==="]
        for item in items:
            poses_str = ", ".join(p["id"] for p in item.get("poses") or [])
            lines.append(
                f"- {item['id']} [{item['source']}] ({item['name_zh']} / {item['name_en']}) | "
                f"default_framing={item['default_framing']} | "
                f"default_bg={item['default_background']} | poses=[{poses_str}]"
            )
            lines.append(f"  template: {item['standard_template_path']}")
        click.echo("\n".join(lines))

    _run()


@main.group("scene")
def scene_group() -> None:
    """Custom scene-pack/v1 tools: `scene init` a blank pack, `scene validate` a directory."""


@scene_group.command("validate")
@click.argument("scene_dir", type=click.Path(file_okay=False))
@click.option("--json", "as_json", is_flag=True, help="emit machine-readable JSON")
def scene_validate_cmd(scene_dir: str, as_json: bool) -> None:
    """Strictly validate a scene-pack/v1 directory (pure data: scene.json + images). Exit 2 on errors."""

    @_guard
    def _run():
        report = validate_scene_pack(scene_dir)
        exit_code = 0 if report["ok"] else 2
        if as_json:
            _emit({"status": "PASS" if report["ok"] else "FAIL", **report}, exit_code)
            return
        label = report["scene_id"] or "?"
        lines = [f"{'PASS' if report['ok'] else 'FAIL'} scene-pack/v1: {label} ({report['path']})"]
        if report["states"]:
            lines.append(f"states: {', '.join(report['states'])}")
        lines += [f"  ERROR: {item}" for item in report["errors"]]
        lines += [f"  WARNING: {item}" for item in report["warnings"]]
        click.echo("\n".join(lines))
        if exit_code:
            raise SystemExit(exit_code)

    _run()


@scene_group.command("init")
@click.argument("target_dir", type=click.Path(file_okay=False))
@click.option("--id", "scene_id", default=None, help="scene id (default: derived from the directory name)")
@click.option("--json", "as_json", is_flag=True, help="emit machine-readable JSON")
def scene_init_cmd(target_dir: str, scene_id: str | None, as_json: bool) -> None:
    """Create a blank, immediately valid scene-pack/v1 directory to edit (refuses non-empty targets)."""

    @_guard
    def _run():
        created = init_scene_pack(target_dir, scene_id)
        report = validate_scene_pack(created["path"])
        payload = {
            "status": "PASS" if report["ok"] else "FAIL",
            **created,
            "errors": report["errors"],
            "next": [
                f"edit {created['path']}/scene.json and replace standard_template.jpg",
                f"avatar-pack scene validate {created['path']}",
                f"avatar-pack anchor-prompt --scene-preset {created['path']} --json",
            ],
        }
        if as_json:
            _emit(payload, 0 if report["ok"] else 2)
            return
        click.echo(f"created scene-pack/v1 '{created['scene_id']}' at {created['path']}")
        click.echo("\n".join(f"  - {item}" for item in payload["next"]))
        if not report["ok"]:
            raise SystemExit(2)

    _run()


@main.command("presets")
@click.option("--json", "as_json", is_flag=True, help="emit machine-readable JSON")
def presets_cmd(as_json: bool) -> None:
    """List built-in provider presets and their verification status (verified | experimental)."""

    @_guard
    def _run():
        items = list_presets()
        if as_json:
            _emit({"status": "PASS", "presets": items}, 0)
            return
        lines = ["=== TalkAlive avatar-pack Presets ==="]
        for item in items:
            lines.append(
                f"- {item['id']} [{item['status']}] | "
                f"image={item.get('image_model') or '-'} | "
                f"video={item.get('video_model') or '-'} | "
                f"duration={item.get('duration')}s | frames={item.get('frames')} | "
                f"example={item.get('example_spec')}"
            )
            lines.append(f"  {item.get('notes', '')}")
        click.echo("\n".join(lines))

    _run()


@main.command()
@click.option("--spec", "spec_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--output-dir", default=None, type=click.Path(file_okay=False))
@click.option("--force", is_flag=True)
@click.option("--only-states", default=None)
@click.option("--dry-run", is_flag=True)
@click.option("--check-cv", is_flag=True, help="enable optional MediaPipe face/mouth CV checks on Step 0 anchor")
@click.option("--confirm-brief", is_flag=True, help="agent_goal only: user approved the complete brief for one anchor")
@click.option("--confirm-anchor", is_flag=True, help="mark Step 0 anchor facial review as confirmed")
@click.option("--generate-state-images", is_flag=True, help="also generate 9 per-state keyframes (default: Step 0 anchor only)")
@click.option("--max-cost-usd", default=None, type=float, help="hard budget ceiling in USD before remote image calls")
@click.option("--candidates", default=1, type=click.IntRange(1, 4), help="zero-photo cast only: generate 1-4 candidate anchors + grid.jpg")
def images(
    spec_path: str,
    output_dir: str | None,
    force: bool,
    only_states: str | None,
    dry_run: bool,
    check_cv: bool,
    confirm_brief: bool,
    confirm_anchor: bool,
    generate_state_images: bool,
    max_cost_usd: float | None,
    candidates: int,
) -> None:
    """Prepare Step 0 anchor (default: anchor-only) via configured VideoGenProvider."""

    @_guard
    def _run():
        spec = load_spec(spec_path)
        report = Pipeline(spec, output_dir=output_dir).stage_images(
            force=force,
            only_states=_states(only_states),
            dry_run=dry_run,
            skip_cv=not check_cv,
            confirm_brief=confirm_brief,
            confirm_anchor=confirm_anchor,
            generate_state_images=generate_state_images,
            max_cost_usd=max_cost_usd,
            candidates=candidates,
        )
        _emit(report, 0 if report.get("status") in {"PASS", "DRY_RUN", "AWAITING_ANCHOR_REVIEW"} else 3)

    _run()


@main.command()
@click.option("--spec", "spec_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--output-dir", default=None, type=click.Path(file_okay=False))
@click.option("--force", is_flag=True)
@click.option("--only-states", default=None)
@click.option("--dry-run", is_flag=True)
@click.option("--confirm-anchor", is_flag=True, help="confirm Step 0 anchor facial review before 9-state video generation")
@click.option("--confirm-sample", is_flag=True, help="agent_goal=pack only: user approved the welcome sample")
@click.option("--max-cost-usd", default=None, type=float, help="hard budget ceiling in USD before remote video calls")
def videos(
    spec_path: str,
    output_dir: str | None,
    force: bool,
    only_states: str | None,
    dry_run: bool,
    confirm_anchor: bool,
    confirm_sample: bool,
    max_cost_usd: float | None,
) -> None:
    """Generate or import 9-state start-end-locked I2V clips via configured VideoGenProvider."""

    @_guard
    def _run():
        spec = load_spec(spec_path)
        report = Pipeline(spec, output_dir=output_dir).stage_videos(
            force=force,
            only_states=_states(only_states),
            dry_run=dry_run,
            confirm_anchor=confirm_anchor,
            confirm_sample=confirm_sample,
            max_cost_usd=max_cost_usd,
        )
        _emit(report, 0 if report.get("status") in {"PASS", "DRY_RUN", "AWAITING_SAMPLE_REVIEW"} else 3)

    _run()


@main.command()
@click.option("--spec", "spec_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--output-dir", default=None, type=click.Path(file_okay=False))
@click.option("--reuse-anchor", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--engine", type=click.Choice(SUPPORTED_ENGINES), default=None)
@click.option("--no-demo", is_flag=True)
@click.option("--skip-adapter/--with-adapter", default=None, help="skip or force 25fps LiveTalking adapter export (default: auto-skipped when lip_sync_required=false)")
@click.option("--seam-lock-frames", default=None, type=click.IntRange(0, 30), help="cosine seam-lock blend frames (default: spec.seam_lock_frames=3; use 10 for naturally-returned clips)")
@click.option("--no-talkalive-zip", is_flag=True, help="skip auto-exporting <character_id>_talkalive_import.zip")
def build(
    spec_path: str,
    output_dir: str | None,
    reuse_anchor: str | None,
    engine: str | None,
    no_demo: bool,
    skip_adapter: bool | None,
    seam_lock_frames: int | None,
    no_talkalive_zip: bool,
) -> None:
    """Normalize, freeze anchor, seam-lock, verify specs, export 25fps adapter, and package TalkAlive .zip."""

    @_guard
    def _run():
        spec = load_spec(spec_path)
        report = Pipeline(spec, output_dir=output_dir).stage_build(
            reuse_anchor=reuse_anchor,
            make_demo=not no_demo,
            engine=engine,
            skip_adapter=skip_adapter,
            blend_frames=seam_lock_frames,
            export_talkalive_zip=not no_talkalive_zip,
        )
        _emit(report, 0 if report.get("status") == "PASS" else 3)

    _run()


@main.command()
@click.option("--spec", "spec_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--output-dir", default=None, type=click.Path(file_okay=False))
@click.option("--only-states", required=True, help="comma-separated states to rebuild")
@click.option("--engine", type=click.Choice(SUPPORTED_ENGINES), default=None)
@click.option("--seam-lock-frames", default=None, type=click.IntRange(0, 30), help="cosine seam-lock blend frames (default: spec.seam_lock_frames=3; use 10 for naturally-returned clips)")
@click.option("--no-talkalive-zip", is_flag=True, help="skip auto-exporting <character_id>_talkalive_import.zip")
def rebuild(
    spec_path: str,
    output_dir: str | None,
    only_states: str,
    engine: str | None,
    seam_lock_frames: int | None,
    no_talkalive_zip: bool,
) -> None:
    """Rebuild selected states while strictly reusing frozen common_anchor.png."""

    @_guard
    def _run():
        spec = load_spec(spec_path)
        states = _states(only_states) or []
        report = Pipeline(spec, output_dir=output_dir).stage_rebuild(
            only_states=states,
            engine=engine,
            blend_frames=seam_lock_frames,
            export_talkalive_zip=not no_talkalive_zip,
        )
        _emit(report, 0 if report.get("status") == "PASS" else 3)

    _run()


@main.command("export-talkalive")
@click.argument("pack_dir", type=click.Path(exists=True, file_okay=False))
@click.option("--out", "out_zip", default=None, type=click.Path(dir_okay=False), help="output zip path (default: <pack_dir>/<character_id>_talkalive_import.zip)")
@click.option("--avatar-id", default=None, help="override character_id / avatar_key inside the exported bundle")
@click.option("--display-name", default=None, help="display name shown in TalkAlive Studio")
@click.option("--scene", default=None, help="override raw scene_preset (e.g. showroom_explain, livestream_host, stylized_3d)")
@click.option("--background-preset", default=None, help="override background preset (green_screen | real_scene)")
def export_talkalive_cmd(
    pack_dir: str,
    out_zip: str | None,
    avatar_id: str | None,
    display_name: str | None,
    scene: str | None,
    background_preset: str | None,
) -> None:
    """Package a built avatar pack into a flat one-click TalkAlive Studio import .zip."""

    @_guard
    def _run():
        report = export_talkalive_bundle(
            pack_dir,
            out_zip=out_zip,
            avatar_id=avatar_id,
            display_name=display_name,
            scene=scene,
            background_preset=background_preset,
        )
        _emit(report, 0 if report.get("status") == "PASS" else 3)

    _run()


@main.command()
@click.option("--pack-dir", required=True, type=click.Path(exists=True, file_okay=False))
@click.option("--anchor", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--prefix", default=None)
@click.option("--frames", default=None, type=int, help="expected fixed master frames (omit to auto-read per-state native/manifest lengths)")
@click.option("--fps", default=None, type=float, help="expected master fps (omit to auto-read from manifest.json or clip stream)")
@click.option("--width", default=None, type=int, help="expected video width (auto-read from manifest.json or 1080)")
@click.option("--height", default=None, type=int, help="expected video height (auto-read from manifest.json or 1920)")
@click.option("--avatar-style", type=click.Choice(["realistic", "stylized_3d"]), default=None, help="override avatar style (auto-read from manifest.json)")
@click.option("--lip-mode", type=click.Choice(["auto", "closed_lips", "animated_talk"]), default=None, help="override lip mode (auto-read from manifest.json)")
@click.option("--scene-preset", default=None, callback=_scene_ref_callback, help="override scene preset for state order/splice (auto-read from manifest.json)")
@click.option("--no-demo", is_flag=True)
def verify(
    pack_dir: str,
    anchor: str | None,
    prefix: str | None,
    frames: int | None,
    fps: float | None,
    width: int | None,
    height: int | None,
    avatar_style: str | None,
    lip_mode: str | None,
    scene_preset: str | None,
    no_demo: bool,
) -> None:
    """Run deterministic ffprobe hard-spec checks and lossless splice keyframe verification."""

    @_guard
    def _run():
        report = verify_pack(
            pack_dir,
            anchor_path=anchor,
            prefix=prefix,
            frames=frames,
            fps=fps,
            width=width,
            height=height,
            make_demo=not no_demo,
            avatar_style=avatar_style,
            lip_mode=lip_mode,
            scene_preset=scene_preset,
        )
        _emit(report, 0 if report.get("status") == "PASS" else 3)

    _run()


@main.command("export-adapter")
@click.option("--pack-dir", required=True, type=click.Path(exists=True, file_okay=False))
@click.option("--avatar-id", required=True)
@click.option("--engine", type=click.Choice(SUPPORTED_ENGINES), default="musetalk")
@click.option("--anchor", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--prefix", default=None)
@click.option("--frames", default=None, type=int, help="fixed 25fps target frames (omit to auto-compute per clip from each master's own frames & fps)")
@click.option("--scene-preset", default=None, callback=_scene_ref_callback, help="override scene preset for state order/routing (auto-read from manifest.json)")
def export_adapter_cmd(
    pack_dir: str,
    avatar_id: str,
    engine: str,
    anchor: str | None,
    prefix: str | None,
    frames: int | None,
    scene_preset: str | None,
) -> None:
    """Export 25fps LiveTalking adapter clips and emotion routing fragment."""

    @_guard
    def _run():
        out_dir = Path(pack_dir) / "adapters" / "livetalking"
        report = export_adapter(
            pack_dir,
            out_dir,
            avatar_id=avatar_id,
            worker_model=engine,
            anchor_path=anchor,
            prefix=prefix or avatar_id,
            frames_count=frames,
            scene_preset=scene_preset,
        )
        _emit(report, 0)

    _run()


@main.command("verify-adapter")
@click.option("--pack-dir", required=True, type=click.Path(exists=True, file_okay=False))
@click.option("--avatar-id", required=True)
@click.option("--engine", type=click.Choice(SUPPORTED_ENGINES), default=None)
@click.option("--anchor", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--frames", default=None, type=int, help="expected fixed 25fps adapter frames (omit to auto-read per-state counts from adapter_manifest.json or clips)")
@click.option("--width", default=None, type=int, help="expected adapter width (auto-read from adapter_manifest.json or anchor)")
@click.option("--height", default=None, type=int, help="expected adapter height (auto-read from adapter_manifest.json or anchor)")
@click.option("--scene-preset", default=None, callback=_scene_ref_callback, help="override scene preset for state order/routing/splice (auto-read from manifest)")
def verify_adapter_cmd(
    pack_dir: str,
    avatar_id: str,
    engine: str | None,
    anchor: str | None,
    frames: int | None,
    width: int | None,
    height: int | None,
    scene_preset: str | None,
) -> None:
    """Verify 25fps adapter clips, splice, fragment routing, and SHA-256."""

    @_guard
    def _run():
        report = verify_adapter(
            pack_dir,
            avatar_id=avatar_id,
            engine=engine,
            anchor_path=anchor,
            frames=frames,
            width=width,
            height=height,
            scene_preset=scene_preset,
        )
        _emit(report, 0 if report.get("status") == "PASS" else 3)

    _run()


@main.command("lock-mannequin")
@click.option("--input", "input_video", default=None, type=click.Path(exists=True, dir_okay=False), help="single mannequin clip to lock")
@click.option("--input-dir", default=None, type=click.Path(exists=True, file_okay=False), help="directory of 9 mannequin clips to batch-lock")
@click.option("--rest-frame", default=None, type=click.Path(exists=True, dir_okay=False), help="shared zero-pose rest image (optional for --input-dir)")
@click.option("--output", "output_video", default=None, type=click.Path(dir_okay=False), help="output path for single-clip mode")
@click.option("--output-dir", default=None, type=click.Path(file_okay=False), help="output directory for batch mode")
@click.option("--prefix", default=None, help="optional filename prefix in --input-dir")
@click.option("--only-states", default=None, help="comma-separated subset of states for --input-dir")
@click.option("--frames", default=DEFAULT_MANNEQUIN_FRAMES, type=int, help="target frame count (default 73 = 4n+1 for Wan VACE)")
@click.option("--width", default=DEFAULT_MANNEQUIN_WIDTH, type=int, help="target width (default 720)")
@click.option("--height", default=DEFAULT_MANNEQUIN_HEIGHT, type=int, help="target height (default 1280)")
@click.option("--ramp-frames", default=DEFAULT_MANNEQUIN_RAMP, type=int, help="cosine blend ramp frames at head/tail")
def lock_mannequin_cmd(
    input_video: str | None,
    input_dir: str | None,
    rest_frame: str | None,
    output_video: str | None,
    output_dir: str | None,
    prefix: str | None,
    only_states: str | None,
    frames: int,
    width: int,
    height: int,
    ramp_frames: int,
) -> None:
    """Auto-lock white-model driving clip(s) head & tail to a shared zero-pose rest frame (4n+1)."""

    @_guard
    def _run():
        if bool(input_video) == bool(input_dir):
            raise click.UsageError("Specify exactly one of --input (single clip) or --input-dir (batch).")
        if input_video:
            if not rest_frame or not output_video:
                raise click.UsageError("Single-clip mode requires --rest-frame and --output.")
            report = lock_mannequin_clip(
                input_video,
                rest_frame,
                output_video,
                frames=frames,
                width=width,
                height=height,
                ramp_frames=ramp_frames,
            )
        else:
            if not output_dir:
                raise click.UsageError("Batch mode (--input-dir) requires --output-dir.")
            report = lock_mannequin_dir(
                input_dir,
                output_dir,
                rest_frame_path=rest_frame,
                prefix=prefix,
                states=_states(only_states),
                frames=frames,
                width=width,
                height=height,
                ramp_frames=ramp_frames,
            )
        _emit(report, 0 if report.get("status") == "PASS" else 3)

    _run()


@main.command()
@click.option("--pack-dir", required=True, type=click.Path(exists=True, file_okay=False))
@click.option("--avatar-id", required=True)
@click.option("--engine", type=click.Choice(SUPPORTED_ENGINES), default="musetalk")
@click.option("--only-states", default=None, help="comma-separated subset of states")
@click.option("--worker-root", default="backends/livetalking", type=click.Path(file_okay=False))
@click.option("--models-dir", default=None, type=click.Path(file_okay=False), help="weights directory (default: <worker-root>/models)")
@click.option("--output-dir", default=None, type=click.Path(file_okay=False), help="baked avatar root (default: <worker-root>/data/avatars)")
@click.option("--wav2lip-size", type=click.Choice(["256", "384"]), default=None, help="Wav2Lip face crop size")
@click.option("--python", "python_path", default="python3")
@click.option("--host", default=None, help="optional SSH host for remote GPU baking")
@click.option("--gpu", default="0")
@click.option("--dry-run", is_flag=True)
def bake(
    pack_dir: str,
    avatar_id: str,
    engine: str,
    only_states: str | None,
    worker_root: str,
    models_dir: str | None,
    output_dir: str | None,
    wav2lip_size: str | None,
    python_path: str,
    host: str | None,
    gpu: str,
    dry_run: bool,
) -> None:
    """Verify QA/adapter PASS + engine routing + SHA-256, then bake target engine assets."""

    @_guard
    def _run():
        report = bake_pack(
            pack_dir,
            avatar_id=avatar_id,
            engine=engine,
            states=_states(only_states),
            worker_root=worker_root,
            models_dir=models_dir,
            output_dir=output_dir,
            wav2lip_size=int(wav2lip_size) if wav2lip_size else None,
            python=python_path,
            host=host,
            gpu=gpu,
            dry_run=dry_run,
        )
        _emit(report, 0 if report.get("status") in {"PASS", "DRY_RUN"} else 3)

    _run()


@main.command()
@click.option("--spec", "spec_path", default=None, type=click.Path(exists=True, dir_okay=False))
def doctor(spec_path: str | None) -> None:
    """Check ffmpeg, ffprobe, configured provider, and disk space."""

    @_guard
    def _run():
        spec = load_spec(spec_path) if spec_path else ProjectSpec(character_id="demo")
        report = Pipeline(spec).doctor()
        _emit(report, 0 if report.get("ok") else 4)

    _run()


if __name__ == "__main__":
    main()
