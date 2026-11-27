#!/usr/bin/env python3
###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Unified Wav2Lip-256 and Wav2Lip-384 offline baking with parameterized
#      --models_dir and --save_path
#    - Delegates to tools.bake_avatar.bake_wav2lip with OOM-safe S3FD batching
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
"""Wav2Lip-256 / Wav2Lip-384 offline avatar generator wrapper."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from tools.bake_avatar import bake_wav2lip


def generate_avatar(
    video_path: str,
    avatar_id: str,
    save_path: str = "./data/avatars",
    models_dir: str = "./models",
    img_size: int = 256,
    pads: list[int] | tuple[int, int, int, int] | None = None,
    nosmooth: bool = False,
    face_det_batch_size: int = 4,
    device: str = "auto",
):
    return bake_wav2lip(
        video_path=Path(video_path),
        avatar_id=avatar_id,
        output_dir=Path(save_path),
        models_dir=Path(models_dir),
        img_size=img_size,
        pads=tuple(pads) if pads is not None else None,
        nosmooth=nosmooth,
        face_det_batch_size=face_det_batch_size,
        device=device,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Wav2Lip-256 or Wav2Lip-384 avatar assets.")
    parser.add_argument("--video_path", required=True, type=str)
    parser.add_argument("--avatar_id", default="demo_idle", type=str)
    parser.add_argument("--save_path", default="./data/avatars", type=str)
    parser.add_argument("--models_dir", default="./models", type=str)
    parser.add_argument("--img_size", default=256, type=int, choices=[256, 384])
    parser.add_argument("--nosmooth", default=False, action="store_true")
    parser.add_argument("--pads", nargs=4, type=int, default=None)
    parser.add_argument("--face_det_batch_size", type=int, default=4)
    args = parser.parse_args(argv)

    generate_avatar(
        video_path=args.video_path,
        avatar_id=args.avatar_id,
        save_path=args.save_path,
        models_dir=args.models_dir,
        img_size=args.img_size,
        pads=args.pads,
        nosmooth=args.nosmooth,
        face_det_batch_size=args.face_det_batch_size,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
