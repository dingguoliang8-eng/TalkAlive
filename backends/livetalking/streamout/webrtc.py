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

from typing import TYPE_CHECKING, Optional

from registry import register
from streamout.base_output import BaseOutput

if TYPE_CHECKING:
    from avatars.base_avatar import BaseAvatar


@register("streamout", "webrtc")
@register("streamout", "rtcpush")
class WebRTCOutput(BaseOutput):
    """WebRTC media output backed by HumanPlayer."""

    def __init__(self, opt=None, parent: Optional["BaseAvatar"] = None, **kwargs):
        super().__init__(opt, parent)
        self._player = None

    def start(self) -> None:
        pass

    def push_video_frame(self, frame) -> None:
        if self._player:
            self._player.push_video(frame)

    def push_audio_frame(self, frame, eventpoint=None) -> None:
        if self._player:
            self._player.push_audio(frame, eventpoint)

    def get_buffer_size(self) -> int:
        if self._player and hasattr(self._player, "get_buffer_size"):
            return self._player.get_buffer_size()
        return 0

    def stop(self) -> None:
        pass
