from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import cv2
from PIL import Image

from ..anchor import postprocess_hologram_anchor
from ..errors import InputError, RuntimeFailure
from ._http_safety import sanitize_error_text

GFLOW_THINKING_MODELS = frozenset({"nano3"})
GFLOW_WAIT_RETRY_DELAYS: tuple[float, ...] = (3.0, 6.0)
_ALT_IMAGE_SUFFIXES = (".jpg", ".jpeg", ".webp", ".JPG", ".JPEG", ".WEBP")


def _extract_json_dict(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    return None


def _is_transient_wait(parsed: dict[str, Any] | None, raw_combined: str) -> bool:
    if isinstance(parsed, dict) and str(parsed.get("next_action") or "").strip().lower() == "wait":
        return True
    if '"next_action"' in raw_combined and '"wait"' in raw_combined:
        return True
    return False


def _cleanup_stale_image_outputs(out_file: Path) -> None:
    """Remove pre-existing out_file and sibling extensions before --force regeneration."""
    candidates = [out_file, *(out_file.with_suffix(s) for s in _ALT_IMAGE_SUFFIXES)]
    for path in candidates:
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass


def _resolve_gflow_image_output(out_file: Path, cli_meta: dict[str, Any]) -> Path | None:
    """Locate the actual file written by gflow CLI.

    gflow 0.119.0 may write `<stem>.jpg` (or `.jpeg`/`.webp`) even when `--out-file <stem>.png`
    is requested. Inspect the exact path first, then CLI JSON metadata, then sibling extensions.
    """
    if out_file.is_file():
        return out_file
    for key in ("out_file", "output_file", "path", "file"):
        raw = cli_meta.get(key)
        if isinstance(raw, str) and raw.strip():
            cand = Path(raw.strip())
            if cand.is_file():
                return cand
    for suffix in _ALT_IMAGE_SUFFIXES:
        cand = out_file.with_suffix(suffix)
        if cand.is_file():
            return cand
    return None


def _convert_image_to_target(src_file: Path, out_file: Path) -> None:
    """Convert an alternate-extension gflow output (e.g. .jpg/.webp) to the requested target path."""
    if src_file.resolve() == out_file.resolve():
        return
    img = cv2.imread(str(src_file), cv2.IMREAD_COLOR)
    if img is not None:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(out_file), img, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
            raise RuntimeFailure(f"google_gflow failed to convert {src_file} to {out_file}")
    else:
        try:
            with Image.open(src_file) as pil_img:
                out_file.parent.mkdir(parents=True, exist_ok=True)
                pil_img.convert("RGB").save(out_file)
        except OSError as exc:
            raise RuntimeFailure(f"google_gflow cannot read generated image {src_file}: {exc}") from None
    try:
        src_file.unlink()
    except OSError:
        pass


def _normalize_image_lanczos(path: Path, width: int, height: int) -> None:
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        return
    h, w = img.shape[:2]
    if w == width and h == height:
        return
    resized = cv2.resize(img, (width, height), interpolation=cv2.INTER_LANCZOS4)
    cv2.imwrite(str(path), resized)


class GoogleGFlowProvider:
    """Google AI Pro/Ultra personal subscription local cost-saving adapter via `gflow` CLI.

    Open-source hygiene:
      - Zero hardcoded profile names, cookie paths, Flow project UUIDs, or local user paths.
      - All runtime parameters are injected via YAML or environment variables:
        `GFLOW_BIN`, `GFLOW_PROFILE`, `GFLOW_PROJECT`, `GFLOW_CLI_MAX_CREDITS`.
      - All subprocess invocations strictly use `shell=False` with explicit argv lists.
    """

    name = "google_gflow"

    def __init__(
        self,
        *,
        gflow_bin: str | None = None,
        gflow_profile: str | None = None,
        gflow_project: str | None = None,
        max_credits: int | None = None,
        image_model: str = "nano2",
        video_model: str = "omni-1.2-flash",
        aspect: str = "9:16",
        resolution: str = "720p",
        duration: int = 4,
        width: int = 1080,
        height: int = 1920,
        timeout_seconds: int = 600,
    ) -> None:
        self.gflow_bin = (gflow_bin or os.environ.get("GFLOW_BIN") or "gflow").strip()
        self.gflow_profile = (
            gflow_profile.strip()
            if isinstance(gflow_profile, str) and gflow_profile.strip()
            else None
        )
        self.gflow_project = (
            gflow_project.strip()
            if isinstance(gflow_project, str) and gflow_project.strip()
            else None
        )
        self.max_credits = max_credits
        self.image_model = image_model or "nano2"
        self.video_model = video_model or "omni-1.2-flash"
        self.aspect = aspect or "9:16"
        self.resolution = (resolution or "720p").strip().lower()
        self.duration = int(duration)
        self.width = int(width)
        self.height = int(height)
        self.timeout_seconds = max(1, int(timeout_seconds))

    def _resolved_profile(self) -> str | None:
        return self.gflow_profile or (os.environ.get("GFLOW_PROFILE") or "").strip() or None

    def _resolved_project(self) -> str | None:
        return self.gflow_project or (os.environ.get("GFLOW_PROJECT") or "").strip() or None

    def _resolved_max_credits(self) -> int | None:
        if self.max_credits is not None:
            return int(self.max_credits)
        raw = (os.environ.get("GFLOW_CLI_MAX_CREDITS") or "").strip()
        if not raw:
            return None
        try:
            return int(raw)
        except ValueError:
            raise InputError("GFLOW_CLI_MAX_CREDITS must be an integer") from None

    def build_image_command(
        self,
        prompt: str,
        refs: list[Path],
        out_file: Path,
        **kwargs: Any,
    ) -> list[str]:
        if not prompt.strip():
            raise InputError("google_gflow image prompt cannot be empty")
        model = str(kwargs.get("model") or self.image_model)
        subcmd = "i2i" if refs else "t2i"
        cmd: list[str] = [self.gflow_bin, "image", subcmd]
        profile = self._resolved_profile()
        project = self._resolved_project()
        if profile:
            cmd.extend(["--profile", profile])
        if project:
            cmd.extend(["--project", project])
        for ref in refs:
            cmd.extend(["--ref", str(Path(ref))])
        cmd.extend(
            [
                "--model",
                model,
                "--aspect",
                str(kwargs.get("aspect", self.aspect)),
            ]
        )
        thinking_level = kwargs.get("thinking_level")
        if thinking_level is None and model in GFLOW_THINKING_MODELS:
            thinking_level = "high"
        if thinking_level:
            cmd.extend(["--thinking-level", str(thinking_level)])
        cmd.extend(
            [
                "--out-file",
                str(out_file),
                "--json",
                "--",
                prompt,
            ]
        )
        return cmd

    def build_video_command(
        self,
        prompt: str,
        start_img: Path,
        end_img: Path | None,
        out_file: Path,
        **kwargs: Any,
    ) -> list[str]:
        if not prompt.strip():
            raise InputError("google_gflow video prompt cannot be empty")
        model = str(kwargs.get("model") or self.video_model)
        duration = int(kwargs.get("duration", self.duration))
        resolution = str(kwargs.get("resolution") or self.resolution or "720p").strip().lower()
        cmd: list[str] = [self.gflow_bin, "video", "i2v"]
        profile = self._resolved_profile()
        project = self._resolved_project()
        max_credits = kwargs.get("max_credits")
        if max_credits is None:
            max_credits = self._resolved_max_credits()
        if profile:
            cmd.extend(["--profile", profile])
        if project:
            cmd.extend(["--project", project])
        cmd.extend(
            [
                "--model",
                model,
                "--initial-frame",
                str(Path(start_img)),
            ]
        )
        if end_img is not None:
            cmd.extend(["--end-frame", str(Path(end_img))])
        cmd.extend(
            [
                "--duration",
                str(duration),
                "--resolution",
                resolution,
                "--aspect",
                str(kwargs.get("aspect", self.aspect)),
                "--out-file",
                str(out_file),
            ]
        )
        if max_credits is not None:
            cmd.extend(["--max-credits", str(int(max_credits))])
        cmd.extend(["--json", "--", prompt])
        return cmd

    def _run_cli(self, argv: list[str], *, operation: str) -> dict[str, Any]:
        max_wait_retries = len(GFLOW_WAIT_RETRY_DELAYS)
        for attempt in range(max_wait_retries + 1):
            try:
                proc = subprocess.run(
                    argv,
                    shell=False,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_seconds,
                    check=False,
                )
            except FileNotFoundError:
                raise RuntimeFailure(
                    f"google_gflow executable not found: {self.gflow_bin!r}. "
                    "Install gflow CLI or set GFLOW_BIN."
                ) from None
            except subprocess.TimeoutExpired:
                raise RuntimeFailure(
                    f"google_gflow {operation} timed out after {self.timeout_seconds}s"
                ) from None

            stdout = (proc.stdout or "").strip()
            stderr = (proc.stderr or "").strip()
            parsed = _extract_json_dict(stdout) or _extract_json_dict(stderr)
            combined = f"{stdout}\n{stderr}"

            if _is_transient_wait(parsed, combined):
                if attempt < max_wait_retries:
                    time.sleep(GFLOW_WAIT_RETRY_DELAYS[attempt])
                    continue
                raise RuntimeFailure(
                    f"google_gflow {operation} returned transient next_action='wait' "
                    f"after {max_wait_retries} retries",
                    details={"transient_wait": True, "retries": max_wait_retries},
                )

            if proc.returncode != 0:
                err_tail = sanitize_error_text((stderr or stdout)[-400:], max_len=240)
                raise RuntimeFailure(
                    f"google_gflow {operation} failed (exit={proc.returncode}): {err_tail}",
                    details={"exit_code": proc.returncode},
                )
            if parsed is not None:
                if attempt > 0:
                    parsed = {**parsed, "wait_retries": attempt}
                return parsed
            res: dict[str, Any] = {"raw_stdout": stdout}
            if attempt > 0:
                res["wait_retries"] = attempt
            return res
        raise RuntimeFailure(f"google_gflow {operation} exhausted retry loop")

    def generate_image(
        self,
        prompt: str,
        refs: list[Path],
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        out_file = Path(out_file)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        if kwargs.get("force"):
            _cleanup_stale_image_outputs(out_file)
        argv = self.build_image_command(prompt, refs, out_file, **kwargs)
        thinking_level_fallback = False
        try:
            cli_meta = self._run_cli(argv, operation="image")
        except RuntimeFailure as exc:
            exit_code = exc.details.get("exit_code") if isinstance(exc.details, dict) else None
            if "--thinking-level" in argv and exit_code not in (None, 0):
                if kwargs.get("force"):
                    _cleanup_stale_image_outputs(out_file)
                fallback_kwargs = {**kwargs, "thinking_level": ""}
                fallback_argv = self.build_image_command(prompt, refs, out_file, **fallback_kwargs)
                cli_meta = self._run_cli(fallback_argv, operation="image")
                thinking_level_fallback = True
            else:
                raise
        produced = _resolve_gflow_image_output(out_file, cli_meta)
        if produced is None:
            raise RuntimeFailure(f"google_gflow image succeeded but did not produce {out_file}")
        converted_from: str | None = None
        if produced.resolve() != out_file.resolve():
            converted_from = str(produced)
            _convert_image_to_target(produced, out_file)

        width = int(kwargs.get("width", self.width))
        height = int(kwargs.get("height", self.height))
        bg_preset = str(kwargs.get("background_preset") or "")
        framing = str(kwargs.get("framing") or "")
        avatar_style = str(kwargs.get("avatar_style") or "realistic")
        postprocess_meta: dict[str, Any] | None = None
        if (kwargs.get("use_standard_template") or avatar_style == "stylized_3d") and (
            bg_preset in {"hologram_pure_black", "hologram_dark"}
            or (bg_preset == "studio_white" and framing == "full_body")
        ):
            master_path = out_file.with_name("anchor_master.png")
            shutil.copy2(out_file, master_path)
            postprocess_meta = postprocess_hologram_anchor(
                master_path,
                out_file,
                framing=framing,
                background_preset=bg_preset,
                width=width,
                height=height,
                avatar_style=avatar_style,
            )
        else:
            _normalize_image_lanczos(out_file, width, height)

        result: dict[str, Any] = {
            "ok": True,
            "provider": self.name,
            "model": str(kwargs.get("model") or self.image_model),
            "path": str(out_file),
            "cli": cli_meta,
        }
        if thinking_level_fallback:
            result["thinking_level_fallback"] = True
        if converted_from:
            result["converted_from"] = converted_from
        if postprocess_meta is not None:
            result["postprocess"] = postprocess_meta
        return result

    def generate_video(
        self,
        prompt: str,
        start_img: Path,
        end_img: Path | None,
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        out_file = Path(out_file)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        if kwargs.get("force") and out_file.is_file():
            try:
                out_file.unlink()
            except OSError:
                pass
        argv = self.build_video_command(prompt, start_img, end_img, out_file, **kwargs)
        cli_meta = self._run_cli(argv, operation="video")
        if not out_file.is_file():
            raise RuntimeFailure(f"google_gflow video succeeded but did not produce {out_file}")
        return {
            "ok": True,
            "provider": self.name,
            "model": str(kwargs.get("model") or self.video_model),
            "path": str(out_file),
            "cli": cli_meta,
        }

    def doctor(self) -> dict[str, Any]:
        resolved_bin = shutil.which(self.gflow_bin)
        return {
            "ok": bool(resolved_bin),
            "provider": self.name,
            "adapter_type": "google_ai_pro_ultra_personal_subscription",
            "gflow_bin": self.gflow_bin,
            "gflow_bin_resolved": resolved_bin,
            "image_model": self.image_model,
            "video_model": self.video_model,
            "resolution": self.resolution,
            "duration": self.duration,
            "profile_configured": bool(self._resolved_profile()),
            "project_configured": bool(self._resolved_project()),
            "max_credits": self._resolved_max_credits(),
            "image_ready": bool(resolved_bin),
            "video_ready": bool(resolved_bin),
        }
