###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Applied MuseTalk 1.5 inference refinement:
#      * PIL RGB avatar/mask loader (_read_avatar_images)
#      * map_location=device on latents.pt loading
#      * len(audiofeat_batch) + _loop_index for partial-batch frame-anchor splits
#      * INTER_LANCZOS4 resize + USM (sigma=0.8, amount=0.15) paste-back
#    - Removed all inference-unused SyncNet code and dependencies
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

from __future__ import annotations

import glob
import os
import pickle

import cv2
import numpy as np
from PIL import Image
import torch

from avatars.audio_features.whisper import WhisperASR
from avatars.base_avatar import BaseAvatar
from avatars.musetalk.myutil import get_image_blending
from avatars.musetalk.utils.utils import load_all_model
from avatars.musetalk.whisper.audio2feature import Audio2Feature
from registry import register
from utils.device import initialize_device
from utils.logger import logger

device = initialize_device()
logger.info("Using %s for MuseTalk inference.", device)

MT_PASTE_USM_SIGMA = float(os.environ.get("MT_PASTE_USM_SIGMA", "0.8"))
MT_PASTE_USM_AMOUNT = float(os.environ.get("MT_PASTE_USM_AMOUNT", "0.15"))


class _TAESDDecoderWrapper:
    """Drop-in fast decoder wrapper around diffusers AutoencoderTiny (MIT)."""

    def __init__(self, model_path: str, device: torch.device, use_fp16: bool) -> None:
        from diffusers import AutoencoderTiny

        dtype = torch.float16 if use_fp16 else torch.float32
        self.vae = AutoencoderTiny.from_pretrained(model_path, torch_dtype=dtype).to(device)
        self.vae.eval()
        self.device = device

    def decode_latents(self, latents: torch.Tensor) -> np.ndarray:
        # AutoencoderTiny decodes scaled diffusion latents directly (no 1/scaling_factor).
        image = self.vae.decode(latents.to(self.vae.dtype)).sample
        image = (image / 2 + 0.5).clamp(0, 1)
        image = image.detach().cpu().permute(0, 2, 3, 1).float().numpy()
        image = (image * 255).round().astype("uint8")
        return image[..., ::-1]  # RGB to BGR


def load_model():
    vae, unet, pe = load_all_model(device=device)
    timesteps = torch.tensor([0], device=device)
    use_fp16 = (
        device.type in ("cuda", "mps")
        and os.environ.get("MT_DTYPE", "").strip().lower() != "fp32"
    )
    use_taesd = os.environ.get("MT_USE_TAESD", "").strip().lower() in ("1", "true", "yes")
    taesd_path = os.environ.get("MT_TAESD_PATH", "./models/taesd").strip()
    if use_taesd and os.path.isfile(os.path.join(taesd_path, "config.json")):
        logger.info("Using TAESD fast decoder from %s (fp16=%s).", taesd_path, use_fp16)
        del vae
        vae = _TAESDDecoderWrapper(taesd_path, device=device, use_fp16=use_fp16)
        if device.type == "mps":
            torch.mps.empty_cache()
    if use_fp16:
        pe = pe.half().to(device)
        vae.vae = vae.vae.half().to(device)
        unet.model = unet.model.half().to(device)
    else:
        pe = pe.float().to(device)
        vae.vae = vae.vae.float().to(device)
        unet.model = unet.model.float().to(device)
    audio_processor = Audio2Feature(model_path="./models/whisper")
    return vae, unet, pe, timesteps, audio_processor


def _read_avatar_images(paths: list[str]) -> list[np.ndarray]:
    if not paths:
        raise ValueError("MuseTalk avatar contains no images")
    images: list[np.ndarray] = []
    for path in paths:
        with Image.open(path) as image:
            rgb = np.asarray(image.convert("RGB"))
            images.append(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    return images


def load_avatar(avatar_id: str, avatar_root: str | os.PathLike[str] | None = None):
    root = str(avatar_root or os.environ.get("AVATAR_ROOT") or "./data/avatars").rstrip("/\\")
    avatar_path = os.path.join(root, avatar_id)
    full_imgs_path = f"{avatar_path}/full_imgs"
    coords_path = f"{avatar_path}/coords.pkl"
    latents_out_path = f"{avatar_path}/latents.pt"
    mask_out_path = f"{avatar_path}/mask"
    mask_coords_path = f"{avatar_path}/mask_coords.pkl"

    input_latent_list_cycle = torch.load(latents_out_path, map_location=device)
    with open(coords_path, "rb") as fh:
        coord_list_cycle = pickle.load(fh)
    input_img_list = glob.glob(os.path.join(full_imgs_path, "*.[jpJP][pnPN]*[gG]"))
    input_img_list = sorted(
        input_img_list, key=lambda x: int(os.path.splitext(os.path.basename(x))[0])
    )
    frame_list_cycle = _read_avatar_images(input_img_list)
    with open(mask_coords_path, "rb") as fh:
        mask_coords_list_cycle = pickle.load(fh)
    input_mask_list = glob.glob(os.path.join(mask_out_path, "*.[jpJP][pnPN]*[gG]"))
    input_mask_list = sorted(
        input_mask_list, key=lambda x: int(os.path.splitext(os.path.basename(x))[0])
    )
    mask_list_cycle = _read_avatar_images(input_mask_list)
    return (
        frame_list_cycle,
        mask_list_cycle,
        coord_list_cycle,
        mask_coords_list_cycle,
        input_latent_list_cycle,
    )


def apply_musetalk_paste_refinement(
    pred_frame: np.ndarray,
    target_wh: tuple[int, int],
    *,
    sigma: float = MT_PASTE_USM_SIGMA,
    amount: float = MT_PASTE_USM_AMOUNT,
) -> np.ndarray:
    """Resize with LANCZOS4 and apply mild USM sharpening (default: sigma=0.8, amount=0.15)."""
    res_frame = cv2.resize(
        pred_frame.astype(np.uint8),
        target_wh,
        interpolation=cv2.INTER_LANCZOS4,
    )
    if amount > 0.0 and sigma > 0.0:
        face = res_frame.astype(np.float32)
        blurred = cv2.GaussianBlur(face, (0, 0), sigmaX=sigma, sigmaY=sigma)
        res_frame = np.clip(face + amount * (face - blurred), 0, 255).astype(np.uint8)
    return res_frame


@torch.no_grad()
def warm_up(batch_size: int, model):
    logger.info("Warming up MuseTalk 1.5 model (batch_size=%d)...", batch_size)
    vae, unet, pe, timesteps, _audio_processor = model
    whisper_batch = np.ones((batch_size, 50, 384), dtype=np.uint8)
    latent_batch = torch.ones(batch_size, 8, 32, 32).to(unet.device)

    audio_feature_batch = torch.from_numpy(whisper_batch).to(
        device=unet.device, dtype=unet.model.dtype
    )
    audio_feature_batch = pe(audio_feature_batch)
    latent_batch = latent_batch.to(dtype=unet.model.dtype)
    pred_latents = unet.model(
        latent_batch,
        timesteps,
        encoder_hidden_states=audio_feature_batch,
    ).sample
    vae.decode_latents(pred_latents)


@register("avatar", "musetalk")
class MuseReal(BaseAvatar):
    @torch.no_grad()
    def __init__(self, opt, model, avatar):
        super().__init__(opt)
        self.vae, self.unet, self.pe, self.timesteps, self.audio_processor = model
        (
            self.frame_list_cycle,
            self.mask_list_cycle,
            self.coord_list_cycle,
            self.mask_coords_list_cycle,
            self.input_latent_list_cycle,
        ) = avatar
        self.configure_multi_avatar(opt.avatar_id, avatar)
        self.asr = WhisperASR(opt, self, self.audio_processor)
        self.asr.warm_up()

    @torch.no_grad()
    def inference_batch(self, index: int, audiofeat_batch, bundle=None):
        latents_cycle = bundle[4] if bundle is not None else self.input_latent_list_cycle
        length = len(latents_cycle)
        whisper_batch = np.stack(audiofeat_batch)
        latent_batch = []
        for i in range(len(audiofeat_batch)):
            idx = self._loop_index(length, index + i)
            latent_batch.append(latents_cycle[idx])
        latent_batch = torch.cat(latent_batch, dim=0)

        audio_feature_batch = torch.from_numpy(whisper_batch).to(
            device=self.unet.device,
            dtype=self.unet.model.dtype,
        )
        audio_feature_batch = self.pe(audio_feature_batch)
        latent_batch = latent_batch.to(dtype=self.unet.model.dtype)

        pred_latents = self.unet.model(
            latent_batch,
            self.timesteps,
            encoder_hidden_states=audio_feature_batch,
        ).sample
        return self.vae.decode_latents(pred_latents)

    def paste_back_frame(self, pred_frame, idx: int, bundle=None):
        if bundle is not None:
            frame_list, mask_list, coord_list, mask_coords_list, _ = bundle
        else:
            frame_list = self.frame_list_cycle
            mask_list = self.mask_list_cycle
            coord_list = self.coord_list_cycle
            mask_coords_list = self.mask_coords_list_cycle
        bbox = coord_list[idx]
        ori_frame = frame_list[idx].copy()
        x1, y1, x2, y2 = bbox

        res_frame = apply_musetalk_paste_refinement(pred_frame, (x2 - x1, y2 - y1))
        mask = mask_list[idx]
        mask_crop_box = mask_coords_list[idx]
        return get_image_blending(ori_frame, res_frame, bbox, mask, mask_crop_box)
