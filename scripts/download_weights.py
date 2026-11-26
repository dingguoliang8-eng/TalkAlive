#!/usr/bin/env python3
"""On-demand GPU weight downloader with mandatory upstream license disclosures.

Zero model weights are bundled in the TalkAlive repository. This script displays
the exact upstream license and non-commercial restrictions for each GPU engine
and requires explicit user acceptance before downloading anything.
"""

from __future__ import annotations

import argparse
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class EngineSpec:
    name: str
    hardware: str
    license_summary: str
    warning_level: str  # INFO | RED_WARNING
    compliance_notice: str
    files: tuple[tuple[str, str], ...]  # (relative_target_path, upstream_url)


ENGINES: dict[str, EngineSpec] = {
    "musetalk-1.5": EngineSpec(
        name="musetalk-1.5",
        hardware="NVIDIA GPU (>=6GB VRAM)",
        license_summary="MIT (code) + Third-party dataset notices (HDTF / CelebAMask-HQ)",
        warning_level="INFO",
        compliance_notice=(
            "MuseTalk 1.5 code is MIT-licensed, but upstream weights and auxiliary models "
            "(such as face-parsing / CelebAMask-HQ and HDTF dataset terms) carry third-party "
            "restrictions. Audit all sub-models before commercial deployment. SyncNet is omitted."
        ),
        files=(
            (
                "musetalk/musetalkV15/unet.pth",
                "https://huggingface.co/TMElyralab/MuseTalk/resolve/main/musetalkV15/unet.pth",
            ),
            (
                "musetalk/musetalkV15/musetalk.json",
                "https://huggingface.co/TMElyralab/MuseTalk/resolve/main/musetalkV15/musetalk.json",
            ),
        ),
    ),
    "quicktalk": EngineSpec(
        name="quicktalk",
        hardware="NVIDIA GPU (>=8GB VRAM) + explicit ENABLE_QUICKTALK=1",
        license_summary="RED WARNING: No explicit commercial license + non-commercial InsightFace",
        warning_level="RED_WARNING",
        compliance_notice=(
            "[RED WARNING] QuickTalk compiled TorchScript weights provide NO explicit commercial "
            "license grant and rely on non-commercial InsightFace preprocessing. "
            "FOR LEARNING AND RESEARCH EVALUATION ONLY. Disabled by default (set ENABLE_QUICKTALK=1)."
        ),
        files=(
            (
                "quicktalk/README_PLACEHOLDER.txt",
                "https://github.com/lipku/LiveTalking/blob/main/README.md",
            ),
        ),
    ),
    "wav2lip-256": EngineSpec(
        name="wav2lip-256",
        hardware="NVIDIA GPU (>=4GB VRAM)",
        license_summary="RED WARNING: LRS2 dataset non-commercial research restriction",
        warning_level="RED_WARNING",
        compliance_notice=(
            "[RED WARNING] Wav2Lip-256 weights trained on the LRS2 dataset are strictly limited "
            "to NON-COMMERCIAL academic and research use. Do NOT use in commercial products."
        ),
        files=(
            (
                "wav2lip/wav2lip256.pth",
                "https://huggingface.co/spaces/lipku/LiveTalking/resolve/main/models/wav2lip.pth",
            ),
        ),
    ),
    "wav2lip-384": EngineSpec(
        name="wav2lip-384",
        hardware="NVIDIA GPU (>=6GB VRAM)",
        license_summary="RED WARNING: LRS2 dataset non-commercial research restriction",
        warning_level="RED_WARNING",
        compliance_notice=(
            "[RED WARNING] Wav2Lip-384 weights trained on the LRS2 dataset are strictly limited "
            "to NON-COMMERCIAL academic and research use. Do NOT use in commercial products."
        ),
        files=(
            (
                "wav2lip/wav2lip384.pth",
                "https://huggingface.co/spaces/lipku/LiveTalking/resolve/main/models/wav2lip384.pth",
            ),
        ),
    ),
}


def print_engine_list() -> None:
    print("Supported GPU LipSync engines (zero weights bundled in Git):")
    for spec in ENGINES.values():
        tag = "[RED WARNING]" if spec.warning_level == "RED_WARNING" else "[NOTICE]"
        print(f"  - {spec.name:14s} | {spec.hardware:34s} | {tag} {spec.license_summary}")


def confirm_license(spec: EngineSpec, accept_flag: bool) -> bool:
    print("=" * 72)
    print(f"Engine   : {spec.name}")
    print(f"Hardware : {spec.hardware}")
    print(f"License  : {spec.license_summary}")
    print("-" * 72)
    print(spec.compliance_notice)
    print("=" * 72)
    if accept_flag:
        print("[license] Accepted via --accept-license flag.")
        return True
    try:
        answer = input("Type 'YES' to confirm you understand and accept these license terms: ").strip()
    except EOFError:
        return False
    return answer == "YES"


def download_engine(spec: EngineSpec, target_dir: Path, dry_run: bool) -> int:
    for rel_path, url in spec.files:
        dest = target_dir / rel_path
        if dry_run:
            print(f"[dry-run] Would download {url} -> {dest}")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"[download] {url} -> {dest}")
        urllib.request.urlretrieve(url, dest)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download optional GPU weights for TalkAlive with license checks.")
    parser.add_argument("--list", action="store_true", help="List supported GPU engines and license summaries.")
    parser.add_argument("--engine", choices=sorted(ENGINES.keys()), help="Target GPU engine to download.")
    parser.add_argument("--target-dir", default="weights", help="Destination directory (gitignored, default: weights).")
    parser.add_argument("--accept-license", action="store_true", help="Non-interactive acceptance of upstream terms.")
    parser.add_argument("--dry-run", action="store_true", help="Print planned downloads without fetching network files.")
    args = parser.parse_args(argv)

    if args.list:
        print_engine_list()
        return 0

    if not args.engine:
        parser.error("Please specify --list or --engine <name>")

    spec = ENGINES[args.engine]
    if not confirm_license(spec, args.accept_license):
        print("Aborted: upstream license terms were not accepted.", file=sys.stderr)
        return 1

    return download_engine(spec, Path(args.target_dir), dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
