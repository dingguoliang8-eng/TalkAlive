from __future__ import annotations


class AvatarPackError(RuntimeError):
    """Base error with a stable CLI process exit code."""

    exit_code = 4

    def __init__(self, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.details = details or {}


class InputError(AvatarPackError):
    exit_code = 2


class QAFailure(AvatarPackError):
    exit_code = 3


class RuntimeFailure(AvatarPackError):
    exit_code = 4
