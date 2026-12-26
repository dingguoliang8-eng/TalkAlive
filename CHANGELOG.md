# Changelog

All notable changes to TalkAlive are documented in this file.

---

## [1.0.0] — TalkAlive Studio & Modular Digital Human Stable Release (English)

### Highlights

- **TalkAlive Studio Admin Console (`/admin`) Enabled by Default**: Zero-build ES Module console backed by single-file SQLite (`data/talkalive.db`) with dynamic SQL migrations (`runtime/db/migrations/` 0001–0005 + `schema_migrations` SHA-256 verification and automatic pre-migration backup).
  - Loopback hosts (`127.0.0.1` / `localhost`) open directly with zero login.
  - Non-loopback bindings (e.g. `0.0.0.0`) fail closed at startup unless `TALKALIVE_ADMIN_TOKEN` is set (enforced via `python -m runtime.server --host 0.0.0.0 --port 8000`, which is now also the `Dockerfile` `CMD`). Standalone `docker run` requires `-e TALKALIVE_ADMIN_TOKEN=<secret>` for public/LAN hosts, or an explicit `-e TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1` opt-in for loopback-only `-p 127.0.0.1:8000:8000` local demos (`docker-compose.yml` maps ports strictly to `127.0.0.1` and passes that opt-in by default, locking down immediately once `TALKALIVE_ADMIN_TOKEN` is set).
  - Sidebar includes **Roles**, **Avatars**, **Knowledge Bases**, **Models & Plugins**, and **Devices & Status** (`#devices`, with `tad_*` Bearer device token lifecycle and live session inspection/release).
- **10 Free Open-Source Built-in Avatar Packs & 5 Official 9:16 Green-Screen Backgrounds**:
  - Retains all 6 existing built-in packs (`demo-avatar`, `demo-avatar-male`, `demo-avatar-3d`, `demo-avatar-gflow-livestream`, `demo-avatar-qwen-showroom`, `demo-avatar-qwen-livestream`) and incrementally ships **4 new native 1080p flagship v4 packs** (`showroom_female_v4`, `showroom_male_v4`, `greenscreen_female_v4`, `greenscreen_male_v4`), each with 9 closed-lip states, 5 voiced `MuseTalk 1.5` showcase clips (Track A pure green screen for green-screen hosts), and `SHA256SUMS` covering `manifest.json` and all clips.
  - Ships 5 official 9:16 backgrounds under `assets/backgrounds/` (auto-seeded on fresh start) and adds **5-background WebGL2 auto-carousel switching** across Studio `#avatars` lightbox, stage `/`, and static `docs/live-demo/`.
- **Emotion Mapping Editor, Single-Clip Baking & WebGL2 Green-Screen Chroma Key (Migrations `0003`–`0005`)**:
  - Visual `[emo:*]` emotion-to-action editor on avatars (default template) with per-role Copy-on-Override, plain-language fallback slots, and real-time LLM prompt preview.
  - Single-clip upload (`POST /api/v1/admin/avatars/{id}/clips`) and per-state or full-pack async MuseTalk 1.5 lip-sync baking directly from `/admin#avatars`, plus voiced showcase clip playback in local rehearsal mode.
  - Asset-level green-screen gating (`background_preset='green_screen'`), background library, and real-time WebGL2 chroma-key compositor (`web/chroma-key.js`) with dark-hair anti-spill shader fix.
- **6 Slots · 25 Built-in Providers & 5 Built-in Tools**:
  - **Local CPU Kokoro-82M TTS (`kokoro_local`)**: Zero-VRAM offline neural TTS via `sherpa-onnx`.
  - **3 New Keyless Built-in Tools (`runtime/providers/tools/info_tools.py`)**: `web_search` (Google News RSS / Bing RSS / DuckDuckGo multi-source fallback + optional Tavily / Metaso / Bocha / SearXNG), `get_weather` (Open-Meteo keyless + optional QWeather), and `get_news` (ChinaNews / ITHome RSS + custom RSS), alongside `get_current_time` and `http_webhook`.
  - **Category A universal presets** expanded across `openai_compat` (17 presets incl. OpenAI, DeepSeek, DashScope, OpenRouter, Doubao Ark, Zhipu GLM, SiliconFlow, Moonshot, MiniMax, Gemini OpenAI-compat, iFlytek Spark, Volcengine Edge Gateway, Ollama, vLLM, SGLang, LM Studio, Xinference), `openai_whisper` (3 presets), and `openai_tts` (5 presets, adding SiliconFlow CosyVoice2 and Volcengine Edge Gateway).
  - **Category B — 8 zero-weight native protocols** (verified via `python -m runtime.providers.check --all` **25/25**; `httpx`/`websockets` only, zero bundled weights):
    - TTS: `doubao_stream_tts`, `dashscope_cosyvoice_ws`, `minimax_http_tts`
    - ASR: `doubao_stream_asr`, `dashscope_paraformer_ws`, `funasr_server` (TLS verification enabled by default)
    - LLM: `anthropic_messages`, `dify`
  - Protocol field mappings reference `xinnan-tech/xiaozhi-esp32-server` (**MIT License**); attribution recorded in `NOTICE` and `THIRD_PARTY_LICENSES.md`.
- **Cross-Protocol `thinking` Control & TTS Safety**:
  - Unified `thinking_mode` (`off` / `on` / `auto`, default `off`), `thinking_dialect` (`auto` domain mapping + explicit override), `thinking_effort` (`default` / `low` / `medium` / `high`), and `max_tokens` (`1024`, `0` = unlimited).
  - Streaming `<think>...</think>` stripping and `reasoning_content` filtering prevent internal reasoning from leaking into TTS speech, while preserving `assistant.reasoning_content` in multi-turn history when enabled (for DeepSeek / GLM compatibility).
- **Prefix Caching, Hot-Config Wiring & Security Hardening**:
  - Static system prefix fixed at `messages[0]`; dynamic RAG snippets are wrapped in `<untrusted_reference>` as transient user context (not persisted in history); chunked history trimming (`20 -> trim 8 -> keep 12`); sorted tool schemas; `prompt_tokens` / `completion_tokens` / `cached_tokens` telemetry.
  - Updating default `model_configs` hot-reloads `asr`, `llm`, `tts`, `lipsync`, `knowledge` (`local_docs` / `ragflow` mutex), and `tools` (`invalidate_tools()`) immediately without restarting.
  - Multi-field secret storage in `InMemorySecretStore` (`set_field` / `get_field`) keeps all `secret=True` fields strictly in RAM (zero plaintext keys written to SQLite).
  - Expanded allowlisted `api_key_env` prefixes (`VOLC_`, `DOUBAO_`, `ZHIPU_`, `MINIMAX_`, `MOONSHOT_`, `XFYUN_`, `TENCENT_`, `BAIDU_`, `COZE_`, `DIFY_`, `FASTGPT_`, `FISHSPEECH_`).
  - Added fail-closed `validate_ws_url()` / `validate_safe_http_url()` SSRF guards, `ConfigField.advanced` folding, `allow_private_hosts: false` defaults for HTTP voice-cloning plugins (`f5_tts`, `qwen3_tts`), and `F5TTSConfig.pcm_sample_rate`.
  - Concurrency and idle-session bounds via `TALKALIVE_MAX_SESSIONS` (default `16`) and `TALKALIVE_SESSION_IDLE_TTL_S` (default `600s`).
  - `docker-compose.yml` binds host ports to `127.0.0.1` by default, starts Runtime with `python -m runtime.server --host 0.0.0.0 --port 8000`, and no longer forces a global `OPENAI_BASE_URL` across all three OpenAI-compatible slots.
- **Developer Tooling**:
  - Offline contract validator: `python -m runtime.providers.check --all` (zero network by default; enforces `secret=True` on sensitive fields).
  - Heavy CPU video encoding e2e tests marked `@pytest.mark.slow` so `pytest -m "not slow"` finishes quickly.

### Upgrade Guide (from `0.3.x`)

1. **Back up your data directory** before upgrading: `cp -a data/ data.backup.<date>/`.
2. **Non-loopback deployments**: Set `TALKALIVE_ADMIN_TOKEN` (e.g. `openssl rand -hex 24`) and start via `python -m runtime.server --host 0.0.0.0 --port 8000` (or pass `TALKALIVE_HOST=0.0.0.0` explicitly if using `uvicorn`).
3. **Database migration**: On first boot, `migrations_runner.py` automatically creates a pre-migration backup, applies pending SQL files under `runtime/db/migrations/`, and records checksums in `schema_migrations`.
4. **Private / LAN cloning endpoints**: If using local `f5_tts` or `qwen3_tts` servers, explicitly set `allow_private_hosts: true` (or add the host to `allowed_hosts`).
5. **Re-enter in-memory keys or switch to `api_key_env`**: Because API keys are never persisted to SQLite, use environment variables (recommended) or re-enter them in `/admin#models` after restarting.

### Rollback Guide

1. Stop the TalkAlive service.
2. Restore the previous Git tag/commit (or container image tag).
3. Restore the backed-up SQLite database (`cp -a data.backup.<date>/talkalive.db data/talkalive.db`, removing stale `-wal`/`-shm` files if present).
4. Start the previous version and verify `GET /api/v1/health`.

### Known Limitations / Items Requiring Manual Verification

- Cloud vendor WS/HTTP handshakes, streaming audio quality, and real billing behavior for the 8 Stage 2 native protocols require manual acceptance with user-supplied API keys before release sign-off.
- Default `input_sample_rate` for SiliconFlow TTS and Volcengine Edge Gateway TTS presets should be confirmed during live audio testing.

---

## [1.0.0] — TalkAlive Studio 正式稳定版发布说明（简体中文）

### 核心亮点

- **TalkAlive Studio 管理后台（`/admin`）默认开启**：零构建原生 ES Module + 单文件 SQLite（`data/talkalive.db`），内置动态 SQL 迁移器（`runtime/db/migrations/` `0001`–`0005` + `schema_migrations` SHA-256 校验与迁移前自动备份）。
  - 回环地址（`127.0.0.1` / `localhost`）免登录直进；非回环监听默认强制要求 `TALKALIVE_ADMIN_TOKEN`（`Dockerfile` `CMD` 统一走 `python -m runtime.server --host 0.0.0.0 --port 8000` 执行同一鉴权守卫：公网/局域网 `docker run` 必须传 `-e TALKALIVE_ADMIN_TOKEN=<强密钥>`，仅限本机回环 `-p 127.0.0.1:8000:8000` 临时演练时才可显式传 `-e TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1`；`docker-compose.yml` 宿主机端口默认仅绑定 `127.0.0.1` 并代为传递该豁免，传入 `TALKALIVE_ADMIN_TOKEN` 即刻启用令牌鉴权）。
  - 侧边栏包含「角色管理」「数字人形象」「知识库」「模型与插件」与「设备与状态」（`#devices`，支持 `tad_*` 设备令牌全生命周期与在线会话查看释放）。
- **10 套全部开源免费内置形象包与 5 张官方 9:16 绿幕背景**：
  - 完整保留既有 6 套内置形象（`demo-avatar`、`demo-avatar-male`、`demo-avatar-3d`、`demo-avatar-gflow-livestream`、`demo-avatar-qwen-showroom`、`demo-avatar-qwen-livestream`），增量随仓开源 **4 套原生 1080p 旗舰 v4 形象**（`showroom_female_v4`、`showroom_male_v4`、`greenscreen_female_v4`、`greenscreen_male_v4`），每套自带 9 态闭唇底片、5 条 RTX 4090 `MuseTalk 1.5` 有声演练切片（绿幕保留纯绿幕轨 A 原片）与含 `manifest.json` 的完整 `SHA256SUMS`。
  - 随仓纳入 5 张官方 9:16 绿幕背景（`assets/backgrounds/`，全新空库启动自动就绪），并在 `#avatars` 灯箱、前台 `/` 与纯静态 `docs/live-demo/` 统一支持「原纯绿 + 5 张官方背景 + 自动轮播」WebGL2 实时抠像换景。
- **情绪映射编辑器、单底片烘焙与 WebGL2 绿幕实时换背景（迁移 `0003`–`0005`）**：
  - 形象级默认 `[emo:*]` 情绪映射模板 + 角色按需覆写（Copy-on-Override）可视化编辑器，支持折叠兜底规则与 AI 实际提示词预览。
  - `#avatars` 支持单底片上传（`POST /api/v1/admin/avatars/{id}/clips`）与单态/全量异步 MuseTalk 1.5 口型烘焙，并打通前台有声 Demo 演示切片连播。
  - 绿幕类型资产门禁（`background_preset='green_screen'`）+ 背景图库 + 实时 WebGL2 抠像工作台（含暗发去绿边溢色修复）。
- **6 槽位 · 25 个内置 Provider 与 5 项内置工具**：
  - **本地纯 CPU 语音合成（`kokoro_local`）**：基于 `sherpa-onnx` 的零显存离线中文/双语神经语音合成。
  - **新增 3 项免 Key 内置工具**：`web_search`（Google News RSS / Bing RSS / DuckDuckGo 免 Key 多源兜底 + 可选 Tavily / 秘塔 / 博查 / SearXNG）、`get_weather`（Open-Meteo 免 Key + 可选和风天气）、`get_news`（中新网 / IT之家 RSS + 自定义 RSS），与时间查询及 HTTP Webhook 共同构成 5 项内置能力并支持前台富文本与工具状态胶囊展示。
  - **A 类通用预设**：扩充 `openai_compat`（17 组主流云端与本地预设）、`openai_whisper`（3 组）、`openai_tts`（5 组，新增硅基流动 CosyVoice2 与火山边缘网关预设）。
  - **B 类 8 大零权重异构协议**（已接入并通过 `python -m runtime.providers.check --all` **25/25** 离线校验；仅依赖 `httpx` / `websockets`，零权重入仓）：
    - TTS：`doubao_stream_tts`、`dashscope_cosyvoice_ws`、`minimax_http_tts`
    - ASR：`doubao_stream_asr`、`dashscope_paraformer_ws`、`funasr_server`（默认开启 TLS 证书校验）
    - LLM：`anthropic_messages`、`dify`
  - 协议字段映射参考自开源项目 `xinnan-tech/xiaozhi-esp32-server`（**MIT License**），已在 `NOTICE` 与 `THIRD_PARTY_LICENSES.md` 中添加致谢与声明。
- **跨协议 `thinking` 思考开关与防播报泄露**：
  - 新增统一 `thinking_mode`（`off` / `on` / `auto`，默认 `off`）、`thinking_dialect`（自动按域名识别并支持手动覆盖）、`thinking_effort`（`default` / `low` / `medium` / `high`）与 `max_tokens`（默认 `1024`，`0` 为不限制）。
  - 流式剥离 `<think>...</think>` 与 `reasoning_content`，杜绝思考过程进入 TTS 朗读；开启思考的多轮对话自动回传 `assistant.reasoning_content`，避免 DeepSeek / GLM 等接口报 400。
- **前缀缓存、热配置接线与安全加固**：
  - 静态前缀固定于 `messages[0]`；动态 RAG 片段以 `<untrusted_reference>` 临时注入当轮 `user` 上下文（不写回历史）；高水位分块截断历史（满 20 裁 8 留 12）；工具 Schema 稳定排序；记录 `prompt_tokens` / `completion_tokens` / `cached_tokens` 遥测指标。
  - `/admin` 更新默认 `model_configs` 后立即热生效，覆盖 `asr` / `llm` / `tts` / `lipsync` / `knowledge`（`local_docs` 与 `ragflow` 互斥）与 `tools`（`invalidate_tools()`）。
  - `InMemorySecretStore` 升级为字段级多密钥内存存储（`set_field` / `get_field`），所有 `secret=True` 字段绝不写入 SQLite。
  - 扩展 `api_key_env` 前缀白名单（`VOLC_`、`DOUBAO_`、`ZHIPU_`、`MINIMAX_`、`MOONSHOT_`、`XFYUN_`、`TENCENT_`、`BAIDU_`、`COZE_`、`DIFY_`、`FASTGPT_`、`FISHSPEECH_`）。
  - 新增 `validate_ws_url()` / `validate_safe_http_url()` SSRF 校验、`ConfigField.advanced` 高级参数折叠、克隆插件（`f5_tts` / `qwen3_tts`）默认 `allow_private_hosts: false`，补齐 `F5TTSConfig.pcm_sample_rate`。
  - 新增会话并发与空闲回收护栏：`TALKALIVE_MAX_SESSIONS`（默认 `16`）、`TALKALIVE_SESSION_IDLE_TTL_S`（默认 `600s`）。
  - `docker-compose.yml` 默认仅向宿主机 `127.0.0.1` 映射端口，使用 `python -m runtime.server --host 0.0.0.0 --port 8000` 启动，且不再全局透传 `OPENAI_BASE_URL` 误覆盖三槽位。
- **开发者校验工具**：
  - `python -m runtime.providers.check --all` 默认零网络检查全部内置 Provider 契约与 `secret=True` 声明。
  - 重型 CPU 视频编码端到端测试已标注 `@pytest.mark.slow`，支持 `pytest -m "not slow"` 快速回归。

### 升级步骤（从 `0.3.x`）

1. **先备份数据目录**：`cp -a data/ data.backup.<日期>/`。
2. **非回环部署**：设置 `TALKALIVE_ADMIN_TOKEN`（如 `openssl rand -hex 24`），并使用 `python -m runtime.server --host 0.0.0.0 --port 8000` 启动（若使用 `uvicorn` 命令须显式加 `TALKALIVE_HOST=0.0.0.0`）。
3. **数据库自动迁移**：首次启动时 `migrations_runner.py` 会自动备份并执行 `runtime/db/migrations/` 下新增 SQL，记录于 `schema_migrations`。
4. **本地/内网克隆服务**：若调用本机或局域网 `f5_tts` / `qwen3_tts`，请显式配置 `allow_private_hosts: true` 或加入 `allowed_hosts`。
5. **密钥恢复**：API Key 仅存进程内存不落盘，重启后推荐通过环境变量 `api_key_env` 注入，或在 `/admin#models` 中重新填入。

### 回滚步骤

1. 停止当前 TalkAlive 服务。
2. 切回上一个稳定 Git 标签或旧版容器镜像。
3. 恢复升级前备份的 `data/talkalive.db`（同时清理旧的 `-wal` / `-shm` 文件）。
4. 重新启动旧版本并访问 `GET /api/v1/health` 验证恢复。

### 已知限制与待人工验收项

- 阶段 2 新增的 8 个零权重异构协议须由验收人填入真实 API Key 完成端到端握手、流式合成/识别与计费确认后方可正式发版。
- 硅基流动 TTS 与火山边缘网关 TTS 预设的默认 `input_sample_rate`（当前暂标 `24000`）需在实测音频时核实。
