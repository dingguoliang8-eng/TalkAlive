"""Regression tests for pre-release red-team P0 + P1 fixes (?v=37)."""

from __future__ import annotations

import asyncio
import tomllib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from runtime.admin.bake_scheduler import run_bake_job_monitor
from runtime.config import load_config
from runtime.contracts import AudioChunk, LLMEvent, PCMFormat
from runtime.providers.llm.anthropic_messages import AnthropicMessagesLLM
from runtime.providers.llm.base import BaseLLMProvider
from runtime.providers.llm.dify import DifyLLMProvider
from runtime.providers.tts.base import BaseTTSProvider
from runtime.server import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_isolated_cfg(tmp_path: Path, *, admin_token: str = "", host: str = "127.0.0.1"):
    cfg = load_config()
    cfg.server.host = host
    cfg.admin.admin_token = admin_token
    cfg.admin.db_path = str(tmp_path / "studio.db")
    cfg.lipsync.backend = "mock"
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    return cfg


def test_p0_1_pillow_in_core_dependencies_and_ci_core_smoke() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = [str(d).lower() for d in pyproject["project"]["dependencies"]]
    assert any(d.startswith("pillow") for d in deps), f"pillow must be in core dependencies: {deps}"

    ci_wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    py_steps = "\n".join(str(s.get("run", "")) for s in ci_wf["jobs"]["test-python"]["steps"])
    assert "import PIL, runtime.server" in py_steps


def test_p0_3_non_openai_llm_is_configured_status_ws_and_claude_tool_calls(tmp_path: Path) -> None:
    # 1. BaseLLMProvider defaults is_configured=True; Claude & Dify inspect api_key
    class _DummyCustomLLM(BaseLLMProvider):
        provider_id = "dummy_custom"

        async def stream(self, messages, tools=None, deadline=None, *, request_id=None):
            yield LLMEvent(kind="delta", text="ok")
            yield LLMEvent(kind="completed")

    assert _DummyCustomLLM().is_configured is True
    assert AnthropicMessagesLLM(api_key="").is_configured is False
    assert AnthropicMessagesLLM(api_key="sk-ant-test").is_configured is True
    assert DifyLLMProvider(api_key="").is_configured is False
    assert DifyLLMProvider(api_key="app-test").is_configured is True

    # 2. Claude _convert_messages preserves BOTH text and tool_use when assistant returns both
    _sys, converted = AnthropicMessagesLLM._convert_messages(
        [
            {"role": "system", "content": "be helpful"},
            {"role": "user", "content": "what time is it"},
            {
                "role": "assistant",
                "content": "Let me check.",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "get_current_time", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "12:00"},
        ]
    )
    assert converted[1]["role"] == "assistant"
    assert isinstance(converted[1]["content"], list)
    block_types = [b["type"] for b in converted[1]["content"]]
    assert block_types == ["text", "tool_use"]
    assert converted[1]["content"][1]["id"] == "call_1"

    # 3. Default Claude config reflects has_llm_key=True on /api/v1/status and does not crash WS with AttributeError
    cfg = _make_isolated_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        st0 = client.get("/api/v1/status").json()
        assert st0["has_llm_key"] is False

        create_mc = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "llm",
                "provider_id": "anthropic_messages",
                "name": "Claude Test",
                "params": {"base_url": "https://api.anthropic.com", "model": "claude-sonnet-4-5"},
                "api_key": "sk-ant-demo-key",
                "is_default": True,
                "is_enabled": True,
            },
        )
        assert create_mc.status_code == 201, create_mc.text
        st1 = client.get("/api/v1/status").json()
        assert st1["has_llm_key"] is True
        assert st1["llm"]["provider"] == "anthropic_messages"

        # Switching to unconfigured Dify returns clean NO_LLM_KEY instead of AttributeError crash
        create_dify = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "llm",
                "provider_id": "dify",
                "name": "Dify Unconfigured",
                "params": {"base_url": "https://api.dify.ai/v1", "mode": "chat-messages"},
                "api_key": "",
                "is_default": True,
                "is_enabled": True,
            },
        )
        assert create_dify.status_code == 201, create_dify.text
        st2 = client.get("/api/v1/status").json()
        assert st2["has_llm_key"] is False

        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            ws.send_json({"type": "chat", "text": "hello", "lang": "zh"})
            ev = ws.receive_json()
            assert ev["kind"] == "error"
            assert ev["metadata"]["code"] == "NO_LLM_KEY"
            assert "/admin#models" in ev["text"]
            assert "右上角" not in ev["text"]


def test_p0_5_compose_uses_dockerfile_build_and_pairs_worker_token() -> None:
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    active_lines = "\n".join(l for l in dockerfile.splitlines() if not l.lstrip().startswith("#"))
    assert "TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1" not in active_lines
    assert "ffmpeg" in dockerfile

    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    mock_svc = compose["services"]["talkalive-mock"]
    gpu_svc = compose["services"]["talkalive-gpu"]
    worker_svc = compose["services"]["livetalking-worker"]
    assert mock_svc.get("build") == "."
    assert gpu_svc.get("build") == "."
    assert "image" not in mock_svc
    assert "image" not in gpu_svc
    assert "WORKER_TOKEN" in worker_svc["environment"]
    assert "TALKALIVE_WORKER_TOKEN" in gpu_svc["environment"]


def test_p1_1_ws_reconnect_epoch_prevents_old_socket_killing_new_socket_and_preserves_role(tmp_path: Path) -> None:
    cfg = _make_isolated_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        default_role = state.store.get_default_role()
        assert default_role is not None
        role_id = default_role["id"]

        # Reconnect against a reaped/unknown session_id with ?role_id= restores role_id
        with client.websocket_connect(f"/ws/chat/reaped-session-1?role_id={role_id}") as ws1:
            rec = state.sessions["reaped-session-1"]
            assert rec.role_id == role_id
            assert rec.ws_connected is True
            epoch1 = rec.ws_epoch

            # Open replacement WS2 BEFORE WS1 closes (simulating reconnect race)
            with client.websocket_connect(f"/ws/chat/reaped-session-1?role_id={role_id}") as ws2:
                assert rec.ws_epoch == epoch1 + 1
                ws1.close()
                # Verify WS2 stays healthy and rec.ws_connected remains True
                ws2.send_json({"type": "ping", "ts": 123})
                pong = ws2.receive_json()
                assert pong["kind"] == "pong"
                assert rec.ws_connected is True
                assert rec.ws_disconnected_at is None


def test_p1_3_tts_preview_respects_role_id_and_falls_back_pcm_only_provider(tmp_path: Path) -> None:
    cfg = _make_isolated_cfg(tmp_path)
    app = create_app(cfg)

    class _PcmOnlyTTS(BaseTTSProvider):
        provider_id = "pcm_only_test"

        async def synthesize(self, text: str, voice: str = "") -> AsyncIterator[AudioChunk]:
            # 100ms of non-empty silence PCM16LE @ 16kHz mono
            yield AudioChunk(
                data=b"\x01\x00" * 1600,
                format=PCMFormat(sample_rate=16000, channels=1, sample_width=2),
                seq=0,
                final=True,
            )

    with TestClient(app) as client:
        state = app.state.runtime
        state.registries.tts.register("pcm_only_test", lambda: _PcmOnlyTTS(), provider_cls=_PcmOnlyTTS)
        mc = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "tts",
                "provider_id": "pcm_only_test",
                "name": "PCM Only Cloud TTS",
                "params": {},
                "is_default": True,
                "is_enabled": True,
            },
        )
        assert mc.status_code == 201, mc.text
        mc_body = mc.json()
        mc_obj = mc_body.get("model_config") or mc_body.get("config") or mc_body
        mc_id = mc_obj["id"]

        role = state.store.get_default_role()
        assert role is not None
        put_r = client.put(
            f"/api/v1/admin/roles/{role['id']}",
            json={"tts_config_id": mc_id},
        )
        assert put_r.status_code == 200, put_r.text

        resp = client.post("/api/v1/tts/preview", json={"text": "你好测试", "role_id": role["id"]})
        assert resp.status_code == 200
        assert resp.headers.get("X-TalkAlive-TTS-Provider") == "pcm_only_test"
        assert resp.headers.get("content-type", "").startswith(("audio/mpeg", "audio/wav"))
        assert len(resp.content) > 64


def test_p1_4_public_backgrounds_endpoint_works_under_admin_token_auth(tmp_path: Path) -> None:
    cfg = _make_isolated_cfg(tmp_path, admin_token="super-secret-token-123")
    app = create_app(cfg)
    with TestClient(app) as client:
        # Admin endpoint requires token
        admin_resp = client.get("/api/v1/admin/backgrounds")
        assert admin_resp.status_code == 401

        # Public read-only gallery endpoint succeeds with 200 for stage switcher
        pub_resp = client.get("/api/v1/backgrounds")
        assert pub_resp.status_code == 200
        assert isinstance(pub_resp.json().get("backgrounds"), list)


def test_p1_5_bake_recovers_queued_jobs_and_exits_on_worker_404(tmp_path: Path) -> None:
    cfg = _make_isolated_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        av = state.store.list_avatars()[0]
        job = state.store.create_bake_job(av["id"], status="queued")
        assert job["status"] == "queued"

        recovered = state.store.recover_stale_bake_jobs()
        assert recovered == 1
        fresh = state.store.get_bake_job(job["id"])
        assert fresh is not None
        assert fresh["status"] == "failed"
        assert fresh["error_code"] == "WORKER_RESTARTED"

        # Worker HTTP 404 during poll terminates monitor immediately with WORKER_JOB_NOT_FOUND
        job2 = state.store.create_bake_job(av["id"], status="queued")

        def _handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == "/api/bake":
                return httpx.Response(200, json={"code": 0, "data": {"job_id": "wjob_404", "status": "baking"}})
            if request.method == "GET" and request.url.path == "/api/bake/wjob_404":
                return httpx.Response(404, json={"code": 404, "msg": "not found"})
            return httpx.Response(500)

        transport = httpx.MockTransport(_handler)
        asyncio.run(
            run_bake_job_monitor(
                state=state,
                job_id=job2["id"],
                avatar=av,
                states_payload=[],
                worker_url="http://127.0.0.1:8010",
                poll_interval_s=0.01,
                transport=transport,
            )
        )
        done2 = state.store.get_bake_job(job2["id"])
        assert done2 is not None
        assert done2["status"] == "failed"
        assert done2["error_code"] == "WORKER_JOB_NOT_FOUND"


def test_p1_6_build_pipeline_and_interrupt_do_not_leak_model_refcounts(tmp_path: Path) -> None:
    cfg = _make_isolated_cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        state = app.state.runtime
        mc = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "llm",
                "provider_id": "anthropic_messages",
                "name": "Claude Refcount Test",
                "params": {"base_url": "https://api.anthropic.com", "model": "claude-sonnet-4-5"},
                "api_key": "sk-ant-ref-test",
                "is_default": True,
                "is_enabled": True,
            },
        )
        assert mc.status_code == 201

        _ = state.build_pipeline()
        assert sum(state._model_refcounts.values()) == 0

        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        ir = client.post(f"/api/v1/session/{sid}/interrupt")
        assert ir.status_code == 200
        assert sum(state._model_refcounts.values()) == 0

        with client.websocket_connect(f"/ws/chat/{sid}") as ws:
            ws.send_json({"type": "interrupt"})
            ev = ws.receive_json()
            assert ev["kind"] == "interrupted"
        assert sum(state._model_refcounts.values()) == 0


def test_p1_7_load_config_auto_loads_talkalive_local_yaml(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import runtime.config as cfg_mod

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "talkalive.example.yaml").write_text("server:\n  port: 8000\n", encoding="utf-8")
    (cfg_dir / "talkalive.local.yaml").write_text("server:\n  port: 9123\n", encoding="utf-8")

    monkeypatch.setattr(cfg_mod, "repo_root", lambda: tmp_path)
    monkeypatch.delenv("TALKALIVE_CONFIG", raising=False)
    monkeypatch.delenv("TALKALIVE_START_MODE", raising=False)
    monkeypatch.delenv("TALKALIVE_PORT", raising=False)

    loaded = cfg_mod.load_config()
    assert loaded.server.port == 9123

    # Explicit TALKALIVE_START_MODE overrides auto local file
    monkeypatch.setenv("TALKALIVE_START_MODE", "cpu")
    loaded_cpu = cfg_mod.load_config()
    assert loaded_cpu.server.port == 8000


def _dockerignore_is_ignored(rel_path: str, rules: list[str]) -> bool:
    """Evaluate .dockerignore rules (last-match-wins with ! negation and ** support)."""
    import fnmatch

    norm = rel_path.strip("/").replace("\\", "/")
    parts = norm.split("/")
    ignored = False

    def _match_pattern(path_str: str, pat: str) -> bool:
        pat_clean = pat.strip("/")
        if not pat_clean:
            return False
        if pat_clean.endswith("/**"):
            prefix = pat_clean[:-3]
            return path_str == prefix or path_str.startswith(prefix + "/")
        if "/" not in pat_clean:
            if fnmatch.fnmatch(path_str, pat_clean):
                return True
            return any(fnmatch.fnmatch(seg, pat_clean) for seg in path_str.split("/"))
        return fnmatch.fnmatch(path_str, pat_clean)

    for raw in rules:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        neg = line.startswith("!")
        pat = line[1:].strip() if neg else line
        # Match against the path itself or any ancestor directory
        matched = _match_pattern(norm, pat)
        if not matched:
            for idx in range(1, len(parts)):
                ancestor = "/".join(parts[:idx])
                if _match_pattern(ancestor, pat):
                    matched = True
                    break
        if matched:
            ignored = not neg
    return ignored


def test_p0_dockerignore_dockerfile_whitelist_worker_ignore_and_wheel_metadata() -> None:
    dockerignore_lines = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    dockerfile_text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")

    # 1. Dockerfile must never use bare `COPY config ./config` and must use runtime.server CLI guard
    active_df_lines = [
        l.strip() for l in dockerfile_text.splitlines() if l.strip() and not l.lstrip().startswith("#")
    ]
    assert not any(
        l.startswith("COPY ") and " config " in f" {l} " for l in active_df_lines
    ), "Dockerfile must not use bare `COPY config ./config`"
    for required_cfg in (
        "config/emotions.default.json",
        "config/talkalive.example.yaml",
        "config/talkalive.gpu.yaml",
    ):
        assert required_cfg in dockerfile_text, f"Missing allowlisted config in Dockerfile: {required_cfg}"
    assert 'CMD ["python", "-m", "runtime.server", "--host", "0.0.0.0", "--port", "8000"]' in dockerfile_text

    # 2. Every COPY source path in Dockerfile (and files inside copied dirs) must NOT be excluded by .dockerignore
    copy_sources: list[str] = []
    for line in active_df_lines:
        if not line.startswith("COPY "):
            continue
        tokens = [tok for tok in line.split()[1:] if not tok.startswith("--")]
        copy_sources.extend(tokens[:-1])
    assert "examples/knowledge" in copy_sources
    for src in copy_sources:
        assert not _dockerignore_is_ignored(src, dockerignore_lines), f".dockerignore blocks Dockerfile COPY source: {src}"
        src_path = REPO_ROOT / src
        assert src_path.exists(), f"Dockerfile COPY source missing on disk: {src}"
        if src_path.is_dir():
            for child in src_path.rglob("*"):
                if not child.is_file():
                    continue
                if any(p in {"__pycache__", ".DS_Store"} for p in child.parts) or child.suffix in {".pyc", ".pyo"}:
                    continue
                rel = child.relative_to(REPO_ROOT).as_posix()
                assert not _dockerignore_is_ignored(rel, dockerignore_lines), (
                    f".dockerignore blocks file {rel} required by Dockerfile COPY {src}"
                )

    # 3. Sensitive local config / secret / build artifacts MUST be excluded by .dockerignore
    for secret_path in (
        "config/talkalive.local.yaml",
        ".env",
        ".env.local",
        ".DS_Store",
        "build",
        "dist",
        "talkalive.egg-info",
        "uv.lock",
        "examples/other_example.py",
    ):
        assert _dockerignore_is_ignored(secret_path, dockerignore_lines), (
            f".dockerignore must exclude {secret_path}"
        )

    # 4. Worker .dockerignore & root .gitignore hygiene
    worker_ignore = (REPO_ROOT / "backends" / "livetalking" / ".dockerignore").read_text(encoding="utf-8").splitlines()
    for blocked in ("data/avatars/demo/x.pkl", "models/unet.pth", "foo.onnx", "bar.safetensors", ".DS_Store"):
        assert _dockerignore_is_ignored(blocked, worker_ignore), f"Worker .dockerignore must exclude {blocked}"
    gitignore_lines = [l.strip() for l in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()]
    assert "backends/livetalking/data/" in gitignore_lines

    # 5. pyproject.toml packages runtime prompts & SQL migrations into wheel
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pkg_data = pyproject.get("tool", {}).get("setuptools", {}).get("package-data", {})
    assert "prompts/*.tmpl" in pkg_data.get("runtime", [])
    assert "db/migrations/*.sql" in pkg_data.get("runtime", []) or "migrations/*.sql" in pkg_data.get("runtime.db", [])

    # 6. CI smoke runs isolated `python -I` from /tmp and isolates pytest TALKALIVE_DB_PATH
    ci_wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    py_jobs = ci_wf["jobs"]["test-python"]["steps"]
    smoke_step = next(s for s in py_jobs if "Smoke test core package" in s.get("name", ""))
    assert "python -I" in smoke_step["run"]
    assert "StudioStore" in smoke_step["run"]
    assert "default_prompt_template_path" in smoke_step["run"]
    pytest_step = next(s for s in py_jobs if "Run pytest suite" in s.get("name", ""))
    assert "TALKALIVE_DB_PATH" in (pytest_step.get("env") or {}) or "TALKALIVE_DB_PATH" in pytest_step.get("run", "")
