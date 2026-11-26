"""Tests for scripts/download_weights.py license gates and scripts/quickstart.sh syntax."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DOWNLOAD_SCRIPT = REPO_ROOT / "scripts" / "download_weights.py"
QUICKSTART_SCRIPT = REPO_ROOT / "scripts" / "quickstart.sh"


def test_download_weights_lists_all_4_gpu_engines():
    res = subprocess.run(
        [sys.executable, str(DOWNLOAD_SCRIPT), "--list"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0
    for engine in ("musetalk-1.5", "quicktalk", "wav2lip-256", "wav2lip-384"):
        assert engine in res.stdout


def test_download_weights_refuses_without_license_acceptance():
    res = subprocess.run(
        [sys.executable, str(DOWNLOAD_SCRIPT), "--engine", "quicktalk", "--dry-run"],
        capture_output=True,
        text=True,
        input="n\n",
        check=False,
    )
    assert res.returncode != 0
    combined = (res.stdout + res.stderr).lower()
    assert "insightface" in combined or "non-commercial" in combined or "research" in combined


def test_download_weights_dry_run_succeeds_with_accept_license():
    for engine in ("musetalk-1.5", "quicktalk", "wav2lip-256", "wav2lip-384"):
        res = subprocess.run(
            [
                sys.executable,
                str(DOWNLOAD_SCRIPT),
                "--engine",
                engine,
                "--dry-run",
                "--accept-license",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"{engine} dry-run failed: {res.stderr}"


def test_quickstart_script_has_valid_bash_syntax():
    assert QUICKSTART_SCRIPT.is_file()
    res = subprocess.run(
        ["bash", "-n", str(QUICKSTART_SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
