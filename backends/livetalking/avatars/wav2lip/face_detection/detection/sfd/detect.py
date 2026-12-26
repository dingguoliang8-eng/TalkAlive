###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Cleaned S3FD detection helpers for TalkAlive offline baking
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

import cv2
import numpy as np
import torch
import torch.nn.functional as F

from .bbox import batch_decode, decode


def detect(net, img: np.ndarray, device: str) -> np.ndarray:
    img = img.astype(np.float32, copy=False) - np.array([104.0, 117.0, 123.0], dtype=np.float32)
    img = np.ascontiguousarray(img.transpose(2, 0, 1))
    img = img.reshape((1,) + img.shape)

    if "cuda" in str(device) and torch.cuda.is_available():
        torch.backends.cudnn.benchmark = True

    img_t = torch.from_numpy(img).to(device)
    with torch.no_grad():
        olist = net(img_t)

    bboxlist = []
    for i in range(len(olist) // 2):
        olist[i * 2] = F.softmax(olist[i * 2], dim=1)
    olist = [oelem.data.cpu() for oelem in olist]
    for i in range(len(olist) // 2):
        ocls, oreg = olist[i * 2], olist[i * 2 + 1]
        stride = 2 ** (i + 2)
        poss = zip(*np.where(ocls[:, 1, :, :] > 0.05))
        for _idx, hindex, windex in poss:
            axc, ayc = stride / 2 + windex * stride, stride / 2 + hindex * stride
            score = ocls[0, 1, hindex, windex]
            loc = oreg[0, :, hindex, windex].contiguous().view(1, 4)
            priors = torch.Tensor([[axc / 1.0, ayc / 1.0, stride * 4 / 1.0, stride * 4 / 1.0]])
            box = decode(loc, priors, [0.1, 0.2])
            x1, y1, x2, y2 = box[0] * 1.0
            bboxlist.append([x1, y1, x2, y2, score])
    out = np.array(bboxlist)
    if len(out) == 0:
        out = np.zeros((1, 5))
    return out


def batch_detect(net, imgs: np.ndarray, device: str) -> np.ndarray:
    imgs = imgs.astype(np.float32, copy=False) - np.array([104.0, 117.0, 123.0], dtype=np.float32)
    imgs = np.ascontiguousarray(imgs.transpose(0, 3, 1, 2))

    if "cuda" in str(device) and torch.cuda.is_available():
        torch.backends.cudnn.benchmark = True

    imgs_t = torch.from_numpy(imgs).to(device)
    bb = imgs_t.size(0)
    with torch.no_grad():
        olist = net(imgs_t)

    bboxlist = []
    for i in range(len(olist) // 2):
        olist[i * 2] = F.softmax(olist[i * 2], dim=1)
    olist = [oelem.data.cpu() for oelem in olist]
    for i in range(len(olist) // 2):
        ocls, oreg = olist[i * 2], olist[i * 2 + 1]
        stride = 2 ** (i + 2)
        # Deduplicate (hindex, windex) across the batch since each anchor is decoded for all bb images.
        poss = zip(*np.where(np.any(ocls[:, 1, :, :].numpy() > 0.05, axis=0)))
        for hindex, windex in poss:
            axc, ayc = stride / 2 + windex * stride, stride / 2 + hindex * stride
            score = ocls[:, 1, hindex, windex]
            loc = oreg[:, :, hindex, windex].contiguous().view(bb, 1, 4)
            priors = torch.Tensor([[axc / 1.0, ayc / 1.0, stride * 4 / 1.0, stride * 4 / 1.0]]).view(1, 1, 4)
            box = batch_decode(loc, priors, [0.1, 0.2])[:, 0] * 1.0
            bboxlist.append(torch.cat([box, score.unsqueeze(1)], 1).cpu().numpy())
    out = np.array(bboxlist)
    if len(out) == 0:
        out = np.zeros((1, bb, 5))
    return out


def flip_detect(net, img: np.ndarray, device: str) -> np.ndarray:
    img = cv2.flip(img, 1)
    b = detect(net, img, device)
    bboxlist = np.zeros(b.shape)
    bboxlist[:, 0] = img.shape[1] - b[:, 2]
    bboxlist[:, 1] = b[:, 1]
    bboxlist[:, 2] = img.shape[1] - b[:, 0]
    bboxlist[:, 3] = b[:, 3]
    bboxlist[:, 4] = b[:, 4]
    return bboxlist
