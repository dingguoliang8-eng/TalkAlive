"""Built-in image provider for a ``muse2api`` gateway (OpenAI-style async image tasks).

Verified contract (image only):

* ``Authorization: Bearer <MUSE2API_API_KEY>`` on every request.
* ``POST /v1/images/tasks`` (fresh ``Idempotency-Key`` per generation, optional
  ``images: [{"url": "data:<mime>;base64,..."}]`` reference images) ->
  ``GET /v1/images/tasks/{id}`` until ``completed`` -> ``GET /v1/media/<filename>``.
* Only the *file name* of the receipt URL is used; the receipt host is ignored so
  the Bearer token is only ever sent to the configured gateway.

``muse-video`` has not been verified, so :meth:`Muse2ApiProvider.generate_video`
refuses explicitly. Pair this provider with another ``video_provider``.
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import os
import logging
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import quote, urlsplit

import aiohttp
from PIL import Image
from yarl import URL

from ..errors import InputError, RuntimeFailure
from ._http_safety import (
    PublicResolver,
    download_public_file,
    encode_rgb_bytes,
    format_client_error,
    format_http_error,
    sanitize_error_text,
)

logger = logging.getLogger(__name__)

BASE_URL_ENV = "MUSE2API_BASE_URL"
API_KEY_ENV = "MUSE2API_API_KEY"
ALLOW_LOCAL_ENV = "MUSE2API_ALLOW_LOCAL"

IMAGE_TASKS_PATH = "/v1/images/tasks"
MEDIA_PATH_PREFIX = "/v1/media/"
MAX_REFERENCE_IMAGES = 4
MAX_REFERENCE_IMAGE_BYTES = 10 * 1024 * 1024
MAX_REFERENCE_TOTAL_BYTES = 24 * 1024 * 1024
MAX_MEDIA_BYTES = 64 * 1024 * 1024

_PENDING = {"queued", "pending", "processing", "running", "in_progress"}
_FAILED = {"failed", "cancelled", "canceled", "unknown", "error"}
_TASK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_MEDIA_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}")
_TRUTHY = {"1", "true", "yes", "on"}

VIDEO_UNSUPPORTED_MESSAGE = (
    "muse2api video generation (muse-video) has not been verified and is not supported; "
    "use muse2api only as image_provider and set video_provider to a verified provider "
    "(for example aliyun_dashscope, google_gemini or local_import)"
)


@dataclass(frozen=True)
class _Endpoint:
    base: str  # scheme://host[:port][/prefix] without trailing slash
    local: bool  # True when http / loopback / private / localhost was explicitly allowed


def _is_truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in _TRUTHY


def resolve_muse2api_endpoint(base_url: str | None, *, allow_local: bool = False) -> _Endpoint:
    """Validate the gateway URL. Plain http / loopback / private hosts need an explicit opt-in."""
    raw = str(base_url or "").strip()
    if not raw:
        raise InputError(f"muse2api requires base_url or the {BASE_URL_ENV} environment variable")
    if any(ord(c) <= 32 or ord(c) == 127 for c in raw) or "\\" in raw:
        raise InputError("muse2api base_url contains invalid characters")
    try:
        parts = urlsplit(raw)
        host = parts.hostname
        port = parts.port
    except ValueError:
        raise InputError("muse2api base_url is not a valid URL") from None
    # A fully-qualified trailing dot ("localhost.", "foo.localhost.") names the same host but would
    # slip past the textual local-host checks below, so normalize it first.
    host = (host or "").rstrip(".")
    if parts.scheme not in {"http", "https"} or not host:
        raise InputError("muse2api base_url must be an http(s) URL with a host")
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise InputError("muse2api base_url must not contain credentials, query or fragment")
    is_local_host = host.lower() == "localhost" or host.lower().endswith(".localhost")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if ip.version == 6 and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        is_local_host = is_local_host or not ip.is_global
    local = parts.scheme == "http" or is_local_host
    if local and not allow_local:
        raise InputError(
            "muse2api base_url is plain http or points to a loopback/private host; "
            f"set provider.allow_local: true or {ALLOW_LOCAL_ENV}=1 to allow it explicitly"
        )
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    base = f"{parts.scheme}://{netloc}{parts.path.rstrip('/')}"
    return _Endpoint(base=base, local=local)


def extract_media_filename(receipt_url: str) -> str:
    """Return only the ``<filename>`` of a ``/v1/media/<filename>`` receipt URL, or raise."""
    raw = str(receipt_url or "").strip()
    try:
        path = urlsplit(raw).path
    except ValueError:
        path = ""
    idx = path.find(MEDIA_PATH_PREFIX)
    name = path[idx + len(MEDIA_PATH_PREFIX):] if idx >= 0 else ""
    if idx < 0 or "/" in name or "%" in name or ".." in name or not _MEDIA_NAME_RE.fullmatch(name):
        raise RuntimeFailure("muse2api receipt does not reference a valid /v1/media/<filename> path")
    return name


class Muse2ApiProvider:
    """Image generation / reference-image editing through a muse2api gateway."""

    name = "muse2api"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key_env: str = API_KEY_ENV,
        image_model: str = "muse-image",
        allow_local: bool = False,
        poll_interval_seconds: float = 5.0,
        timeout_seconds: int = 300,
        request_timeout_seconds: float = 60.0,
    ) -> None:
        self.base_url = str(base_url or "").strip() or os.environ.get(BASE_URL_ENV, "").strip()
        self.api_key_env = api_key_env or API_KEY_ENV
        self.image_model = image_model or "muse-image"
        self.allow_local = bool(allow_local) or _is_truthy(os.environ.get(ALLOW_LOCAL_ENV))
        self.poll_interval_seconds = max(0.01, float(poll_interval_seconds))
        self.timeout_seconds = max(1, int(timeout_seconds))
        self.request_timeout_seconds = max(0.1, float(request_timeout_seconds))

    # ------------------------------------------------------------------ helpers
    def _endpoint(self) -> _Endpoint:
        return resolve_muse2api_endpoint(self.base_url, allow_local=self.allow_local)

    def _token(self) -> str:
        token = os.environ.get(self.api_key_env, "").strip()
        if not token:
            raise InputError(f"muse2api requires API key in environment variable {self.api_key_env}")
        return token

    def _headers(self, *, idempotency_key: str | None = None, json_body: bool = False) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._token()}", "Accept": "application/json"}
        if json_body:
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    @staticmethod
    def _timeout(deadline: float, cap: float) -> aiohttp.ClientTimeout:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise TimeoutError
        return aiohttp.ClientTimeout(total=min(remaining, cap), ceil_threshold=float("inf"))

    @staticmethod
    def _session(endpoint: _Endpoint) -> tuple[aiohttp.ClientSession, PublicResolver | None]:
        if endpoint.local:
            # Explicitly allowed local gateway: never route loopback through env proxies.
            session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(use_dns_cache=False),
                trust_env=False,
                cookie_jar=aiohttp.DummyCookieJar(),
            )
            return session, None
        resolver = PublicResolver()
        session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(resolver=resolver, use_dns_cache=False),
            trust_env=True,
            cookie_jar=aiohttp.DummyCookieJar(),
        )
        return session, resolver

    async def _json(
        self,
        session: aiohttp.ClientSession,
        method: str,
        url: str,
        *,
        operation: str,
        deadline: float,
        headers: dict[str, str],
        data: bytes | None = None,
    ) -> dict[str, Any]:
        try:
            async with session.request(
                method,
                URL(url, encoded=True),
                data=data,
                headers=headers,
                allow_redirects=False,
                timeout=self._timeout(deadline, self.request_timeout_seconds),
            ) as response:
                if response.status >= 300:
                    body_text = await response.text(errors="replace")
                    raise RuntimeFailure(format_http_error(self.name, operation, response.status, body_text))
                parsed = await response.json(content_type=None)
        except TimeoutError:
            if asyncio.get_running_loop().time() >= deadline:
                raise
            hint = " (submit outcome unknown: check the gateway before resubmitting)" if method == "POST" else ""
            raise RuntimeFailure(f"muse2api {operation} request timed out{hint}") from None
        except (aiohttp.ClientError, OSError, ValueError) as exc:
            raise RuntimeFailure(format_client_error(self.name, operation, exc)) from None
        if not isinstance(parsed, dict):
            raise RuntimeFailure(f"muse2api {operation} expected a JSON object")
        return parsed

    # --------------------------------------------------------------- payload
    def build_image_payload(self, prompt: str, refs: list[Path], **kwargs: Any) -> dict[str, Any]:
        if not str(prompt or "").strip():
            raise InputError("muse2api image prompt cannot be empty")
        refs = [Path(r) for r in refs or []]
        if len(refs) > MAX_REFERENCE_IMAGES:
            raise InputError(f"muse2api accepts at most {MAX_REFERENCE_IMAGES} reference images")
        # The gateway has no negative_prompt field: fold it into the prompt instead of dropping it.
        negative = str(kwargs.get("negative_prompt") or "").strip()
        full_prompt = f"{prompt.rstrip()}\n\nAvoid: {negative}" if negative else prompt
        payload: dict[str, Any] = {
            "model": str(kwargs.get("model") or self.image_model),
            "prompt": full_prompt,
            "response_format": "url",
        }
        if refs:
            images: list[dict[str, str]] = []
            total = 0
            for ref in refs:
                mime, raw = encode_rgb_bytes(ref)
                if len(raw) > MAX_REFERENCE_IMAGE_BYTES:
                    raise InputError(f"muse2api reference image {ref.name!r} exceeds 10 MiB")
                total += len(raw)
                images.append({"url": f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"})
            if total > MAX_REFERENCE_TOTAL_BYTES:
                raise InputError("muse2api reference images exceed 24 MiB in total")
            payload["images"] = images
        return payload

    @staticmethod
    def _unsupported_params(kwargs: dict[str, Any]) -> list[str]:
        """Caller hints the gateway cannot honour (never forwarded: no invented upstream fields)."""
        return [key for key in ("size", "aspect_ratio") if kwargs.get(key) not in (None, "")]

    @staticmethod
    def _task_id(resp: dict[str, Any]) -> str:
        task_id = resp.get("id") or resp.get("task_id")
        if not isinstance(task_id, str) or not _TASK_ID_RE.fullmatch(task_id):
            raise RuntimeFailure("muse2api submit response missing a valid task id")
        return task_id

    @staticmethod
    def _receipt_url(resp: dict[str, Any]) -> str | None:
        data = resp.get("data")
        if isinstance(data, list) and data and isinstance(data[0], dict) and data[0].get("url"):
            return str(data[0]["url"])
        result = resp.get("result")
        if isinstance(result, dict) and result.get("url"):
            return str(result["url"])
        if resp.get("url"):
            return str(resp["url"])
        return None

    @staticmethod
    def _failure_detail(resp: dict[str, Any]) -> str:
        err = resp.get("error")
        if isinstance(err, dict):
            err = err.get("message") or err.get("code")
        return sanitize_error_text(str(err or ""), max_len=200)

    # ------------------------------------------------------------- generation
    def generate_image(
        self,
        prompt: str,
        refs: list[Path],
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        out_file = Path(out_file)
        payload = self.build_image_payload(prompt, refs, **kwargs)
        endpoint = self._endpoint()
        self._token()  # fail fast, before any network use
        ignored = self._unsupported_params(kwargs)
        if ignored:
            logger.warning(
                "muse2api ignores unsupported image parameter(s) %s; the gateway chooses the output size",
                ", ".join(ignored),
            )
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        result = asyncio.run(self._generate_image(endpoint, payload["model"], body, out_file))
        if ignored:
            result["ignored_params"] = ignored
        if str(kwargs.get("negative_prompt") or "").strip():
            result["negative_prompt_merged"] = True
        return result

    async def _generate_image(
        self, endpoint: _Endpoint, model: str, body: bytes, out_file: Path
    ) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + self.timeout_seconds
        idempotency_key = uuid.uuid4().hex  # one independent key per generation request
        task_id: str | None = None
        polls = 0
        last_status = "submitting"
        session, resolver = self._session(endpoint)
        try:
            async with asyncio.timeout_at(deadline), session:
                # POST is never auto-retried: a repeated paid submit must be a conscious rerun.
                submit = await self._json(
                    session,
                    "POST",
                    endpoint.base + IMAGE_TASKS_PATH,
                    operation="submit",
                    deadline=deadline,
                    headers=self._headers(idempotency_key=idempotency_key, json_body=True),
                    data=body,
                )
                task_id = self._task_id(submit)
                last_status = "submitted"
                resp = submit
                while True:
                    status = str(resp.get("status") or "").strip().lower()
                    if not status and polls == 0:
                        status = "queued"
                    if status == "completed":
                        receipt = self._receipt_url(resp)
                        if not receipt:
                            raise RuntimeFailure(f"muse2api task {task_id} completed without an image url")
                        filename = extract_media_filename(receipt)
                        last_status = "downloading"
                        await self._download(session, endpoint, filename, out_file, deadline)
                        width, height = self._image_size(out_file)
                        return {
                            "ok": True,
                            "provider": self.name,
                            "model": model,
                            "task_id": task_id,
                            "status": status,
                            "polls": polls,
                            "media": filename,
                            "width": width,
                            "height": height,
                            "path": str(out_file),
                        }
                    if status in _FAILED:
                        detail = self._failure_detail(resp)
                        raise RuntimeFailure(
                            f"muse2api task {task_id} failed (status={status})" + (f": {detail}" if detail else "")
                        )
                    if status not in _PENDING:
                        raise RuntimeFailure(f"muse2api task {task_id} returned unexpected status {status!r}")
                    last_status = status
                    await asyncio.sleep(
                        max(0.0, min(self.poll_interval_seconds, deadline - asyncio.get_running_loop().time()))
                    )
                    polls += 1
                    resp = await self._json(
                        session,
                        "GET",
                        f"{endpoint.base}{IMAGE_TASKS_PATH}/{task_id}",
                        operation="poll",
                        deadline=deadline,
                        headers=self._headers(),
                    )
        except TimeoutError:
            raise RuntimeFailure(
                f"muse2api timed out after {self.timeout_seconds}s "
                f"(last_status={last_status}, polls={polls}, task_id={task_id})"
            ) from None
        finally:
            if resolver is not None:
                await resolver.close()

    async def _download(
        self,
        session: aiohttp.ClientSession,
        endpoint: _Endpoint,
        filename: str,
        out_file: Path,
        deadline: float,
    ) -> None:
        # Always the configured gateway, never the host written in the receipt.
        target = URL(f"{endpoint.base}{MEDIA_PATH_PREFIX}{quote(filename, safe='')}", encoded=True)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=out_file.parent, suffix=".dl", delete=False) as tmp:
            raw_path = Path(tmp.name)
        try:
            # The size limit is enforced while streaming, so an oversized body is cut off early.
            await download_public_file(
                session,
                target,
                raw_path,
                deadline=deadline,
                provider_name=self.name,
                headers=self._headers(),
                max_bytes=MAX_MEDIA_BYTES,
            )
            self._store_image(raw_path, out_file)
        finally:
            raw_path.unlink(missing_ok=True)

    @staticmethod
    def _store_image(raw_path: Path, out_file: Path) -> None:
        """Validate the download as an image and store it in the format implied by ``out_file``."""
        suffix = out_file.suffix.lower()
        tmp_out = out_file.with_name(out_file.name + ".part")
        try:
            with Image.open(raw_path) as img:
                img.load()
                if suffix in {".jpg", ".jpeg"}:
                    img.convert("RGB").save(tmp_out, format="JPEG", quality=95)
                elif suffix == ".webp":
                    img.save(tmp_out, format="WEBP", quality=95)
                else:
                    img.save(tmp_out, format="PNG")
            tmp_out.replace(out_file)
        except Exception as exc:
            raise RuntimeFailure(f"muse2api download is not a readable image ({type(exc).__name__})") from None
        finally:
            tmp_out.unlink(missing_ok=True)

    @staticmethod
    def _image_size(path: Path) -> tuple[int, int]:
        with Image.open(path) as img:
            return img.size

    def generate_video(
        self,
        prompt: str,
        start_img: Path,
        end_img: Path | None,
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        raise InputError(VIDEO_UNSUPPORTED_MESSAGE)

    # ----------------------------------------------------------------- doctor
    def doctor(self) -> dict[str, Any]:
        """Report readiness. Probes ``/readyz`` then ``/v1/models``; never prints keys or bodies."""
        report: dict[str, Any] = {
            "ok": False,
            "provider": self.name,
            "image_model": self.image_model,
            "api_key_env": self.api_key_env,
            "api_key_present": bool(os.environ.get(self.api_key_env, "").strip()),
            "allow_local": self.allow_local,
            "image_ready": False,
            "video_ready": False,
            "video_supported": False,
            "video_note": VIDEO_UNSUPPORTED_MESSAGE,
        }
        try:
            endpoint = self._endpoint()
        except InputError as exc:
            report["error"] = str(exc)
            return report
        report["base_url"] = endpoint.base
        if not report["api_key_present"]:
            report["error"] = f"missing API key in environment variable {self.api_key_env}"
            return report
        try:
            probe = asyncio.run(self._probe(endpoint))
        except Exception as exc:  # doctor must report, not raise
            report["error"] = sanitize_error_text(f"{type(exc).__name__}: {exc}", max_len=200)
            return report
        report.update(probe)
        report["image_ready"] = bool(probe.get("reachable")) and probe.get("auth_ok") is not False
        report["ok"] = report["image_ready"]
        if probe.get("auth_ok") is False:
            report["error"] = (
                f"gateway rejected the Bearer key from {self.api_key_env} "
                f"(HTTP {probe.get('auth_status')}); check the key"
            )
        return report

    async def _probe(self, endpoint: _Endpoint) -> dict[str, Any]:
        """``/readyz`` only proves the gateway is up; ``/v1/models`` proves the Bearer key is accepted.

        ``auth_ok`` is True (2xx), False (401/403: key rejected) or None (not verified, e.g. the
        gateway has no ``/v1/models`` or it failed for another reason). Bodies and keys are never kept.
        """
        deadline = asyncio.get_running_loop().time() + min(self.timeout_seconds, 30)
        session, resolver = self._session(endpoint)
        result: dict[str, Any] = {"reachable": False, "probe": None, "status": None, "auth_ok": None}
        try:
            async with asyncio.timeout_at(deadline), session:
                for path in ("/readyz", "/v1/models"):
                    try:
                        async with session.get(
                            URL(endpoint.base + path, encoded=True),
                            headers=self._headers(),
                            allow_redirects=False,
                            timeout=self._timeout(deadline, 10.0),
                        ) as response:
                            status = response.status
                    except (aiohttp.ClientError, OSError) as exc:
                        result.update({"probe": path, "status": None, "error": type(exc).__name__})
                        break
                    if path == "/readyz":
                        result.update({"probe": path, "status": status})
                        if 200 <= status < 300:
                            result["reachable"] = True
                            continue  # unauthenticated liveness is not enough: verify the key next
                        continue  # readyz unavailable: fall back to /v1/models as the reachability probe
                    # /v1/models: Bearer-authenticated
                    result["auth_status"] = status
                    if 200 <= status < 300:
                        result["auth_ok"] = True
                        if not result["reachable"]:
                            result.update({"reachable": True, "probe": path, "status": status})
                    elif status in (401, 403):
                        result["auth_ok"] = False
        finally:
            if resolver is not None:
                await resolver.close()
        return result
