from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import mimetypes
import os
import re
import shutil
import socket
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import aiohttp
from aiohttp.resolver import AsyncResolver
from yarl import URL

from ..errors import InputError, RuntimeFailure
from ..spec import SUPPORTED_MINIMAX_MODELS


MINIMAX_ENDPOINTS: dict[str, str] = {
    "intl": "https://api.minimax.io",
    "cn": "https://api.minimax.cn",
}

_PENDING_STATUSES = {"preparing", "queueing", "queued", "processing", "running", "pending"}
_SUCCESS_STATUSES = {"succeeded", "success"}
_FAILED_STATUSES = {"failed", "fail", "cancelled", "canceled", "error"}

_FRAME_ROLES = {"first_frame", "last_frame"}
_REFERENCE_ROLES = {"reference_image", "reference_video", "reference_audio"}
_PROTECTED_FIELDS = {"model", "content", "resolution", "duration", "ratio", "prompt_optimizer"}
_OPTIONAL_FIELDS = {"generate_audio", "callback_url", "response_format"}
_RATIOS = {"adaptive", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16"}
_MAX_REQUEST_BYTES = 64 * 1024 * 1024


def _is_public_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or getattr(ip, "is_site_local", False))


class _PublicResolver(AsyncResolver):
    """Return only validated DNS results to the connector, so it connects to the checked IPs."""

    async def resolve(self, host: str, port: int = 0, family: int = socket.AF_INET):
        answers = await super().resolve(host, port, family)
        if not answers or any(not _is_public_ip(answer["host"]) for answer in answers):
            raise OSError("non-public destination")
        return answers


def _download_target(raw: str) -> URL:
    try:
        url = URL(raw, encoded=True)
        host = url.raw_host
        if (
            any(ord(char) <= 32 or ord(char) == 127 for char in raw)
            or "\\" in raw
            or url.scheme != "https"
            or not host
            or url.raw_user is not None
            or url.raw_password is not None
            or url.port != 443
            or "%" in host
        ):
            raise ValueError
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            if not _is_public_ip(host):
                raise ValueError
    except ValueError:
        raise RuntimeFailure("minimax_h3 download requires a public HTTPS destination") from None
    return url.with_fragment(None)


def _request_timeout(deadline: float) -> aiohttp.ClientTimeout:
    remaining = deadline - asyncio.get_running_loop().time()
    if remaining <= 0:
        raise TimeoutError
    return aiohttp.ClientTimeout(total=remaining, ceil_threshold=float("inf"))


def _encode_media_as_data_uri(path: Path, default_mime: str = "image/png") -> str:
    if not path.is_file():
        raise InputError(f"minimax_h3 media file not found: {path}")
    mime, _ = mimetypes.guess_type(str(path))
    mime = mime or default_mime
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _resolve_media_url(value: str | Path, *, default_mime: str = "image/png") -> str:
    text = str(value).strip()
    if not text:
        raise InputError("minimax_h3 media reference cannot be empty")
    if text.startswith(("http://", "https://", "data:", "mm_file://")):
        return text
    return _encode_media_as_data_uri(Path(text).expanduser().resolve(), default_mime=default_mime)


def validate_content_roles(content: list[dict[str, Any]]) -> None:
    """Enforce MiniMax V2 API mutual-exclusion between first/last frame and reference_* roles."""
    roles = [str(item.get("role") or "") for item in content]
    if any(roles.count(role) > 1 for role in _FRAME_ROLES):
        raise InputError("minimax_h3 first_frame and last_frame may each occur at most once")
    has_frame = any(role in _FRAME_ROLES for role in roles)
    has_ref = any(role in _REFERENCE_ROLES for role in roles)
    if has_frame and has_ref:
        raise InputError(
            "minimax_h3 mutual-exclusion violation: first_frame/last_frame cannot be mixed "
            "with reference_image/reference_video/reference_audio in the same request"
        )


class MiniMaxH3Provider:
    """Native asynchronous MiniMax Video Generation V2 provider (MiniMax-H3 series).

    Supports:
      - Models: MiniMax-H3, MiniMax-H3-Highspeed, MiniMax-H3-Lite
      - Endpoints: international (`https://api.minimax.io`) and China mainland
        (`https://api.minimax.cn`)
      - Async lifecycle:
          POST /v2/video_generation
          -> poll GET /v2/query/video_generation/{task_id}
          -> download task.content.url to out_file
      - Dual input modes with strict mutual-exclusion validation:
          1. `first_last_frame` (default): `role: "first_frame"` + `role: "last_frame"`
          2. `reference_image`: `role: "reference_image"` (+ optional reference_video/audio)
    """

    name = "minimax_h3"

    def __init__(
        self,
        *,
        region: str = "intl",
        endpoint_url: str = "",
        api_key_env: str = "MINIMAX_API_KEY",
        video_model: str = "MiniMax-H3",
        resolution: str = "768P",
        duration: int = 6,
        aspect: str = "9:16",
        reference_mode: str = "first_last_frame",
        reference_images: list[str] | None = None,
        reference_video: str | None = None,
        reference_audio: str | None = None,
        prompt_optimizer: bool | None = None,
        headers: dict[str, str] | None = None,
        extra_payload: dict[str, Any] | None = None,
        poll_interval_seconds: float = 5.0,
        timeout_seconds: int = 600,
        anchor_image: Path | None = None,
    ) -> None:
        if video_model not in SUPPORTED_MINIMAX_MODELS:
            raise InputError(
                f"unsupported MiniMax V2 model, choose from {SUPPORTED_MINIMAX_MODELS}"
            )
        if endpoint_url:
            raise InputError("minimax_h3 endpoint_url is managed by region and cannot be overridden")
        if region not in MINIMAX_ENDPOINTS:
            raise InputError("unsupported MiniMax region, choose 'intl' or 'cn'")
        if reference_mode not in {"first_last_frame", "reference_image"}:
            raise InputError(
                "unsupported reference_mode, choose 'first_last_frame' or 'reference_image'"
            )
        self.region = region
        self.api_key_env = api_key_env
        self.video_model = video_model
        self.resolution = resolution
        self.duration = duration
        self.aspect = aspect
        self.reference_mode = reference_mode
        self.reference_images = list(reference_images or [])
        self.reference_video = reference_video
        self.reference_audio = reference_audio
        self.prompt_optimizer = prompt_optimizer
        self.headers = dict(headers or {})
        self.extra_payload = dict(extra_payload or {})
        self.poll_interval_seconds = max(0.01, float(poll_interval_seconds))
        self.timeout_seconds = max(1, int(timeout_seconds))
        self.anchor_image = Path(anchor_image).expanduser().resolve() if anchor_image else None

    @property
    def endpoint_url(self) -> str:
        return MINIMAX_ENDPOINTS[self.region]

    def _build_headers(self) -> dict[str, str]:
        headers = {name.lower(): value for name, value in self.headers.items()}
        forbidden = {"host", "content-length", "transfer-encoding", "connection", "proxy-authorization"}
        if forbidden.intersection(headers):
            raise InputError("minimax_h3 custom headers cannot override routing or HTTP framing")
        headers["content-type"] = "application/json"
        if not headers.get("authorization", "").strip():
            token = os.environ.get(self.api_key_env, "").strip()
            if not token:
                raise InputError(f"minimax_h3 requires API key in environment variable {self.api_key_env}")
            headers["authorization"] = f"Bearer {token}"
        return headers

    async def _request_json(
        self,
        session: aiohttp.ClientSession,
        method: str,
        path: str,
        *,
        deadline: float,
        data: bytes | None = None,
    ) -> dict[str, Any]:
        operation = "submit" if method == "POST" else "poll"
        try:
            async with session.request(
                method,
                self.endpoint_url + path,
                data=data,
                headers=self._build_headers(),
                allow_redirects=False,
                timeout=_request_timeout(deadline),
            ) as response:
                if response.status >= 300:
                    raise RuntimeFailure(f"minimax_h3 {operation} HTTP {response.status}")
                parsed = await response.json(content_type=None)
        except TimeoutError:
            raise
        except (aiohttp.ClientError, ValueError):
            raise RuntimeFailure(f"minimax_h3 {operation} failed") from None
        if not isinstance(parsed, dict):
            raise RuntimeFailure(f"minimax_h3 {operation} expected a JSON object")
        base_resp = parsed.get("base_resp")
        if isinstance(base_resp, dict):
            code = base_resp.get("status_code")
            if code not in (None, 0):
                error_code = f" (status_code={code})" if type(code) is int else ""
                raise RuntimeFailure(f"minimax_h3 {operation} API error{error_code}")
        return parsed

    async def _download_file(
        self, session: aiohttp.ClientSession, target: URL, out_file: Path, *, deadline: float,
    ) -> None:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            async with session.get(
                target, allow_redirects=False, timeout=_request_timeout(deadline),
            ) as response:
                if response.status != 200:
                    raise RuntimeFailure(f"minimax_h3 download HTTP {response.status}")
                with NamedTemporaryFile(dir=out_file.parent, suffix=".part", delete=False) as partial:
                    temp_path = Path(partial.name)
                    async for chunk in response.content.iter_chunked(64 * 1024):
                        partial.write(chunk)
                    if not partial.tell():
                        raise RuntimeFailure("minimax_h3 download returned an empty file")
            _request_timeout(deadline)
            temp_path.replace(out_file)
        except TimeoutError:
            raise
        except (aiohttp.ClientError, OSError):
            raise RuntimeFailure("minimax_h3 download failed") from None
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def _validate_options(self, payload: dict[str, Any], mode: str) -> None:
        model = payload["model"]
        if model not in SUPPORTED_MINIMAX_MODELS:
            raise InputError(f"unsupported MiniMax V2 model; choose from {SUPPORTED_MINIMAX_MODELS}")
        if model == "MiniMax-H3":
            resolutions = ("768P", "2K") if self.region == "cn" else ("480P", "768P", "2K")
        else:
            resolutions = ("480P", "768P")
        if payload["resolution"] not in resolutions:
            raise InputError(f"unsupported MiniMax V2 resolution for {model} in {self.region}, choose from {resolutions}")
        duration = payload["duration"]
        if type(duration) is not int or not 4 <= duration <= 15:
            raise InputError("minimax_h3 duration must be an integer from 4 to 15 seconds")
        ratio = payload["ratio"]
        if ratio not in _RATIOS or (model == "MiniMax-H3-Lite" and mode == "reference_image" and ratio == "adaptive"):
            raise InputError("minimax_h3 unsupported V2 ratio")
        if "generate_audio" in payload and type(payload["generate_audio"]) is not bool:
            raise InputError("minimax_h3 generate_audio must be a boolean")
        if payload.get("response_format", "task") not in ("task", "flat"):
            raise InputError("minimax_h3 response_format must be task or flat")
        if "callback_url" in payload and not isinstance(payload["callback_url"], str):
            raise InputError("minimax_h3 callback_url must be a string")

    def _options(self, kwargs: dict[str, Any], mode: str) -> dict[str, Any]:
        if _PROTECTED_FIELDS.intersection(self.extra_payload):
            raise InputError("minimax_h3 extra_payload cannot override protected V2 fields")
        if self.extra_payload.keys() - _OPTIONAL_FIELDS:
            raise InputError("minimax_h3 extra_payload contains unsupported V2 options")
        if kwargs.get("prompt_optimizer", self.prompt_optimizer) is not None:
            raise InputError("minimax_h3 prompt_optimizer is not a V2 option")
        payload = {
            "model": str(kwargs.get("model", self.video_model)),
            "resolution": str(kwargs.get("resolution", self.resolution)),
            "duration": kwargs.get("duration", self.duration),
            "ratio": str(kwargs.get("aspect", self.aspect)),
            **self.extra_payload,
        }
        self._validate_options(payload, mode)
        return payload

    def build_video_payload(
        self,
        prompt: str,
        start_img: Path | str | None,
        end_img: Path | str | None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        mode = str(kwargs.get("reference_mode", self.reference_mode))
        if mode not in {"first_last_frame", "reference_image"}:
            raise InputError("unsupported MiniMax V2 reference_mode")

        payload = self._options(kwargs, mode)
        if not prompt.strip() or len(prompt) > 7000:
            raise InputError("minimax_h3 requires a non-empty prompt of at most 7000 characters")
        if "first_frame" in kwargs or "last_frame" in kwargs:
            raise InputError("minimax_h3 pass first/last frame media only as start_img/end_img")

        ref_images = kwargs.get("reference_images", self.reference_images)
        ref_video = kwargs.get("reference_video", self.reference_video)
        ref_audio = kwargs.get("reference_audio", self.reference_audio)
        has_refs = bool(ref_images) or bool(ref_video) or bool(ref_audio)

        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]

        if mode == "first_last_frame":
            if has_refs:
                raise InputError(
                    "minimax_h3 mutual-exclusion violation: cannot pass reference_images/reference_video/reference_audio "
                    "while reference_mode='first_last_frame'"
                )
            if not start_img:
                raise InputError("minimax_h3 first_last_frame mode requires start_img (first_frame)")
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": _resolve_media_url(start_img)},
                    "role": "first_frame",
                }
            )
            if end_img:
                content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": _resolve_media_url(end_img)},
                        "role": "last_frame",
                    }
                )
        else:
            if end_img is not None:
                raise InputError("minimax_h3 reference_image mode does not accept end_img")
            effective_refs = list(ref_images or [])
            if not effective_refs and start_img:
                effective_refs = [str(start_img)]
            if not effective_refs and not ref_video and not ref_audio:
                raise InputError("minimax_h3 reference_image mode requires at least one reference input")
            if len(effective_refs) > 9:
                raise InputError("minimax_h3 accepts at most nine reference images")
            for ref in effective_refs:
                content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": _resolve_media_url(ref)},
                        "role": "reference_image",
                    }
                )
            if ref_video:
                content.append(
                    {
                        "type": "video_url",
                        "video_url": {"url": _resolve_media_url(ref_video, default_mime="video/mp4")},
                        "role": "reference_video",
                    }
                )
            if ref_audio:
                content.append(
                    {
                        "type": "audio_url",
                        "audio_url": {"url": _resolve_media_url(ref_audio, default_mime="audio/mpeg")},
                        "role": "reference_audio",
                    }
                )

        payload["content"] = content
        validate_content_roles(payload["content"])
        return payload

    def _extract_task_id(self, submit_resp: dict[str, Any]) -> str:
        task_id = submit_resp.get("task_id")
        if not task_id and isinstance(submit_resp.get("task"), dict):
            task_id = submit_resp["task"].get("id") or submit_resp["task"].get("task_id")
        if not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", task_id):
            raise RuntimeFailure("minimax_h3 submit response missing a valid task_id")
        return task_id

    def _extract_status_and_url(self, poll_resp: dict[str, Any]) -> tuple[str, str | None]:
        task = poll_resp.get("task") if isinstance(poll_resp.get("task"), dict) else poll_resp
        raw_status = str(task.get("status") or poll_resp.get("status") or "").strip().lower()
        url: str | None = None
        content = task.get("content")
        if isinstance(content, dict) and content.get("url"):
            url = str(content["url"])
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("url"):
                    url = str(item["url"])
                    break
        if not url:
            for key in ("video_url", "file_url", "url"):
                if task.get(key):
                    url = str(task[key])
                    break
        return raw_status, url

    def generate_image(
        self,
        prompt: str,
        refs: list[Path],
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """MiniMax H3 is a video generation provider; reuse local anchor/source photo as keyframe."""
        del prompt, kwargs
        out_file = Path(out_file)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        candidates: list[Path] = []
        if self.anchor_image and self.anchor_image.is_file():
            candidates.append(self.anchor_image)
        candidates.extend(Path(r) for r in refs if Path(r).is_file())
        for src in candidates:
            if src.resolve() != out_file.resolve():
                shutil.copy2(src, out_file)
            return {
                "ok": True,
                "provider": self.name,
                "copied_from_local": True,
                "source": str(src),
                "path": str(out_file),
            }
        raise InputError(
            "minimax_h3 is a video-only provider; supply source_photo or provider.anchor_image "
            "as the locked portrait anchor image."
        )

    def generate_video(
        self,
        prompt: str,
        start_img: Path,
        end_img: Path | None,
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        out_file = Path(out_file)
        payload = self.build_video_payload(prompt, start_img, end_img, **kwargs)

        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(body) > _MAX_REQUEST_BYTES:
            raise InputError("minimax_h3 V2 payload exceeds 64 MB; use public media URLs")
        return asyncio.run(self._generate_video(payload["model"], body, out_file))

    async def _generate_video(self, model: str, data: bytes, out_file: Path) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + self.timeout_seconds
        polls = 0
        last_status = "submitting"
        resolver = _PublicResolver()
        try:
            async with asyncio.timeout_at(deadline), aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(resolver=resolver, use_dns_cache=False),
                trust_env=False,
                cookie_jar=aiohttp.DummyCookieJar(),
            ) as session:
                submit_resp = await self._request_json(
                    session, "POST", "/v2/video_generation", data=data, deadline=deadline,
                )
                task_id = self._extract_task_id(submit_resp)
                last_status = "submitted"
                while True:
                    polls += 1
                    poll_resp = await self._request_json(
                        session, "GET", f"/v2/query/video_generation/{task_id}", deadline=deadline,
                    )
                    status, video_url = self._extract_status_and_url(poll_resp)
                    if status in _SUCCESS_STATUSES:
                        if not video_url:
                            raise RuntimeFailure("minimax_h3 succeeded response missing task.content.url")
                        last_status = "downloading"
                        target = _download_target(video_url)
                        await self._download_file(session, target, out_file, deadline=deadline)
                        return {
                            "ok": True,
                            "provider": self.name,
                            "model": model,
                            "task_id": task_id,
                            "status": status,
                            "polls": polls,
                            "video_url": str(target.origin()),
                            "path": str(out_file),
                        }
                    if status in _FAILED_STATUSES:
                        raise RuntimeFailure(f"minimax_h3 task failed (status={status})")
                    if status not in _PENDING_STATUSES:
                        raise RuntimeFailure("minimax_h3 poll returned an unexpected status")
                    last_status = status
                    await asyncio.sleep(min(self.poll_interval_seconds, deadline - asyncio.get_running_loop().time()))
        except TimeoutError:
            raise RuntimeFailure(
                f"minimax_h3 timed out after {self.timeout_seconds}s (last_status={last_status}, polls={polls})"
            ) from None
        finally:
            await resolver.close()

    def doctor(self) -> dict[str, Any]:
        try:
            self._build_headers()
        except InputError:
            has_key = False
        else:
            has_key = True
        config_error = None
        try:
            self._options({}, self.reference_mode)
        except InputError as exc:
            config_error = str(exc)
        return {
            "ok": has_key and config_error is None,
            "provider": self.name,
            "region": self.region,
            "endpoint_url": self.endpoint_url,
            "video_model": self.video_model,
            "supported_models": list(SUPPORTED_MINIMAX_MODELS),
            "resolution": self.resolution,
            "reference_mode": self.reference_mode,
            "api_key_env": self.api_key_env,
            "api_key_present": has_key,
            "config_error": config_error,
        }
