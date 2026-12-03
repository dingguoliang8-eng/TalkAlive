from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

import click

from . import __version__
from .adapter import export_adapter, verify_adapter
from .align import align_clip
from .anchor import extract_canonical_anchor
from .bake import bake_pack
from .errors import AvatarPackError
from .face_lock import lock_face_identity_clip
from .pipeline import Pipeline
from .precheck import precheck_anchor, precheck_photo, precheck_state_image
from .restyle import run_restyle_command
from .spec import ProjectSpec, SUPPORTED_ENGINES, load_spec
from .verify import audit_video_consistency, verify_pack


def _emit(payload: dict, exit_code: int = 0) -> None:
    click.echo(json.dumps(payload, ensure_ascii=False))
    if exit_code:
        raise SystemExit(exit_code)


def _states(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [item.strip() for item in value.split(",") if item.strip()]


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


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="avatar-pack")
def main() -> None:
    """TalkAlive 9-state seamless digital human avatar pack toolchain."""


@main.command()
@click.argument("image", type=click.Path(exists=True, dir_okay=False))
@click.option("--mode", type=click.Choice(["photo", "anchor", "state"]), default="photo")
@click.option("--state", default="idle", help="state id for --mode state")
@click.option("--skip-cv", is_flag=True, help="skip MediaPipe face/hand checks")
def precheck(image: str, mode: str, state: str, skip_cv: bool) -> None:
    """Precheck a source photo, anchor image, or state keyframe."""

    @_guard
    def _run():
        if mode == "photo":
            report = precheck_photo(image, skip_cv=skip_cv)
        elif mode == "anchor":
            report = precheck_anchor(image, skip_cv=skip_cv)
        else:
            report = precheck_state_image(image, state, skip_cv=skip_cv)
        _emit(report, 2 if report.get("status") == "FAIL" else 0)

    _run()


@main.command()
@click.option("--spec", "spec_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--output-dir", default=None, type=click.Path(file_okay=False))
@click.option("--force", is_flag=True)
@click.option("--only-states", default=None)
@click.option("--dry-run", is_flag=True)
def images(spec_path: str, output_dir: str | None, force: bool, only_states: str | None, dry_run: bool) -> None:
    """Generate or import anchor and 9 state keyframes via configured VideoGenProvider."""

    @_guard
    def _run():
        spec = load_spec(spec_path)
        report = Pipeline(spec, output_dir=output_dir).stage_images(
            force=force, only_states=_states(only_states), dry_run=dry_run
        )
        _emit(report, 0 if report.get("status") in {"PASS", "DRY_RUN"} else 3)

    _run()


@main.command()
@click.option("--spec", "spec_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--output-dir", default=None, type=click.Path(file_okay=False))
@click.option("--force", is_flag=True)
@click.option("--only-states", default=None)
@click.option("--dry-run", is_flag=True)
def videos(spec_path: str, output_dir: str | None, force: bool, only_states: str | None, dry_run: bool) -> None:
    """Generate or import 9-state action videos via configured VideoGenProvider."""

    @_guard
    def _run():
        spec = load_spec(spec_path)
        report = Pipeline(spec, output_dir=output_dir).stage_videos(
            force=force, only_states=_states(only_states), dry_run=dry_run
        )
        _emit(report, 0 if report.get("status") in {"PASS", "DRY_RUN"} else 3)

    _run()


@main.command()
@click.option("--spec", "spec_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--output-dir", default=None, type=click.Path(file_okay=False))
@click.option("--reuse-anchor", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--anchor-mode",
    type=click.Choice(["auto", "canonical_ref", "median_composite", "explicit_anchor"]),
    default=None,
    help="anchor derivation mode (canonical_ref extracts an in-domain frame from idle/first clip)",
)
@click.option("--anchor-ref-state", default=None, help="state clip used for canonical_ref anchor")
@click.option("--no-align", is_flag=True, help="disable geometric affine alignment before seamlock")
@click.option("--no-color-norm", is_flag=True, help="disable temporally smoothed Lab exposure/skin alignment")
@click.option("--lock-bg", is_flag=True, help="enable per-frame static background lock via portrait matting")
@click.option("--matting-model", default=None, type=click.Path(exists=True, dir_okay=False), help="path to selfie_segmenter.tflite")
@click.option("--face-lock", is_flag=True, help="enable per-frame Face-ID lock via InsightFace inswapper_128")
@click.option("--face-id-model-root", default=None, type=click.Path(file_okay=False), help="InsightFace cache root containing models/buffalo_l")
@click.option("--swapper-model", default=None, type=click.Path(exists=True, dir_okay=False), help="path to inswapper_128.onnx")
@click.option("--engine", type=click.Choice(SUPPORTED_ENGINES), default=None)
@click.option("--skip-lipsync-cv", is_flag=True)
@click.option("--skip-consistency", is_flag=True, help="skip anti-cheat character consistency checks")
@click.option("--allow-heuristic-face", is_flag=True, help="allow legacy HOG+Lab fallback when real Face-ID weights are absent")
@click.option("--no-demo", is_flag=True)
def build(
    spec_path: str,
    output_dir: str | None,
    reuse_anchor: str | None,
    anchor_mode: str | None,
    anchor_ref_state: str | None,
    no_align: bool,
    no_color_norm: bool,
    lock_bg: bool,
    matting_model: str | None,
    face_lock: bool,
    face_id_model_root: str | None,
    swapper_model: str | None,
    engine: str | None,
    skip_lipsync_cv: bool,
    skip_consistency: bool,
    allow_heuristic_face: bool,
    no_demo: bool,
) -> None:
    """Normalize, freeze canonical anchor, align, Face-ID/BG lock, seam-lock, verify, and export 25fps adapter."""

    @_guard
    def _run():
        spec = load_spec(spec_path)
        report = Pipeline(spec, output_dir=output_dir).stage_build(
            reuse_anchor=reuse_anchor,
            anchor_mode=anchor_mode,
            anchor_ref_state=anchor_ref_state,
            align_geometry=not no_align,
            normalize_color=not no_color_norm,
            lock_background=lock_bg,
            matting_model=matting_model,
            face_lock=face_lock,
            face_id_model_root=face_id_model_root,
            swapper_model=swapper_model,
            skip_lipsync_cv=skip_lipsync_cv,
            skip_consistency=skip_consistency,
            allow_heuristic_face=allow_heuristic_face,
            make_demo=not no_demo,
            engine=engine,
        )
        _emit(report, 0 if report.get("status") == "PASS" else 3)

    _run()


@main.command()
@click.option("--spec", "spec_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--output-dir", default=None, type=click.Path(file_okay=False))
@click.option("--only-states", required=True, help="comma-separated states to rebuild")
@click.option("--no-align", is_flag=True)
@click.option("--no-color-norm", is_flag=True)
@click.option("--lock-bg", is_flag=True)
@click.option("--matting-model", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--face-lock", is_flag=True)
@click.option("--face-id-model-root", default=None, type=click.Path(file_okay=False))
@click.option("--swapper-model", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--engine", type=click.Choice(SUPPORTED_ENGINES), default=None)
@click.option("--skip-lipsync-cv", is_flag=True)
@click.option("--skip-consistency", is_flag=True)
@click.option("--allow-heuristic-face", is_flag=True)
def rebuild(
    spec_path: str,
    output_dir: str | None,
    only_states: str,
    no_align: bool,
    no_color_norm: bool,
    lock_bg: bool,
    matting_model: str | None,
    face_lock: bool,
    face_id_model_root: str | None,
    swapper_model: str | None,
    engine: str | None,
    skip_lipsync_cv: bool,
    skip_consistency: bool,
    allow_heuristic_face: bool,
) -> None:
    """Rebuild selected states while reusing the frozen common_anchor.png."""

    @_guard
    def _run():
        spec = load_spec(spec_path)
        states = _states(only_states) or []
        report = Pipeline(spec, output_dir=output_dir).stage_rebuild(
            only_states=states,
            align_geometry=not no_align,
            normalize_color=not no_color_norm,
            lock_background=lock_bg,
            matting_model=matting_model,
            face_lock=face_lock,
            face_id_model_root=face_id_model_root,
            swapper_model=swapper_model,
            skip_lipsync_cv=skip_lipsync_cv,
            skip_consistency=skip_consistency,
            allow_heuristic_face=allow_heuristic_face,
            engine=engine,
        )
        _emit(report, 0 if report.get("status") == "PASS" else 3)

    _run()


@main.command()
@click.option("--pack-dir", required=True, type=click.Path(exists=True, file_okay=False))
@click.option("--anchor", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--prefix", default=None)
@click.option("--frames", default=96, type=int)
@click.option("--skip-lipsync-cv", is_flag=True)
@click.option("--skip-consistency", is_flag=True)
@click.option("--allow-heuristic-face", is_flag=True, help="allow legacy HOG+Lab fallback when real Face-ID weights are absent")
@click.option("--face-id-model-root", default=None, type=click.Path(file_okay=False))
@click.option("--no-demo", is_flag=True)
def verify(
    pack_dir: str,
    anchor: str | None,
    prefix: str | None,
    frames: int,
    skip_lipsync_cv: bool,
    skip_consistency: bool,
    allow_heuristic_face: bool,
    face_id_model_root: str | None,
    no_demo: bool,
) -> None:
    """Run codec, seam SSIM/MAD, real Face-ID consistency + 1:1 audit sheet, lossless splice, and CV checks."""

    @_guard
    def _run():
        report = verify_pack(
            pack_dir,
            anchor_path=anchor,
            prefix=prefix,
            frames=frames,
            skip_lipsync_cv=skip_lipsync_cv,
            skip_consistency=skip_consistency,
            allow_heuristic_face=allow_heuristic_face,
            face_id_model_root=face_id_model_root,
            make_demo=not no_demo,
        )
        _emit(report, 0 if report.get("status") == "PASS" else 3)

    _run()


@main.command()
@click.option("--input", "src_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--anchor", "anchor_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--output", "out_path", required=True, type=click.Path(dir_okay=False))
@click.option("--no-align", is_flag=True, help="skip geometric affine alignment")
@click.option("--no-color-norm", is_flag=True, help="skip per-frame smoothed Lab exposure/skin alignment")
@click.option("--lock-bg", is_flag=True, help="enable per-frame static background lock")
@click.option("--matting-model", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--face-lock", is_flag=True, help="enable per-frame Face-ID lock")
@click.option("--face-id-model-root", default=None, type=click.Path(file_okay=False))
@click.option("--swapper-model", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--fps", default=24, type=int)
def align(
    src_path: str,
    anchor_path: str,
    out_path: str,
    no_align: bool,
    no_color_norm: bool,
    lock_bg: bool,
    matting_model: str | None,
    face_lock: bool,
    face_id_model_root: str | None,
    swapper_model: str | None,
    fps: int,
) -> None:
    """Run geometry, Face-ID lock, per-frame exposure/skin alignment, and static BG lock on a single clip."""

    @_guard
    def _run():
        report = align_clip(
            src_path,
            anchor_path,
            out_path,
            align_geometry=not no_align,
            normalize_color=not no_color_norm,
            lock_background=lock_bg,
            matting_model=matting_model,
            face_lock=face_lock,
            face_id_model_root=face_id_model_root,
            swapper_model=swapper_model,
            fps=fps,
        )
        _emit({"status": "PASS", **report}, 0)

    _run()


@main.command("face-lock")
@click.option("--input", "src_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--anchor", "anchor_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--output", "out_path", required=True, type=click.Path(dir_okay=False))
@click.option("--face-id-model-root", default=None, type=click.Path(file_okay=False))
@click.option("--swapper-model", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--blend-ratio", default=1.0, type=float)
@click.option("--fps", default=24, type=int)
def face_lock_cmd(
    src_path: str,
    anchor_path: str,
    out_path: str,
    face_id_model_root: str | None,
    swapper_model: str | None,
    blend_ratio: float,
    fps: int,
) -> None:
    """Lock per-frame facial identity to a canonical anchor PNG using InsightFace + inswapper_128."""

    @_guard
    def _run():
        report = lock_face_identity_clip(
            src_path,
            anchor_path,
            out_path,
            model_root=face_id_model_root,
            swapper_model=swapper_model,
            blend_ratio=blend_ratio,
            fps=fps,
        )
        _emit({"status": "PASS", **report}, 0)

    _run()


@main.command("audit-video")
@click.option("--video", "video_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--anchor", "anchor_path", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--output-sheet", "sheet_path", required=True, type=click.Path(dir_okay=False))
@click.option("--frames", "frames_csv", default=None, help="comma-separated frame indices (e.g. 0,20,45,70,95,96,115,140,165,190)")
@click.option("--allow-heuristic-face", is_flag=True)
@click.option("--face-id-model-root", default=None, type=click.Path(file_okay=False))
def audit_video_cmd(
    video_path: str,
    anchor_path: str | None,
    sheet_path: str,
    frames_csv: str | None,
    allow_heuristic_face: bool,
    face_id_model_root: str | None,
) -> None:
    """Run real Face-ID + exposure/BG consistency gate on any video and render a 1:1 face audit sheet."""

    @_guard
    def _run():
        sample_indices = (
            [int(tok.strip()) for tok in frames_csv.split(",") if tok.strip()]
            if frames_csv
            else None
        )
        report = audit_video_consistency(
            video_path,
            anchor_path,
            sheet_path,
            sample_indices=sample_indices,
            allow_heuristic_face=allow_heuristic_face,
            face_id_model_root=face_id_model_root,
        )
        _emit(report, 0 if report.get("status") == "PASS" else 3)

    _run()


@main.command("canonical-anchor")
@click.option("--reference", "ref_clip", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--output", "out_path", required=True, type=click.Path(dir_okay=False))
@click.option("--frame-index", default=0, type=int, help="frame index to extract (default 0)")
def canonical_anchor_cmd(ref_clip: str, out_path: str, frame_index: int) -> None:
    """Extract an in-domain canonical anchor PNG from a reference video clip."""

    @_guard
    def _run():
        report = extract_canonical_anchor(ref_clip, out_path, frame_index=frame_index)
        _emit(report, 0)

    _run()


@main.command()
@click.option("--input-dir", required=True, type=click.Path(exists=True, file_okay=False))
@click.option("--output-dir", required=True, type=click.Path(file_okay=False))
@click.option(
    "--cmd",
    "cmd_template",
    required=True,
    help="external restyle command template with {input} {output} and optional {state} {anchor}",
)
@click.option("--anchor", "anchor_path", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--prefix", default=None, help="optional filename prefix (e.g. demo)")
@click.option("--only-states", default=None, help="comma-separated states to restyle")
@click.option("--force", is_flag=True, help="overwrite existing output clips")
@click.option("--dry-run", is_flag=True, help="print planned commands without executing")
def restyle(
    input_dir: str,
    output_dir: str,
    cmd_template: str,
    anchor_path: str | None,
    prefix: str | None,
    only_states: str | None,
    force: bool,
    dry_run: bool,
) -> None:
    """Run a neutral user-supplied external V2V/restyle command over state clips."""

    @_guard
    def _run():
        report = run_restyle_command(
            input_dir,
            output_dir,
            cmd_template,
            anchor_path=anchor_path,
            prefix=prefix,
            states=_states(only_states),
            force=force,
            dry_run=dry_run,
        )
        _emit(report, 0)

    _run()


@main.command("export-adapter")
@click.option("--pack-dir", required=True, type=click.Path(exists=True, file_okay=False))
@click.option("--avatar-id", required=True)
@click.option("--engine", type=click.Choice(SUPPORTED_ENGINES), default="musetalk")
@click.option("--anchor", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--prefix", default=None)
@click.option("--frames", default=100, type=int)
def export_adapter_cmd(
    pack_dir: str,
    avatar_id: str,
    engine: str,
    anchor: str | None,
    prefix: str | None,
    frames: int,
) -> None:
    """Export 25fps/100-frame LiveTalking adapter clips and emotion routing fragment."""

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
        )
        _emit(report, 0)

    _run()


@main.command("verify-adapter")
@click.option("--pack-dir", required=True, type=click.Path(exists=True, file_okay=False))
@click.option("--avatar-id", required=True)
@click.option("--engine", type=click.Choice(SUPPORTED_ENGINES), default=None)
@click.option("--anchor", default=None, type=click.Path(exists=True, dir_okay=False))
@click.option("--frames", default=100, type=int)
def verify_adapter_cmd(
    pack_dir: str,
    avatar_id: str,
    engine: str | None,
    anchor: str | None,
    frames: int,
) -> None:
    """Verify 25fps/100-frame adapter clips, splice, fragment routing, and SHA-256."""

    @_guard
    def _run():
        report = verify_adapter(
            pack_dir,
            avatar_id=avatar_id,
            engine=engine,
            anchor_path=anchor,
            frames=frames,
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
    """Check ffmpeg, ffprobe, configured provider, optional MediaPipe CV, and disk space."""

    @_guard
    def _run():
        spec = load_spec(spec_path) if spec_path else ProjectSpec(character_id="demo")
        report = Pipeline(spec).doctor()
        _emit(report, 0 if report.get("ok") else 4)

    _run()
