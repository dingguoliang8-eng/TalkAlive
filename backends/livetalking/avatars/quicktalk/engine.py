###############################################################################
#  Copyright (C) 2026 TalkAlive Contributors
#  Licensed under the Apache License, Version 2.0.
#
#  COMPLIANCE NOTICE:
#  QuickTalk weights carry no explicit commercial license and offline baking
#  depends on non-commercial InsightFace. This backend is disabled by default
#  and requires explicit ENABLE_QUICKTALK=1 opt-in for research/non-commercial
#  evaluation only.
###############################################################################
"""Shared QuickTalk + HuBERT engine using pure PyTorch GPU warp/ROI paste."""

from __future__ import annotations

import os
from pathlib import Path
from threading import Lock

import cv2
import numpy as np
import torch
import torch.nn.functional as F
from transformers import HubertModel, Wav2Vec2FeatureExtractor

from utils.logger import logger

_MIN_HUBERT_SAMPLES_16K = 480


def _norm_mat(h: int, w: int, device: torch.device, dtype: torch.dtype) -> torch.Tensor:
    m = torch.eye(3, device=device, dtype=dtype).unsqueeze(0)
    m[:, 0, 0] = 2.0 / max(w - 1, 1)
    m[:, 1, 1] = 2.0 / max(h - 1, 1)
    m[:, 0, 2] = -1.0
    m[:, 1, 2] = -1.0
    return m


def pure_torch_warp_affine(
    src: torch.Tensor,
    M: torch.Tensor,
    dsize: tuple[int, int],
    fill_value: torch.Tensor,
) -> torch.Tensor:
    """Pure-PyTorch equivalent of kornia warp_affine(align_corners=True, padding_mode='fill')."""
    B, C, Hs, Ws = src.shape
    Hd, Wd = dsize
    bottom = (
        torch.tensor([0.0, 0.0, 1.0], device=M.device, dtype=torch.float32)
        .view(1, 1, 3)
        .expand(B, 1, 3)
    )
    M33 = torch.cat([M.float(), bottom], dim=1)
    dst_norm = (
        _norm_mat(Hd, Wd, M.device, torch.float32)
        @ M33
        @ torch.linalg.inv(_norm_mat(Hs, Ws, M.device, torch.float32))
    )
    src_norm = torch.linalg.inv(dst_norm)

    xs = torch.linspace(-1.0, 1.0, Wd, device=src.device, dtype=torch.float32)
    ys = torch.linspace(-1.0, 1.0, Hd, device=src.device, dtype=torch.float32)
    by, bx = torch.meshgrid(ys, xs, indexing="ij")
    m = src_norm
    grid = torch.stack(
        [
            m[:, 0, 0, None, None] * bx + m[:, 0, 1, None, None] * by + m[:, 0, 2, None, None],
            m[:, 1, 0, None, None] * bx + m[:, 1, 1, None, None] * by + m[:, 1, 2, None, None],
        ],
        dim=-1,
    ).to(dtype=src.dtype)

    out = F.grid_sample(src, grid, mode="bilinear", padding_mode="zeros", align_corners=True)
    ones = torch.ones_like(src)
    inv_ones = 1.0 - F.grid_sample(
        ones, grid, mode="bilinear", padding_mode="zeros", align_corners=True
    )
    fv = fill_value.view(1, C, 1, 1).to(device=src.device, dtype=src.dtype)
    return out + inv_ones * fv


def _load_fixed_mask(repair_path: Path, resolution: int, device: torch.device) -> torch.Tensor:
    mask_image = np.load(str(repair_path))
    mask_image = cv2.cvtColor(mask_image, cv2.COLOR_BGR2RGB)
    mask_image = cv2.resize(
        mask_image, (resolution, resolution), interpolation=cv2.INTER_LANCZOS4
    )
    mask_image = mask_image.astype(np.float32) / 255.0
    chw = np.transpose(mask_image, (2, 0, 1))
    return torch.from_numpy(chw).unsqueeze(0).to(device=device, dtype=torch.float32)


class QuickTalkEngine:
    """Process-wide singleton holding HuBERT-large + QuickTalk TorchScript weights."""

    def __init__(self, asset_root: str | Path, device: torch.device) -> None:
        self.asset_root = Path(asset_root)
        self.checkpoints = self.asset_root / "checkpoints"
        self.pth_path = self.checkpoints / "quicktalk.pth"
        self.repair_path = self.checkpoints / "repair.npy"
        self.hubert_path = self.checkpoints / "chinese-hubert-large"
        self.device = device
        self.resolution = 256

        if not self.pth_path.is_file():
            raise FileNotFoundError(f"QuickTalk model not found: {self.pth_path}")
        if not self.repair_path.is_file():
            raise FileNotFoundError(f"QuickTalk repair mask not found: {self.repair_path}")
        if not self.hubert_path.is_dir():
            raise FileNotFoundError(f"QuickTalk HuBERT directory not found: {self.hubert_path}")

        if self.device.type == "cuda":
            torch.backends.cuda.matmul.allow_tf32 = True
            torch.backends.cudnn.allow_tf32 = True
            torch.backends.cudnn.benchmark = True

        self._hubert_lock = Lock()
        self._infer_lock = Lock()

        local_only = os.environ.get("HF_HUB_OFFLINE", "1").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        logger.info("[QuickTalk] loading HuBERT from %s (local_only=%s)", self.hubert_path, local_only)
        self.feature_extractor = Wav2Vec2FeatureExtractor.from_pretrained(
            str(self.hubert_path), local_files_only=local_only
        )
        self.hubert_model = HubertModel.from_pretrained(
            str(self.hubert_path), local_files_only=local_only
        ).to(self.device)
        if self.device.type == "cuda":
            self.hubert_model = self.hubert_model.half()
        self.hubert_model.eval()

        logger.info("[QuickTalk] loading TorchScript model from %s", self.pth_path)
        model = torch.jit.load(str(self.pth_path), map_location=self.device).eval()
        if os.environ.get("QUICKTALK_JIT_OPT", "1").strip().lower() in ("1", "true", "yes", "on"):
            try:
                model = torch.jit.optimize_for_inference(torch.jit.freeze(model))
            except Exception as exc:
                logger.warning("[QuickTalk] optimize_for_inference skipped: %s", exc)
        self.model = model

        self.mask_image = _load_fixed_mask(self.repair_path, self.resolution, self.device)
        self.mask_1ch = self.mask_image[:, 0:1].contiguous()
        self.fill_value = torch.tensor([127.0, 127.0, 127.0], device=self.device, dtype=torch.float32)

    @torch.inference_mode()
    def extract_hubert(self, wav_16k: np.ndarray) -> np.ndarray:
        wav = np.asarray(wav_16k, dtype=np.float32).reshape(-1)
        if wav.size < _MIN_HUBERT_SAMPLES_16K:
            wav = np.pad(wav, (0, _MIN_HUBERT_SAMPLES_16K - wav.size), mode="constant")
        with self._hubert_lock:
            inputs = self.feature_extractor(
                wav, sampling_rate=16000, return_tensors="pt"
            ).input_values.to(self.device)
            if self.device.type == "cuda":
                inputs = inputs.half()
            outputs = self.hubert_model(inputs)
            return outputs.last_hidden_state.squeeze(0).float().detach().cpu().numpy()

    @torch.inference_mode()
    def run_frame_and_paste_roi(
        self,
        rep_chunk: np.ndarray,
        face_rgb_u8: torch.Tensor,
        full_frame_bgr: np.ndarray,
        coords: tuple[int, int, int, int],
        roi: tuple[int, int, int, int],
        inv_affine_roi: torch.Tensor,
        hard_mask_roi: torch.Tensor,
        soft_mask_roi: torch.Tensor,
        hn: torch.Tensor,
        cn: torch.Tensor,
    ) -> tuple[tuple[np.ndarray, tuple[int, int, int, int]], torch.Tensor, torch.Tensor]:
        x1, y1, x2, y2 = coords
        x0, y0, rx1, ry1 = roi
        roi_h = ry1 - y0
        roi_w = rx1 - x0
        with self._infer_lock:
            rep_t = (
                torch.from_numpy(np.ascontiguousarray(rep_chunk, dtype=np.float32))
                .unsqueeze(0)
                .to(device=self.device, dtype=torch.float32, non_blocking=True)
            )
            face_t = (
                face_rgb_u8.to(device=self.device, dtype=torch.float32, non_blocking=True)
                .permute(2, 0, 1)
                .unsqueeze(0)
                / 255.0
            )
            masked_t = face_t * self.mask_image
            face_input = torch.cat((self.mask_1ch, masked_t, face_t), dim=1)

            g, hn_out, cn_out = self.model(rep_t, face_input, hn, cn)
            patch_t = g.squeeze(0)[[2, 1, 0], :, :]  # RGB -> BGR
            patch_t = F.interpolate(
                patch_t.unsqueeze(0),
                size=(y2 - y1, x2 - x1),
                mode="bicubic",
                align_corners=False,
                antialias=True,
            )
            inv_face = (
                pure_torch_warp_affine(
                    patch_t,
                    inv_affine_roi.unsqueeze(0).to(
                        device=self.device, dtype=torch.float32, non_blocking=True
                    ),
                    (roi_h, roi_w),
                    self.fill_value,
                )
                .squeeze(0)
                .clamp(0.0, 1.0)
                * 255.0
            )

            hard_m = hard_mask_roi.to(
                device=self.device, dtype=torch.float32, non_blocking=True
            ).unsqueeze(0)
            soft_m = soft_mask_roi.to(
                device=self.device, dtype=torch.float32, non_blocking=True
            ).unsqueeze(0)
            base_roi = (
                torch.from_numpy(np.ascontiguousarray(full_frame_bgr[y0:ry1, x0:rx1]))
                .to(device=self.device, dtype=torch.float32, non_blocking=True)
                .permute(2, 0, 1)
                .contiguous()
            )
            roi_out = soft_m * (hard_m * inv_face) + (1.0 - soft_m) * base_roi
            roi_bgr_u8 = (
                roi_out.permute(1, 2, 0)
                .contiguous()
                .clamp(0.0, 255.0)
                .to(torch.uint8)
                .cpu()
                .numpy()
            )
        return (roi_bgr_u8, roi), hn_out, cn_out

    @torch.inference_mode()
    def warm_up(self, iterations: int = 8) -> None:
        dummy_wav = np.zeros(16000, dtype=np.float32)
        _ = self.extract_hubert(dummy_wav)
        rep_t = torch.zeros((1, 10, 1024), device=self.device, dtype=torch.float32)
        face_t = torch.zeros(
            (1, 7, self.resolution, self.resolution), device=self.device, dtype=torch.float32
        )
        hn = torch.zeros((2, 1, 576), device=self.device, dtype=torch.float32)
        cn = torch.zeros((2, 1, 576), device=self.device, dtype=torch.float32)
        patch_dummy = torch.zeros((1, 3, 280, 210), device=self.device, dtype=torch.float32)
        m_dummy = torch.tensor(
            [[[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]], device=self.device, dtype=torch.float32
        )
        with self._infer_lock:
            for _ in range(max(1, iterations)):
                g, hn, cn = self.model(rep_t, face_t, hn, cn)
                _ = F.interpolate(
                    g, size=(280, 210), mode="bicubic", align_corners=False, antialias=True
                )
                _ = pure_torch_warp_affine(patch_dummy, m_dummy, (320, 260), self.fill_value)
        if self.device.type == "cuda":
            torch.cuda.synchronize(self.device)
