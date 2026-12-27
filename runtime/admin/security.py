"""TalkAlive Studio host safety, single-token guard, device token, and origin helpers."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from fastapi.responses import JSONResponse

ADMIN_TOKEN_COOKIE_NAME = "talkalive_admin_token"
ADMIN_TOKEN_HEADER_NAME = "X-Admin-Token"
DEVICE_TOKEN_COOKIE_NAME = "talkalive_device_token"
SESSION_TOKEN_HEADER_NAME = "X-Session-Token"
EMBED_ORIGIN_HEADER_NAME = "X-TalkAlive-Embed-Origin"
SURFACE_HEADER_NAME = "X-TalkAlive-Surface"

_LOOPBACK_NAMES = {"localhost", "testclient"}
_STRICT_ORIGIN_RE = re.compile(r"^https?://[^/\*\s\?#]+(?::\d{1,5})?$", re.IGNORECASE)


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


def generate_session_token() -> tuple[str, str, str]:
    """Return (plaintext_token, sha256_hash, non_secret_prefix) for short-lived embed/API tokens."""
    raw = f"tast_{secrets.token_urlsafe(28)}"
    return raw, sha256_hex(raw), raw[:8]


def normalize_origin(raw: str | None) -> str | None:
    """Validate and normalize a strict origin (`scheme://host[:port]`, no path/wildcard/query)."""
    text = str(raw or "").strip()
    if not text or text.lower() == "null":
        return None
    if text.endswith("/"):
        text = text[:-1]
    if "*" in text or not _STRICT_ORIGIN_RE.match(text):
        return None
    parsed = urlsplit(text)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        return None
    if parsed.username or parsed.password:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if not host:
        return None
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    scheme = parsed.scheme.lower()
    if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        return f"{scheme}://{host}:{port}"
    return f"{scheme}://{host}"


def validate_allowed_origins(origins: list[str] | None) -> list[str]:
    """Validate a list of allowed embed origins, rejecting wildcards, paths, or malformed URLs."""
    if not origins:
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in origins:
        norm = normalize_origin(item)
        if norm is None:
            raise ValueError(
                f"Invalid origin {item!r}: must be strict http(s)://host[:port] without path or wildcard '*'"
            )
        if norm not in seen:
            seen.add(norm)
            cleaned.append(norm)
    return cleaned


def is_origin_in_allowlist(origin_header: str | None, allowed_origins: list[str]) -> bool:
    """Strict allowlist check: when allowed_origins is non-empty, missing or 'null' Origin is ALWAYS rejected."""
    if not allowed_origins:
        return True
    norm = normalize_origin(origin_header)
    if norm is None:
        return False
    allowed_set = {o for o in (normalize_origin(x) for x in allowed_origins) if o}
    return norm in allowed_set


def is_origin_allowed_for_embed(
    headers: Mapping[str, str],
    allowed_origins: list[str],
    *,
    query_parent_origin: str | None = None,
    allow_same_origin_get_without_origin: bool = False,
) -> bool:
    """Validate Origin against allowed_origins with TalkAlive same-origin iframe synergy.

    Security contract:
    1. If allowed_origins is empty, allow.
    2. Direct cross-origin API calls: Origin must be present, non-'null', and in allowed_origins.
    3. Cross-site <talkalive-stage> iframe (served from TalkAlive's own origin with CSP frame-ancestors):
       browser sends Origin == TalkAlive Host (or omits Origin on same-origin GET) alongside
       X-TalkAlive-Embed-Origin (or WS ?parent_origin=). Allowed ONLY when:
       - embed_origin is strictly in allowed_origins, AND
       - Origin is strictly same-origin with Host (or for same-origin GET without Origin, Referer/Sec-Fetch-Site proves same-origin embed iframe).
    """
    if not allowed_origins:
        return True

    origin_hdr = str(headers.get("origin") or headers.get("Origin") or "").strip()
    if origin_hdr:
        if origin_hdr.lower() == "null":
            return False
        if is_origin_in_allowlist(origin_hdr, allowed_origins):
            return True
        host_hdr = str(headers.get("host") or headers.get("Host") or "").strip()
        embed_origin = str(
            headers.get(EMBED_ORIGIN_HEADER_NAME)
            or headers.get(EMBED_ORIGIN_HEADER_NAME.lower())
            or query_parent_origin
            or ""
        ).strip()
        if (
            embed_origin
            and is_same_origin(origin_hdr, None, host_hdr)
            and is_origin_in_allowlist(embed_origin, allowed_origins)
        ):
            referer_hdr = str(headers.get("referer") or headers.get("Referer") or "").strip()
            if referer_hdr and not is_same_origin(None, referer_hdr, host_hdr):
                return False
            return True
        return False

    # Missing Origin header: strictly rejected for all mutating/WS calls;
    # for same-origin GET (browsers omit Origin on same-origin GET), require both same-origin iframe proof AND allowlisted embed origin.
    if not allow_same_origin_get_without_origin:
        return False
    host_hdr = str(headers.get("host") or headers.get("Host") or "").strip()
    embed_origin = str(
        headers.get(EMBED_ORIGIN_HEADER_NAME)
        or headers.get(EMBED_ORIGIN_HEADER_NAME.lower())
        or query_parent_origin
        or ""
    ).strip()
    if not embed_origin or not is_origin_in_allowlist(embed_origin, allowed_origins):
        return False
    referer_hdr = str(headers.get("referer") or headers.get("Referer") or "").strip()
    sec_fetch_site = str(headers.get("sec-fetch-site") or headers.get("Sec-Fetch-Site") or "").strip().lower()
    if referer_hdr and is_same_origin(None, referer_hdr, host_hdr) and "embed=1" in referer_hdr:
        return True
    if sec_fetch_site == "same-origin":
        return True
    return False


def is_cross_origin_header_present(origin_header: str | None, host_header: str | None) -> bool:
    """Return True when an Origin header is supplied and does NOT match the request Host (blocks browser CSRF/DNS rebinding)."""
    raw = str(origin_header or "").strip()
    if not raw:
        return False
    if raw.lower() == "null":
        return True
    return not is_same_origin(raw, None, host_header)


def constant_time_equals(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def resolve_admin_token(env_value: str | None = None) -> str:
    raw = os.environ.get("TALKALIVE_ADMIN_TOKEN", "") if env_value is None else env_value
    return str(raw or "").strip()


def resolve_auth_mode_for_token(admin_token: str | None) -> str:
    return "token" if str(admin_token or "").strip() else "none"


def allow_unauthenticated_public(env_value: str | None = None) -> bool:
    raw = os.environ.get("TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC", "") if env_value is None else env_value
    return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}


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


def validate_listen_host_security(
    host: str,
    *,
    admin_token: str | None = None,
    allow_public: bool | None = None,
) -> None:
    """Require TALKALIVE_ADMIN_TOKEN (or explicit opt-out) when binding non-loopback hosts."""
    if is_loopback_host(host):
        return
    token = resolve_admin_token(admin_token)
    allow = allow_unauthenticated_public() if allow_public is None else bool(allow_public)
    if not token and not allow:
        raise ValueError(
            f"Refusing to bind non-loopback host {host!r} without TALKALIVE_ADMIN_TOKEN. "
            "Use 127.0.0.1 with an SSH tunnel, or set TALKALIVE_ADMIN_TOKEN (override: TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1)."
        )


def extract_admin_token(
    headers: Mapping[str, str],
    cookies: Mapping[str, str],
    query_params: Mapping[str, str] | None = None,
) -> tuple[str, bool]:
    """Extract admin token from Bearer header, X-Admin-Token, ?token= query, or cookie.

    Returns ``(token, from_query)``.
    """
    auth_header = str(headers.get("authorization") or headers.get("Authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        bearer = auth_header[7:].strip()
        if bearer:
            return bearer, False
    header_tok = str(headers.get(ADMIN_TOKEN_HEADER_NAME) or headers.get(ADMIN_TOKEN_HEADER_NAME.lower()) or "").strip()
    if header_tok:
        return header_tok, False
    if query_params is not None:
        query_tok = str(query_params.get("token") or "").strip()
        if query_tok:
            return query_tok, True
    cookie_tok = str(cookies.get(ADMIN_TOKEN_COOKIE_NAME) or "").strip()
    if cookie_tok:
        return cookie_tok, False
    return "", False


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
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return False
    return parsed.netloc.lower() == target_host


def api_error(status_code: int, code: str, message: str, *, extra: dict[str, Any] | None = None) -> JSONResponse:
    """Structured error response compatible with both {code, message} UI and FastAPI detail."""
    payload: dict[str, Any] = {"code": code, "message": message, "detail": message}
    if extra:
        payload.update(extra)
    return JSONResponse(status_code=status_code, content=payload)
