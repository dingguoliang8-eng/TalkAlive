from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

import aiohttp
import cv2
import numpy as np
from PIL import Image

from ..anchor import normalize_anchor_image, postprocess_hologram_anchor
from ..dashscope_anchor import (
    GUIDED_MODELS as ANCHOR_MODELS,
    MODEL as ANCHOR_MODEL,
    generation_parameters,
)

from ..errors import InputError, RuntimeFailure
from ..jobs import JobLedger
from ..spec import (
    DASHSCOPE_FIXED_5S_MODELS,
    REMOVED_DASHSCOPE_IMAGE_MODELS,
    SUPPORTED_DASHSCOPE_IMAGE_MODELS,
    SUPPORTED_DASHSCOPE_VIDEO_MODELS,
)
from ._http_safety import (
    PublicResolver,
    download_public_file,
    encode_rgb_data_uri,
    format_client_error,
    format_http_error,
    request_timeout,
    sanitize_error_text,
    validate_download_target,
)


DASHSCOPE_ENDPOINTS: dict[str, str] = {
    "cn": "https://dashscope.aliyuncs.com",
    "intl": "https://dashscope-intl.aliyuncs.com",
}

DASHSCOPE_TRUSTED_SUFFIXES: tuple[str, ...] = ("aliyuncs.com", "alicdn.com")

DASHSCOPE_IMAGE_PATH = "/api/v1/services/aigc/multimodal-generation/generation"
DASHSCOPE_ASYNC_IMAGE_PATH = "/api/v1/services/aigc/image-generation/generation"
DASHSCOPE_UNIFIED_VIDEO_PATH = "/api/v1/services/aigc/video-generation/video-synthesis"
DASHSCOPE_LEGACY_KF2V_PATH = "/api/v1/services/aigc/image2video/video-synthesis"
DASHSCOPE_TASK_QUERY_PREFIX = "/api/v1/tasks/"

MAX_DASHSCOPE_PROMPT_CHARS = 800

_PENDING_STATUSES = {"pending", "running", "queued", "pre-processing", "post-processing"}
_SUCCESS_STATUSES = {"succeeded", "success"}
_FAILED_STATUSES = {"failed", "canceled", "cancelled", "unknown"}


def resolve_dashscope_endpoint(
    *,
    region: str = "cn",
    base_url: str | None = None,
    workspace_id: str | None = None,
) -> str:
    """Resolve DashScope endpoint strictly separating Beijing (cn) and Singapore (intl)."""
    if region not in DASHSCOPE_ENDPOINTS:
        raise InputError("aliyun_dashscope region must be 'cn' (Beijing) or 'intl' (Singapore)")
    if base_url and str(base_url).strip():
        cleaned = str(base_url).strip().rstrip("/")
        if not cleaned.startswith("https://"):
            raise InputError("aliyun_dashscope base_url must start with https://")
        return cleaned
    if workspace_id and str(workspace_id).strip():
        ws = str(workspace_id).strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", ws):
            raise InputError("aliyun_dashscope workspace_id contains invalid characters")
        if region == "cn":
            return f"https://{ws}.cn-beijing.maas.aliyuncs.com"
        return f"https://{ws}.ap-southeast-1.maas.aliyuncs.com"
    return DASHSCOPE_ENDPOINTS[region]


def _master_path_for(out_file: Path) -> Path:
    """Per-output 2K master path: ``anchors/anchor.png`` -> ``anchor_master.png`` (unchanged),
    ``states/idle.png`` -> ``idle_master.png`` so multi-state runs never overwrite each other."""
    return out_file.with_name(f"{out_file.stem}_master.png")


def _normalize_image_file_lanczos(path: Path, width: int, height: int) -> None:
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        return
    h, w = img.shape[:2]
    if w == width and h == height:
        return
    resized = cv2.resize(img, (width, height), interpolation=cv2.INTER_LANCZOS4)
    cv2.imwrite(str(path), resized)


class AliyunDashScopeProvider:
    """Native Aliyun DashScope provider for Step 0 image and Step 1 start-end-locked video.

    Defaults (Route B · Wan2.7 Suite):
      - Step 0 Image: `wan2.7-image-pro` (async 2K `image-generation` API, live-verified
        Plan B 2-Ref strict role-isolation & 5600K 3:1 sculpted lighting; also supports
        `qwen-image-3.0-pro`, `qwen-image-2.0-pro`, `wan2.6-image`; rejects removed
        `qwen-image-edit-plus`).
      - Step 1 Video: `wan2.7-i2v` (unified async video-synthesis API with
        `input.media: [first_frame, last_frame]`, native 4s / 1080P, live-verified
        closed-lip fidelity; switchable to `wan3.0-video-prime`, `wan3.0-video`,
        or legacy 5s economy `wan2.2-kf2v-flash`).
    """

    name = "aliyun_dashscope"

    def __init__(
        self,
        *,
        region: str = "cn",
        base_url: str | None = None,
        workspace_id: str | None = None,
        api_key_env: str = "DASHSCOPE_API_KEY",
        image_model: str = "wan2.7-image-pro",
        video_model: str = "wan2.7-i2v",
        resolution: str = "1080P",
        duration: int = 4,
        width: int = 1080,
        height: int = 1920,
        prompt_extend: bool = False,
        generate_audio: bool = False,
        negative_prompt: str | None = None,
        headers: dict[str, str] | None = None,
        extra_payload: dict[str, Any] | None = None,
        poll_interval_seconds: float = 5.0,
        timeout_seconds: int = 600,
    ) -> None:
        if image_model in REMOVED_DASHSCOPE_IMAGE_MODELS:
            raise InputError(
                f"aliyun_dashscope image_model {image_model!r} is deprecated/removed; "
                f"choose from {SUPPORTED_DASHSCOPE_IMAGE_MODELS}"
            )
        if image_model not in SUPPORTED_DASHSCOPE_IMAGE_MODELS:
            raise InputError(
                f"unsupported aliyun_dashscope image_model {image_model!r}; "
                f"choose from {SUPPORTED_DASHSCOPE_IMAGE_MODELS}"
            )
        if video_model not in SUPPORTED_DASHSCOPE_VIDEO_MODELS:
            raise InputError(
                f"unsupported aliyun_dashscope video_model {video_model!r}; "
                f"choose from {SUPPORTED_DASHSCOPE_VIDEO_MODELS}"
            )
        self.region = region
        self.base_url = base_url
        self.workspace_id = workspace_id
        self.endpoint_url = resolve_dashscope_endpoint(
            region=region, base_url=base_url, workspace_id=workspace_id
        )
        self.api_key_env = api_key_env
        self.image_model = image_model
        self.video_model = video_model
        self.resolution = resolution
        self.duration = 5 if video_model in DASHSCOPE_FIXED_5S_MODELS else int(duration)
        self.width = int(width)
        self.height = int(height)
        self.prompt_extend = bool(prompt_extend)
        self.generate_audio = bool(generate_audio)
        self.negative_prompt = negative_prompt
        self.headers = dict(headers or {})
        self.extra_payload = dict(extra_payload or {})
        self.poll_interval_seconds = max(0.01, float(poll_interval_seconds))
        self.timeout_seconds = max(1, int(timeout_seconds))

    def _build_headers(self, *, async_enable: bool = False) -> dict[str, str]:
        headers = {k.lower(): v for k, v in self.headers.items()}
        forbidden = {"host", "content-length", "transfer-encoding", "connection", "proxy-authorization"}
        if forbidden.intersection(headers):
            raise InputError("aliyun_dashscope custom headers cannot override routing or HTTP framing")
        headers["content-type"] = "application/json"
        if async_enable:
            headers["x-dashscope-async"] = "enable"
        if not headers.get("authorization", "").strip():
            token = os.environ.get(self.api_key_env, "").strip()
            if not token:
                raise InputError(
                    f"aliyun_dashscope requires API key in environment variable {self.api_key_env}"
                )
            headers["authorization"] = f"Bearer {token}"
        return headers

    def build_image_payload(
        self,
        prompt: str,
        refs: list[Path],
        **kwargs: Any,
    ) -> dict[str, Any]:
        model = str(kwargs.get("model") or self.image_model)
        if model in REMOVED_DASHSCOPE_IMAGE_MODELS or model not in SUPPORTED_DASHSCOPE_IMAGE_MODELS:
            raise InputError(
                f"unsupported aliyun_dashscope image_model {model!r}; "
                f"choose from {SUPPORTED_DASHSCOPE_IMAGE_MODELS}"
            )
        if not prompt.strip():
            raise InputError("aliyun_dashscope image prompt cannot be empty")
        guided = kwargs.get("qwen_anchor", False)
        is_wan27_image = model == ANCHOR_MODEL
        if guided and (model not in ANCHOR_MODELS or kwargs.get("state") != "anchor" or len(refs) not in (1, 2, 3)):
            raise InputError("The DashScope guided portrait recipe requires 1 to 3 reference images")
        content: list[dict[str, Any]] = []
        for ref in refs:
            if guided:
                try:
                    with Image.open(ref) as photo:
                        w, h = photo.size
                        if max(w, h) > 8000 or max(w, h) > 10 * min(w, h):
                            raise InputError("Qwen reference exceeds 8000 pixels per side or 10:1 aspect ratio")
                except OSError:
                    raise InputError("Cannot read Qwen reference image") from None
            uri = encode_rgb_data_uri(Path(ref), orient=guided)
            if guided and len(uri.partition(",")[2]) > 4 * ((10_000_000 + 2) // 3):
                raise InputError("Encoded Qwen reference exceeds 10 MB. Reduce the image size.")
            content.append({"image": uri})
        content.append({"text": prompt})

        width = int(kwargs.get("width", self.width))
        height = int(kwargs.get("height", self.height))
        if guided or is_wan27_image:
            parameters = generation_parameters(
                model,
                width=width,
                height=height,
                zero_ref=bool(kwargs.get("zero_ref")) and not guided and len(refs) == 0,
            )
        else:
            parameters = {
                "size": f"{width}*{height}",
                "n": 1,
                "watermark": False,
            }
        neg = kwargs.get("negative_prompt", self.negative_prompt)
        if neg and str(neg).strip():
            parameters["negative_prompt"] = str(neg).strip()

        return {
            "model": model,
            "input": {
                "messages": [
                    {
                        "role": "user",
                        "content": content,
                    }
                ]
            },
            "parameters": parameters,
        }

    def build_video_request(
        self,
        prompt: str,
        start_img: Path,
        end_img: Path | None,
        **kwargs: Any,
    ) -> tuple[str, dict[str, Any]]:
        model = str(kwargs.get("model") or self.video_model)
        if model not in SUPPORTED_DASHSCOPE_VIDEO_MODELS:
            raise InputError(
                f"unsupported aliyun_dashscope video_model {model!r}; "
                f"choose from {SUPPORTED_DASHSCOPE_VIDEO_MODELS}"
            )
        positive_prompt = prompt.strip()
        if not positive_prompt:
            raise InputError("aliyun_dashscope video prompt cannot be empty")
        if len(positive_prompt) > MAX_DASHSCOPE_PROMPT_CHARS:
            raise InputError(
                f"aliyun_dashscope positive video prompt length {len(positive_prompt)} "
                f"exceeds limit {MAX_DASHSCOPE_PROMPT_CHARS}"
            )
        neg = str(kwargs.get("negative_prompt") or self.negative_prompt or "").strip()
        resolution = str(kwargs.get("resolution") or self.resolution)
        start_uri = encode_rgb_data_uri(Path(start_img))
        end_uri = encode_rgb_data_uri(Path(end_img)) if end_img is not None else start_uri

        if model in DASHSCOPE_FIXED_5S_MODELS:
            # Legacy kf2v endpoint (fixed 5s -> frames=120)
            input_obj: dict[str, Any] = {
                "prompt": positive_prompt,
                "first_frame_url": start_uri,
                "last_frame_url": end_uri,
            }
            if neg:
                input_obj["negative_prompt"] = neg
            payload = {
                "model": model,
                "input": input_obj,
                "parameters": {
                    "resolution": resolution,
                    "duration": 5,
                    "prompt_extend": bool(kwargs.get("prompt_extend", self.prompt_extend)),
                    "watermark": False,
                },
            }
            return DASHSCOPE_LEGACY_KF2V_PATH, payload

        # New unified video-synthesis endpoint (wan3.0-video-prime / wan3.0-video / wan2.7-i2v)
        duration = int(kwargs.get("duration", self.duration))
        media: list[dict[str, Any]] = [
            {"type": "first_frame", "url": start_uri},
            {"type": "last_frame", "url": end_uri},
        ]
        input_obj = {
            "prompt": positive_prompt,
            "media": media,
        }
        if neg:
            input_obj["negative_prompt"] = neg
        payload = {
            "model": model,
            "input": input_obj,
            "parameters": {
                "resolution": resolution,
                "duration": duration,
                "audio": bool(kwargs.get("audio", self.generate_audio)),
                "prompt_extend": bool(kwargs.get("prompt_extend", self.prompt_extend)),
                "watermark": False,
            },
        }
        return DASHSCOPE_UNIFIED_VIDEO_PATH, payload

    def _extract_image_url(self, resp: dict[str, Any]) -> str:
        output = resp.get("output") if isinstance(resp.get("output"), dict) else resp
        choices = output.get("choices")
        if isinstance(choices, list):
            for choice in choices:
                msg = choice.get("message") if isinstance(choice, dict) else None
                content = msg.get("content") if isinstance(msg, dict) else None
                if isinstance(content, list):
                    for item in content:
                        if isinstance(item, dict) and item.get("image"):
                            return str(item["image"])
                        if isinstance(item, dict) and item.get("url"):
                            return str(item["url"])
        results = output.get("results")
        if isinstance(results, list):
            for item in results:
                if isinstance(item, dict) and item.get("url"):
                    return str(item["url"])
        if output.get("url"):
            return str(output["url"])
        raise RuntimeFailure("aliyun_dashscope image response missing output image URL")

    def _extract_task_id(self, resp: dict[str, Any]) -> str:
        output = resp.get("output") if isinstance(resp.get("output"), dict) else resp
        task_id = output.get("task_id") or resp.get("task_id")
        if not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", task_id):
            raise RuntimeFailure("aliyun_dashscope submit response missing a valid task_id")
        return task_id

    def _extract_video_status_and_url(self, resp: dict[str, Any]) -> tuple[str, str | None]:
        output = resp.get("output") if isinstance(resp.get("output"), dict) else resp
        status = str(output.get("task_status") or output.get("status") or "").strip().lower()
        video_url = output.get("video_url") or output.get("url")
        if not video_url and isinstance(output.get("results"), list) and output["results"]:
            first = output["results"][0]
            if isinstance(first, dict):
                video_url = first.get("video_url") or first.get("url")
        return status, (str(video_url) if video_url else None)

    async def _request_json(
        self,
        session: aiohttp.ClientSession,
        method: str,
        path: str,
        *,
        deadline: float,
        async_enable: bool = False,
        data: bytes | None = None,
    ) -> dict[str, Any]:
        operation = "submit" if method == "POST" else "poll"
        try:
            async with session.request(
                method,
                self.endpoint_url + path,
                data=data,
                headers=self._build_headers(async_enable=async_enable),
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
            raise RuntimeFailure(f"aliyun_dashscope {operation} expected a JSON object")
        if parsed.get("code") and str(parsed.get("code")) not in {"200", "0"}:
            err_code = sanitize_error_text(str(parsed.get("code")), max_len=64)
            err_msg = sanitize_error_text(str(parsed.get("message", "")), max_len=240)
            raise RuntimeFailure(f"aliyun_dashscope {operation} API error ({err_code}): {err_msg}")
        return parsed

    def generate_image(
        self,
        prompt: str,
        refs: list[Path],
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        out_file = Path(out_file)
        guided = bool(kwargs.get("qwen_anchor"))
        resolved_model = str(kwargs.get("model") or self.image_model)
        is_wan27_image = resolved_model == ANCHOR_MODEL
        use_async_master = guided or is_wan27_image
        jobs_ledger: JobLedger | None = kwargs.get("jobs_ledger")
        job_key: str = str(kwargs.get("job_key") or f"image:{kwargs.get('state', out_file.stem)}")
        force: bool = bool(kwargs.get("force", False))

        resumed_task_id: str | None = None
        if use_async_master and jobs_ledger is not None and not force:
            resumed_task_id = jobs_ledger.get_resumable_id(job_key, provider=self.name)

        payload = self.build_image_payload(prompt, refs, **kwargs)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        width = int(kwargs.get("width", self.width))
        height = int(kwargs.get("height", self.height))
        return asyncio.run(
            self._generate_image(
                payload["model"],
                body,
                out_file,
                width,
                height,
                keep_master=use_async_master,
                async_image=use_async_master,
                jobs_ledger=jobs_ledger,
                job_key=job_key,
                resumed_task_id=resumed_task_id,
                framing=str(kwargs.get("framing") or "full_body"),
                background_preset=str(kwargs.get("background_preset") or ""),
                avatar_style=str(kwargs.get("avatar_style") or "realistic"),
            )
        )

    async def _generate_image(
        self,
        model: str,
        body: bytes,
        out_file: Path,
        width: int,
        height: int,
        *,
        keep_master: bool = False,
        async_image: bool = False,
        jobs_ledger: JobLedger | None = None,
        job_key: str = "image:anchor",
        resumed_task_id: str | None = None,
        framing: str = "full_body",
        background_preset: str = "",
        avatar_style: str = "realistic",
    ) -> dict[str, Any]:
        target_path = _master_path_for(out_file) if keep_master else out_file
        deadline = asyncio.get_running_loop().time() + self.timeout_seconds
        polls = 0
        task_id = resumed_task_id
        resumed = bool(resumed_task_id)
        last_status = "resuming" if resumed_task_id else "submitting"
        resolver = PublicResolver(trusted_suffixes=DASHSCOPE_TRUSTED_SUFFIXES)
        try:
            async with asyncio.timeout_at(deadline), aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(resolver=resolver, use_dns_cache=False),
                trust_env=True,
                cookie_jar=aiohttp.DummyCookieJar(),
            ) as session:
                if async_image:
                    if not task_id:
                        submit_resp = await self._request_json(
                            session,
                            "POST",
                            DASHSCOPE_ASYNC_IMAGE_PATH,
                            data=body,
                            deadline=deadline,
                            async_enable=True,
                        )
                        task_id = self._extract_task_id(submit_resp)
                        if jobs_ledger is not None:
                            jobs_ledger.record_submitted(
                                job_key,
                                provider=self.name,
                                model=model,
                                remote_id=task_id,
                                endpoint=self.endpoint_url + DASHSCOPE_ASYNC_IMAGE_PATH,
                            )
                        last_status = "submitted"
                    while True:
                        polls += 1
                        resp = await self._request_json(
                            session,
                            "GET",
                            f"{DASHSCOPE_TASK_QUERY_PREFIX}{task_id}",
                            deadline=deadline,
                        )
                        output = resp.get("output") if isinstance(resp.get("output"), dict) else resp
                        status = str(output.get("task_status") or output.get("status") or "").strip().lower()
                        if status in _SUCCESS_STATUSES:
                            last_status = "downloading"
                            image_url = self._extract_image_url(resp)
                            target = validate_download_target(image_url, provider_name=self.name)
                            await download_public_file(
                                session, target, target_path, deadline=deadline, provider_name=self.name
                            )
                            if jobs_ledger is not None:
                                jobs_ledger.record_completed(
                                    job_key, out_file=str(target_path), remote_id=task_id
                                )
                            break
                        if status in _FAILED_STATUSES:
                            err_msg = sanitize_error_text(str(output.get("message") or f"status={status}"), max_len=240)
                            if jobs_ledger is not None:
                                jobs_ledger.record_failed(job_key, error=err_msg, remote_id=task_id)
                            raise RuntimeFailure(f"aliyun_dashscope image task failed ({status}): {err_msg}")
                        if status not in _PENDING_STATUSES:
                            raise RuntimeFailure(
                                f"aliyun_dashscope image poll returned unexpected status: {status!r}"
                            )
                        last_status = status
                        await asyncio.sleep(
                            min(self.poll_interval_seconds, max(0.05, deadline - asyncio.get_running_loop().time()))
                        )
                else:
                    resp = await self._request_json(
                        session,
                        "POST",
                        DASHSCOPE_IMAGE_PATH,
                        data=body,
                        deadline=deadline,
                        async_enable=False,
                    )
                    image_url = self._extract_image_url(resp)
                    target = validate_download_target(image_url, provider_name=self.name)
                    await download_public_file(
                        session, target, target_path, deadline=deadline, provider_name=self.name
                    )
        except TimeoutError:
            suffix = f" (last_status={last_status}, polls={polls}, task_id={task_id})" if async_image else ""
            raise RuntimeFailure(
                f"aliyun_dashscope image generation timed out after {self.timeout_seconds}s{suffix}"
            ) from None
        finally:
            await resolver.close()

        extra: dict[str, Any] = {}
        if async_image and task_id:
            extra.update({"task_id": task_id, "resumed": resumed, "polls": polls})
        if keep_master:
            try:
                with Image.open(target_path) as master:
                    w, h = master.size
                    master.verify()
            except OSError:
                raise RuntimeFailure("Unreadable DashScope master. Check the existing attempt before retrying.") from None
            if w * h <= 2_250_000 or w < width or h < height or abs((w / h) / (9 / 16) - 1) > 0.01:
                raise RuntimeFailure(f"Unexpected master {w}x{h}. Retained for review without upscaling or retrying.")
            if background_preset in {"hologram_pure_black", "hologram_dark"} or (
                background_preset == "studio_white" and framing == "full_body"
            ):
                pp_meta = postprocess_hologram_anchor(
                    target_path,
                    out_file,
                    framing=framing,
                    background_preset=background_preset,
                    width=width,
                    height=height,
                    avatar_style=avatar_style,
                )
                extra["postprocess"] = pp_meta
            else:
                normalize_anchor_image(target_path, out_file, width=width, height=height)
            extra.update({"master": str(target_path), "master_resolution": [w, h]})
            usage = resp.get("usage")
            if isinstance(usage, dict):
                extra["usage"] = {
                    k: usage[k]
                    for k in (
                        "input_image_count",
                        "output_image_count",
                        "output_width",
                        "output_height",
                        "input_image_type",
                        "output_image_type",
                    )
                    if k in usage
                }
        elif avatar_style == "stylized_3d" and (
            background_preset in {"hologram_pure_black", "hologram_dark"}
            or (background_preset == "studio_white" and framing == "full_body")
        ):
            master_path = _master_path_for(out_file)
            shutil.copy2(out_file, master_path)
            pp_meta = postprocess_hologram_anchor(
                master_path,
                out_file,
                framing=framing,
                background_preset=background_preset,
                width=width,
                height=height,
                avatar_style=avatar_style,
            )
            extra["postprocess"] = pp_meta
        else:
            _normalize_image_file_lanczos(out_file, width, height)
        return {
            **extra,
            "ok": True,
            "provider": self.name,
            "model": model,
            "region": self.region,
            "path": str(out_file),
        }

    def generate_video(
        self,
        prompt: str,
        start_img: Path,
        end_img: Path | None,
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        out_file = Path(out_file)
        jobs_ledger: JobLedger | None = kwargs.get("jobs_ledger")
        job_key: str = str(kwargs.get("job_key") or f"video:{kwargs.get('state', out_file.stem)}")
        force: bool = bool(kwargs.get("force", False))

        resumed_task_id: str | None = None
        if jobs_ledger is not None and not force:
            resumed_task_id = jobs_ledger.get_resumable_id(job_key, provider=self.name)

        path, payload = self.build_video_request(prompt, start_img, end_img, **kwargs)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return asyncio.run(
            self._generate_video(
                model=payload["model"],
                submit_path=path,
                data=body,
                out_file=out_file,
                jobs_ledger=jobs_ledger,
                job_key=job_key,
                resumed_task_id=resumed_task_id,
            )
        )

    async def _generate_video(
        self,
        *,
        model: str,
        submit_path: str,
        data: bytes,
        out_file: Path,
        jobs_ledger: JobLedger | None,
        job_key: str,
        resumed_task_id: str | None,
    ) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + self.timeout_seconds
        polls = 0
        last_status = "resuming" if resumed_task_id else "submitting"
        task_id = resumed_task_id
        resumed = bool(resumed_task_id)
        resolver = PublicResolver(trusted_suffixes=DASHSCOPE_TRUSTED_SUFFIXES)
        try:
            async with asyncio.timeout_at(deadline), aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(resolver=resolver, use_dns_cache=False),
                trust_env=True,
                cookie_jar=aiohttp.DummyCookieJar(),
            ) as session:
                if not task_id:
                    # POST retries=0: never auto-retry paid submit calls
                    submit_resp = await self._request_json(
                        session,
                        "POST",
                        submit_path,
                        data=data,
                        deadline=deadline,
                        async_enable=True,
                    )
                    task_id = self._extract_task_id(submit_resp)
                    if jobs_ledger is not None:
                        jobs_ledger.record_submitted(
                            job_key,
                            provider=self.name,
                            model=model,
                            remote_id=task_id,
                            endpoint=self.endpoint_url + submit_path,
                        )
                    last_status = "submitted"

                while True:
                    polls += 1
                    poll_resp = await self._request_json(
                        session,
                        "GET",
                        f"{DASHSCOPE_TASK_QUERY_PREFIX}{task_id}",
                        deadline=deadline,
                    )
                    status, video_url = self._extract_video_status_and_url(poll_resp)
                    if status in _SUCCESS_STATUSES:
                        if not video_url:
                            raise RuntimeFailure(
                                "aliyun_dashscope succeeded response missing output.video_url"
                            )
                        last_status = "downloading"
                        target = validate_download_target(video_url, provider_name=self.name)
                        await download_public_file(
                            session, target, out_file, deadline=deadline, provider_name=self.name
                        )
                        if jobs_ledger is not None:
                            jobs_ledger.record_completed(
                                job_key, out_file=str(out_file), remote_id=task_id
                            )
                        return {
                            "ok": True,
                            "provider": self.name,
                            "model": model,
                            "region": self.region,
                            "task_id": task_id,
                            "resumed": resumed,
                            "status": status,
                            "polls": polls,
                            "path": str(out_file),
                        }
                    if status in _FAILED_STATUSES:
                        if jobs_ledger is not None:
                            jobs_ledger.record_failed(
                                job_key, error=f"status={status}", remote_id=task_id
                            )
                        raise RuntimeFailure(f"aliyun_dashscope task failed (status={status})")
                    if status not in _PENDING_STATUSES:
                        raise RuntimeFailure(
                            f"aliyun_dashscope poll returned unexpected status: {status!r}"
                        )
                    last_status = status
                    await asyncio.sleep(
                        min(self.poll_interval_seconds, deadline - asyncio.get_running_loop().time())
                    )
        except TimeoutError:
            raise RuntimeFailure(
                f"aliyun_dashscope timed out after {self.timeout_seconds}s "
                f"(last_status={last_status}, polls={polls}, task_id={task_id})"
            ) from None
        finally:
            await resolver.close()

    def doctor(self) -> dict[str, Any]:
        try:
            self._build_headers()
            has_key = True
        except InputError:
            has_key = False
        effective_duration = 5 if self.video_model in DASHSCOPE_FIXED_5S_MODELS else self.duration
        return {
            "ok": has_key,
            "provider": self.name,
            "region": self.region,
            "endpoint_url": self.endpoint_url,
            "workspace_id": self.workspace_id,
            "image_model": self.image_model,
            "video_model": self.video_model,
            "supported_image_models": list(SUPPORTED_DASHSCOPE_IMAGE_MODELS),
            "supported_video_models": list(SUPPORTED_DASHSCOPE_VIDEO_MODELS),
            "resolution": self.resolution,
            "duration": effective_duration,
            "legacy_kf2v_5s": self.video_model in DASHSCOPE_FIXED_5S_MODELS,
            "api_key_env": self.api_key_env,
            "api_key_present": has_key,
            "image_ready": has_key,
            "video_ready": has_key,
        }
