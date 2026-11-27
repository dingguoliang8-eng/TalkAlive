###############################################################################
#  Copyright (C) 2026 TalkAlive Contributors
#  Derived from LiveTalking multi-avatar choreography (Apache-2.0)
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
"""Frame-driven automatic sub-avatar choreography."""

from __future__ import annotations

from collections.abc import Iterable


class AutoAvatarChoreographer:
    """Play each configured sub-avatar once per speaking turn."""

    def __init__(self, avatar_ids: Iterable[str] = ()) -> None:
        self._avatar_ids = tuple(
            dict.fromkeys(
                avatar_id
                for value in avatar_ids
                if (avatar_id := str(value or "").strip())
            )
        )
        self._step_index = 0
        self._frames_in_step = 0
        self._started = False
        self._finished = not self._avatar_ids
        self._active_id: str | None = None

    @property
    def avatar_ids(self) -> tuple[str, ...]:
        return self._avatar_ids

    @property
    def active_id(self) -> str | None:
        return self._active_id

    @property
    def has_sequence(self) -> bool:
        return bool(self._avatar_ids)

    @property
    def is_finished(self) -> bool:
        return self._finished

    def begin_turn(self) -> None:
        self._step_index = 0
        self._frames_in_step = 0
        self._started = False
        self._finished = not self._avatar_ids
        self._active_id = None

    def cancel(self) -> None:
        self._started = False
        self._finished = True
        self._active_id = None
        self._frames_in_step = 0

    def on_speech_started(self) -> str | None:
        if self._finished or not self._avatar_ids:
            return None
        if not self._started:
            self._started = True
            self._active_id = self._avatar_ids[self._step_index]
        return self._active_id

    def on_speech_frames(self, frame_count: int, step_frame_count: int) -> str | None:
        if not self._started or self._finished:
            return self._active_id

        self._frames_in_step += max(0, int(frame_count))
        step_frame_count = max(1, int(step_frame_count))
        while self._frames_in_step >= step_frame_count:
            self._frames_in_step -= step_frame_count
            self._step_index += 1
            if self._step_index >= len(self._avatar_ids):
                self._active_id = None
                self._finished = True
                self._frames_in_step = 0
                break
            self._active_id = self._avatar_ids[self._step_index]
        return self._active_id

    def on_silence(self) -> None:
        self._started = False
        self._active_id = None
        self._frames_in_step = 0
