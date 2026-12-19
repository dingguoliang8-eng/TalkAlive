"""muse2api built-in provider: mocked HTTP only (no external network, no paid calls, no real keys)."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from PIL import Image

from avatar_pack.errors import InputError, RuntimeFailure
from avatar_pack.presets import list_presets
from avatar_pack.providers import Muse2ApiProvider, create_provider
from avatar_pack.providers.muse2api import extract_media_filename, resolve_muse2api_endpoint
from avatar_pack.spec import ProjectSpec, load_spec

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "skills" / "avatar-pack" / "examples"
API_KEY = "test-key-not-real-0123456789abcdef"


def _png(path: Path, size: tuple[int, int] = (32, 48), color=(200, 30, 30)) -> Path:
    Image.new("RGB", size, color).save(path, format="PNG")
    return path


def _webp_bytes(size: tuple[int, int] = (36, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (10, 120, 200)).save(buf, format="WEBP", lossless=True)
    return buf.getvalue()


class FakeMuse:
    """Tiny in-process muse2api gateway recorded for assertions."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.pending_polls = 1
        self.final_status = "completed"
        self.receipt_url = "http://evil.invalid/v1/media/gen-1.webp"
        self.error_message = ""
        self.readyz_status = 200
        self.submit_status = 200
        self.polls = 0
        self.media: dict[str, bytes] = {"gen-1.webp": _webp_bytes()}
        self.base_url = ""
        self._loop: asyncio.AbstractEventLoop | None = None
        self._runner: web.AppRunner | None = None
        self._thread: threading.Thread | None = None

    # -- handlers
    def _record(self, request: web.Request, body: Any = None) -> None:
        self.requests.append(
            {
                "method": request.method,
                "path": request.path,
                "authorization": request.headers.get("Authorization"),
                "idempotency_key": request.headers.get("Idempotency-Key"),
                "body": body,
            }
        )

    async def submit(self, request: web.Request) -> web.Response:
        body = await request.json()
        self._record(request, body)
        if self.submit_status == 302:
            return web.Response(status=302, headers={"Location": "http://evil.invalid/steal"})
        if self.submit_status >= 400:
            return web.json_response({"error": {"message": f"nope Bearer {API_KEY}"}}, status=self.submit_status)
        return web.json_response({"id": "task_abc123", "status": "queued"})

    async def poll(self, request: web.Request) -> web.Response:
        self._record(request)
        self.polls += 1
        if self.polls <= self.pending_polls or self.final_status == "processing":
            return web.json_response({"id": "task_abc123", "status": "processing"})
        if self.final_status != "completed":
            return web.json_response(
                {"id": "task_abc123", "status": self.final_status, "error": {"message": self.error_message}}
            )
        return web.json_response(
            {"id": "task_abc123", "status": "completed", "data": [{"url": self.receipt_url}]}
        )

    async def media_file(self, request: web.Request) -> web.Response:
        self._record(request)
        name = request.match_info["name"]
        if name not in self.media:
            return web.Response(status=404, text="missing")
        return web.Response(body=self.media[name], content_type="image/webp")

    async def readyz(self, request: web.Request) -> web.Response:
        self._record(request)
        return web.json_response({"status": "ok", "secret": "do-not-echo"}, status=self.readyz_status)

    async def models(self, request: web.Request) -> web.Response:
        self._record(request)
        return web.json_response({"data": [{"id": "muse-image"}]})

    # -- lifecycle
    def start(self) -> None:
        ready = threading.Event()

        def run() -> None:
            loop = asyncio.new_event_loop()
            self._loop = loop
            asyncio.set_event_loop(loop)
            app = web.Application()
            app.router.add_post("/v1/images/tasks", self.submit)
            app.router.add_get("/v1/images/tasks/{tid}", self.poll)
            app.router.add_get("/v1/media/{name}", self.media_file)
            app.router.add_get("/readyz", self.readyz)
            app.router.add_get("/v1/models", self.models)
            runner = web.AppRunner(app)
            loop.run_until_complete(runner.setup())
            site = web.TCPSite(runner, "127.0.0.1", 0)
            loop.run_until_complete(site.start())
            port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
            self.base_url = f"http://127.0.0.1:{port}"
            self._runner = runner
            ready.set()
            loop.run_forever()
            loop.run_until_complete(runner.cleanup())
            loop.close()

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        assert ready.wait(10)

    def stop(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None:
            self._thread.join(10)

    def calls(self, method: str, prefix: str) -> list[dict[str, Any]]:
        return [r for r in self.requests if r["method"] == method and r["path"].startswith(prefix)]


@pytest.fixture()
def muse(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MUSE2API_API_KEY", API_KEY)
    monkeypatch.delenv("MUSE2API_BASE_URL", raising=False)
    monkeypatch.delenv("MUSE2API_ALLOW_LOCAL", raising=False)
    server = FakeMuse()
    server.start()
    try:
        yield server
    finally:
        server.stop()


def _provider(server: FakeMuse, **kwargs: Any) -> Muse2ApiProvider:
    kwargs.setdefault("allow_local", True)
    kwargs.setdefault("poll_interval_seconds", 0.01)
    kwargs.setdefault("timeout_seconds", 20)
    return Muse2ApiProvider(base_url=server.base_url, **kwargs)


def test_text_to_image_polls_downloads_and_converts_webp_to_png(muse: FakeMuse, tmp_path: Path):
    out = tmp_path / "anchor.png"
    result = _provider(muse).generate_image("a presenter, 9:16", [], out)

    assert result["ok"] is True and result["task_id"] == "task_abc123" and result["media"] == "gen-1.webp"
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"  # WebP receipt stored as real PNG
    assert (result["width"], result["height"]) == (36, 64)

    submit = muse.calls("POST", "/v1/images/tasks")[0]
    assert submit["authorization"] == f"Bearer {API_KEY}"
    assert submit["body"] == {"model": "muse-image", "prompt": "a presenter, 9:16", "response_format": "url"}
    polls = muse.calls("GET", "/v1/images/tasks/task_abc123")
    assert len(polls) == 2 and result["polls"] == 2
    media = muse.calls("GET", "/v1/media/")
    # Only the file name from the receipt is used; Bearer goes to the configured gateway.
    assert [m["path"] for m in media] == ["/v1/media/gen-1.webp"]
    assert media[0]["authorization"] == f"Bearer {API_KEY}"


def test_reference_image_edit_sends_data_uri_images(muse: FakeMuse, tmp_path: Path):
    ref1 = _png(tmp_path / "ref1.png", color=(255, 0, 0))
    ref2 = _png(tmp_path / "ref2.png", color=(0, 255, 0))
    out = tmp_path / "edited.png"
    _provider(muse).generate_image("keep face, change suit", [ref1, ref2], out)

    images = muse.calls("POST", "/v1/images/tasks")[0]["body"]["images"]
    assert len(images) == 2
    for item, color in zip(images, [(255, 0, 0), (0, 255, 0)]):
        assert item["url"].startswith("data:image/png;base64,")
        decoded = Image.open(io.BytesIO(base64.b64decode(item["url"].split(",", 1)[1])))
        assert decoded.convert("RGB").getpixel((1, 1)) == color


def test_too_many_reference_images_rejected_before_network(muse: FakeMuse, tmp_path: Path):
    refs = [_png(tmp_path / f"r{i}.png") for i in range(5)]
    with pytest.raises(InputError, match="at most 4"):
        _provider(muse).generate_image("x", refs, tmp_path / "o.png")
    assert muse.requests == []


def test_each_generation_uses_a_fresh_idempotency_key(muse: FakeMuse, tmp_path: Path):
    provider = _provider(muse)
    provider.generate_image("one", [], tmp_path / "a.png")
    muse.polls = 0
    provider.generate_image("two", [], tmp_path / "b.png")
    keys = [r["idempotency_key"] for r in muse.calls("POST", "/v1/images/tasks")]
    assert len(keys) == 2 and all(k and len(k) >= 16 for k in keys) and keys[0] != keys[1]


def test_output_format_follows_target_suffix(muse: FakeMuse, tmp_path: Path):
    out = tmp_path / "anchor.jpg"
    _provider(muse).generate_image("x", [], out)
    assert out.read_bytes()[:3] == b"\xff\xd8\xff"


@pytest.mark.parametrize(
    "receipt",
    [
        "http://h/v1/media/../../etc/passwd",
        "http://h/v1/media/%2e%2e%2fsecret.png",
        "http://h/v1/media/a/b.png",
        "http://h/v1/media/..",
        "http://h/v1/other/gen.png",
        "/v1/media/",
        "",
    ],
)
def test_media_filename_rejects_traversal(receipt: str):
    with pytest.raises(RuntimeFailure, match="/v1/media/<filename>"):
        extract_media_filename(receipt)


def test_media_filename_accepts_plain_names_only_keeps_filename():
    assert extract_media_filename("http://other-host:9/v1/media/gen-1.webp") == "gen-1.webp"
    assert extract_media_filename("/v1/media/abc_DEF.9.png?sig=1") == "abc_DEF.9.png"


def test_receipt_with_traversal_never_downloads(muse: FakeMuse, tmp_path: Path):
    muse.receipt_url = "http://evil.invalid/v1/media/../../etc/passwd"
    with pytest.raises(RuntimeFailure, match="valid /v1/media/<filename>"):
        _provider(muse).generate_image("x", [], tmp_path / "o.png")
    assert muse.calls("GET", "/v1/media/") == []
    assert not (tmp_path / "o.png").exists()


def test_failed_task_reports_status_and_redacts_secrets(muse: FakeMuse, tmp_path: Path):
    muse.final_status = "failed"
    muse.error_message = f"quota exhausted Bearer {API_KEY}"
    with pytest.raises(RuntimeFailure) as exc:
        _provider(muse).generate_image("x", [], tmp_path / "o.png")
    assert "failed (status=failed)" in str(exc.value) and "task_abc123" in str(exc.value)
    assert API_KEY not in str(exc.value)


def test_submit_http_error_is_sanitized(muse: FakeMuse, tmp_path: Path):
    muse.submit_status = 401
    with pytest.raises(RuntimeFailure) as exc:
        _provider(muse).generate_image("x", [], tmp_path / "o.png")
    assert "HTTP 401" in str(exc.value) and API_KEY not in str(exc.value)
    assert len(muse.calls("POST", "/v1/images/tasks")) == 1  # paid POST is never auto-retried


def test_redirects_are_not_followed(muse: FakeMuse, tmp_path: Path):
    muse.submit_status = 302
    with pytest.raises(RuntimeFailure, match="HTTP 302"):
        _provider(muse).generate_image("x", [], tmp_path / "o.png")


def test_poll_timeout_is_reported_with_task_id(muse: FakeMuse, tmp_path: Path):
    muse.final_status = "processing"
    with pytest.raises(RuntimeFailure, match=r"timed out after 1s.*task_id=task_abc123"):
        _provider(muse, timeout_seconds=1, poll_interval_seconds=0.05).generate_image("x", [], tmp_path / "o.png")


def test_doctor_probes_readyz_without_leaking_secrets(muse: FakeMuse):
    report = _provider(muse).doctor()
    assert report["ok"] is True and report["image_ready"] is True
    assert report["video_ready"] is False and report["video_supported"] is False
    assert report["probe"] == "/readyz" and report["status"] == 200
    dumped = json.dumps(report)
    assert API_KEY not in dumped and "do-not-echo" not in dumped
    assert muse.calls("GET", "/readyz")[0]["authorization"] == f"Bearer {API_KEY}"


def test_doctor_falls_back_to_models_probe(muse: FakeMuse):
    muse.readyz_status = 404
    report = _provider(muse).doctor()
    assert report["ok"] is True and report["probe"] == "/v1/models"


def test_doctor_reports_missing_key_without_network(muse: FakeMuse, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("MUSE2API_API_KEY")
    report = _provider(muse).doctor()
    assert report["ok"] is False and report["api_key_present"] is False and "MUSE2API_API_KEY" in report["error"]
    assert muse.requests == []


def test_doctor_reports_unreachable_gateway(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MUSE2API_API_KEY", API_KEY)
    report = Muse2ApiProvider(base_url="http://127.0.0.1:9", allow_local=True, timeout_seconds=5).doctor()
    assert report["ok"] is False and report.get("reachable") is False


def test_video_generation_is_explicitly_unsupported(muse: FakeMuse, tmp_path: Path):
    start = _png(tmp_path / "s.png")
    with pytest.raises(InputError, match="muse-video"):
        _provider(muse).generate_video("p", start, None, tmp_path / "o.mp4")
    assert muse.requests == []


def test_loopback_requires_explicit_opt_in(muse: FakeMuse, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    blocked = Muse2ApiProvider(base_url=muse.base_url, poll_interval_seconds=0.01)
    with pytest.raises(InputError, match="allow_local"):
        blocked.generate_image("x", [], tmp_path / "o.png")
    assert muse.requests == []
    assert blocked.doctor()["ok"] is False

    monkeypatch.setenv("MUSE2API_ALLOW_LOCAL", "1")
    allowed = Muse2ApiProvider(base_url=muse.base_url, poll_interval_seconds=0.01)
    assert allowed.allow_local is True
    allowed.generate_image("x", [], tmp_path / "o.png")
    assert (tmp_path / "o.png").is_file()


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:18610",
        "https://127.0.0.1",
        "https://localhost",
        "https://10.0.0.5",
        "https://192.168.1.2:8443",
        "https://[::1]",
        "http://example.com",
    ],
)
def test_local_or_plain_http_gateways_need_opt_in(url: str):
    with pytest.raises(InputError, match="allow_local"):
        resolve_muse2api_endpoint(url)
    assert resolve_muse2api_endpoint(url, allow_local=True).local is True


@pytest.mark.parametrize(
    "url", ["", "ftp://example.com", "https://user:pw@example.com", "https://example.com/?k=1", "https://exa mple.com"]
)
def test_invalid_gateway_urls_rejected_even_with_opt_in(url: str):
    with pytest.raises(InputError):
        resolve_muse2api_endpoint(url, allow_local=True)


def test_public_https_gateway_is_accepted_and_prefix_preserved():
    ep = resolve_muse2api_endpoint("https://muse.example.com/v1/proxy/native/muse2api/")
    assert ep.local is False and ep.base == "https://muse.example.com/v1/proxy/native/muse2api"


def test_base_url_falls_back_to_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MUSE2API_BASE_URL", "http://127.0.0.1:18610")
    provider = Muse2ApiProvider(allow_local=True)
    assert provider.base_url == "http://127.0.0.1:18610"
    assert provider.doctor()["base_url"] == "http://127.0.0.1:18610"


def test_registry_spec_and_sanitized_example(muse: FakeMuse, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    spec = load_spec(EXAMPLES_DIR / "project.muse2api.yaml")
    cfg = spec.effective_image_provider_config
    assert cfg.kind == "muse2api" and cfg.image_model == "muse-image" and cfg.api_key_env == "MUSE2API_API_KEY"
    assert spec.video_provider is not None and spec.video_provider.kind != "muse2api"
    text = (EXAMPLES_DIR / "project.muse2api.yaml").read_text(encoding="utf-8")
    assert "/Users/" not in text and "sk-" not in text

    provider = create_provider(spec, config_override=cfg)
    assert isinstance(provider, Muse2ApiProvider) and provider.name == "muse2api"

    local_spec = ProjectSpec(
        provider={"kind": "muse2api", "base_url": muse.base_url, "allow_local": True, "poll_interval_seconds": 0.01}
    )
    made = create_provider(local_spec)
    assert isinstance(made, Muse2ApiProvider) and made.allow_local is True
    made.generate_image("x", [], tmp_path / "from_registry.png")
    assert (tmp_path / "from_registry.png").is_file()


def test_preset_registry_lists_muse2api():
    by_id = {item["id"]: item for item in list_presets()}
    assert by_id["muse2api"]["provider_kind"] == "muse2api"
    assert by_id["muse2api"]["video_model"] is None and by_id["muse2api"]["image_model"] == "muse-image"
