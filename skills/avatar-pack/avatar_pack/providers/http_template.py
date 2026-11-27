from __future__ import annotations

import base64
import json
import os
import urllib.request
from pathlib import Path
from typing import Any

from ..errors import InputError, RuntimeFailure


class HttpTemplateProvider:
    """Generic HTTP JSON VideoGenProvider template for community I2I/I2V APIs.

    Adapt `endpoint_url`, `image_path`, `video_path`, `headers`, and `extra_payload`
    to integrate services such as Kling, Veo, Wan, Runway, or self-hosted ComfyUI/API
    gateways without modifying the core avatar-pack pipeline.

    Expected JSON response keys (any of the following):
      - `output_url` / `url` / `video_url` / `image_url` (downloaded to `out_file`)
      - `b64_json` / `content_base64` (base64-decoded directly to `out_file`)
      - `local_path` / `path` (copied from local filesystem)
    """

    name = "http_template"

    def __init__(
        self,
        *,
        endpoint_url: str,
        api_key_env: str = "AVATAR_PACK_API_KEY",
        image_path: str = "/v1/images/generations",
        video_path: str = "/v1/videos/generations",
        image_model: str = "default-image",
        video_model: str = "default-video",
        aspect: str = "9:16",
        duration: int = 4,
        headers: dict[str, str] | None = None,
        extra_payload: dict[str, Any] | None = None,
        timeout_seconds: int = 300,
    ) -> None:
        self.endpoint_url = endpoint_url.rstrip("/")
        self.api_key_env = api_key_env
        self.image_path = image_path
        self.video_path = video_path
        self.image_model = image_model
        self.video_model = video_model
        self.aspect = aspect
        self.duration = duration
        self.headers = dict(headers or {})
        self.extra_payload = dict(extra_payload or {})
        self.timeout_seconds = timeout_seconds

    def _build_headers(self) -> dict[str, str]:
        req_headers = {"Content-Type": "application/json", **self.headers}
        token = os.environ.get(self.api_key_env, "").strip()
        if token and "Authorization" not in req_headers:
            req_headers["Authorization"] = f"Bearer {token}"
        return req_headers

    def _encode_file(self, path: Path) -> str:
        return base64.b64encode(path.read_bytes()).decode("ascii")

    def _post_json(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.endpoint_url:
            raise InputError(
                "http_template provider requires provider.endpoint_url to be configured"
            )
        url = f"{self.endpoint_url}/{path.lstrip('/')}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=self._build_headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8")
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    raise RuntimeFailure(f"http_template expected JSON object from {url}")
                return parsed
        except Exception as exc:
            raise RuntimeFailure(f"http_template POST {url} failed: {exc}") from exc

    def _materialize_response(self, response: dict[str, Any], out_file: Path) -> Path:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        for key in ("b64_json", "content_base64"):
            if response.get(key):
                out_file.write_bytes(base64.b64decode(str(response[key])))
                return out_file
        for key in ("output_url", "video_url", "image_url", "url"):
            if response.get(key):
                with urllib.request.urlopen(str(response[key]), timeout=self.timeout_seconds) as r:
                    out_file.write_bytes(r.read())
                return out_file
        for key in ("local_path", "path"):
            if response.get(key) and Path(str(response[key])).is_file():
                out_file.write_bytes(Path(str(response[key])).read_bytes())
                return out_file
        raise RuntimeFailure(
            "http_template response did not contain output_url, b64_json, or local_path"
        )

    def generate_image(
        self,
        prompt: str,
        refs: list[Path],
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        out_file = Path(out_file)
        payload: dict[str, Any] = {
            "model": kwargs.get("model", self.image_model),
            "prompt": prompt,
            "aspect_ratio": kwargs.get("aspect", self.aspect),
            "references_b64": [self._encode_file(Path(r)) for r in refs if Path(r).is_file()],
            **self.extra_payload,
        }
        response = self._post_json(self.image_path, payload)
        self._materialize_response(response, out_file)
        return {"ok": True, "provider": self.name, "path": str(out_file), "response": response}

    def generate_video(
        self,
        prompt: str,
        start_img: Path,
        end_img: Path | None,
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        out_file = Path(out_file)
        payload: dict[str, Any] = {
            "model": kwargs.get("model", self.video_model),
            "prompt": prompt,
            "duration_seconds": kwargs.get("duration", self.duration),
            "aspect_ratio": kwargs.get("aspect", self.aspect),
            "start_image_b64": self._encode_file(Path(start_img)),
            "end_image_b64": self._encode_file(Path(end_img)) if end_img else None,
            **self.extra_payload,
        }
        response = self._post_json(self.video_path, payload)
        self._materialize_response(response, out_file)
        return {"ok": True, "provider": self.name, "path": str(out_file), "response": response}

    def doctor(self) -> dict[str, Any]:
        configured = bool(self.endpoint_url)
        has_key = bool(os.environ.get(self.api_key_env, "").strip())
        return {
            "ok": configured,
            "provider": self.name,
            "endpoint_url": self.endpoint_url or None,
            "api_key_env": self.api_key_env,
            "api_key_present": has_key,
        }
