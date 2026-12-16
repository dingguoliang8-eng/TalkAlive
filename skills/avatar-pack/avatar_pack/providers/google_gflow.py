from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import cv2

from ..errors import InputError, RuntimeFailure
from ._http_safety import sanitize_error_text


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
        cmd: list[str] = [self.gflow_bin, "image", "i2i"]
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

        if proc.returncode != 0:
            err_tail = sanitize_error_text((proc.stderr or proc.stdout or "").strip()[-400:], max_len=240)
            raise RuntimeFailure(
                f"google_gflow {operation} failed (exit={proc.returncode}): {err_tail}"
            )
        stdout = (proc.stdout or "").strip()
        if stdout:
            try:
                parsed = json.loads(stdout)
                if isinstance(parsed, dict):
                    return parsed
            except ValueError:
                pass
        return {"raw_stdout": stdout}

    def generate_image(
        self,
        prompt: str,
        refs: list[Path],
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        out_file = Path(out_file)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        argv = self.build_image_command(prompt, refs, out_file, **kwargs)
        cli_meta = self._run_cli(argv, operation="image")
        if not out_file.is_file():
            raise RuntimeFailure(f"google_gflow image succeeded but did not produce {out_file}")
        _normalize_image_lanczos(
            out_file,
            int(kwargs.get("width", self.width)),
            int(kwargs.get("height", self.height)),
        )
        return {
            "ok": True,
            "provider": self.name,
            "model": str(kwargs.get("model") or self.image_model),
            "path": str(out_file),
            "cli": cli_meta,
        }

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
            "duration": self.duration,
            "profile_configured": bool(self._resolved_profile()),
            "project_configured": bool(self._resolved_project()),
            "max_credits": self._resolved_max_credits(),
            "image_ready": bool(resolved_bin),
            "video_ready": bool(resolved_bin),
        }
