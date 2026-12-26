# Writing a Custom Provider Plugin

TalkAlive organizes its 6 real-time digital human slots (`asr`, `llm`, `tts`, `lipsync`, `knowledge`, `tools`) using a **two-tier ABC hierarchy**:

- Root superclass: [`runtime/providers/base.py`](../runtime/providers/base.py) (`BaseProvider`, `ConfigField`, `ProbeResult`)
- Slot superclasses:
  - `BaseASRProvider` (`runtime/providers/asr/base.py`)
  - `BaseLLMProvider` (`runtime/providers/llm/base.py`)
  - `BaseTTSProvider` (`runtime/providers/tts/base.py`)
  - `BaseLipSyncProvider` + `BaseLipSyncSession` (`runtime/providers/lipsync/base.py`)
  - `BaseKnowledgeProvider` (`runtime/providers/knowledge/base.py`)
  - `BaseToolProvider` (`runtime/providers/tools/base.py`)

> **Security invariant**: TalkAlive uses an explicit allowlist registry (`runtime/registry.py`). There is no dynamic `importlib` scanning of arbitrary user-supplied paths.

## Minimal Example (Custom LLM Subclass)

```python
from collections.abc import AsyncIterator
from typing import Any

from runtime.contracts import LLMEvent
from runtime.providers.base import ConfigField, ProbeResult
from runtime.providers.llm.base import BaseLLMProvider


class MyCustomLLM(BaseLLMProvider):
    provider_id = "my_custom_llm"
    display_name = "My Custom LLM"
    display_name_en = "My Custom LLM"
    protocol = "custom-http-sse"
    mode = "local"  # "local" | "cloud" | "hybrid"
    description = "Connects to an internal or custom inference server."
    config_schema = (
        ConfigField(
            key="base_url",
            label="Base URL",
            field_type="url",
            default="http://127.0.0.1:8000/v1",
            required=True,
        ),
        ConfigField(
            key="model",
            label="Model",
            field_type="text",
            default="my-model",
            required=True,
        ),
    )

    def __init__(self, *, base_url: str = "", model: str = "my-model", api_key: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key

    @property
    def is_configured(self) -> bool:
        # BaseLLMProvider defaults to True; cloud providers should check credentials here.
        return bool(self.base_url)

    async def probe(self) -> ProbeResult:
        return ProbeResult(ok=bool(self.base_url), message="Ready")

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        deadline: float | None = None,
        *,
        request_id: str | None = None,
    ) -> AsyncIterator[LLMEvent]:
        yield LLMEvent(kind="delta", text="Hello from MyCustomLLM!")
        yield LLMEvent(kind="completed")
```

## Explicit Registration

Register your subclass in `runtime/providers/bootstrap.py`:

```python
regs.llm.register(
    "my_custom_llm",
    lambda: MyCustomLLM(),
    description="My custom LLM adapter",
    provider_cls=MyCustomLLM,
)
```

Once registered, `GET /api/v1/admin/providers/schema` automatically exposes its metadata and `config_schema`, and the `/admin` **Models & Plugins** modal renders its form fields with zero frontend changes.

## Local Validation CLI (`runtime.providers.check`)

Before registering or committing a custom plugin, validate it locally with the dev-only CLI tool (strictly offline by default; **never** exposed via any HTTP `/admin` endpoint):

```bash
# 1. Validate all built-in providers across all 6 slots
PYTHONPATH=. python -m runtime.providers.check --all

# 2. Validate a single registered built-in plugin (with offline smoke + JSON report)
PYTHONPATH=. python -m runtime.providers.check llm:openai_compat --smoke --json

# 3. Validate a custom subclass before registering it
PYTHONPATH=. python -m runtime.providers.check my_pkg.my_mod:MyCustomLLM \
  --slot llm \
  --config '{"base_url":"http://127.0.0.1:8000/v1","model":"my-model"}' \
  --smoke

# 4. Load constructor kwargs from a JSON file
PYTHONPATH=. python -m runtime.providers.check my_pkg.my_mod:MyCustomLLM \
  --config-file ./my_provider_config.json

# 5. Explicitly opt in to a live network probe (timeout-bounded, secrets redacted)
PYTHONPATH=. python -m runtime.providers.check my_pkg.my_mod:MyCustomLLM \
  --config-file ./my_provider_config.json \
  --probe --timeout 10
```

### Default Zero-Network Contract Checks
- Inheritance (`BaseProvider` + matching slot `Base*Provider` ABC, concrete class)
- Metadata (`slot`, `provider_id`, `protocol`, `mode` in `{"local","cloud","hybrid"}`, JSON-serializable `describe()`)
- `config_schema` (all `ConfigField`, unique `key`, valid `field_type`, non-empty `select.options`, sensitive fields marked `secret=True`)
- Core slot method signatures (`transcribe`, `stream`/`interrupt`, `synthesize`, `open_session`, `retrieve`/`aretrieve`, `schemas`/`execute`)
- Instantiation with `--config` / `--config-file` or defaults (`TypeError` is surfaced directly, never swallowed)

### Flags
- `--smoke`: runs lightweight offline contract checks (e.g., `interrupt("check-turn")` returns `int`, `off`/`mock`/`local_docs` smoke calls).
- `--probe`: explicitly enables calling `await inst.probe()` with `--timeout` (default `10s`); secret keys and values are redacted from output.
- `--json`: emits a machine-readable JSON report to stdout.

### Exit Codes
- `0`: all checks passed
- `1`: one or more contract, instantiation, smoke, or probe checks failed
- `2`: CLI argument, JSON config, unknown built-in provider, or module import error

## Advanced Fields (`advanced: bool`) & Preset Metadata

To keep the `/admin` modal minimal (3–4 primary inputs on first view), mark secondary tuning parameters with `advanced=True` on `ConfigField`:

```python
ConfigField(
    key="speech_rate",
    label="语速 (-50~100)",
    label_en="Speech Rate (-50~100)",
    field_type="integer",
    default=0,
    min_value=-50,
    max_value=100,
    advanced=True,
)
```

For quick-fill preset chips (`presets = (...)`), include `api_key_env` (and `thinking_dialect` for LLMs) alongside parameter defaults so clicking a chip fills the recommended environment variable hint without hardcoding any secret.

## Multi-Field In-Memory Secrets (`secret=True`)

Providers requiring multiple credentials (e.g., `access_token`, `api_secret`, `secret_key`) must declare each sensitive input with `field_type="password"` and `secret=True`:

```python
ConfigField(
    key="access_token",
    label="访问令牌 (Access Token)",
    field_type="password",
    required=True,
    secret=True,
)
```

- **Storage rule**: Never write sensitive fields to SQLite `model_configs.params_json`. The admin API strips all `secret=True` keys into `InMemorySecretStore` via field-scoped keys (`set_field(config_id, field_key, value)` / `get_field(...)`), and `resolve_field_secret(...)` falls back to allowlisted env vars (`runtime/providers/factory.py`).
- **Validation rule**: `python -m runtime.providers.check --all` automatically **fails** if any `password`-typed field or secret-like key name omits `secret=True`.
- **WebSocket URLs**: Always validate `ws://` / `wss://` endpoints via `validate_ws_url()` in `runtime/providers/base.py` (fail-closed SSRF guard blocking cloud metadata and disallowed IPs; keep TLS certificate verification enabled by default).
