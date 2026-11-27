###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Make tqdm progress bar optional for lightweight headless environments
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

from concurrent.futures import ThreadPoolExecutor, as_completed

import cv2

try:
    from tqdm import tqdm
except ImportError:  # pragma: no cover - optional dependency
    def tqdm(iterable, **_kwargs):
        return iterable


def read_imgs(img_list):
    def load_image(index, img_path):
        return index, cv2.imread(img_path)

    frames = [None] * len(img_list)
    with ThreadPoolExecutor() as executor:
        futures = {
            executor.submit(load_image, idx, img_path): idx
            for idx, img_path in enumerate(img_list)
        }
        for future in tqdm(as_completed(futures), total=len(img_list)):
            idx, img = future.result()
            frames[idx] = img
    return frames


def mirror_index(size, index):
    turn = index // size
    res = index % size
    if turn % 2 == 0:
        return res
    return size - res - 1
