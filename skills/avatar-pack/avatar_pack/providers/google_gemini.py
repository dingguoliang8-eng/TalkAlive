from __future__ import annotations

import asyncio
import base64
import json
import os
import re
from pathlib import Path
from typing import Any

import aiohttp
import cv2
import numpy as np

from ..anchor import postprocess_hologram_anchor
from ..errors import InputError, RuntimeFailure
from ..jobs import JobLedger
from ..spec import SUPPORTED_GEMINI_IMAGE_MODELS
from ._http_safety import (
    PublicResolver,
    download_public_file,
    encode_rgb_bytes,
    format_client_error,
    format_http_error,
    request_timeout,
    sanitize_error_text,
    validate_download_target,
)


AI_STUDIO_BASE_URL = "https://generativelanguage.googleapis.com"
VERTEX_API_BASE_URL = "https://aiplatform.googleapis.com"

GEMINI_TRUSTED_SUFFIXES: tuple[str, ...] = ("googleapis.com", "googleusercontent.com")

VERTEX_EXPRESS_VIDEO_BLOCK_MSG = (
    "VERTEX_API_KEY (Vertex Express Mode) only supports Step 0 image generation and cannot run "
    "Step 1 video via Interactions API. Switch to GEMINI_API_KEY (Google AI Studio Paid Tier) "
    "or configure backend='vertex_adc' with a standard GCP project and ADC/Service Account."
)

_PENDING_STATUSES = {"in_progress", "pending", "queued", "running", "processing", "created"}
_SUCCESS_STATUSES = {"completed", "succeeded", "done", "success"}
_FAILED_STATUSES = {"failed", "cancelled", "canceled", "error", "incomplete"}


def _decode_and_downsample_lanczos(raw_bytes: bytes, out_file: Path, width: int, height: int) -> None:
    arr = np.frombuffer(raw_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeFailure("google_gemini returned invalid image bytes")
    h, w = img.shape[:2]
    if w != width or h != height:
        img = cv2.resize(img, (width, height), interpolation=cv2.INTER_LANCZOS4)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(out_file), img):
        raise RuntimeFailure(f"google_gemini failed to write image to {out_file}")


class GoogleGeminiProvider:
    """Native Google Gemini API provider (AI Studio Paid Key / Vertex ADC / Vertex Express image-only).

    Defaults (Route B · Quality First):
      - Step 0 Image: `gemini-nano-banana-3` (also supports `gemini-3-pro-image`,
        `gemini-3.1-flash-image`), requests 2K + 9:16 then downsamples locally with
        LANCZOS4 to exact 1080x1920.
      - Step 1 Video: `gemini-omni-1.2-flash` (4s / 1080p via Interactions API).
      - Auth routing:
          * `ai_studio` (default): `GEMINI_API_KEY` handles both Step 0 image and Step 1 video.
          * `vertex_adc`: standard GCP project + ADC/Service Account via `aiplatform.googleapis.com`.
          * `vertex_express`: `VERTEX_API_KEY` image-only; Step 1 video is explicitly blocked
            in both `doctor` and `videos --dry-run`.
    """

    name = "google_gemini"

    def __init__(
        self,
        *,
        backend: str | None = None,
        base_url: str | None = None,
        api_key_env: str = "GEMINI_API_KEY",
        vertex_api_key_env: str = "VERTEX_API_KEY",
        vertex_project: str | None = None,
        vertex_location: str = "global",
        image_model: str = "gemini-nano-banana-3",
        video_model: str = "gemini-omni-1.2-flash",
        image_size: str = "2K",
        aspect: str = "9:16",
        resolution: str = "1080P",
        duration: int = 4,
        width: int = 1080,
        height: int = 1920,
        headers: dict[str, str] | None = None,
        poll_interval_seconds: float = 5.0,
        timeout_seconds: int = 600,
    ) -> None:
        if image_model not in SUPPORTED_GEMINI_IMAGE_MODELS:
            raise InputError(
                f"unsupported google_gemini image_model {image_model!r}; "
                f"choose from {SUPPORTED_GEMINI_IMAGE_MODELS}"
            )
        if backend is not None and backend not in {"ai_studio", "vertex_adc", "vertex_express"}:
            raise InputError(
                "google_gemini backend must be 'ai_studio', 'vertex_adc', or 'vertex_express'"
            )
        self.configured_backend = backend
        if base_url and str(base_url).strip():
            cleaned_base = str(base_url).strip().rstrip("/")
            if not cleaned_base.startswith("https://"):
                raise InputError("google_gemini base_url must start with https://")
            self.base_url: str | None = cleaned_base
        else:
            self.base_url = None
        self.api_key_env = api_key_env
        self.vertex_api_key_env = vertex_api_key_env
        self.vertex_project = vertex_project
        self.vertex_location = vertex_location or "global"
        self.image_model = image_model
        self.video_model = video_model
        self.image_size = image_size
        self.aspect = aspect
        self.resolution = resolution
        self.duration = int(duration)
        self.width = int(width)
        self.height = int(height)
        self.headers = dict(headers or {})
        self.poll_interval_seconds = max(0.01, float(poll_interval_seconds))
        self.timeout_seconds = max(1, int(timeout_seconds))

    def _gemini_key(self) -> str:
        return os.environ.get(self.api_key_env, "").strip()

    def _vertex_key(self) -> str:
        return os.environ.get(self.vertex_api_key_env, "").strip()

    def _resolved_vertex_project(self) -> str:
        return (
            (self.vertex_project or "").strip()
            or os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
            or os.environ.get("VERTEX_PROJECT", "").strip()
        )

    def resolve_backend(self) -> str:
        if self.configured_backend == "vertex_adc":
            return "vertex_adc"
        if self.configured_backend == "vertex_express":
            return "vertex_express"
        if self._gemini_key():
            return "ai_studio"
        if self._vertex_key():
            return "vertex_express"
        return self.configured_backend or "ai_studio"

    def _get_adc_access_token(self) -> str | None:
        env_token = os.environ.get("GOOGLE_ACCESS_TOKEN", "").strip()
        if env_token:
            return env_token
        try:
            import google.auth
            from google.auth.transport.requests import Request as GoogleAuthRequest

            creds, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
            if not creds.valid:
                creds.refresh(GoogleAuthRequest())
            return str(creds.token) if creds.token else None
        except Exception:
            return None

    def check_video_preflight(self) -> None:
        """P0 guard: explicitly block Vertex Express Mode (VERTEX_API_KEY) before Step 1 video."""
        backend = self.resolve_backend()
        if backend == "vertex_express":
            raise InputError(VERTEX_EXPRESS_VIDEO_BLOCK_MSG)
        if backend == "vertex_adc" and not self._resolved_vertex_project():
            raise InputError(
                "google_gemini backend='vertex_adc' requires vertex_project "
                "(or GOOGLE_CLOUD_PROJECT / VERTEX_PROJECT env var)."
            )

    def _image_endpoint(self) -> str:
        backend = self.resolve_backend()
        if self.base_url:
            return f"{self.base_url}/v1beta/models/{self.image_model}:generateContent"
        if backend == "vertex_adc":
            project = self._resolved_vertex_project()
            if not project:
                raise InputError(
                    "google_gemini backend='vertex_adc' requires vertex_project "
                    "(or GOOGLE_CLOUD_PROJECT env var)"
                )
            return (
                f"{VERTEX_API_BASE_URL}/v1beta1/projects/{project}"
                f"/locations/{self.vertex_location}/publishers/google/models/{self.image_model}:generateContent"
            )
        if backend == "vertex_express":
            return (
                f"{VERTEX_API_BASE_URL}/v1beta1/publishers/google/models/{self.image_model}:generateContent"
            )
        return f"{AI_STUDIO_BASE_URL}/v1beta/models/{self.image_model}:generateContent"

    def _interactions_base_url(self) -> str:
        backend = self.resolve_backend()
        if backend == "vertex_express":
            raise InputError(VERTEX_EXPRESS_VIDEO_BLOCK_MSG)
        if self.base_url:
            return f"{self.base_url}/v1beta/interactions"
        if backend == "vertex_adc":
            project = self._resolved_vertex_project()
            if not project:
                raise InputError(
                    "google_gemini backend='vertex_adc' requires vertex_project "
                    "(or GOOGLE_CLOUD_PROJECT env var)"
                )
            return (
                f"{VERTEX_API_BASE_URL}/v1beta1/projects/{project}"
                f"/locations/{self.vertex_location}/interactions"
            )
        return f"{AI_STUDIO_BASE_URL}/v1beta/interactions"

    def _build_headers(self, *, stage: str) -> dict[str, str]:
        backend = self.resolve_backend()
        headers = {k.lower(): v for k, v in self.headers.items()}
        forbidden = {"host", "content-length", "transfer-encoding", "connection", "proxy-authorization"}
        if forbidden.intersection(headers):
            raise InputError("google_gemini custom headers cannot override routing or HTTP framing")
        headers["content-type"] = "application/json"

        if backend == "vertex_express":
            if stage == "video":
                raise InputError(VERTEX_EXPRESS_VIDEO_BLOCK_MSG)
            key = self._vertex_key()
            if not key:
                raise InputError(
                    f"google_gemini vertex_express requires API key in {self.vertex_api_key_env}"
                )
            headers["x-goog-api-key"] = key
            return headers

        if backend == "vertex_adc":
            token = self._get_adc_access_token()
            if not token:
                raise InputError(
                    "google_gemini vertex_adc requires Google Cloud ADC credentials "
                    "(or GOOGLE_ACCESS_TOKEN)"
                )
            headers["authorization"] = f"Bearer {token}"
            project = self._resolved_vertex_project()
            if project:
                headers["x-goog-user-project"] = project
            return headers

        # ai_studio (default)
        key = self._gemini_key()
        if not key:
            raise InputError(
                f"google_gemini requires AI Studio Paid API key in environment variable {self.api_key_env}"
            )
        headers["x-goog-api-key"] = key
        return headers

    def build_image_payload(self, prompt: str, refs: list[Path], **kwargs: Any) -> dict[str, Any]:
        if not prompt.strip():
            raise InputError("google_gemini image prompt cannot be empty")
        parts: list[dict[str, Any]] = []
        for ref in refs:
            mime, raw = encode_rgb_bytes(Path(ref))
            parts.append(
                {
                    "inlineData": {
                        "mimeType": mime,
                        "data": base64.b64encode(raw).decode("ascii"),
                    }
                }
            )
        parts.append({"text": prompt})
        return {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "responseModalities": ["IMAGE"],
                "imageConfig": {
                    "aspectRatio": str(kwargs.get("aspect", self.aspect)),
                    "imageSize": str(kwargs.get("image_size", self.image_size)),
                },
            },
        }

    def build_video_payload(
        self,
        prompt: str,
        start_img: Path,
        end_img: Path | None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self.check_video_preflight()
        if not prompt.strip():
            raise InputError("google_gemini video prompt cannot be empty")
        start_mime, start_raw = encode_rgb_bytes(Path(start_img))
        end_path = Path(end_img) if end_img is not None else Path(start_img)
        end_mime, end_raw = encode_rgb_bytes(end_path)

        inputs: list[dict[str, Any]] = [
            {"type": "text", "text": prompt},
            {
                "type": "image",
                "role": "first_frame",
                "mime_type": start_mime,
                "data": base64.b64encode(start_raw).decode("ascii"),
            },
            {
                "type": "image",
                "role": "last_frame",
                "mime_type": end_mime,
                "data": base64.b64encode(end_raw).decode("ascii"),
            },
        ]
        duration = int(kwargs.get("duration", self.duration))
        aspect = str(kwargs.get("aspect", self.aspect))
        resolution = str(kwargs.get("resolution", self.resolution))
        return {
            "model": str(kwargs.get("model") or self.video_model),
            "background": True,
            "input": inputs,
            "response_format": [
                {
                    "type": "video",
                    "resolution": resolution.lower(),
                    "aspect_ratio": aspect,
                    "duration": f"{duration}s",
                    "delivery": "inline",
                }
            ],
        }

    def _extract_image_bytes(self, resp: dict[str, Any]) -> bytes:
        candidates = resp.get("candidates")
        final_data: str | None = None
        if isinstance(candidates, list):
            for cand in candidates:
                content = cand.get("content") if isinstance(cand, dict) else None
                parts = content.get("parts") if isinstance(content, dict) else None
                if isinstance(parts, list):
                    for part in parts:
                        if not isinstance(part, dict):
                            continue
                        if part.get("thought") is True:
                            continue
                        inline = part.get("inlineData") or part.get("inline_data")
                        if isinstance(inline, dict) and inline.get("data"):
                            final_data = str(inline["data"])
        if final_data is not None:
            return base64.b64decode(final_data)
        raise RuntimeFailure("google_gemini image response missing non-thought inline image data")

    def _extract_interaction_id(self, resp: dict[str, Any]) -> str:
        iid = resp.get("id") or resp.get("name") or resp.get("interaction_id")
        if isinstance(iid, str) and "/" in iid:
            iid = iid.rsplit("/", 1)[-1]
        if not isinstance(iid, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", iid):
            raise RuntimeFailure("google_gemini interactions submit response missing valid id")
        return iid

    def _extract_interaction_status_and_media(
        self, resp: dict[str, Any]
    ) -> tuple[str, bytes | None, str | None]:
        status = str(resp.get("status") or "").strip().lower()
        # 1. Preferred live Interactions API schema: steps[type="model_output"].content[type="video"]
        steps = resp.get("steps")
        if isinstance(steps, list):
            for step in steps:
                if not isinstance(step, dict) or step.get("type") != "model_output":
                    continue
                content = step.get("content")
                if not isinstance(content, list):
                    continue
                for item in content:
                    if not isinstance(item, dict) or item.get("type") != "video":
                        continue
                    if item.get("data"):
                        return status, base64.b64decode(str(item["data"])), None
                    for key in ("video_url", "uri", "url"):
                        if item.get(key):
                            return status, None, str(item[key])
        # 2. Fallback: outputs[]
        outputs = resp.get("outputs")
        if isinstance(outputs, list):
            for item in outputs:
                if not isinstance(item, dict):
                    continue
                if item.get("data"):
                    return status, base64.b64decode(str(item["data"])), None
                for key in ("video_url", "uri", "url"):
                    if item.get(key):
                        return status, None, str(item[key])
        for key in ("video_url", "uri", "url"):
            if resp.get(key):
                return status, None, str(resp[key])
        return status, None, None

    async def _request_json(
        self,
        session: aiohttp.ClientSession,
        method: str,
        url: str,
        *,
        stage: str,
        deadline: float,
        data: bytes | None = None,
    ) -> dict[str, Any]:
        operation = "submit" if method == "POST" else "poll"
        try:
            async with session.request(
                method,
                url,
                data=data,
                headers=self._build_headers(stage=stage),
                allow_redirects=False,
                timeout=request_timeout(deadline),
            ) as response:
                if response.status >= 300:
                    body_text = await response.text(errors="replace")
                    raise RuntimeFailure(
                        format_http_error(self.name, operation, response.status, body_text)
                    )
                parsed = await response.json(content_type=None)
        except TimeoutError:
            raise
        except (aiohttp.ClientError, OSError, ValueError) as exc:
            raise RuntimeFailure(format_client_error(self.name, operation, exc)) from None
        if not isinstance(parsed, dict):
            raise RuntimeFailure(f"google_gemini {operation} expected a JSON object")
        if isinstance(parsed.get("error"), dict):
            msg = parsed["error"].get("message") or parsed["error"].get("status") or "API error"
            raise RuntimeFailure(
                f"google_gemini {operation} error: {sanitize_error_text(str(msg), max_len=240)}"
            )
        return parsed

    def generate_image(
        self,
        prompt: str,
        refs: list[Path],
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        out_file = Path(out_file)
        payload = self.build_image_payload(prompt, refs, **kwargs)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        width = int(kwargs.get("width", self.width))
        height = int(kwargs.get("height", self.height))
        return asyncio.run(
            self._generate_image(
                body,
                out_file,
                width,
                height,
                framing=str(kwargs.get("framing") or ""),
                background_preset=str(kwargs.get("background_preset") or ""),
                use_standard_template=bool(kwargs.get("use_standard_template", False)),
                avatar_style=str(kwargs.get("avatar_style") or "realistic"),
            )
        )

    async def _generate_image(
        self,
        body: bytes,
        out_file: Path,
        width: int,
        height: int,
        *,
        framing: str = "",
        background_preset: str = "",
        use_standard_template: bool = False,
        avatar_style: str = "realistic",
    ) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + self.timeout_seconds
        url = self._image_endpoint()
        resolver = PublicResolver(trusted_suffixes=GEMINI_TRUSTED_SUFFIXES)
        try:
            async with asyncio.timeout_at(deadline), aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(resolver=resolver, use_dns_cache=False),
                trust_env=True,
                cookie_jar=aiohttp.DummyCookieJar(),
            ) as session:
                resp = await self._request_json(
                    session, "POST", url, stage="image", deadline=deadline, data=body
                )
        except TimeoutError:
            raise RuntimeFailure(
                f"google_gemini image generation timed out after {self.timeout_seconds}s"
            ) from None
        finally:
            await resolver.close()

        raw_img = self._extract_image_bytes(resp)
        postprocess_meta: dict[str, Any] | None = None
        if (use_standard_template or avatar_style == "stylized_3d") and (
            background_preset in {"hologram_pure_black", "hologram_dark"}
            or (background_preset == "studio_white" and framing == "full_body")
        ):
            arr = np.frombuffer(raw_img, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is None:
                raise RuntimeFailure("google_gemini returned invalid image bytes")
            master_path = out_file.with_name("anchor_master.png")
            master_path.parent.mkdir(parents=True, exist_ok=True)
            if not cv2.imwrite(str(master_path), img, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
                raise RuntimeFailure(f"google_gemini failed to write master image to {master_path}")
            postprocess_meta = postprocess_hologram_anchor(
                master_path,
                out_file,
                framing=framing,
                background_preset=background_preset,
                width=width,
                height=height,
                avatar_style=avatar_style,
            )
        else:
            _decode_and_downsample_lanczos(raw_img, out_file, width, height)
        result: dict[str, Any] = {
            "ok": True,
            "provider": self.name,
            "backend": self.resolve_backend(),
            "model": self.image_model,
            "path": str(out_file),
        }
        if postprocess_meta is not None:
            result["postprocess"] = postprocess_meta
        return result

    def generate_video(
        self,
        prompt: str,
        start_img: Path,
        end_img: Path | None,
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self.check_video_preflight()
        out_file = Path(out_file)
        jobs_ledger: JobLedger | None = kwargs.get("jobs_ledger")
        job_key: str = str(kwargs.get("job_key") or f"video:{kwargs.get('state', out_file.stem)}")
        force: bool = bool(kwargs.get("force", False))

        resumed_id: str | None = None
        if jobs_ledger is not None and not force:
            resumed_id = jobs_ledger.get_resumable_id(job_key, provider=self.name)

        payload = self.build_video_payload(prompt, start_img, end_img, **kwargs)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return asyncio.run(
            self._generate_video(
                model=payload["model"],
                data=body,
                out_file=out_file,
                jobs_ledger=jobs_ledger,
                job_key=job_key,
                resumed_id=resumed_id,
            )
        )

    async def _generate_video(
        self,
        *,
        model: str,
        data: bytes,
        out_file: Path,
        jobs_ledger: JobLedger | None,
        job_key: str,
        resumed_id: str | None,
    ) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + self.timeout_seconds
        base = self._interactions_base_url()
        polls = 0
        interaction_id = resumed_id
        resumed = bool(resumed_id)
        last_status = "resuming" if resumed_id else "submitting"
        resolver = PublicResolver(trusted_suffixes=GEMINI_TRUSTED_SUFFIXES)
        try:
            async with asyncio.timeout_at(deadline), aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(resolver=resolver, use_dns_cache=False),
                trust_env=True,
                cookie_jar=aiohttp.DummyCookieJar(),
            ) as session:
                if not interaction_id:
                    # POST retries=0: never auto-retry paid submit calls
                    submit_resp = await self._request_json(
                        session, "POST", base, stage="video", deadline=deadline, data=data
                    )
                    interaction_id = self._extract_interaction_id(submit_resp)
                    if jobs_ledger is not None:
                        jobs_ledger.record_submitted(
                            job_key,
                            provider=self.name,
                            model=model,
                            remote_id=interaction_id,
                            endpoint=base,
                        )
                    last_status = "submitted"

                while True:
                    polls += 1
                    poll_resp = await self._request_json(
                        session,
                        "GET",
                        f"{base}/{interaction_id}",
                        stage="video",
                        deadline=deadline,
                    )
                    status, inline_bytes, video_url = self._extract_interaction_status_and_media(
                        poll_resp
                    )
                    if status in _SUCCESS_STATUSES:
                        if inline_bytes is not None:
                            out_file.parent.mkdir(parents=True, exist_ok=True)
                            out_file.write_bytes(inline_bytes)
                        elif video_url:
                            last_status = "downloading"
                            target = validate_download_target(video_url, provider_name=self.name)
                            await download_public_file(
                                session,
                                target,
                                out_file,
                                deadline=deadline,
                                provider_name=self.name,
                            )
                        else:
                            raise RuntimeFailure(
                                "google_gemini completed interaction missing video output"
                            )
                        if jobs_ledger is not None:
                            jobs_ledger.record_completed(
                                job_key, out_file=str(out_file), remote_id=interaction_id
                            )
                        return {
                            "ok": True,
                            "provider": self.name,
                            "backend": self.resolve_backend(),
                            "model": model,
                            "interaction_id": interaction_id,
                            "resumed": resumed,
                            "status": status,
                            "polls": polls,
                            "path": str(out_file),
                        }
                    if status in _FAILED_STATUSES:
                        if jobs_ledger is not None:
                            jobs_ledger.record_failed(
                                job_key, error=f"status={status}", remote_id=interaction_id
                            )
                        raise RuntimeFailure(f"google_gemini interaction failed (status={status})")
                    if status not in _PENDING_STATUSES:
                        raise RuntimeFailure(
                            f"google_gemini poll returned unexpected status: {status!r}"
                        )
                    last_status = status
                    await asyncio.sleep(
                        min(self.poll_interval_seconds, deadline - asyncio.get_running_loop().time())
                    )
        except TimeoutError:
            raise RuntimeFailure(
                f"google_gemini timed out after {self.timeout_seconds}s "
                f"(last_status={last_status}, polls={polls}, interaction_id={interaction_id})"
            ) from None
        finally:
            await resolver.close()

    def doctor(self) -> dict[str, Any]:
        backend = self.resolve_backend()
        video_error: str | None = None
        image_ready = False
        video_ready = False

        if backend == "vertex_express":
            image_ready = bool(self._vertex_key())
            video_ready = False
            video_error = VERTEX_EXPRESS_VIDEO_BLOCK_MSG
        elif backend == "vertex_adc":
            has_proj = bool(self._resolved_vertex_project())
            has_token = bool(self._get_adc_access_token())
            image_ready = has_proj and has_token
            video_ready = has_proj and has_token
            if not has_proj:
                video_error = "vertex_adc requires vertex_project or GOOGLE_CLOUD_PROJECT"
            elif not has_token:
                video_error = "vertex_adc requires ADC credentials or GOOGLE_ACCESS_TOKEN"
        else:
            has_key = bool(self._gemini_key())
            image_ready = has_key
            video_ready = has_key
            if not has_key:
                video_error = f"missing {self.api_key_env}"

        return {
            "ok": image_ready and video_ready,
            "provider": self.name,
            "backend": backend,
            "image_model": self.image_model,
            "video_model": self.video_model,
            "supported_image_models": list(SUPPORTED_GEMINI_IMAGE_MODELS),
            "image_size": self.image_size,
            "resolution": self.resolution,
            "duration": self.duration,
            "api_key_env": self.api_key_env,
            "gemini_api_key_present": bool(self._gemini_key()),
            "vertex_api_key_present": bool(self._vertex_key()),
            "vertex_project": self._resolved_vertex_project() or None,
            "image_ready": image_ready,
            "video_ready": video_ready,
            "video_error": video_error,
        }
