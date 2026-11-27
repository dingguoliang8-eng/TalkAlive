###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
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

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Optional

import numpy as np
from numpy.typing import NDArray

if TYPE_CHECKING:
    from avatars.base_avatar import BaseAvatar


class BaseOutput(ABC):
    """Abstract base class for worker media outputs."""

    def __init__(self, opt=None, parent: Optional["BaseAvatar"] = None, **kwargs):
        self.opt = opt
        self.parent = parent

    @abstractmethod
    def start(self) -> None:
        ...

    @abstractmethod
    def push_video_frame(self, frame) -> None:
        ...

    @abstractmethod
    def push_audio_frame(self, frame: NDArray[np.int16], eventpoint=None) -> None:
        ...

    def get_buffer_size(self) -> int:
        return 0

    @abstractmethod
    def stop(self) -> None:
        ...
