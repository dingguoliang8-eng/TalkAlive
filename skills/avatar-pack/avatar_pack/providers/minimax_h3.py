from __future__ import annotations

import base64
import json
import mimetypes
import os
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from ..errors import InputError, RuntimeFailure
from ..spec import SUPPORTED_MINIMAX_MODELS


MINIMAX_ENDPOINTS: dict[str, str] = {
    "intl": "https://api.minimax.io",
    "cn": "https://api.minimaxi.com",
}

_PENDING_STATUSES = {"preparing", "queueing", "queued", "processing", "running", "pending"}
_SUCCESS_STATUSES = {"succeeded", "success"}
_FAILED_STATUSES = {"failed", "fail", "cancelled", "canceled", "error"}

_FRAME_ROLES = {"first_frame", "last_frame"}
_REFERENCE_ROLES = {"reference_image", "reference_video", "reference_audio"}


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
    if text.startswith(("http://", "https://", "data:")):
        return text
    return _encode_media_as_data_uri(Path(text).expanduser().resolve(), default_mime=default_mime)


def validate_content_roles(content: list[dict[str, Any]]) -> None:
    """Enforce MiniMax V2 API mutual-exclusion between first/last frame and reference_* roles."""
    roles = {str(item.get("role") or "").strip() for item in content if isinstance(item, dict)}
    has_frame = bool(roles & _FRAME_ROLES)
    has_ref = bool(roles & _REFERENCE_ROLES)
    if has_frame and has_ref:
        raise InputError(
            "minimax_h3 mutual-exclusion violation: first_frame/last_frame cannot be mixed "
            "with reference_image/reference_video/reference_audio in the same request"
        )


class MiniMaxH3Provider:
    """Native asynchronous MiniMax Video Generation V2 provider (MiniMax-H3 series).

    Supports:
      - Models: MiniMax-H3, MiniMax-H3-Highspeed, MiniMax-H3-Lite, MiniMax-Hailuo-02
      - Endpoints: international (`https://api.minimax.io`) and China mainland
        (`https://api.minimaxi.com`), or custom `endpoint_url` override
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
                f"unsupported MiniMax model {video_model!r}; choose from {SUPPORTED_MINIMAX_MODELS}"
            )
        if region not in MINIMAX_ENDPOINTS and not endpoint_url:
            raise InputError(f"unsupported MiniMax region {region!r}; choose 'intl' or 'cn'")
        if reference_mode not in {"first_last_frame", "reference_image"}:
            raise InputError(
                f"unsupported reference_mode {reference_mode!r}; choose 'first_last_frame' or 'reference_image'"
            )
        self.region = region
        self.endpoint_url = (endpoint_url or MINIMAX_ENDPOINTS[region]).rstrip("/")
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

    def _build_headers(self) -> dict[str, str]:
        req_headers = {"Content-Type": "application/json", **self.headers}
        token = os.environ.get(self.api_key_env, "").strip()
        if not token and "Authorization" not in req_headers:
            raise InputError(
                f"minimax_h3 requires API key in environment variable {self.api_key_env}"
            )
        if token and "Authorization" not in req_headers:
            req_headers["Authorization"] = f"Bearer {token}"
        return req_headers

    def _request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.endpoint_url}/{path.lstrip('/')}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            headers=self._build_headers(),
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8")
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    raise RuntimeFailure(f"minimax_h3 expected JSON object from {method} {url}")
                base_resp = parsed.get("base_resp")
                if isinstance(base_resp, dict):
                    code = base_resp.get("status_code")
                    if code not in (None, 0):
                        msg = base_resp.get("status_msg") or "unknown API error"
                        raise RuntimeFailure(
                            f"minimax_h3 API error (status_code={code}): {msg}"
                        )
                return parsed
        except (InputError, RuntimeFailure):
            raise
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")[:400]
            except Exception:
                pass
            raise RuntimeFailure(
                f"minimax_h3 {method} {url} HTTP {exc.code}: {body or exc.reason}"
            ) from exc
        except Exception as exc:
            raise RuntimeFailure(f"minimax_h3 {method} {url} failed: {exc}") from exc

    def _download_file(self, url: str, out_file: Path) -> Path:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                out_file.write_bytes(resp.read())
            return out_file
        except Exception as exc:
            raise RuntimeFailure(f"minimax_h3 download failed from {url}: {exc}") from exc

    def build_video_payload(
        self,
        prompt: str,
        start_img: Path | str | None,
        end_img: Path | str | None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        mode = str(kwargs.get("reference_mode", self.reference_mode))
        if mode not in {"first_last_frame", "reference_image"}:
            raise InputError(f"unsupported reference_mode {mode!r}")

        ref_images = kwargs.get("reference_images", self.reference_images)
        ref_video = kwargs.get("reference_video", self.reference_video)
        ref_audio = kwargs.get("reference_audio", self.reference_audio)
        has_refs = bool(ref_images) or bool(ref_video) or bool(ref_audio)

        content: list[dict[str, Any]] = []
        if prompt:
            content.append({"type": "text", "text": prompt})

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
                    "type": "image",
                    "image_url": {"url": _resolve_media_url(start_img)},
                    "role": "first_frame",
                }
            )
            if end_img:
                content.append(
                    {
                        "type": "image",
                        "image_url": {"url": _resolve_media_url(end_img)},
                        "role": "last_frame",
                    }
                )
        else:
            # reference_image mode: never mix first_frame / last_frame
            if kwargs.get("first_frame") or kwargs.get("last_frame"):
                raise InputError(
                    "minimax_h3 mutual-exclusion violation: first_frame/last_frame cannot be passed "
                    "in reference_image mode"
                )
            effective_refs = list(ref_images)
            if not effective_refs and start_img:
                effective_refs = [str(start_img)]
            if not effective_refs and not ref_video:
                raise InputError(
                    "minimax_h3 reference_image mode requires at least one reference_image or reference_video"
                )
            for ref in effective_refs:
                content.append(
                    {
                        "type": "image",
                        "image_url": {"url": _resolve_media_url(ref)},
                        "role": "reference_image",
                    }
                )
            if ref_video:
                content.append(
                    {
                        "type": "video",
                        "video_url": {"url": _resolve_media_url(ref_video, default_mime="video/mp4")},
                        "role": "reference_video",
                    }
                )
            if ref_audio:
                content.append(
                    {
                        "type": "audio",
                        "audio_url": {"url": _resolve_media_url(ref_audio, default_mime="audio/mpeg")},
                        "role": "reference_audio",
                    }
                )

        # Merge any extra content entries while enforcing strict mutual exclusion
        extra = dict(self.extra_payload)
        extra_content = extra.pop("content", None)
        if isinstance(extra_content, list):
            content.extend(extra_content)

        validate_content_roles(content)

        model = str(kwargs.get("model", self.video_model))
        if model not in SUPPORTED_MINIMAX_MODELS:
            raise InputError(
                f"unsupported MiniMax model {model!r}; choose from {SUPPORTED_MINIMAX_MODELS}"
            )

        payload: dict[str, Any] = {
            "model": model,
            "content": content,
            "resolution": str(kwargs.get("resolution", self.resolution)),
            "duration": int(kwargs.get("duration", self.duration)),
            "ratio": str(kwargs.get("aspect", self.aspect)),
        }
        prompt_opt = kwargs.get("prompt_optimizer", self.prompt_optimizer)
        if prompt_opt is not None:
            payload["prompt_optimizer"] = bool(prompt_opt)
        payload.update(extra)
        return payload

    def _extract_task_id(self, submit_resp: dict[str, Any]) -> str:
        task_id = submit_resp.get("task_id")
        if not task_id and isinstance(submit_resp.get("task"), dict):
            task_id = submit_resp["task"].get("id") or submit_resp["task"].get("task_id")
        if not task_id:
            raise RuntimeFailure(f"minimax_h3 submit response missing task_id: {submit_resp}")
        return str(task_id)

    def _extract_status_and_url(self, poll_resp: dict[str, Any]) -> tuple[str, str | None, str | None]:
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
        err_msg = None
        if isinstance(task.get("error"), dict):
            err_msg = str(task["error"].get("message") or task["error"])
        elif task.get("error"):
            err_msg = str(task["error"])
        elif task.get("error_message"):
            err_msg = str(task["error_message"])
        return raw_status, url, err_msg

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

        submit_resp = self._request_json("POST", "/v2/video_generation", payload)
        task_id = self._extract_task_id(submit_resp)

        deadline = time.monotonic() + self.timeout_seconds
        polls = 0
        last_status = "submitted"
        while True:
            polls += 1
            poll_resp = self._request_json("GET", f"/v2/query/video_generation/{task_id}")
            status, video_url, err_msg = self._extract_status_and_url(poll_resp)
            last_status = status or last_status

            if status in _SUCCESS_STATUSES:
                if not video_url:
                    raise RuntimeFailure(
                        f"minimax_h3 task {task_id} succeeded but response missing task.content.url: {poll_resp}"
                    )
                self._download_file(video_url, out_file)
                return {
                    "ok": True,
                    "provider": self.name,
                    "model": payload["model"],
                    "task_id": task_id,
                    "status": status,
                    "polls": polls,
                    "video_url": video_url,
                    "path": str(out_file),
                }

            if status in _FAILED_STATUSES:
                raise RuntimeFailure(
                    f"minimax_h3 task {task_id} failed (status={status}): {err_msg or poll_resp}"
                )

            if status and status not in _PENDING_STATUSES:
                raise RuntimeFailure(
                    f"minimax_h3 task {task_id} returned unexpected status={status!r}: {poll_resp}"
                )

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeFailure(
                    f"minimax_h3 task {task_id} timed out after {self.timeout_seconds}s "
                    f"(last_status={last_status}, polls={polls})"
                )
            time.sleep(min(self.poll_interval_seconds, remaining))

    def doctor(self) -> dict[str, Any]:
        has_key = bool(os.environ.get(self.api_key_env, "").strip())
        model_ok = self.video_model in SUPPORTED_MINIMAX_MODELS
        return {
            "ok": has_key and model_ok,
            "provider": self.name,
            "region": self.region,
            "endpoint_url": self.endpoint_url,
            "video_model": self.video_model,
            "supported_models": list(SUPPORTED_MINIMAX_MODELS),
            "reference_mode": self.reference_mode,
            "api_key_env": self.api_key_env,
            "api_key_present": has_key,
        }
