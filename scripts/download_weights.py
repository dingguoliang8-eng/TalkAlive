#!/usr/bin/env python3
"""On-demand GPU weight downloader & completeness checker with mandatory license disclosures.

Zero model weights are bundled in the TalkAlive repository. This script displays
the exact upstream license and non-commercial restrictions for each GPU engine,
requires explicit acceptance before downloading or verifying weights, and keeps
the default output under the gitignored ./weights directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile


@dataclass(frozen=True)
class FileIntegrity:
    size: int
    sha256: str


@dataclass(frozen=True)
class EngineSpec:
    name: str
    hardware: str
    license_summary: str
    warning_level: str  # INFO | RED_WARNING
    compliance_notice: str
    files: tuple[tuple[str, str], ...]  # (relative_target_path, upstream_url)
    required_paths: tuple[tuple[str, str], ...] = ()  # (relative_target_path, "file" | "dir")
    manual_instructions: str = ""
    reuse_existing: bool = False
    integrity: dict[str, FileIntegrity] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.reuse_existing and self.integrity.keys() != {rel for rel, _ in self.files}:
            raise ValueError(f"incomplete weight integrity manifest for {self.name}")


# Published LFS object IDs for the pinned revisions. For Git blobs, SHA-256 was
# computed from the pinned raw file after matching its upstream Git object ID.
_PINNED_INTEGRITY = json.loads(Path(__file__).with_name("weight_integrity.json").read_text(encoding="utf-8"))


def _integrity_for(engine: str) -> dict[str, FileIntegrity]:
    return {path: FileIntegrity(**entry) for path, entry in _PINNED_INTEGRITY[engine].items()}


_WAN_REPO = "Wan-AI/Wan2.1-VACE-14B-diffusers"
_WAN_REVISION = "db79b90c60bbb45ceec9e41b9d5a4df934538ac4"
_WAN_FILES = (
    "model_index.json",
    "scheduler/scheduler_config.json",
    "text_encoder/config.json",
    "text_encoder/model.safetensors.index.json",
    *(f"text_encoder/model-{i:05d}-of-00003.safetensors" for i in range(1, 4)),
    "tokenizer/special_tokens_map.json",
    "tokenizer/spiece.model",
    "tokenizer/tokenizer.json",
    "tokenizer/tokenizer_config.json",
    "transformer/config.json",
    "transformer/diffusion_pytorch_model.safetensors.index.json",
    *(f"transformer/diffusion_pytorch_model-{i:05d}-of-00013.safetensors" for i in range(1, 14)),
    "vae/config.json",
    "vae/diffusion_pytorch_model.safetensors",
)
_LIGHTX2V_REPO = "lightx2v/Wan2.1-T2V-14B-StepDistill-CfgDistill-Lightx2v"
_LIGHTX2V_REVISION = "f683105866bf9afe574cb2dea6069c7f3d003e54"
_LIGHTX2V_FILE = "Wan21_T2V_14B_lightx2v_cfg_step_distill_lora_rank64.safetensors"
_DWPOSE_REPO = "yzd-v/DWPose"
_DWPOSE_REVISION = "1a7144101628d69ee7a3768d1ee3a094070dc388"
_DWPOSE_FILES = ("dw-ll_ucoco_384.onnx", "yolox_l.onnx")


def _hf_files(
    repo: str, revision: str, output_dir: str, paths: tuple[str, ...],
) -> tuple[tuple[str, str], ...]:
    return tuple(
        (f"{output_dir}/{path}", f"https://huggingface.co/{repo}/resolve/{revision}/{path}")
        for path in paths
    )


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
                "musetalkV15/unet.pth",
                "https://huggingface.co/TMElyralab/MuseTalk/resolve/main/musetalkV15/unet.pth",
            ),
            (
                "musetalkV15/musetalk.json",
                "https://huggingface.co/TMElyralab/MuseTalk/resolve/main/musetalkV15/musetalk.json",
            ),
            (
                "sd-vae/config.json",
                "https://huggingface.co/stabilityai/sd-vae-ft-mse/resolve/main/config.json",
            ),
            (
                "sd-vae/diffusion_pytorch_model.safetensors",
                "https://huggingface.co/stabilityai/sd-vae-ft-mse/resolve/main/diffusion_pytorch_model.safetensors",
            ),
            (
                "whisper/config.json",
                "https://huggingface.co/openai/whisper-tiny/resolve/main/config.json",
            ),
            (
                "whisper/preprocessor_config.json",
                "https://huggingface.co/openai/whisper-tiny/resolve/main/preprocessor_config.json",
            ),
            (
                "whisper/model.safetensors",
                "https://huggingface.co/openai/whisper-tiny/resolve/main/model.safetensors",
            ),
            (
                "face-parse-bisent/79999_iter.pth",
                "https://huggingface.co/ManyOtherFunctions/face-parse-bisent/resolve/main/79999_iter.pth",
            ),
            (
                "face-parse-bisent/resnet18-5c106cde.pth",
                "https://download.pytorch.org/models/resnet18-5c106cde.pth",
            ),
            (
                "s3fd/s3fd.pth",
                "https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth",
            ),
        ),
        required_paths=(
            ("musetalkV15/unet.pth", "file"),
            ("musetalkV15/musetalk.json", "file"),
            ("sd-vae/config.json", "file"),
            ("sd-vae/diffusion_pytorch_model.safetensors", "file"),
            ("whisper/config.json", "file"),
            ("whisper/preprocessor_config.json", "file"),
            ("whisper/model.safetensors", "file"),
            ("face-parse-bisent/79999_iter.pth", "file"),
            ("face-parse-bisent/resnet18-5c106cde.pth", "file"),
            ("s3fd/s3fd.pth", "file"),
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
        files=(),
        required_paths=(
            ("quicktalk/checkpoints/quicktalk.pth", "file"),
            ("quicktalk/checkpoints/repair.npy", "file"),
            ("quicktalk/checkpoints/chinese-hubert-large", "dir"),
        ),
        manual_instructions=(
            "QuickTalk weights are NOT auto-downloaded because upstream compiled checkpoints carry\n"
            "no explicit commercial redistribution license. For non-commercial research evaluation:\n"
            "  1. Obtain the QuickTalk TorchScript checkpoint (`quicktalk.pth`) and fixed face mask\n"
            "     (`repair.npy`) directly from the upstream QuickTalk research release.\n"
            "  2. Download `TencentGameMate/chinese-hubert-large` from HuggingFace into:\n"
            "       <target_dir>/quicktalk/checkpoints/chinese-hubert-large/\n"
            "  3. Place the files under your weights directory (mounted to /app/models in Docker):\n"
            "       <target_dir>/quicktalk/checkpoints/quicktalk.pth\n"
            "       <target_dir>/quicktalk/checkpoints/repair.npy\n"
            "       <target_dir>/quicktalk/checkpoints/chinese-hubert-large/\n"
            "  4. Verify local completeness with:\n"
            "       python scripts/download_weights.py --engine quicktalk --target-dir <target_dir> --check\n"
            "  5. Opt in explicitly at runtime and baking with ENABLE_QUICKTALK=1."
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
                "wav2lip.pth",
                "https://huggingface.co/spaces/lipku/LiveTalking/resolve/main/models/wav2lip.pth",
            ),
            (
                "s3fd/s3fd.pth",
                "https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth",
            ),
        ),
        required_paths=(
            ("wav2lip.pth", "file"),
            ("s3fd/s3fd.pth", "file"),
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
                "wav2lip384.pth",
                "https://huggingface.co/spaces/lipku/LiveTalking/resolve/main/models/wav2lip384.pth",
            ),
            (
                "s3fd/s3fd.pth",
                "https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth",
            ),
        ),
        required_paths=(
            ("wav2lip384.pth", "file"),
            ("s3fd/s3fd.pth", "file"),
        ),
    ),
    "wan-vace-14b": EngineSpec(
        name="wan-vace-14b",
        hardware="NVIDIA CUDA GPU (80 GB VRAM recommended)",
        license_summary="Apache-2.0 (Wan2.1-VACE-14B Diffusers weights and LightX2V 4-step LoRA)",
        warning_level="INFO",
        compliance_notice=(
            f"Wan2.1-VACE-14B model card and license: https://huggingface.co/{_WAN_REPO}/tree/{_WAN_REVISION}\n"
            f"LightX2V LoRA terms: https://huggingface.co/{_LIGHTX2V_REPO}/blob/{_LIGHTX2V_REVISION}/LICENSE.txt\n"
            "Wan2.1 includes the UMT5 text encoder and Wan VAE in the official snapshot. "
            "Keep upstream attribution and follow the model card notices."
        ),
        files=_hf_files(_WAN_REPO, _WAN_REVISION, "wan-vace-14b", _WAN_FILES)
        + _hf_files(_LIGHTX2V_REPO, _LIGHTX2V_REVISION, "lightx2v", (f"loras/{_LIGHTX2V_FILE}",)),
        reuse_existing=True,
        integrity=_integrity_for("wan-vace-14b"),
    ),
    "dwpose": EngineSpec(
        name="dwpose",
        hardware="CPU ONNX Runtime (no CUDA required)",
        license_summary="Apache-2.0 (upstream DWPose ONNX and YOLOX ONNX weights)",
        warning_level="INFO",
        compliance_notice=(
            f"DWPose/YOLOX weight license: https://huggingface.co/{_DWPOSE_REPO}/tree/{_DWPOSE_REVISION}\n"
            "DWPose ONNX source license: https://github.com/IDEA-Research/DWPose/blob/onnx/LICENSE"
        ),
        files=_hf_files(_DWPOSE_REPO, _DWPOSE_REVISION, "dwpose", _DWPOSE_FILES),
        reuse_existing=True,
        integrity=_integrity_for("dwpose"),
    ),
    "kokoro-local": EngineSpec(
        name="kokoro-local",
        hardware="CPU only (optional pip install -e '.[kokoro]')",
        license_summary="Apache-2.0 (Kokoro-82M & sherpa-onnx) + espeak-ng-data (GPL-3.0-or-later)",
        warning_level="INFO",
        compliance_notice=(
            "Kokoro-82M weights (https://huggingface.co/hexgrad/Kokoro-82M) and sherpa-onnx "
            "(https://github.com/k2-fsa/sherpa-onnx) are Apache-2.0 licensed.\n"
            "Note: the pre-packaged kokoro-int8-multi-lang-v1_1.tar.bz2 archive bundles "
            "espeak-ng-data (GPL-3.0-or-later) for phonemization. Audit compliance before "
            "redistributing bundled binaries."
        ),
        files=(),
        required_paths=(
            ("kokoro-onnx/kokoro-int8-multi-lang-v1_1/model.int8.onnx", "file"),
            ("kokoro-onnx/kokoro-int8-multi-lang-v1_1/voices.bin", "file"),
            ("kokoro-onnx/kokoro-int8-multi-lang-v1_1/tokens.txt", "file"),
        ),
        manual_instructions=(
            "Install the optional Python dependency and extract Kokoro-82M ONNX weights:\n"
            "  1. Install optional extra (not included in default zero-GPU install):\n"
            "       pip install -e \".[kokoro]\"   # or: pip install sherpa-onnx\n"
            "  2. Download kokoro-int8-multi-lang-v1_1.tar.bz2 (~140 MB) from:\n"
            "       https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-int8-multi-lang-v1_1.tar.bz2\n"
            "  3. Extract into <target_dir>/kokoro-onnx/:\n"
            "       mkdir -p <target_dir>/kokoro-onnx && tar -xjf kokoro-int8-multi-lang-v1_1.tar.bz2 -C <target_dir>/kokoro-onnx/\n"
            "  4. Verify local completeness with:\n"
            "       python scripts/download_weights.py --engine kokoro-local --target-dir <target_dir> --check --accept-license\n"
            "  Default config path: weights/kokoro-onnx/kokoro-int8-multi-lang-v1_1 (env: KOKORO_MODEL_DIR)."
        ),
    ),
}


def print_engine_list() -> None:
    print("Supported model weight sets (zero weights bundled in Git):")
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


def _valid_weight_file(path: Path, expected: FileIntegrity | None) -> bool:
    try:
        if not path.is_file():
            return False
        size = path.stat().st_size
        if expected is None:
            return size > 0
        if size != expected.size:
            return False
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest() == expected.sha256
    except FileNotFoundError:
        return False


def check_engine_weights(spec: EngineSpec, target_dir: Path) -> tuple[bool, list[Path], list[Path]]:
    """Check required paths and the integrity of pinned files."""
    checks = spec.required_paths or tuple((rel, "file") for rel, _ in spec.files)
    present: list[Path] = []
    missing: list[Path] = []
    for rel_path, kind in checks:
        dest = target_dir / rel_path
        valid = dest.is_dir() if kind == "dir" else _valid_weight_file(dest, spec.integrity.get(rel_path))
        if valid:
            present.append(dest)
        else:
            missing.append(dest)
    return len(missing) == 0, present, missing


def download_engine(spec: EngineSpec, target_dir: Path, dry_run: bool) -> int:
    if not spec.files:
        print(spec.manual_instructions)
        ok, present, missing = check_engine_weights(spec, target_dir)
        for p in present:
            print(f"[present] {p}")
        for m in missing:
            print(f"[missing] {m}")
        if dry_run:
            print(f"[dry-run] Manual acquisition required for {spec.name} (target: {target_dir}).")
            return 0
        if ok:
            print(f"[ok] All required local weights for {spec.name} are present under {target_dir}.")
            return 0
        print(
            f"[incomplete] Missing {len(missing)} required weight path(s) for {spec.name}.",
            file=sys.stderr,
        )
        return 1

    for rel_path, url in spec.files:
        dest = target_dir / rel_path
        if dry_run:
            print(f"[dry-run] Would download {url} -> {dest}")
            continue
        expected = spec.integrity.get(rel_path)
        if spec.reuse_existing and _valid_weight_file(dest, expected):
            print(f"[present] {dest}")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"[download] {url} -> {dest}")
        with NamedTemporaryFile(dir=dest.parent, suffix=".part", delete=False) as partial:
            temp_path = Path(partial.name)
        try:
            urllib.request.urlretrieve(url, temp_path)
            if not _valid_weight_file(temp_path, expected):
                reason = "size or SHA-256 mismatch" if expected is not None else "empty file"
                print(f"[fail] Download rejected for {rel_path} ({reason}).", file=sys.stderr)
                return 1
            temp_path.replace(dest)
        finally:
            temp_path.unlink(missing_ok=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Download or verify optional model weights for TalkAlive with license checks."
    )
    parser.add_argument("--list", action="store_true", help="List supported GPU engines and license summaries.")
    parser.add_argument("--engine", choices=sorted(ENGINES.keys()), help="Target GPU engine.")
    parser.add_argument(
        "--target-dir",
        default="weights",
        help="Destination directory (gitignored; mounted to /app/models in Docker, default: weights).",
    )
    parser.add_argument("--accept-license", action="store_true", help="Non-interactive acceptance of upstream terms.")
    parser.add_argument("--dry-run", action="store_true", help="Print planned downloads/paths without fetching files.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify local weights and pinned SHA-256 digests without downloading.",
    )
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

    target_dir = Path(args.target_dir)
    if args.check:
        ok, present, missing = check_engine_weights(spec, target_dir)
        for p in present:
            print(f"[present] {p}")
        for path in missing:
            status = "invalid" if path.exists() and path.relative_to(target_dir).as_posix() in spec.integrity else "missing"
            print(f"[{status}] {path}")
        if not ok and spec.manual_instructions:
            print("-" * 72)
            print(spec.manual_instructions)
        if ok:
            print(f"[ok] All required weights for {spec.name} verified under {target_dir}.")
            return 0
        print(
            f"[fail] {len(missing)} missing or invalid weight path(s) for {spec.name} under {target_dir}.",
            file=sys.stderr,
        )
        return 1

    return download_engine(spec, target_dir, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
