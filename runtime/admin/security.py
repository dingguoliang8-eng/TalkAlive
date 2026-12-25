"""TalkAlive Studio authentication, session, CSRF, and host safety helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import secrets
import time
from collections import defaultdict, deque
from typing import Any
from urllib.parse import urlsplit

from fastapi.responses import JSONResponse

SESSION_COOKIE_NAME = "talkalive_session"
CSRF_HEADER_NAME = "X-CSRF-Token"

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_SCRYPT_SALT_LEN = 16

_LOOPBACK_NAMES = {"localhost", "testclient"}


def utc_iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def generate_device_token() -> tuple[str, str, str]:
    """Return (plaintext_token, sha256_hash, non_secret_prefix)."""
    raw = f"tad_{secrets.token_urlsafe(28)}"
    return raw, sha256_hex(raw), raw[:6]


def validate_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("Password must be at least 8 characters long")
    if len(password) > 256:
        raise ValueError("Password must be at most 256 characters long")


def hash_password(password: str) -> str:
    """Hash a password with Python stdlib hashlib.scrypt (zero extra packages)."""
    validate_password(password)
    salt = secrets.token_bytes(_SCRYPT_SALT_LEN)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    hash_b64 = base64.b64encode(digest).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${hash_b64}"


def verify_password(password: str, stored: str) -> bool:
    if not isinstance(password, str) or not isinstance(stored, str):
        return False
    parts = stored.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n_val = int(parts[1])
        r_val = int(parts[2])
        p_val = int(parts[3])
        salt = base64.b64decode(parts[4].encode("ascii"), validate=True)
        expected = base64.b64decode(parts[5].encode("ascii"), validate=True)
        computed = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n_val,
            r=r_val,
            p=p_val,
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(computed, expected)


def constant_time_equals(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def resolve_auth_mode(env_value: str | None = None, no_auth_flag: bool = False) -> str:
    """Resolve auth mode per D1: default 'on'; 'off' only when explicitly opted out."""
    if no_auth_flag:
        return "off"
    raw = (env_value or "").strip().lower()
    if raw in {"off", "0", "false", "no", "disabled"}:
        return "off"
    return "on"


def is_loopback_host(host: str) -> bool:
    clean = (host or "").strip().lower()
    if clean.startswith("[") and clean.endswith("]"):
        clean = clean[1:-1]
    if clean in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(clean).is_loopback
    except ValueError:
        return False


def validate_listen_host_for_auth(auth_mode: str, host: str) -> None:
    """Enforce D1 safety rule: auth=off may only bind loopback addresses."""
    if auth_mode == "off" and not is_loopback_host(host):
        raise ValueError(
            f"Refusing to start with TALKALIVE_ADMIN_AUTH=off (--no-auth) on non-loopback host {host!r}. "
            "Bind to 127.0.0.1 / localhost or enable TALKALIVE_ADMIN_AUTH=on."
        )


def is_same_origin(origin: str | None, referer: str | None, host_header: str | None) -> bool:
    """Verify Origin or Referer matches the request Host when browser headers are present."""
    candidate = (origin or "").strip() or (referer or "").strip()
    if not candidate:
        return True
    if candidate.lower() == "null":
        return False
    target_host = (host_header or "").strip().lower()
    if not target_host:
        return False
    parsed = urlsplit(candidate)
    if not parsed.netloc:
        return False
    return parsed.netloc.lower() == target_host


class LoginRateLimiter:
    """Simple in-memory sliding-window limiter keyed by (client_ip, username)."""

    def __init__(self, max_attempts: int = 8, window_seconds: float = 300.0) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def _prune(self, key: tuple[str, str], now: float) -> deque[float]:
        bucket = self._attempts[key]
        cutoff = now - self.window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        return bucket

    def is_blocked(self, client_ip: str, username: str) -> bool:
        now = time.monotonic()
        key = (client_ip.strip().lower(), username.strip().lower())
        return len(self._prune(key, now)) >= self.max_attempts

    def record_failure(self, client_ip: str, username: str) -> None:
        now = time.monotonic()
        key = (client_ip.strip().lower(), username.strip().lower())
        bucket = self._prune(key, now)
        bucket.append(now)

    def reset(self, client_ip: str, username: str) -> None:
        key = (client_ip.strip().lower(), username.strip().lower())
        self._attempts.pop(key, None)


def api_error(status_code: int, code: str, message: str, *, extra: dict[str, Any] | None = None) -> JSONResponse:
    """Structured error response compatible with both {code, message} UI and FastAPI detail."""
    payload: dict[str, Any] = {"code": code, "message": message, "detail": message}
    if extra:
        payload.update(extra)
    return JSONResponse(status_code=status_code, content=payload)
