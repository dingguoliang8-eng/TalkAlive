###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Hardened session lifecycle and cleanup on failure/cancellation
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

import asyncio
import uuid
from typing import Any, Dict, Optional

from utils.logger import logger


class MaxSessionError(Exception):
    """Raised when active session count reaches max_session."""


def _rand_session_id() -> str:
    return str(uuid.uuid4())


class SessionManager:
    """Global digital human session manager."""

    _instance = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if not hasattr(self, "initialized"):
            self.sessions: Dict[str, Any] = {}
            self.build_session_fn = None
            self.max_session = 1
            self.initialized = True

    def set_max_session(self, n: int) -> None:
        self.max_session = max(1, n)

    def init_builder(self, build_session_fn) -> None:
        self.build_session_fn = build_session_fn

    def get_session(self, sessionid: str) -> Optional[Any]:
        return self.sessions.get(sessionid)

    def has_session(self, sessionid: str) -> bool:
        return sessionid in self.sessions and self.sessions[sessionid] is not None

    async def create_session(self, params: dict, sessionid: str | None = None) -> str:
        if self.build_session_fn is None:
            raise RuntimeError("SessionManager builder not initialized")

        if sessionid is None:
            sessionid = _rand_session_id()

        if sessionid in self.sessions:
            raise ValueError("Session ID already in use")
        active_count = len(self.sessions)
        if active_count >= self.max_session:
            raise MaxSessionError(
                f"Maximum session limit reached ({active_count}/{self.max_session})"
            )

        logger.info("Creating sessionid=%s, current session num=%d", sessionid, active_count)
        self.sessions[sessionid] = None
        try:
            avatar_session = await asyncio.get_running_loop().run_in_executor(
                None, self.build_session_fn, sessionid, params
            )
        except (Exception, asyncio.CancelledError):
            self.sessions.pop(sessionid, None)
            raise
        self.sessions[sessionid] = avatar_session
        return sessionid

    def add_session(self, sessionid: str, avatar_session: Any) -> None:
        self.sessions[sessionid] = avatar_session

    def remove_session(self, sessionid: str) -> None:
        if sessionid in self.sessions:
            logger.info("Removing session %s", sessionid)
            avatar_session = self.sessions.pop(sessionid, None)
            try:
                if avatar_session is not None and getattr(avatar_session, "quit_event", None) is not None:
                    avatar_session.quit_event.set()
                    avatar_session.flush_talk()
            except Exception:
                logger.exception("session %s cleanup error", sessionid)


session_manager = SessionManager()
