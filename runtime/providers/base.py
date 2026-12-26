"""Two-tier Provider ABC hierarchy, declarative config schemas, and local-host URL helpers.

Secondary developers can subclass any slot ABC (BaseASRProvider, BaseLLMProvider,
BaseTTSProvider, BaseLipSyncProvider, BaseKnowledgeProvider, BaseToolProvider),
declare ``provider_id``, ``protocol``, ``mode``, and ``config_schema``, and register
the class explicitly in ``runtime/providers/bootstrap.py`` (or custom startup code).
No implicit plugin scanning or dynamic importlib loading is performed.
"""

from __future__ import annotations

import inspect
import ipaddress
import socket
import time
from abc import ABC
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlparse

BLOCKED_METADATA_HOSTS = frozenset(
    {
        "169.254.169.254",
        "metadata.google.internal",
        "metadata.goog",
        "metadata.azure.com",
    }
)

ProviderMode = Literal["local", "cloud", "hybrid"]
ProviderSlot = Literal["asr", "llm", "tts", "lipsync", "knowledge", "tools"]
FieldType = Literal[
    "text",
    "password",
    "url",
    "number",
    "integer",
    "select",
    "boolean",
    "textarea",
    "csv",
]


@dataclass(frozen=True)
class ConfigField:
    """Declarative form field metadata used by /admin to render provider forms dynamically."""

    key: str
    label: str
    field_type: FieldType = "text"
    default: Any = ""
    required: bool = False
    placeholder: str = ""
    help: str = ""
    options: tuple[dict[str, str], ...] = ()
    secret: bool = False
    min_value: float | None = None
    max_value: float | None = None
    step: float | None = None
    label_en: str = ""
    help_en: str = ""
    advanced: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "label_en": self.label_en or self.label,
            "field_type": self.field_type,
            "default": self.default,
            "required": self.required,
            "placeholder": self.placeholder,
            "help": self.help,
            "help_en": self.help_en or self.help,
            "options": [dict(o) for o in self.options],
            "secret": self.secret,
            "min": self.min_value,
            "max": self.max_value,
            "step": self.step,
            "advanced": self.advanced,
        }


@dataclass(frozen=True)
class ProbeResult:
    """Result returned by BaseProvider.probe() for admin connectivity checks."""

    ok: bool
    message: str = ""
    latency_ms: float | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": self.ok,
            "message": self.message,
        }
        if self.latency_ms is not None:
            payload["latency_ms"] = round(float(self.latency_ms), 1)
        if self.details:
            payload["details"] = self.details
        return payload


def try_parse_ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse IPv4/IPv6 plus legacy octal/hex/short/integer IPv4 forms (e.g. 0251.0376.0251.0376, 0xa9fea9fe)."""
    clean = str(host or "").strip()
    if clean.startswith("[") and clean.endswith("]"):
        clean = clean[1:-1]
    clean = clean.split("%", 1)[0]
    if not clean:
        return None
    try:
        ip = ipaddress.ip_address(clean)
        return getattr(ip, "ipv4_mapped", None) or ip
    except ValueError:
        pass
    if all(ch in "0123456789abcdefABCDEFxX." for ch in clean):
        try:
            packed = socket.inet_aton(clean)
            return ipaddress.IPv4Address(packed)
        except OSError:
            pass
    return None


def is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True for link-local (incl. 169.254.169.254), multicast, unspecified, or non-loopback reserved ranges."""
    normalized = getattr(ip, "ipv4_mapped", None) or ip
    if normalized.is_link_local or normalized.is_multicast or normalized.is_unspecified:
        return True
    return bool(normalized.is_reserved and not normalized.is_loopback)


def _extract_host(url_or_host: str) -> str:
    raw = str(url_or_host or "").strip()
    if not raw:
        return ""
    host = urlparse(raw).hostname or "" if "://" in raw else raw
    return host.strip().lower().rstrip(".")


def is_local_or_private_host(url_or_host: str) -> bool:
    """Return True for loopback, .local, or RFC1918/ULA private hosts (never metadata/link-local/reserved)."""
    host = _extract_host(url_or_host)
    if not host or host in BLOCKED_METADATA_HOSTS:
        return False
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return True
    ip = try_parse_ip_literal(host)
    if ip is None or is_disallowed_ip(ip):
        return False
    return bool(ip.is_loopback or ip.is_private)


def should_trust_env(url: str) -> bool:
    """Bypass HTTP(S)_PROXY env vars for loopback/private hosts (e.g. local vLLM / RAGFlow)."""
    return not is_local_or_private_host(url)


def validate_http_url(url: str, *, allow_empty: bool = False) -> str:
    """Validate http(s) URL syntax and block cloud metadata / link-local / multicast / unspecified / reserved IPs."""
    clean = str(url or "").strip().rstrip("/")
    if not clean:
        if allow_empty:
            return ""
        raise ValueError("URL 不能为空")
    parsed = urlparse(clean)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("URL 必须以 http:// 或 https:// 开头并包含有效主机名")
    if parsed.username or parsed.password:
        raise ValueError("URL 不得内嵌用户名或密码")
    host = parsed.hostname.strip().lower().rstrip(".")
    if host in BLOCKED_METADATA_HOSTS:
        raise ValueError("禁止访问云元数据地址")
    literal_ip = try_parse_ip_literal(host)
    if literal_ip is not None and is_disallowed_ip(literal_ip):
        raise ValueError(f"禁止访问受限 IP 地址范围: {literal_ip}")
    return clean


def default_resolve_host(host: str) -> list[str]:
    """Resolve hostname to unique IP strings via getaddrinfo."""
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and sockaddr[0]:
            ip_text = str(sockaddr[0]).split("%", 1)[0]
            if ip_text not in ips:
                ips.append(ip_text)
    return ips


class URLValidationError(ValueError):
    """Structured URL / SSRF validation error raised by shared DNS-backed validator."""

    def __init__(self, message: str, *, code: str = "ssrf_blocked") -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _check_resolved_ip_safety(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    label: str,
    allow_private_hosts: bool,
    host_explicitly_allowed: bool,
) -> None:
    normalized = getattr(ip, "ipv4_mapped", None) or ip
    if is_disallowed_ip(normalized):
        raise URLValidationError(
            f"Blocked disallowed target IP address ({'ipv6' if normalized.version == 6 else 'ipv4'} restricted range).",
            code="ssrf_blocked",
        )
    if (normalized.is_private or normalized.is_loopback) and not (allow_private_hosts or host_explicitly_allowed):
        raise URLValidationError(
            f"Private or loopback {label} endpoint blocked by default; set allow_private_hosts=true or add host to allowed_hosts.",
            code="ssrf_blocked",
        )


def validate_safe_http_url(
    url: str,
    *,
    label: str = "endpoint",
    allowed_hosts: list[str] | None = None,
    allow_private_hosts: bool = False,
    require_allowlist: bool = False,
    resolve_host: Callable[[str], list[str]] | None = None,
) -> str:
    """Fail-closed HTTP(S) URL validator with optional allowlist and DNS-backed SSRF checks."""
    raw = str(url or "").strip().rstrip("/")
    if not raw:
        raise URLValidationError(f"{label} URL is required.", code="invalid_config")

    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise URLValidationError(
            f"{label} URL must use http:// or https:// with a valid hostname.",
            code="invalid_config",
        )
    if parsed.username or parsed.password:
        raise URLValidationError(
            f"{label} URL must not contain embedded credentials.",
            code="invalid_config",
        )

    host = parsed.hostname.strip().lower().rstrip(".")
    if host in BLOCKED_METADATA_HOSTS:
        raise URLValidationError("Cloud metadata endpoint is blocked.", code="ssrf_blocked")

    allow_set = {h.strip().lower().rstrip(".") for h in (allowed_hosts or []) if h and h.strip()}
    if require_allowlist and not allow_set:
        raise URLValidationError(
            f"{label} allowed_hosts is empty; requests are denied by default.",
            code="ssrf_blocked",
        )
    if allow_set and host not in allow_set:
        raise URLValidationError(
            f"{label} host '{host}' is not in allowed_hosts.",
            code="ssrf_blocked",
        )
    host_explicitly_allowed = host in allow_set

    if (host == "localhost" or host.endswith(".localhost")) and not (allow_private_hosts or host_explicitly_allowed):
        raise URLValidationError(
            f"Loopback hostname 'localhost' blocked by default; set allow_private_hosts=true or add host to allowed_hosts.",
            code="ssrf_blocked",
        )

    literal_ip = try_parse_ip_literal(host)
    if literal_ip is not None:
        _check_resolved_ip_safety(
            literal_ip,
            label=label,
            allow_private_hosts=allow_private_hosts,
            host_explicitly_allowed=host_explicitly_allowed,
        )
        return raw

    resolver = resolve_host or default_resolve_host
    try:
        resolved_list = list(resolver(host) or [])
    except OSError as exc:
        raise URLValidationError(
            f"DNS resolution failed for {label} host ({exc.__class__.__name__}); request rejected (fail-closed).",
            code="ssrf_blocked",
        ) from exc

    if not resolved_list:
        raise URLValidationError(
            f"DNS resolution returned no addresses for {label} host; request rejected (fail-closed).",
            code="ssrf_blocked",
        )

    checked_any = False
    for ip_text in resolved_list:
        parsed_ip = try_parse_ip_literal(str(ip_text).split("%", 1)[0])
        if parsed_ip is None:
            raise URLValidationError(
                f"DNS resolution returned invalid IP for {label} host; request rejected (fail-closed).",
                code="ssrf_blocked",
            )
        _check_resolved_ip_safety(
            parsed_ip,
            label=label,
            allow_private_hosts=allow_private_hosts,
            host_explicitly_allowed=host_explicitly_allowed,
        )
        checked_any = True

    if not checked_any:
        raise URLValidationError(
            f"DNS resolution produced no verifiable IP for {label} host.",
            code="ssrf_blocked",
        )

    return raw


def validate_ws_url(
    url: str,
    *,
    allow_empty: bool = False,
    allow_private_hosts: bool = False,
    allowed_hosts: list[str] | None = None,
    resolve_host: Callable[[str], list[str]] | None = None,
    label: str = "websocket",
) -> str:
    """Validate ws(s) URL syntax and enforce fail-closed SSRF protection (metadata/disallowed/private IPs)."""
    raw = str(url or "").strip()
    if not raw:
        if allow_empty:
            return ""
        raise URLValidationError("WebSocket URL 不能为空", code="invalid_config")

    parsed = urlparse(raw)
    if parsed.scheme not in {"ws", "wss"} or not parsed.hostname:
        raise URLValidationError(
            "WebSocket URL 必须以 ws:// 或 wss:// 开头并包含有效主机名",
            code="invalid_config",
        )
    if parsed.username or parsed.password:
        raise URLValidationError(
            "WebSocket URL 不得内嵌用户名或密码",
            code="invalid_config",
        )

    host = parsed.hostname.strip().lower().rstrip(".")
    if host in BLOCKED_METADATA_HOSTS:
        raise URLValidationError("禁止访问云元数据地址", code="ssrf_blocked")

    allow_set = {h.strip().lower().rstrip(".") for h in (allowed_hosts or []) if h and h.strip()}
    if allow_set and host not in allow_set:
        raise URLValidationError(
            f"{label} host '{host}' is not in allowed_hosts.",
            code="ssrf_blocked",
        )
    host_explicitly_allowed = host in allow_set

    if (host == "localhost" or host.endswith(".localhost")) and not (allow_private_hosts or host_explicitly_allowed):
        raise URLValidationError(
            f"Loopback hostname 'localhost' blocked by default; set allow_private_hosts=true or add host to allowed_hosts.",
            code="ssrf_blocked",
        )

    literal_ip = try_parse_ip_literal(host)
    if literal_ip is not None:
        _check_resolved_ip_safety(
            literal_ip,
            label=label,
            allow_private_hosts=allow_private_hosts,
            host_explicitly_allowed=host_explicitly_allowed,
        )
        return raw

    if resolve_host is not None:
        try:
            resolved_list = list(resolve_host(host) or [])
        except OSError as exc:
            raise URLValidationError(
                f"DNS resolution failed for {label} host ({exc.__class__.__name__}); request rejected (fail-closed).",
                code="ssrf_blocked",
            ) from exc
        if not resolved_list:
            raise URLValidationError(
                f"DNS resolution returned no addresses for {label} host; request rejected (fail-closed).",
                code="ssrf_blocked",
            )
        for ip_text in resolved_list:
            parsed_ip = try_parse_ip_literal(str(ip_text).split("%", 1)[0])
            if parsed_ip is None:
                raise URLValidationError(
                    f"DNS resolution returned invalid IP for {label} host; request rejected (fail-closed).",
                    code="ssrf_blocked",
                )
            _check_resolved_ip_safety(
                parsed_ip,
                label=label,
                allow_private_hosts=allow_private_hosts,
                host_explicitly_allowed=host_explicitly_allowed,
            )
    else:
        try:
            resolved_list = list(default_resolve_host(host) or [])
        except OSError as exc:
            raise URLValidationError(
                f"DNS resolution failed for {label} host ({exc.__class__.__name__}); request rejected (fail-closed).",
                code="ssrf_blocked",
            ) from exc
        if not resolved_list:
            raise URLValidationError(
                f"DNS resolution returned no addresses for {label} host; request rejected (fail-closed).",
                code="ssrf_blocked",
            )
        for ip_text in resolved_list:
            parsed_ip = try_parse_ip_literal(str(ip_text).split("%", 1)[0])
            if parsed_ip is None:
                raise URLValidationError(
                    f"DNS resolution returned invalid IP for {label} host; request rejected (fail-closed).",
                    code="ssrf_blocked",
                )
            _check_resolved_ip_safety(
                parsed_ip,
                label=label,
                allow_private_hosts=allow_private_hosts,
                host_explicitly_allowed=host_explicitly_allowed,
            )

    return raw


def parse_csv_or_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str):
        return [x.strip() for x in raw.split(",") if x.strip()]
    return []


def coerce_int(raw: Any, default: int) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def coerce_float(raw: Any, default: float) -> float:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def coerce_bool(raw: Any, default: bool = False) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    if raw is None:
        return default
    return bool(raw)


def _clamp_number(value: int | float, f: ConfigField) -> int | float:
    if f.min_value is not None:
        value = max(f.min_value, value)
    if f.max_value is not None:
        value = min(f.max_value, value)
    return value


class BaseProvider(ABC):
    """Root abstract base class shared across all 6 TalkAlive provider slots."""

    slot: ProviderSlot | str = ""
    provider_id: str = ""
    display_name: str = ""
    display_name_en: str = ""
    protocol: str = ""
    mode: ProviderMode = "hybrid"
    badge: str = ""
    badge_en: str = ""
    description: str = ""
    description_en: str = ""
    implemented: bool = True
    non_commercial: bool = False
    requires_api_key: bool = False
    exclusive_group: str = ""
    config_schema: tuple[ConfigField, ...] = ()
    presets: tuple[dict[str, Any], ...] = ()

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> BaseProvider:
        """Declaratively construct a provider instance from params filtered by config_schema."""
        p = dict(params or {})
        sig = inspect.signature(cls.__init__)
        accepted = sig.parameters
        accepts_var_kw = any(
            param.kind == inspect.Parameter.VAR_KEYWORD for param in accepted.values()
        )
        kwargs: dict[str, Any] = {}
        for f in cls.config_schema:
            if not accepts_var_kw and f.key not in accepted:
                continue
            raw = p.get(f.key)
            if f.field_type == "integer":
                val: Any = int(_clamp_number(coerce_int(raw, coerce_int(f.default, 0)), f))
            elif f.field_type == "number":
                val = float(_clamp_number(coerce_float(raw, coerce_float(f.default, 0.0)), f))
            elif f.field_type == "boolean":
                val = coerce_bool(raw, bool(f.default))
            elif f.field_type == "csv":
                val = parse_csv_or_list(raw if raw is not None else f.default)
            else:
                if raw is None or (isinstance(raw, str) and raw == ""):
                    val = f.default
                else:
                    val = str(raw)
            kwargs[f.key] = val

        if accepts_var_kw or "api_key" in accepted:
            existing_key = str(kwargs.get("api_key") or p.get("api_key") or "").strip()
            if existing_key or api_key:
                kwargs["api_key"] = existing_key or api_key
        if (accepts_var_kw or "api_key_env" in accepted) and api_key_env:
            kwargs["api_key_env"] = api_key_env
        return cls(**kwargs)

    @classmethod
    def describe(cls) -> dict[str, Any]:
        """Return read-only JSON-serializable metadata for /api/v1/admin/providers/schema."""
        return {
            "slot": cls.slot,
            "provider_id": cls.provider_id,
            "display_name": cls.display_name or cls.provider_id,
            "display_name_en": cls.display_name_en or cls.display_name or cls.provider_id,
            "protocol": cls.protocol,
            "mode": cls.mode,
            "badge": cls.badge,
            "badge_en": cls.badge_en or cls.badge,
            "description": cls.description,
            "description_en": cls.description_en or cls.description,
            "implemented": cls.implemented,
            "non_commercial": cls.non_commercial,
            "requires_api_key": cls.requires_api_key,
            "exclusive_group": getattr(cls, "exclusive_group", ""),
            "config_schema": [f.to_dict() for f in cls.config_schema],
            "presets": [dict(p) for p in cls.presets],
        }

    async def probe(self) -> ProbeResult:
        """Optional connectivity check invoked by the admin console's Test button."""
        started = time.monotonic()
        return ProbeResult(
            ok=True,
            message="已就绪（该插件无需额外连接探测）",
            latency_ms=(time.monotonic() - started) * 1000.0,
        )

    async def aclose(self) -> None:
        """Release underlying HTTP clients or background resources if held."""
        return None
