###############################################################################
#  Copyright (C) 2026 TalkAlive Contributors
#  Licensed under the Apache License, Version 2.0.
#
#  COMPLIANCE NOTICE:
#  QuickTalk is experimental and disabled by default (ENABLE_QUICKTALK=1).
#  Upstream weights lack an explicit commercial license and offline baking
#  depends on non-commercial InsightFace. Research/non-commercial use only.
###############################################################################
"""QuickTalk digital human adapter registered into LiveTalking."""

from __future__ import annotations

import glob
import os
from threading import Lock

import cv2
import numpy as np
from PIL import Image
import torch

from avatars.audio_features.quicktalk_hubert import QuickTalkHubertASR
from avatars.base_avatar import BaseAvatar
from avatars.quicktalk.engine import QuickTalkEngine
from registry import register
from utils.device import initialize_device
from utils.logger import logger

device = initialize_device()
DEFAULT_QUICKTALK_ASSET_ROOT = os.environ.get("QUICKTALK_ASSET_ROOT", "./models/quicktalk")


def load_model(asset_root: str | None = None) -> QuickTalkEngine:
    root = asset_root or os.environ.get("QUICKTALK_ASSET_ROOT", DEFAULT_QUICKTALK_ASSET_ROOT)
    return QuickTalkEngine(asset_root=root, device=device)


def _read_avatar_images(paths: list[str]) -> list[np.ndarray]:
    if not paths:
        raise ValueError("QuickTalk avatar contains no images")
    images: list[np.ndarray] = []
    for path in paths:
        img = cv2.imread(path, cv2.IMREAD_COLOR)
        if img is None:
            with Image.open(path) as image:
                rgb = np.asarray(image.convert("RGB"))
                img = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        images.append(img)
    return images


def load_avatar(avatar_id: str):
    avatar_path = f"./data/avatars/{avatar_id}"
    full_imgs_path = f"{avatar_path}/full_imgs"
    bundle_path = f"{avatar_path}/quicktalk_bundle.pt"

    input_img_list = glob.glob(os.path.join(full_imgs_path, "*.[jpJP][pnPN]*[gG]"))
    input_img_list = sorted(
        input_img_list, key=lambda x: int(os.path.splitext(os.path.basename(x))[0])
    )
    frame_list_cycle = _read_avatar_images(input_img_list)

    bundle = torch.load(bundle_path, map_location="cpu", weights_only=True)
    if len(frame_list_cycle) != int(bundle["faces_rgb"].shape[0]):
        raise ValueError(
            f"QuickTalk avatar {avatar_id} frame count mismatch: "
            f"full_imgs={len(frame_list_cycle)} vs bundle={bundle['faces_rgb'].shape[0]}"
        )
    return frame_list_cycle, bundle


@torch.no_grad()
def warm_up(batch_size: int, model: QuickTalkEngine) -> None:
    logger.info("[QuickTalk] warming up shared engine (batch_size=%d)...", batch_size)
    model.warm_up(iterations=max(8, batch_size))
    logger.info("[QuickTalk] warmup complete")


@register("avatar", "quicktalk")
class QuickTalkReal(BaseAvatar):
    def __init__(self, opt, model: QuickTalkEngine, avatar):
        super().__init__(opt)
        self.engine = model
        self.frame_list_cycle, self.qt_bundle = avatar
        self.configure_multi_avatar(opt.avatar_id, avatar)

        self._qt_state_lock = Lock()
        self._hn = torch.zeros((2, 1, 576), device=self.engine.device, dtype=torch.float32)
        self._cn = torch.zeros((2, 1, 576), device=self.engine.device, dtype=torch.float32)

        self.asr = QuickTalkHubertASR(opt, self, self.engine)
        self.asr.warm_up()

    def _reset_qt_state(self) -> None:
        with self._qt_state_lock:
            self._hn = torch.zeros((2, 1, 576), device=self.engine.device, dtype=torch.float32)
            self._cn = torch.zeros((2, 1, 576), device=self.engine.device, dtype=torch.float32)

    def flush_talk(self):
        super().flush_talk()
        self._reset_qt_state()

    def on_speech_state_changed(self, speaking: bool) -> None:
        self._reset_qt_state()

    def on_avatar_switched(self, avatar_id: str, immediate: bool) -> None:
        self._reset_qt_state()

    @torch.no_grad()
    def inference_batch(self, index: int, audiofeat_batch, bundle=None):
        frame_list = bundle[0] if bundle is not None else self.frame_list_cycle
        qt_bundle = bundle[1] if bundle is not None else self.qt_bundle
        length = len(frame_list)

        faces_rgb = qt_bundle["faces_rgb"]
        coords_all = qt_bundle["coords"]
        rois_all = qt_bundle["rois"]
        inv_affines_all = qt_bundle["inv_affine_rois"]
        hard_masks = qt_bundle["hard_masks_roi"]
        soft_masks = qt_bundle["soft_masks_roi"]

        results = []
        with self._qt_state_lock:
            hn, cn = self._hn, self._cn
            for i, rep in enumerate(audiofeat_batch):
                idx = self._loop_index(length, index + i)
                c = coords_all[idx].tolist()
                r = rois_all[idx].tolist()
                roi_payload, hn, cn = self.engine.run_frame_and_paste_roi(
                    rep_chunk=rep,
                    face_rgb_u8=faces_rgb[idx],
                    full_frame_bgr=frame_list[idx],
                    coords=(c[0], c[1], c[2], c[3]),
                    roi=(r[0], r[1], r[2], r[3]),
                    inv_affine_roi=inv_affines_all[idx],
                    hard_mask_roi=hard_masks[idx],
                    soft_mask_roi=soft_masks[idx],
                    hn=hn,
                    cn=cn,
                )
                results.append(roi_payload)
            self._hn, self._cn = hn, cn
        return results

    def paste_back_frame(self, pred_frame, idx: int, bundle=None):
        frame_list = bundle[0] if bundle is not None else self.frame_list_cycle
        roi_bgr_u8, (x0, y0, x1, y1) = pred_frame
        combine_frame = frame_list[idx].copy()
        combine_frame[y0:y1, x0:x1] = roi_bgr_u8
        return combine_frame
