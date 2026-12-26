# Contributing to TalkAlive

Thank you for your interest in contributing to **TalkAlive**! We welcome bug fixes, new provider plugins, Studio UX improvements, `avatar-pack` enhancements, benchmarks, and documentation updates.

TalkAlive's source code is licensed under the **Apache License, Version 2.0**. By submitting a pull request, you agree that your contributions will be licensed under Apache-2.0.

---

## 1. Repository Architecture

TalkAlive keeps its runtime, control plane, frontend, GPU worker, and avatar toolchain cleanly separated:

| Layer / Path | Responsibility | Key Rules |
| :--- | :--- | :--- |
| `runtime/` | FastAPI HTTP + WebSocket gateway (`server.py`, `ws_handler.py`, `session_service.py`), config loader (`config.py`), typed contracts (`contracts.py`), Scheme A `[emo:*]` parser (`emotions.py`), streaming FSM & barge-in (`pipeline.py`), explicit-allowlist registries (`registry.py`), GPU auto-detect (`gpu_detect.py`) | Keep core imports free of `[dev]`-only packages (`pip install .` must import `PIL` & `runtime.server:create_app`). |
| `runtime/providers/` | Two-tier ABC hierarchy (`base.py`), declarative factory & RAM-only `InMemorySecretStore` (`factory.py`), explicit registration (`bootstrap.py`), offline contract validator (`check.py`), and 6 slot packages (`asr/`, `llm/`, `tts/`, `lipsync/`, `knowledge/`, `tools/`) | Explicit allowlist only; zero dynamic `importlib` scanning of user paths; `secret=True` on all credentials. |
| `runtime/db/` | Single-file SQLite store (`store.py`), domain repos (`repos/`), SHA-256-verified migration runner (`migrations_runner.py`), and append-only SQL migrations (`migrations/0001_*.sql`–`0005_*.sql`) | Never edit released migration files; append a new numbered `.sql` file for schema changes. |
| `runtime/admin/` | TalkAlive Studio API (`routes.py`, `routers/`, `model_configs_routes.py`), loopback/token auth (`security.py`), avatar zip import (`avatar_import.py`), async bake dispatcher (`bake_scheduler.py`), and background manager (`backgrounds.py`) | Loopback (`127.0.0.1`) opens without login; non-loopback fails closed without `TALKALIVE_ADMIN_TOKEN`. |
| `web/` | Zero-build native ES Module frontend: public stage (`index.html`, `stage-app.js`, `stage-keepalive.js`, `emotion-controller.js`, `webrtc-client.js`, `chroma-key.js`) and TalkAlive Studio (`web/admin/`, `web/admin/views/`) | Keep zero-build ES Modules (no webpack/Vite build step); bump `?v=` atomically on asset edits. |
| `backends/livetalking/` | GPU LipSync WebRTC + PCM v1 worker derived from `lipku/LiveTalking` (Apache-2.0), plus offline baker (`tools/bake_avatar.py`) and HTTP bake routes (`server/bake_routes.py`) | Preserve upstream Apache-2.0 headers and `NOTICE`; keep `quicktalk` gated by `ENABLE_QUICKTALK=1`. |
| `skills/avatar-pack/` | Standalone installable 9-state avatar pack generator, BT.709 `seamlock`, QA verifier, `export-talkalive` bundler, and AI Agent Skill (`SKILL.md`) | Preserve explicit BT.709 color tagging, closed-lip gates, and `manifest.json` SHA-256 checks. |
| `config/`, `scripts/`, `docs/`, `tests/` | Sample YAML configs (`talkalive.example.yaml`, `talkalive.gpu.yaml`), quickstart & weight download scripts, bilingual docs, Live Demo catalog, and Python/Node.js test suites | Never commit `config/talkalive.local.yaml`, `data/talkalive.db`, or real keys. |

---

## 2. Local Development Setup & Test Commands

### Environment Setup (Python 3.11+ & Node.js 22+)

```bash
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e ".[dev]" -e "./skills/avatar-pack"

# Optional: install sherpa-onnx extra if developing/testing kokoro_local CPU TTS
# uv pip install -e ".[dev,kokoro]" -e "./skills/avatar-pack"
```

### Standard Verification Commands

Run these checks locally before opening a PR (all are enforced in `.github/workflows/ci.yml`):

```bash
# 1. Offline provider contract check across all 6 slots (zero network)
PYTHONPATH=. python3 -m runtime.providers.check --all

# 2. Fast Python regression suite (skips heavy CPU video-encoding e2e tests)
pytest -q -m "not slow" --tb=short

# 3. Full Python test suite (required when touching skills/avatar-pack or backends/livetalking)
pytest -v

# 4. Live Demo catalog schema & public copy guard
python3 scripts/validate_live_demo_catalog.py

# 5. Frontend ES Module & Studio UI contract tests (Node.js 22+)
node --test \
  tests/test_emotion_controller.mjs \
  tests/test_stylized_3d_frontend.mjs \
  tests/test_demo_catalog.mjs \
  tests/test_voice_session.mjs \
  tests/test_admin_ui.mjs
```

### Core-Only Import Smoke Check (No `[dev]` Extras)

Whenever you add a runtime dependency or top-level import inside `runtime/`, verify that a clean core install works without `[dev]`:

```bash
python3 -m venv /tmp/talkalive-core-smoke
/tmp/talkalive-core-smoke/bin/pip install .
TALKALIVE_DB_PATH=/tmp/talkalive-core-smoke/smoke.db \
  /tmp/talkalive-core-smoke/bin/python -c "import PIL, runtime.server; from runtime.server import create_app; assert create_app is not None"
rm -rf /tmp/talkalive-core-smoke
```

---

## 3. Adding a New Provider Plugin (6 Slots & Declarative `BaseProvider.from_params()`)

TalkAlive provides **6 explicit-allowlist slots** (`asr`, `llm`, `tts`, `lipsync`, `knowledge`, `tools`). Full worked examples live in [docs/custom-provider.md](docs/custom-provider.md); the standard workflow is:

1. **Subclass the matching slot ABC** under `runtime/providers/<slot>/`:
   - `BaseASRProvider` (`runtime/providers/asr/base.py`)
   - `BaseLLMProvider` (`runtime/providers/llm/base.py`)
   - `BaseTTSProvider` (`runtime/providers/tts/base.py`)
   - `BaseLipSyncProvider` (`runtime/providers/lipsync/base.py`)
   - `BaseKnowledgeProvider` (`runtime/providers/knowledge/base.py`)
   - `BaseToolProvider` (`runtime/providers/tools/base.py`)
2. **Declare class metadata & `config_schema`**:
   - Define `provider_id`, `display_name`, `display_name_en`, `protocol`, `mode` (`"local" | "cloud" | "hybrid"`), `requires_api_key`, and `config_schema = (ConfigField(...), ...)`.
   - Keep the Studio modal concise by marking secondary tuning knobs `advanced=True`.
   - Mark **every** credential field with `field_type="password"` and `secret=True`, and provide an allowlisted `api_key_env` hint in `presets` (never hardcode keys).
3. **Use declarative `BaseProvider.from_params()` construction**:
   - `runtime/providers/factory.py` instantiates every registered provider via `cls.from_params(params, api_key=..., api_key_env=..., config=...)`.
   - The base implementation in `runtime/providers/base.py` inspects `cls.__init__`, coerces and clamps `integer` / `number` / `boolean` / `csv` / string fields declared in `config_schema`, and forwards `api_key` / `api_key_env` automatically.
   - Align your `__init__` parameter names with `config_schema` keys so zero boilerplate factory wiring is needed (override `from_params()` only if your provider requires custom assembly).
4. **Enforce network & secret safety**:
   - Validate outbound HTTP(S) endpoints with `validate_safe_http_url()` and WebSocket endpoints with `validate_ws_url()` from `runtime/providers/base.py` (fail-closed SSRF guard blocking metadata and private/loopback IPs unless explicitly allowed; keep TLS verification enabled by default).
   - Never persist secrets to SQLite `model_configs.params_json`; sensitive fields are routed exclusively through `InMemorySecretStore`.
5. **Register explicitly in `runtime/providers/bootstrap.py`**:
   - Add `regs.<slot>.register("<provider_id>", lambda: YourProvider(), description="...", provider_cls=YourProvider)`.
   - Once registered, `/api/v1/admin/providers/schema` and `/admin#models` render its form automatically with zero frontend changes.
6. **Validate via `runtime.providers.check` & add unit tests**:
   ```bash
   # Validate your provider + offline smoke check
   PYTHONPATH=. python3 -m runtime.providers.check <slot>:<provider_id> --smoke --json

   # Validate all built-in providers across all 6 slots
   PYTHONPATH=. python3 -m runtime.providers.check --all
   ```
   > `runtime.providers.check` is strictly offline by default and is dev-only (never import or expose it on HTTP routes). Add mocked-transport tests under `tests/` and run `pytest -q -m "not slow"`.

---

## 4. Frontend Zero-Build & Static Cache `?v=` Convention

TalkAlive's Stage (`/`) and Studio (`/admin`) use **zero-build native ES Modules** under `web/`. Because browsers aggressively cache static ES module graphs, TalkAlive enforces a synchronized cache-busting query string:

- Every `<link>`, `<script type="module">`, poster URL, and ES `import ... from '...js?v=N'` across `web/index.html`, `web/stage-*.js`, `web/admin/index.html`, `web/admin/*.js`, and `web/admin/views/*.js` shares **one uniform version number** (currently `?v=41` in `v1.0.0`).
- Whenever you modify any JS, CSS, or HTML file under `web/`:
  1. Increment the `?v=` version uniformly across **all** referencing files under `web/` (leave zero stale `?v=` references behind).
  2. Update the matching `?v=` consistency assertions in `tests/test_admin_ui.mjs`.
  3. Verify with `node --test tests/test_admin_ui.mjs`.

---

## 5. Zero-Weight Policy, Licensing & Security Redlines

Please verify all of the following before submitting a PR:

1. **Zero Model Weights in Git**: Never commit `.pth`, `.pt`, `.ckpt`, `.safetensors`, `.onnx`, `.bin`, `.pkl`, or large model archives. All optional weights are downloaded on demand into ignored `./weights/` via `scripts/download_weights.py` with SHA-256 verification and explicit upstream license prompts.
2. **License Boundaries**:
   - TalkAlive source (`runtime/`, `web/`, `scripts/`, `config/`, `skills/avatar-pack/`) is **Apache-2.0**.
   - `backends/livetalking/` derives from `lipku/LiveTalking` (**Apache-2.0**): keep upstream headers and document incremental changes in [NOTICE](NOTICE).
   - Provider protocol mappings referencing `xinnan-tech/xiaozhi-esp32-server` (**MIT**) keep attribution in [NOTICE](NOTICE) and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
   - Non-commercial evaluation backends (`quicktalk` gated by `ENABLE_QUICKTALK=1`, `wav2lip-256/384` LRS2) and optional `kokoro_local` (`espeak-ng-data` GPL-3.0-or-later notice) must preserve all compliance disclosures in [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
3. **Zero Runtime State & Secrets**: Never commit `data/talkalive.db`, `config/talkalive.local.yaml`, `.env`, API keys (`sk-...`), Bearer/admin tokens, local host absolute paths, internal/private IPs, or personal identifiers.
4. **Untrusted Inputs**: Treat user prompts, RAG documents, uploaded files, and external HTTP/WS responses as untrusted. Keep `http_webhook` allowlist-gated and path checks confined with `Path.resolve()` + `is_relative_to()`.

---

## 6. Submitting a Pull Request

1. Fork the repository and create a focused feature/fix branch from `main`.
2. Follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat(studio): ...`, `fix(runtime): ...`, `docs: ...`, `test: ...`) and keep commits logically grouped.
3. Run all relevant checks from Section 2 and include the results in the PR description using `.github/PULL_REQUEST_TEMPLATE.md`.
4. For UI changes under `web/`, include before/after screenshots or a brief recording.
5. Keep changes tightly scoped—avoid unrelated reformatting or introducing build toolchains into `web/`.
