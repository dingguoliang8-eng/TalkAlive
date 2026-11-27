###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Removed all training and SyncNet utilities; kept inference-only helpers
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

import os

import cv2
import torch

from avatars.musetalk.models.unet import PositionalEncoding, UNet
from avatars.musetalk.models.vae import VAE


def load_all_model(
    unet_model_path=os.path.join("models", "musetalkV15", "unet.pth"),
    vae_type="sd-vae",
    unet_config=os.path.join("models", "musetalkV15", "musetalk.json"),
    device=None,
):
    vae = VAE(model_path=os.path.join("models", vae_type))
    unet = UNet(unet_config=unet_config, model_path=unet_model_path, device=device)
    pe = PositionalEncoding(d_model=384)
    return vae, unet, pe


def get_file_type(video_path: str) -> str:
    _, ext = os.path.splitext(video_path)
    if ext.lower() in [".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"]:
        return "image"
    if ext.lower() in [".avi", ".mp4", ".mov", ".flv", ".mkv"]:
        return "video"
    return "unsupported"


def get_video_fps(video_path: str) -> float:
    video = cv2.VideoCapture(video_path)
    fps = video.get(cv2.CAP_PROP_FPS)
    video.release()
    return fps


def datagen(whisper_chunks, vae_encode_latents, batch_size=8, delay_frame=0, device="cuda:0"):
    whisper_batch, latent_batch = [], []
    for i, w in enumerate(whisper_chunks):
        idx = (i + delay_frame) % len(vae_encode_latents)
        whisper_batch.append(w)
        latent_batch.append(vae_encode_latents[idx])
        if len(latent_batch) >= batch_size:
            yield torch.stack(whisper_batch), torch.cat(latent_batch, dim=0)
            whisper_batch, latent_batch = [], []
    if len(latent_batch) > 0:
        yield torch.stack(whisper_batch).to(device), torch.cat(latent_batch, dim=0).to(device)
