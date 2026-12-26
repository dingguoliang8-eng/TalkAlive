# TalkAlive v1.0.0 Release Notes

**English** | [简体中文](#talkalive-v100-正式版发布说明简体中文)

---

## TalkAlive v1.0.0 — TalkAlive Studio & Modular Real-Time Digital Human Stable Release

**TalkAlive `v1.0.0`** establishes the stable **TalkAlive Studio** control plane, **25 built-in providers across 6 explicit-allowlist slots**, visual **`[emo:*]` emotion choreography**, **single-clip / full-pack MuseTalk 1.5 baking**, **real-time WebGL2 green-screen chroma key**, **zero-bake 3D direct playback with seamless GPU round-trip switching**, and **stage keepalive self-healing with in-place New Chat**.

> **Versioning & Zero-Weight Note**: `v1.0.0` is the first formal stable release of TalkAlive (earlier `0.x` and pre-release previews are superseded; starting here, TalkAlive follows standard semantic versioning `v1.0.x` / `v1.1.0`). **Zero model weights are bundled** in this repository or container images.

---

### Highlights

#### 1. TalkAlive Studio (`/admin`) — Zero-Build Local Control Plane
- **Enabled by Default**: Mounted at `http://127.0.0.1:8000/admin` using zero-build native ES Modules (`web/admin/`, `web/admin/views/`) and single-file SQLite (`data/talkalive.db`) with SHA-256-verified dynamic SQL migrations (`runtime/db/migrations/0001`–`0005`) and automatic pre-migration backups.
- **5 Integrated Management Modules**:
  - **Roles**: System prompt authoring, per-role provider/voice/KB/background bindings, and live preview workbench.
  - **Avatars**: 3-axis orthogonal filters, 4-tab detail drawer, voiced 9:16 showcase lightbox playback, single-clip uploads, and zero-config one-click `avatar-pack` `.zip` import (`avatar-pack export-talkalive`).
  - **Knowledge Bases**: Local zero-DB Markdown/JSON BM25 (`local_docs`) and self-hosted `ragflow` (strictly mutually exclusive same-source composition).
  - **Models & Plugins (UX v2)**: Declarative forms auto-rendered from `/api/v1/admin/providers/schema`, quick-fill vendor presets, `advanced=True` field folding, and instant hot-config reload without server restarts.
  - **Devices & Status (`#devices`)**: Full lifecycle for `tad_*` Bearer device tokens, live session inspection/release, and bounded session guardrails (`TALKALIVE_MAX_SESSIONS=16`, `TALKALIVE_SESSION_IDLE_TTL_S=600`).
- **Loopback Zero-Login & Fail-Closed Public Guard**: Loopback hosts (`127.0.0.1` / `localhost`) open directly; non-loopback bindings refuse to start without `TALKALIVE_ADMIN_TOKEN`. All `secret=True` fields are held strictly in RAM (`InMemorySecretStore`) and never persisted to SQLite.

#### 2. 25 Built-in Providers Across 6 Slots, Offline CPU `kokoro_local` & 5 Built-in Tools
All **25/25** built-in providers pass offline contract verification via `PYTHONPATH=. python3 -m runtime.providers.check --all`:

| Slot | Count | Built-in Providers |
| :--- | :---: | :--- |
| **1. ASR** | 6 | `off`, `openai_whisper` (3 presets), `sensevoice_local`, `doubao_stream_asr`, `dashscope_paraformer_ws`, `funasr_server` |
| **2. LLM** | 3 | `openai_compat` (17 presets), `anthropic_messages`, `dify` |
| **3. TTS** | 9 | `off`, `edge_tts` (zero-key default), `kokoro_local` (offline CPU), `openai_tts` (5 presets), `f5_tts`, `qwen3_tts`, `doubao_stream_tts`, `dashscope_cosyvoice_ws`, `minimax_http_tts` |
| **4. LipSync** | 2 | `mock` (CPU 9-state), `livetalking` (GPU worker: `musetalk-1.5` / `wav2lip-256` / `wav2lip-384` / gated `quicktalk`) |
| **5. Knowledge** | 3 | `off`, `local_docs`, `ragflow` |
| **6. Tools** | 2 | `off`, `default` (5 built-in tools) |

- **Offline Zero-VRAM CPU TTS (`kokoro_local`)**: Runs Kokoro-82M (`kokoro-int8-multi-lang-v1_1`) on CPU via optional `sherpa-onnx` (`pip install -e ".[kokoro]"`), requiring **0 GPU**, `~140 MB` disk weights, and `~0.60 GB` RAM.
- **5 Built-in Tools (`runtime/providers/tools/`)**:
  1. `get_current_time` — Timezone-aware clock.
  2. `web_search` — Keyless multi-source fallback (Google News RSS / Bing RSS / DuckDuckGo) with optional Tavily, Metaso, Bocha, or SearXNG backends.
  3. `get_weather` — Keyless Open-Meteo with optional QWeather support.
  4. `get_news` — Built-in RSS feeds (ChinaNews / ITHome) plus custom RSS URL support.
  5. `http_webhook` — Disabled by default; strict `allowed_hosts` allowlist and fail-closed DNS-backed SSRF protection.
- **Cross-Protocol `thinking` Control & Prefix Caching**: Unified `thinking_mode` (`off` / `on` / `auto`, default `off`), streaming `<think>...</think>` & `reasoning_content` stripping so internal reasoning never leaks into TTS, static system prefix fixed at `messages[0]`, transient `<untrusted_reference>` RAG injection, and chunked history trimming (`20 -> trim 8 -> keep 12`).

#### 3. Visual `[emo:*]` Emotion Mapping Editor (Migration `0003`)
- Manage avatar-level default `[emo:*]`-to-clip mappings (`default_emotion_profile_json`) and customize individual roles with **Copy-on-Override** (`emotion_override_json`).
- Supports collapsible fallback slots, weighted `explain` gesture rotation, and real-time preview of the compiled LLM emotion prompt.

#### 4. Single-Clip & Full-Pack MuseTalk 1.5 Baking (Migration `0004`)
- Upload individual custom clips (`POST /api/v1/admin/avatars/{id}/clips`) or full 9-state packs directly inside `/admin#avatars` for automatic 25fps normalization and async per-state or full-pack **MuseTalk 1.5** baking (`runtime/admin/bake_scheduler.py`, `backends/livetalking/server/bake_routes.py`).
- Studio baking readiness now reconciles directly against the live GPU Worker's actual baked avatar list, eliminating stale/false Ready states.
- Paired with `avatar-pack export-talkalive` for one-click `.zip` packaging from `skills/avatar-pack` into Studio.

#### 5. 10 Free Open-Source Built-in Avatars & Real-Time WebGL2 Green-Screen Chroma Key (Migrations `0004`–`0005`)
- **10 Open-Source Built-in Packs (Zero Paywalls)**: Retains all 6 existing built-in packs and incrementally adds **4 new native 1080p flagship v4 packs** (`demo-avatar-showroom-female`, `demo-avatar-showroom-male`, `demo-avatar-greenscreen-female`, `demo-avatar-greenscreen-male`), baked with **MuseTalk 1.5** on RTX 4090, complete with 9 closed-lip states, 5 Track-A voiced `showcase/*.mp4` clips, and `SHA256SUMS` (covering `manifest.json` and all MP4s). Fresh installs initialize cleanly to 10 unique avatars while existing databases with imported `av_*` packs deduplicate automatically without creating duplicate cards.
- **5 Official 9:16 Backgrounds & Live Auto-Carousel**: Ships 5 official 9:16 backgrounds in `assets/backgrounds/` (auto-seeded on fresh start) and compressed WebP copies in `docs/live-demo/previews/backgrounds/`, enabling **Raw Green + 5 Official Scenes + Auto-Cycle** across `/admin#avatars` demo lightbox, interactive stage `/`, and zero-backend `docs/live-demo/`.
- Added the `green_screen` scene preset in `skills/avatar-pack`, asset-level green-screen gating (`background_preset='green_screen'`), Studio background library (`runtime/admin/backgrounds.py` with Pillow validation), and avatar default + per-role background settings.
- Built a zero-build **WebGL2 YCbCr chroma-key compositor** (`web/chroma-key.js`) featuring warm-skin protection, dark-hair anti-spill suppression, dual-texture zero-flash clip crossfade, head-safe bottom-anchored 16:9 framing, and automatic fallback to native `<video>` if WebGL2 context is unavailable.

#### 6. Zero-Bake 3D Direct Playback & Seamless GPU Round-Trip Switching
- `stylized_3d` (`lip_mode: "animated_talk"`, `lip_sync_required: false`) characters play native local clips directly at **0 GPU** with zero offline baking.
- Switching from a GPU-baked realistic avatar to a 3D avatar cleanly releases the GPU WebRTC session (`manualDisconnect` + backend degradation to mock); switching back to a baked realistic avatar automatically reconnects GPU WebRTC (`connectLive`) without page reloads.

#### 7. Stage Keepalive Self-Healing & In-Place New Chat (`web/stage-keepalive.js`, `web/stage-app.js`)
- **WebRTC Self-Healing**: Bounded reconnect backoff (`1.5s`, `4s`) after a `4s` disconnected grace window, plus manual retry controls.
- **Background Tab GPU Yield**: Automatically pauses and releases GPU WebRTC after `12s` hidden (`visibilitychange`), then resumes live streaming seamlessly when returning to the foreground.
- **Lightweight WS Heartbeat**: `25s` visible `ping`/`pong` keepalive with single-timer bounded reconnect (up to 5 attempts, `1s`–`15s` backoff).
- **In-Place New Chat**: The **New Chat** button (`reset_context` / `new_chat` WS event and `POST /api/v1/session/{id}/reset`) cancels active turns, clears conversation history, and snaps the avatar back to `idle` while preserving the live WebRTC stream.

---

### Dual-Platform Benchmark Summary (Apple M5 & NVIDIA RTX 4090)

Full methodology, TTS/ASR breakdown, and tiered recommendations are in [docs/benchmarks.md](benchmarks.md).

| Platform & Workload | Lip-Sync Engine | Measured Performance | Practical Takeaway |
| :--- | :--- | :--- | :--- |
| **Apple M5 (32 GB Unified · macOS MPS)** | `MuseTalk 1.5` (`TAESD fp16, bs=4`) | **`32.6–34.0 FPS`** standalone; **`25.00 FPS`** steady (`29.5–34.0` infer, 0 dropouts) with Cloud LLM + `Edge-TTS` or CPU `kokoro_local` | Keep only `MuseTalk 1.5` on M5 GPU; offload TTS (`Edge-TTS` / CPU `kokoro_local` `RTF 0.58–0.75`) and ASR (`SenseVoice int8` `0.58 GB` RAM) off GPU. |
| **Apple M5 (32 GB Unified · macOS MPS)** | `QuickTalk` (`fp32, bs=1` LSTM) | `24.9–25.2 FPS` standalone (`1.34 GB` MPS); drops to `10.3–23.0 FPS` with local 4B LLM | Low memory & fast bake, but slower than `MuseTalk 1.5` on Apple Silicon; non-commercial eval only. |
| **NVIDIA RTX 4090 (48 GB · CUDA 12.8)** | `MuseTalk 1.5` (`sd-vae fp16, bs=8`) | **`92.18 FPS`** standalone · **`44.93 FPS`** w/ 27B LLM · **`29.63 FPS`** (`min 28.87`) under 100% 3-way saturation (27B LLM + 1.7B TTS) | **Stays cleanly above 25 FPS real-time even at 100% 3-way local concurrency**; recommended GPU production default. |
| **NVIDIA RTX 4090 (48 GB · CUDA 12.8)** | `QuickTalk` (`fp32, bs=1` + ROI warp) | **`307.53 FPS`** standalone · `43.63 FPS` w/ 27B LLM · `22.03 FPS` under 3-way saturation | Highest idle throughput, but frame-by-frame LSTM queues behind heavy co-hosted services under full saturation; non-commercial eval only. |
| **NVIDIA RTX 4090 Local Voice Stack** | `Qwen3-TTS-1.7B` / `Qwen3-ASR-0.6B` | TTS **`0.66–0.76s`** (`RTF 0.125–0.143`, TTFB `67 ms`) · ASR **`0.149–0.166s`** (`RTF 0.028–0.032`) | Full offline local 4-model stack runs smoothly on a single 24–48 GB RTX 4090. |

---

### Upgrade Guide, Breaking Changes & Compliance Notices (from `0.3.x`)

1. **Back up `data/` before upgrading**: `cp -a data/ data.backup.<date>/`. On first startup, `migrations_runner.py` creates an automatic pre-migration backup and applies `0001`–`0005` cleanly.
2. **Non-Loopback Auth Hardening (Breaking for Public Unauthenticated Deployments)**:
   - Legacy `/admin/login.html` and `/admin/setup.html` flows are removed.
   - Loopback (`127.0.0.1` / `localhost`) opens without login; non-loopback bindings (`0.0.0.0`) **refuse to start** unless `TALKALIVE_ADMIN_TOKEN` is set (start via `python -m runtime.server --host 0.0.0.0 --port 8000` or export `TALKALIVE_HOST=0.0.0.0` with `uvicorn`).
3. **SSRF & Secret Storage Hardening (Breaking for Local Voice-Cloning Defaults)**:
   - `f5_tts` and `qwen3_tts` now default to `allow_private_hosts: false`. If pointing to a localhost or LAN server, explicitly enable `allow_private_hosts: true` or add the host to `allowed_hosts`.
   - API keys are never written to SQLite (`InMemorySecretStore`). Configure `api_key_env` environment variables for automatic persistence across restarts.
4. **Docker, Wheel Packaging & Core Dependency Changes**:
   - `Dockerfile` copies only the 3 allowlisted config templates (`emotions.default.json`, `talkalive.example.yaml`, `talkalive.gpu.yaml`), fixes `.dockerignore` to keep `examples/knowledge` while excluding `config/talkalive.local.yaml` and `.env*`, and runs `python -m runtime.server --host 0.0.0.0 --port 8000` so standalone `docker run` fails closed without `-e TALKALIVE_ADMIN_TOKEN=<secret>` (use `-p 127.0.0.1:8000:8000 -e TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1` only for local loopback demos).
   - `docker-compose.yml` binds host ports strictly to `127.0.0.1` by default and no longer forwards a global `OPENAI_BASE_URL` across all three OpenAI-compatible slots.
   - `pyproject.toml` now includes `pillow>=10.2.0` in core dependencies and bundles `runtime/prompts/*.tmpl` + `runtime/db/migrations/*.sql` into non-editable wheels (verified in CI via isolated `python -I` smoke testing from `/tmp` with `StudioStore.initialize()`); `kokoro_local` requires optional extra `pip install -e ".[kokoro]"` plus user-downloaded weights (`python scripts/download_weights.py --engine kokoro-local --check`).
5. **Dual Startup Modes**:
   - `./scripts/quickstart.sh` (or `.\scripts\quickstart.bat`) starts CPU/Demo mode (`config/talkalive.example.yaml`); `--gpu` loads the open-source zero-key GPU baseline (`config/talkalive.gpu.yaml`). Saved Studio SQLite defaults (`is_default=1`) persist across restarts and are not overwritten by startup scripts.
6. **Manual Verification Notice**:
   - Offline contract tests pass **25/25** via `runtime.providers.check --all`. Live vendor handshakes, audio sample rates, and real billing for the 8 Category B cloud/self-hosted protocols (`doubao_stream_*`, `dashscope_*`, `minimax_http_tts`, `funasr_server`, `anthropic_messages`, `dify`) should be validated with real credentials in your target environment.

---

### Acknowledgements

TalkAlive `v1.0.0` stands on the shoulders of the open-source community:
- **[`lipku/LiveTalking`](https://github.com/lipku/LiveTalking)** (Apache-2.0) — Upstream base for `backends/livetalking/` (see [NOTICE](../NOTICE)).
- **[`xinnan-tech/xiaozhi-esp32-server`](https://github.com/xinnan-tech/xiaozhi-esp32-server)** (MIT) — Protocol field mappings and framing reference for Category B providers (see [NOTICE](../NOTICE) and [THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md)).
- **[`TMElyralab/MuseTalk`](https://github.com/TMElyralab/MuseTalk)**, **[`k2-fsa/sherpa-onnx`](https://github.com/k2-fsa/sherpa-onnx)**, **[`hexgrad/Kokoro-82M`](https://huggingface.co/hexgrad/Kokoro-82M)**, **[`infiniflow/ragflow`](https://github.com/infiniflow/ragflow)**, **FastAPI / Uvicorn / Pydantic**, and every contributor who tested, benchmarked, and refined TalkAlive.

---
---

## TalkAlive v1.0.0 正式版发布说明（简体中文）

**TalkAlive `v1.0.0`** 是面向开源社区与生产落地的首个正式稳定版，完整交付零构建 **TalkAlive Studio 管理后台（`/admin`）**、**6 大显式白名单槽位 25 个内置 Provider**、可视化 **`[emo:*]` 情绪映射编辑器**、**单底片 / 全量 MuseTalk 1.5 异步烘焙**、**WebGL2 绿幕实时换背景**、**3D 免烘直出与 GPU 往返无缝切换**，以及 **前台保活自愈与原地新对话**。

> **版本与合规说明**：`v1.0.0` 为 TalkAlive 首个正式稳定版（取代早期 `0.x` 及预发布预览；自本版起严格遵循 `v1.0.x` / `v1.1.0` 语义化版本规范）。本仓库与容器镜像**零模型权重入仓**，所有可选权重均由用户通过 `scripts/download_weights.py` 按需下载并确认上游许可条款。

---

### 核心功能亮点

#### 1. TalkAlive Studio 管理后台（`/admin`）默认开启
- **零构建轻量化控制面**：默认挂载于 `http://127.0.0.1:8000/admin`，采用原生 ES Module（`web/admin/`、`web/admin/views/`）与单文件 SQLite（`data/talkalive.db`），内置 SHA-256 校验动态迁移器（`runtime/db/migrations/0001`–`0005`）与迁移前自动备份。
- **五大核心管理模块**：
  - **角色管理（Roles）**：系统提示词编排、按角色绑定模型/音色/知识库/背景及实时预览工作台。
  - **数字人形象（Avatars）**：3 维正交筛选、4 标签抽屉详情、9:16 有声 Demo 灯箱播放、单底片上传以及 `avatar-pack export-talkalive` 一键 `.zip` 零配置导入。
  - **知识库（Knowledge Bases）**：内置零外置库 Markdown/JSON BM25（`local_docs`）与自建 `ragflow`（同源组合、严禁混用）。
  - **模型与插件（Models & Plugins UX v2）**：由 `/api/v1/admin/providers/schema` 声明式自动渲染表单，支持厂商预设一键填充、`advanced=True` 高级项折叠以及免重启热更新生效。
  - **设备与状态（Devices & Status，`#devices`）**：`tad_*` 设备 Bearer 令牌全生命周期管理、在线会话查看与释放，以及会话并发与空闲回收护栏（`TALKALIVE_MAX_SESSIONS=16`、`TALKALIVE_SESSION_IDLE_TTL_S=600`）。
- **本机免登 + 公网默认拒启**：回环地址（`127.0.0.1` / `localhost`）免登录直进；非回环监听未配置 `TALKALIVE_ADMIN_TOKEN` 时拒绝启动。所有 `secret=True` 密钥字段仅存进程内存（`InMemorySecretStore`），绝不落盘 SQLite。

#### 2. 6 大槽位 25 个内置 Provider、离线纯 CPU `kokoro_local` 与 5 项内置工具
全部 **25/25** 内置 Provider 已通过 `PYTHONPATH=. python3 -m runtime.providers.check --all` 离线契约校验：

| 槽位 | 数量 | 内置 Provider 清单 |
| :--- | :---: | :--- |
| **1. ASR** | 6 | `off`、`openai_whisper`（3 组预设）、`sensevoice_local`、`doubao_stream_asr`、`dashscope_paraformer_ws`、`funasr_server` |
| **2. LLM** | 3 | `openai_compat`（17 组预设）、`anthropic_messages`、`dify` |
| **3. TTS** | 9 | `off`、`edge_tts`（免 Key 默认）、`kokoro_local`（离线 CPU）、`openai_tts`（5 组预设）、`f5_tts`、`qwen3_tts`、`doubao_stream_tts`、`dashscope_cosyvoice_ws`、`minimax_http_tts` |
| **4. LipSync** | 2 | `mock`（CPU 9 态）、`livetalking`（GPU Worker：`musetalk-1.5` / `wav2lip-256` / `wav2lip-384` / 门禁 `quicktalk`） |
| **5. Knowledge** | 3 | `off`、`local_docs`、`ragflow` |
| **6. Tools** | 2 | `off`、`default`（5 项内置工具） |

- **离线零显存 CPU 语音合成（`kokoro_local`）**：基于可选依赖 `sherpa-onnx`（`pip install -e ".[kokoro]"`）在纯 CPU 上运行 Kokoro-82M（`kokoro-int8-multi-lang-v1_1`），**0 显存占用**、仅需约 `140 MB` 磁盘与 `0.60 GB` 内存。
- **5 项内置工具（`runtime/providers/tools/`）**：
  1. `get_current_time`：时区感知实时时间查询。
  2. `web_search`：免 Key 多源兜底搜索（Google News RSS / Bing RSS / DuckDuckGo），并支持可选 Tavily、秘塔（Metaso）、博查（Bocha）与自建 SearXNG。
  3. `get_weather`：免 Key Open-Meteo 天气查询，可选接入和风天气（QWeather）。
  4. `get_news`：内置中新网 / IT之家 RSS 新闻摘要，支持自定义 RSS 源。
  5. `http_webhook`：默认关闭，强制 `allowed_hosts` 主机白名单与 DNS 级 fail-closed SSRF 防护。
- **跨协议 `thinking` 思考开关与前缀缓存优化**：统一支持 `thinking_mode`（`off` / `on` / `auto`，默认 `off`），流式剥离 `<think>...</think>` 与 `reasoning_content` 绝不送入 TTS；固定 `messages[0]` 静态系统前缀，RAG 片段以 `<untrusted_reference>` 临时注入不写回历史，配合高水位分块历史裁剪（满 20 裁 8 留 12）提升缓存命中率。

#### 3. 可视化 `[emo:*]` 情绪映射编辑器（迁移 `0003`）
- 支持形象级默认情绪映射模板（`default_emotion_profile_json`）与角色级按需覆写（**Copy-on-Override**，`emotion_override_json`）。
- 提供折叠兜底动作槽位、`explain` 变体权重轮换及编译后的 AI 实际情绪提示词实时预览。

#### 4. 单底片 / 全量 MuseTalk 1.5 异步烘焙（迁移 `0004`）
- 在 `/admin#avatars` 中直接上传单条动作底片（`POST /api/v1/admin/avatars/{id}/clips`）或整套 9 态形象包，自动完成 25fps 规范化并异步调度单态或全量 **MuseTalk 1.5** 烘焙（`runtime/admin/bake_scheduler.py`、`backends/livetalking/server/bake_routes.py`）。
- 后台烘焙就绪状态与在线 GPU Worker 的真实已烘焙列表强对齐，彻底消除假 Ready 状态。
- 联动 `skills/avatar-pack` 新增的 `export-talkalive` 一键 `.zip` 打包命令，打通制包到 Studio 导入全闭环。

#### 5. 10 套全开源免费内置形象与 WebGL2 绿幕实时换背景（迁移 `0004`–`0005`）
- **10 套全部开源免费内置形象**：完整保留既有 6 套形象，增量追加 **4 套原生 1080p 旗舰 v4 形象**（`demo-avatar-showroom-female`、`demo-avatar-showroom-male`、`demo-avatar-greenscreen-female`、`demo-avatar-greenscreen-male`），均已完成 RTX 4090 `MuseTalk 1.5` 口型烘焙，自带 9 态闭唇底片、5 条轨 A 有声 `showcase/*.mp4` 与完整 `SHA256SUMS`（含 `manifest.json`）。全新空库冷启精确得到 10 套不重复形象，已有本地导入 `av_*` 的旧库自动去重不重复造卡。
- **5 张官方 9:16 绿幕背景与一键自动轮播**：5 张官方 9:16 竖版背景已随仓落盘 `assets/backgrounds/`（空库冷启自动就绪）并同步压缩版至 `docs/live-demo/previews/backgrounds/`，在 `/admin#avatars` `▶ Demo` 灯箱、前台 `/` 与纯静态 `docs/live-demo/` 均支持「原纯绿 + 5 张官方背景 + 自动轮播」实时抠像换景。
- `skills/avatar-pack` 新增 `green_screen` 绿幕场景预设；Studio 新增资产级绿幕门禁（`background_preset='green_screen'`）、背景图库（`runtime/admin/backgrounds.py` + Pillow 校验）及形象默认/角色级背景配置。
- 零构建 **WebGL2 YCbCr 实时抠像合成器**（`web/chroma-key.js`），内置暖肤色保护、暗发去绿边溢色抑制、双纹理零闪黑交叉淡入淡出、16:9 底部锚定防裁头适配，以及 WebGL2 不可用时的原生 `<video>` 平滑回退。

#### 6. 3D 免烘直出与 GPU 往返无缝切换
- `stylized_3d`（`lip_mode: "animated_talk"`、`lip_sync_required: false`）角色免离线烘焙、零 GPU 直出原生本地动画底片。
- 从 GPU 写实形象切到 3D 形象时自动干净释放 GPU WebRTC 会话（`manualDisconnect` + 后端原地降级为 mock）；切回已烘焙写实形象时自动无刷新重连 GPU WebRTC（`connectLive`）。

#### 7. 前台保活自愈与原地新对话（`web/stage-keepalive.js`、`web/stage-app.js`）
- **WebRTC 断线自愈**：`4s` 断流宽限期后按有界退避（`1.5s`、`4s`）自动重连，耗尽后提供手动重试入口。
- **后台标签页 GPU 让位与前台恢复**：页面切至后台 `12s` 后自动暂停并释放 GPU 算力（`visibilitychange`），切回前台瞬间自动恢复推流。
- **轻量 WS 心跳保活**：可见状态下每 `25s` 发送 `ping`/`pong`，断线后单定时器有界指数重连（最多 5 次，`1s`–`15s`）。
- **原地新对话**：点击「新对话」（`reset_context` / `new_chat` WS 指令与 `POST /api/v1/session/{id}/reset`）同步打断当前生成、清空上下文并切回 `idle`，无需重建 WebRTC 音视频通道。

---

### Apple M5 & NVIDIA RTX 4090 双平台实测摘要

完整测试方法、TTS/ASR 横评与分档部署推荐详见 [docs/benchmarks.md](benchmarks.md)。

| 测试平台与负载 | 修嘴引擎 | 实测结果 | 选型结论 |
| :--- | :--- | :--- | :--- |
| **Apple M5（32 GB 统一内存 · macOS MPS）** | `MuseTalk 1.5`（`TAESD fp16, bs=4`） | 单跑 **`32.6–34.0 FPS`**；搭配云端 LLM + `Edge-TTS` 或纯 CPU `kokoro_local` 稳跑 **`25.00 FPS`**（推理 `29.5–34.0 FPS`，零断音） | M5 建议 GPU 专供 `MuseTalk 1.5`，TTS（`Edge-TTS` / 纯 CPU `kokoro_local` `RTF 0.58–0.75`）与 ASR（`SenseVoice int8` `0.58 GB` 内存）全放 CPU/云端。 |
| **Apple M5（32 GB 统一内存 · macOS MPS）** | `QuickTalk`（`fp32, bs=1` LSTM） | 单跑 `24.9–25.2 FPS`（`1.34 GB` MPS）；并发本地 4B LLM 降至 `10.3–23.0 FPS` | 显存省、烘焙快，但 Apple Silicon 上吞吐弱于 `MuseTalk 1.5`，且仅限非商用评估。 |
| **NVIDIA RTX 4090（48 GB · CUDA 12.8）** | `MuseTalk 1.5`（`sd-vae fp16, bs=8`） | 单跑 **`92.18 FPS`** · 并发 27B LLM **`44.93 FPS`** · 27B LLM + 1.7B TTS **100% 三并发满载仍稳守 `29.63 FPS`**（最低 `28.87`） | **满载三并发依然高于 25 FPS 实时线**，为 GPU 生产环境默认首选。 |
| **NVIDIA RTX 4090（48 GB · CUDA 12.8）** | `QuickTalk`（`fp32, bs=1` + ROI warp） | 单跑 **`307.53 FPS`** · 并发 27B LLM `43.63 FPS` · 三并发满载降至 `22.03 FPS` | 空载帧率最高，但逐帧串行 LSTM 在重并发下受 GPU 调度排队拖累明显，且仅限非商用评估。 |
| **NVIDIA RTX 4090 本地语音栈** | `Qwen3-TTS-1.7B` / `Qwen3-ASR-0.6B` | TTS **`0.66–0.76s`**（`RTF 0.125–0.143`，TTFB `67 ms`）· ASR **`0.149–0.166s`**（`RTF 0.028–0.032`） | 单张 24–48 GB RTX 4090 可流畅同卡并行全离线四模型栈。 |

---

### 升级指引、破坏性变更与安全提示（从 `0.3.x` 升级）

1. **升级前先备份数据目录**：`cp -a data/ data.backup.<日期>/`。首次启动时 `migrations_runner.py` 会自动生成迁移前备份并依次执行 `0001`–`0005` 迁移。
2. **非回环访问鉴权收紧（涉及公网免密旧部署的破坏性变更）**：
   - 移除旧版 `/admin/login.html` 与 `/admin/setup.html` 流程。
   - 回环地址（`127.0.0.1` / `localhost`）免登直进；绑定非回环地址（如 `0.0.0.0`）时**必须**配置 `TALKALIVE_ADMIN_TOKEN`，否则拒绝启动（请通过 `python -m runtime.server --host 0.0.0.0 --port 8000` 启动，或在使用 `uvicorn` 时显式传入 `TALKALIVE_HOST=0.0.0.0`）。
3. **SSRF 与内存密钥加固（涉及本地声音克隆默认值的破坏性变更）**：
   - `f5_tts` / `qwen3_tts` 默认收紧为 `allow_private_hosts: false`；若调用本机或局域网克隆服务，请显式开启 `allow_private_hosts: true` 或将其主机加入 `allowed_hosts`。
   - API Key 绝不写入 SQLite（仅存 `InMemorySecretStore`），推荐通过白名单环境变量 `api_key_env` 注入以实现重启持久生效。
4. **Docker、Wheel 打包与核心依赖变更**：
   - `Dockerfile` 仅白名单拷贝 3 份配置模板（`emotions.default.json`、`talkalive.example.yaml`、`talkalive.gpu.yaml`），修复 `.dockerignore` 保留 `examples/knowledge` 并拦截 `config/talkalive.local.yaml` 与 `.env*`，且 `CMD` 改为 `python -m runtime.server --host 0.0.0.0 --port 8000`——独立 `docker run` 公网部署须传 `-e TALKALIVE_ADMIN_TOKEN=<强密钥>`，仅限本机回环 `-p 127.0.0.1:8000:8000` 演练时显式传 `-e TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1`。
   - `docker-compose.yml` 默认仅向宿主机 `127.0.0.1` 映射端口，且不再全局透传 `OPENAI_BASE_URL` 误覆盖三个 OpenAI 兼容槽位。
   - `pyproject.toml` 已将 `pillow>=10.2.0` 纳入核心依赖，并将 `runtime/prompts/*.tmpl` 与 `runtime/db/migrations/*.sql` 打入非编辑态 wheel（CI 已升级为在 `/tmp` 下以 `python -I` 实测纯净 `site-packages` 导入、`StudioStore.initialize()` 建表与模板读取）；启用 `kokoro_local` 需安装可选扩展 `pip install -e ".[kokoro]"` 并按需下载权重（`python scripts/download_weights.py --engine kokoro-local --check`）。
5. **双启动模式（CPU 演示 / GPU 全开源免 Key）**：
   - `./scripts/quickstart.sh`（Windows：`.\scripts\quickstart.bat`）默认加载 CPU/Demo 模式（`config/talkalive.example.yaml`）；加 `--gpu` 加载全开源免 Key GPU 基线（`config/talkalive.gpu.yaml`）。后台 SQLite 已保存的默认配置（`is_default=1`）持久化保留，不会被启动脚本覆盖。
6. **待真实密钥人工核验提示**：
   - 全部 25 个内置 Provider 均已通过 `runtime.providers.check --all` 离线契约校验；B 类 8 个云端/自建异构协议（`doubao_stream_*`、`dashscope_*`、`minimax_http_tts`、`funasr_server`、`anthropic_messages`、`dify`）在生产启用前仍需填入真实凭证核验握手、采样率与计费表现。

---

### 致谢

感谢以下优秀开源项目与社区贡献者：
- **[`lipku/LiveTalking`](https://github.com/lipku/LiveTalking)**（Apache-2.0）：`backends/livetalking/` GPU 推流 Worker 上游基座（详见 [NOTICE](../NOTICE)）。
- **[`xinnan-tech/xiaozhi-esp32-server`](https://github.com/xinnan-tech/xiaozhi-esp32-server)**（MIT）：B 类异构 Provider 协议字段与帧结构参考（详见 [NOTICE](../NOTICE) 与 [THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md)）。
- **[`TMElyralab/MuseTalk`](https://github.com/TMElyralab/MuseTalk)**、**[`k2-fsa/sherpa-onnx`](https://github.com/k2-fsa/sherpa-onnx)**、**[`hexgrad/Kokoro-82M`](https://huggingface.co/hexgrad/Kokoro-82M)**、**[`infiniflow/ragflow`](https://github.com/infiniflow/ragflow)**、**FastAPI / Uvicorn / Pydantic** 以及每一位参与测试、压测与反馈的开发者。
