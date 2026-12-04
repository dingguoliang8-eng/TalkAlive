from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

import click

from . import __version__
from .adapter import export_adapter, verify_adapter
from .bake import bake_pack
from .errors import AvatarPackError
from .pipeline import Pipeline
from .precheck import precheck_anchor, precheck_photo, precheck_state_image
from .spec import ProjectSpec, SUPPORTED_ENGINES, load_spec
from .verify import verify_pack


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
    """TalkAlive 9-state 1080p start-end-locked I2V avatar pack toolchain."""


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
    """Generate or import 9-state start-end-locked I2V clips via configured VideoGenProvider."""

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
@click.option("--engine", type=click.Choice(SUPPORTED_ENGINES), default=None)
@click.option("--skip-lipsync-cv", is_flag=True)
@click.option("--allow-heuristic-face", is_flag=True, help="allow offline HOG+Lab fallback when ArcFace weights are absent")
@click.option("--face-id-model-root", default=None, type=click.Path(file_okay=False), help="InsightFace cache root containing models/buffalo_l")
@click.option("--no-demo", is_flag=True)
def build(
    spec_path: str,
    output_dir: str | None,
    reuse_anchor: str | None,
    engine: str | None,
    skip_lipsync_cv: bool,
    allow_heuristic_face: bool,
    face_id_model_root: str | None,
    no_demo: bool,
) -> None:
    """Normalize, freeze anchor, seam-lock, run 4 hard quality gates, and export 25fps adapter."""

    @_guard
    def _run():
        spec = load_spec(spec_path)
        report = Pipeline(spec, output_dir=output_dir).stage_build(
            reuse_anchor=reuse_anchor,
            skip_lipsync_cv=skip_lipsync_cv,
            allow_heuristic_face=allow_heuristic_face,
            face_id_model_root=face_id_model_root,
            make_demo=not no_demo,
            engine=engine,
        )
        _emit(report, 0 if report.get("status") == "PASS" else 3)

    _run()


@main.command()
@click.option("--spec", "spec_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--output-dir", default=None, type=click.Path(file_okay=False))
@click.option("--only-states", required=True, help="comma-separated states to rebuild")
@click.option("--engine", type=click.Choice(SUPPORTED_ENGINES), default=None)
@click.option("--skip-lipsync-cv", is_flag=True)
@click.option("--allow-heuristic-face", is_flag=True)
@click.option("--face-id-model-root", default=None, type=click.Path(file_okay=False))
def rebuild(
    spec_path: str,
    output_dir: str | None,
    only_states: str,
    engine: str | None,
    skip_lipsync_cv: bool,
    allow_heuristic_face: bool,
    face_id_model_root: str | None,
) -> None:
    """Rebuild selected states while strictly reusing frozen common_anchor.png."""

    @_guard
    def _run():
        spec = load_spec(spec_path)
        states = _states(only_states) or []
        report = Pipeline(spec, output_dir=output_dir).stage_rebuild(
            only_states=states,
            skip_lipsync_cv=skip_lipsync_cv,
            allow_heuristic_face=allow_heuristic_face,
            face_id_model_root=face_id_model_root,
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
@click.option("--allow-heuristic-face", is_flag=True, help="allow offline HOG+Lab fallback when ArcFace weights are absent")
@click.option("--face-id-model-root", default=None, type=click.Path(file_okay=False))
@click.option("--no-demo", is_flag=True)
def verify(
    pack_dir: str,
    anchor: str | None,
    prefix: str | None,
    frames: int,
    skip_lipsync_cv: bool,
    allow_heuristic_face: bool,
    face_id_model_root: str | None,
    no_demo: bool,
) -> None:
    """Run mechanical codec/seam checks, 4 hard quality gates, lossless splice, and CV checks."""

    @_guard
    def _run():
        report = verify_pack(
            pack_dir,
            anchor_path=anchor,
            prefix=prefix,
            frames=frames,
            skip_lipsync_cv=skip_lipsync_cv,
            allow_heuristic_face=allow_heuristic_face,
            face_id_model_root=face_id_model_root,
            make_demo=not no_demo,
        )
        _emit(report, 0 if report.get("status") == "PASS" else 3)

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
    """Check ffmpeg, ffprobe, configured provider, optional MediaPipe CV, read-only ArcFace, and disk space."""

    @_guard
    def _run():
        spec = load_spec(spec_path) if spec_path else ProjectSpec(character_id="demo")
        report = Pipeline(spec).doctor()
        _emit(report, 0 if report.get("ok") else 4)

    _run()
