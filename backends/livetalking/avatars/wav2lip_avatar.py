###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Unified Wav2Lip-256 (fp32) & Wav2Lip-384 (SAM, fp16) automatic routing
#    - Jaw elliptical feather mask + 3-frame silence/speech transition
#    - Optional LANCZOS4 + USM (sigma=0.8, amount=0.15) paste refinement
#    - Removed SyncNet dependencies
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
import queue
import time

import cv2
import numpy as np
import torch

from avatars.audio_features.mel import MelASR
from avatars.base_avatar import BaseAvatar, _fit_to_canvas
from avatars.wav2lip.models import Wav2Lip as Wav2Lip256
from avatars.wav2lip.models.wav2lip import Wav2Lip as Wav2Lip384
from registry import register
from utils.device import initialize_device
from utils.image import read_imgs
from utils.logger import logger

device = initialize_device()
logger.info("Using %s for Wav2Lip inference.", device)

_INTERP_MAP = {
    "AREA": cv2.INTER_AREA,
    "CUBIC": cv2.INTER_CUBIC,
    "LANCZOS": cv2.INTER_LANCZOS4,
}
_RAW_INTERP = os.environ.get("W2L384_INTERP", "LANCZOS").strip().upper()
if _RAW_INTERP not in _INTERP_MAP:
    logger.warning("[W2L384] Unknown W2L384_INTERP=%s, fallback to LANCZOS", _RAW_INTERP)
    _RAW_INTERP = "LANCZOS"
W2L384_INTERP_NAME = _RAW_INTERP
W2L384_INTERP = _INTERP_MAP[W2L384_INTERP_NAME]
W2L384_FEATHER_PX = max(1, int(os.environ.get("W2L384_FEATHER_PX", "8")))
W2L384_USM_SIGMA = float(os.environ.get("W2L384_USM_SIGMA", "0.8"))
W2L384_USM_AMOUNT = float(os.environ.get("W2L384_USM_AMOUNT", "0.15"))
W2L384_TRANS_FRAMES = max(0, int(os.environ.get("W2L384_TRANS_FRAMES", "3")))
W2L384_TRANS_WEIGHTS = [
    (k + 1) / (W2L384_TRANS_FRAMES + 1) for k in range(W2L384_TRANS_FRAMES)
]
W2L384_BATCH_SIZE = max(1, int(os.environ.get("W2L384_BATCH_SIZE", "4")))
W2L384_MODEL_PATH = os.environ.get("W2L384_MODEL_PATH", "./models/wav2lip384.pth")

_w2l384_mask_cache: dict[tuple[int, int, int], np.ndarray] = {}


def build_jaw_elliptical_mask(h: int, w: int, feather_px: int = 8) -> np.ndarray:
    core = np.ones((h, w), dtype=np.uint8)
    cx, cy = int(round(w * 0.50)), int(round(h * 0.68))
    rx, ry = max(6, int(round(w * 0.28))), max(6, int(round(h * 0.17)))
    cv2.ellipse(core, (cx, cy), (rx, ry), 0, 0, 360, 0, -1)
    dist = cv2.distanceTransform(core, cv2.DIST_L2, 5)
    t = np.clip(dist / float(max(1, feather_px)), 0.0, 1.0)
    alpha = 1.0 - (3.0 * t * t - 2.0 * t * t * t)
    alpha[:3, :] = 0.0
    alpha[-3:, :] = 0.0
    alpha[:, :3] = 0.0
    alpha[:, -3:] = 0.0
    return np.clip(alpha, 0.0, 1.0)[:, :, None].astype(np.float32)


def get_w2l384_mask(h: int, w: int) -> np.ndarray:
    key = (h, w, W2L384_FEATHER_PX)
    mask = _w2l384_mask_cache.get(key)
    if mask is None:
        mask = build_jaw_elliptical_mask(h, w, W2L384_FEATHER_PX)
        _w2l384_mask_cache[key] = mask
    return mask


def _is_face_list_384(face_list) -> bool:
    if not face_list:
        return False
    shape = getattr(face_list[0], "shape", None)
    return shape is not None and len(shape) >= 2 and shape[0] == 384 and shape[1] == 384


def _load(checkpoint_path: str):
    return torch.load(checkpoint_path, map_location="cpu")


def _load_256_model(path: str):
    model = Wav2Lip256()
    logger.info("Load Wav2Lip-256 checkpoint from: %s", path)
    checkpoint = _load(path)
    sd = {k.replace("module.", ""): v for k, v in checkpoint["state_dict"].items()}
    model.load_state_dict(sd)
    return model.to(device).eval()


def _load_384_model(path: str):
    model = Wav2Lip384()
    checkpoint = _load(path)
    sd = {k.replace("module.", ""): v for k, v in checkpoint["state_dict"].items()}
    model.load_state_dict(sd)
    model = model.to(device).eval()
    if str(device).startswith("cuda"):
        model = model.half()
    logger.info(
        "[W2L384] loaded %s fp16=%s interp=%s feather=%d trans=%d bs=%d",
        os.path.basename(path),
        str(device).startswith("cuda"),
        W2L384_INTERP_NAME,
        W2L384_FEATHER_PX,
        W2L384_TRANS_FRAMES,
        W2L384_BATCH_SIZE,
    )
    return model


def load_model(path: str):
    models = {"256": None, "384": None}
    if os.path.isfile(path):
        models["256"] = _load_256_model(path)
    else:
        logger.warning("[W2L256] checkpoint not found at %s; 256 avatars unavailable", path)
    if os.path.isfile(W2L384_MODEL_PATH):
        models["384"] = _load_384_model(W2L384_MODEL_PATH)
    else:
        logger.warning("[W2L384] checkpoint not found at %s; 384 avatars unavailable", W2L384_MODEL_PATH)
    if models["256"] is None and models["384"] is None:
        raise FileNotFoundError(
            f"No Wav2Lip checkpoint found at {path} or {W2L384_MODEL_PATH}"
        )
    return models


def load_avatar(avatar_id: str):
    avatar_path = f"./data/avatars/{avatar_id}"
    full_imgs_path = f"{avatar_path}/full_imgs"
    face_imgs_path = f"{avatar_path}/face_imgs"
    coords_path = f"{avatar_path}/coords.pkl"

    with open(coords_path, "rb") as fh:
        coord_list_cycle = pickle.load(fh)
    input_img_list = sorted(
        glob.glob(os.path.join(full_imgs_path, "*.[jpJP][pnPN]*[gG]")),
        key=lambda x: int(os.path.splitext(os.path.basename(x))[0]),
    )
    frame_list_cycle = read_imgs(input_img_list)
    input_face_list = sorted(
        glob.glob(os.path.join(face_imgs_path, "*.[jpJP][pnPN]*[gG]")),
        key=lambda x: int(os.path.splitext(os.path.basename(x))[0]),
    )
    face_list_cycle = read_imgs(input_face_list)
    return frame_list_cycle, face_list_cycle, coord_list_cycle


@torch.no_grad()
def warm_up(batch_size: int, model, modelres: int):
    if isinstance(model, dict):
        m256 = model.get("256")
        if m256 is not None:
            logger.info("Warming up Wav2Lip-256 model...")
            img_batch = torch.ones(batch_size, 6, modelres, modelres, device=device)
            mel_batch = torch.ones(batch_size, 1, 80, 16, device=device)
            m256(mel_batch, img_batch)
        m384 = model.get("384")
        if m384 is not None:
            dtype = torch.float16 if str(device).startswith("cuda") else torch.float32
            logger.info("[W2L384] warmup bs=%d res=384 fp16=%s", W2L384_BATCH_SIZE, dtype == torch.float16)
            img = torch.ones(W2L384_BATCH_SIZE, 6, 384, 384, device=device, dtype=dtype)
            mel = torch.ones(W2L384_BATCH_SIZE, 1, 80, 16, device=device, dtype=dtype)
            for _ in range(3):
                m384(mel, img)
            if str(device).startswith("cuda"):
                torch.cuda.synchronize()
        if str(device).startswith("cuda"):
            torch.cuda.empty_cache()
        return

    img_batch = torch.ones(batch_size, 6, modelres, modelres).to(device)
    mel_batch = torch.ones(batch_size, 1, 80, 16).to(device)
    model(mel_batch, img_batch)


@register("avatar", "wav2lip")
class LipReal(BaseAvatar):
    @torch.no_grad()
    def __init__(self, opt, model, avatar):
        super().__init__(opt)
        self.model = model
        if isinstance(model, dict):
            self.model_256 = model.get("256")
            self.model_384 = model.get("384")
        else:
            self.model_256 = model
            self.model_384 = None

        self.frame_list_cycle, self.face_list_cycle, self.coord_list_cycle = avatar
        self._is_w2l384 = _is_face_list_384(self.face_list_cycle)
        self._w2l384_stat = {"n": 0, "t": 0.0}
        self.configure_multi_avatar(opt.avatar_id, avatar)

        self.asr = MelASR(opt, self)
        self.asr.warm_up()

    def _inference_batch_384(self, index: int, audiofeat_batch, face_list):
        if self.model_384 is None:
            raise RuntimeError("Wav2Lip-384 model is not loaded")
        t0 = time.perf_counter()
        length = len(face_list)
        n_frames = len(audiofeat_batch)
        img_batch = np.asarray(
            [face_list[self._loop_index(length, index + i)] for i in range(n_frames)]
        )
        masked = img_batch.copy()
        masked[:, img_batch.shape[1] // 2 :] = 0
        cat = np.concatenate((masked, img_batch), axis=3) / 255.0
        mel = np.asarray(audiofeat_batch).reshape(len(audiofeat_batch), 80, 16, 1)
        dtype = torch.float16 if str(device).startswith("cuda") else torch.float32
        t_img = torch.from_numpy(np.transpose(cat, (0, 3, 1, 2))).to(device=device, dtype=dtype)
        t_mel = torch.from_numpy(np.transpose(mel, (0, 3, 1, 2))).to(device=device, dtype=dtype)
        with torch.no_grad():
            pred = self.model_384(t_mel, t_img).float().cpu().numpy().transpose(0, 2, 3, 1) * 255.0
        pred = np.clip(pred, 0, 255)
        self._w2l384_stat["n"] += len(pred)
        self._w2l384_stat["t"] += time.perf_counter() - t0
        if self._w2l384_stat["n"] >= 200:
            n = self._w2l384_stat["n"]
            dt = self._w2l384_stat["t"]
            logger.info("[W2L384] infer fps=%.1f (bs=%d)", n / max(dt, 1e-6), self.batch_size)
            self._w2l384_stat["n"] = 0
            self._w2l384_stat["t"] = 0.0
        return pred

    def inference_batch(self, index: int, audiofeat_batch, bundle=None):
        face_list = bundle[1] if bundle is not None else self.face_list_cycle
        if _is_face_list_384(face_list):
            return self._inference_batch_384(index, audiofeat_batch, face_list)

        if self.model_256 is None:
            raise RuntimeError("Wav2Lip-256 model is not loaded")
        length = len(face_list)
        img_batch = [face_list[self._loop_index(length, index + i)] for i in range(len(audiofeat_batch))]
        img_batch_arr = np.asarray(img_batch)
        audiofeat_arr = np.asarray(audiofeat_batch)

        img_masked = img_batch_arr.copy()
        img_masked[:, img_batch_arr.shape[1] // 2 :] = 0
        cat = np.concatenate((img_masked, img_batch_arr), axis=3) / 255.0
        mel = np.reshape(audiofeat_arr, [len(audiofeat_arr), audiofeat_arr.shape[1], audiofeat_arr.shape[2], 1])

        t_img = torch.FloatTensor(np.transpose(cat, (0, 3, 1, 2))).to(device)
        t_mel = torch.FloatTensor(np.transpose(mel, (0, 3, 1, 2))).to(device)
        with torch.no_grad():
            pred = self.model_256(t_mel, t_img)
        return pred.cpu().numpy().transpose(0, 2, 3, 1) * 255.0

    def paste_back_frame(self, pred_frame, idx: int, bundle=None):
        if bundle is not None:
            frame_list, _, coord_list = bundle
        else:
            frame_list = self.frame_list_cycle
            coord_list = self.coord_list_cycle
        y1, y2, x1, x2 = coord_list[idx]
        if y2 <= y1 and x1 > y1 and x2 > y2:
            y1, y2, x1, x2 = y2, x2, y1, x1
        combine_frame = frame_list[idx].copy()
        h, w = y2 - y1, x2 - x1
        if getattr(pred_frame, "shape", None) is not None and pred_frame.shape[0] == 384:
            res = cv2.resize(
                pred_frame.astype(np.uint8), (w, h), interpolation=W2L384_INTERP
            ).astype(np.float32)
            if W2L384_USM_AMOUNT > 0.0 and W2L384_USM_SIGMA > 0.0:
                blurred = cv2.GaussianBlur(res, (0, 0), sigmaX=W2L384_USM_SIGMA, sigmaY=W2L384_USM_SIGMA)
                res = np.clip(res + W2L384_USM_AMOUNT * (res - blurred), 0, 255)
            orig = combine_frame[y1:y2, x1:x2].astype(np.float32)
            alpha = get_w2l384_mask(h, w)
            combine_frame[y1:y2, x1:x2] = np.clip(alpha * res + (1.0 - alpha) * orig, 0, 255).astype(np.uint8)
            return combine_frame

        res_frame = cv2.resize(pred_frame.astype(np.uint8), (w, h))
        combine_frame[y1:y2, x1:x2] = res_frame
        return combine_frame

    def process_frames(self, quit_event):
        if not self._is_w2l384 or W2L384_TRANS_FRAMES <= 0:
            return super().process_frames(quit_event)

        if self.output is not None:
            self.output.start()
        last_speaking = False
        last_pred = None
        to_speak_left = 0
        to_silent_left = 0
        while not quit_event.is_set():
            try:
                res_frame, audio_frames, idx_info = self.res_frame_queue.get(block=True, timeout=1)
            except queue.Empty:
                continue
            if isinstance(idx_info, tuple):
                idx, bundle = idx_info
            else:
                idx, bundle = idx_info, None
            silent = audio_frames[0].type != 0 and audio_frames[1].type != 0
            if silent:
                self.speaking = False
                atype = audio_frames[0].type
                if self.custom_index.get(atype) is not None:
                    mi = self.custom_index[atype] % len(self.custom_img_cycle[atype])
                    target = self.custom_img_cycle[atype][mi]
                    self.custom_index[atype] += 1
                elif bundle is not None:
                    target = bundle[0][idx]
                else:
                    target = self.frame_list_cycle[idx]
                if last_speaking:
                    to_silent_left = W2L384_TRANS_FRAMES if last_pred is not None else 0
                    to_speak_left = 0
                if to_silent_left > 0:
                    w_new = W2L384_TRANS_WEIGHTS[W2L384_TRANS_FRAMES - to_silent_left]
                    try:
                        sp = (
                            self.paste_back_frame(last_pred, idx, bundle=bundle)
                            if bundle is not None
                            else self.paste_back_frame(last_pred, idx)
                        )
                        combine = cv2.addWeighted(sp, 1.0 - w_new, target, w_new, 0)
                    except Exception as exc:
                        logger.warning("[W2L384] silence blend err %s", exc)
                        combine = target
                    to_silent_left -= 1
                else:
                    combine = target
                last_speaking = False
            else:
                self.speaking = True
                try:
                    cur = (
                        self.paste_back_frame(res_frame, idx, bundle=bundle)
                        if bundle is not None
                        else self.paste_back_frame(res_frame, idx)
                    )
                except Exception as exc:
                    logger.warning("[W2L384] paste_back_frame error: %s", exc)
                    continue
                if not last_speaking:
                    to_speak_left = W2L384_TRANS_FRAMES
                    to_silent_left = 0
                if to_speak_left > 0:
                    w_new = W2L384_TRANS_WEIGHTS[W2L384_TRANS_FRAMES - to_speak_left]
                    base = bundle[0][idx] if bundle is not None else self.frame_list_cycle[idx]
                    combine = cv2.addWeighted(base, 1.0 - w_new, cur, w_new, 0)
                    to_speak_left -= 1
                else:
                    combine = cur
                last_pred = res_frame
                last_speaking = True

            if self._base_frame_hw is None:
                self._base_frame_hw = combine.shape[:2]
            combine = _fit_to_canvas(combine, self._base_frame_hw)
            if not getattr(self.opt, "no_watermark", False):
                cv2.putText(
                    combine, "LiveTalking", (10, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.3, (128, 128, 128), 1
                )
            if self.output is not None:
                self.output.push_video_frame(combine)
            self.record_video_data(combine)
            for af in audio_frames:
                frame = (af.data * 32767).astype(np.int16)
                if self.output is not None:
                    self.output.push_audio_frame(frame, af.userdata)
                self.record_audio_data(frame)
        if self.output is not None:
            self.output.stop()
