#!/usr/bin/env python3
###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Parameterized --models_dir and --save_path (removed hardcoded Windows path)
#    - Delegates to tools.bake_avatar.bake_musetalk (VAE + FaceParsing only, no UNet)
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
###############################################################################
"""MuseTalk 1.5 offline avatar generator wrapper."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from tools.bake_avatar import bake_musetalk


def generate_avatar(
    video_path: str,
    avatar_id: str,
    save_path: str = "./data/avatars",
    models_dir: str = "./models",
    bbox_shift: int = 0,
    extra_margin: int = 10,
    parsing_mode: str = "jaw",
    version: str = "v15",
    left_cheek_width: int = 90,
    right_cheek_width: int = 90,
    device: str = "auto",
):
    return bake_musetalk(
        video_path=Path(video_path),
        avatar_id=avatar_id,
        output_dir=Path(save_path),
        models_dir=Path(models_dir),
        device=device,
        bbox_shift=bbox_shift,
        extra_margin=extra_margin,
        parsing_mode=parsing_mode,
        version=version,
        left_cheek_width=left_cheek_width,
        right_cheek_width=right_cheek_width,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate MuseTalk 1.5 avatar assets.")
    parser.add_argument("--file", required=True, help="Input video file or frames directory.")
    parser.add_argument("--avatar_id", default="demo_idle", type=str)
    parser.add_argument("--save_path", default="./data/avatars", type=str)
    parser.add_argument("--models_dir", default="./models", type=str)
    parser.add_argument("--version", type=str, default="v15", choices=["v1", "v15"])
    parser.add_argument("--gpu_id", type=int, default=None)
    parser.add_argument("--left_cheek_width", type=int, default=90)
    parser.add_argument("--right_cheek_width", type=int, default=90)
    parser.add_argument("--bbox_shift", type=int, default=0)
    parser.add_argument("--extra_margin", type=int, default=10)
    parser.add_argument("--parsing_mode", default="jaw")
    args = parser.parse_args(argv)

    if args.gpu_id is not None:
        os.environ["CUDA_VISIBLE_DEVICES"] = str(args.gpu_id)

    generate_avatar(
        video_path=args.file,
        avatar_id=args.avatar_id,
        save_path=args.save_path,
        models_dir=args.models_dir,
        bbox_shift=args.bbox_shift,
        extra_margin=args.extra_margin,
        parsing_mode=args.parsing_mode,
        version=args.version,
        left_cheek_width=args.left_cheek_width,
        right_cheek_width=args.right_cheek_width,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
