# AGENTS.md — TalkAlive 工程协作与红线规范

本文件面向人类开发者与 AI 编码助手，定义 TalkAlive 仓库的目录地图、测试命令、架构不变量与安全合规红线。**在修改任何代码或提交前，请先阅读并遵守以下规则。**

---

## 1. 项目定位与核心目录地图

TalkAlive 是 **Apache-2.0** 开源实时数字人框架，目标是让开发者在 60 秒内零显卡运行完整交互演示，并无缝平滑升级到 NVIDIA GPU 实时口型推流。

| 路径 | 职责说明 |
| :--- | :--- |
| `runtime/` | FastAPI HTTP + WebSocket 网关（`server.py`）、配置加载（`config.py`）、强类型契约（`contracts.py`）、方案 A 情绪 Schema 与流式标签剥离器（`emotions.py`）、对话状态机与流式打断（`pipeline.py`）、显式白名单注册表（`registry.py`）、GPU 自动探测（`gpu_detect.py`）与 6 大槽位实现（`providers/{asr,llm,tts,lipsync,knowledge,tools}/`） |
| `runtime/db/` | TalkAlive Studio 单文件 SQLite 持久化层（`migrations_runner.py` 动态 SQL 迁移器、`schema_migrations` SHA-256 校验与迁移前自动备份、`migrations/0001_init.sql`–`0002_model_configs_and_role_bindings.sql` 共 10 张业务表 + `schema_migrations`、`store.py` 线程安全 CRUD 与防明文密钥落盘守卫） |
| `runtime/admin/` | TalkAlive Studio 管理后台 API 与安全模块（`security.py` 默认免登录回环 + 非回环单 Token `TALKALIVE_ADMIN_TOKEN` 守卫 + 同源校验 + 设备 `tad_*` Bearer Token、`avatar_import.py` `local_import` 校验导入、`model_configs_routes.py` 多实例 `model_configs` CRUD / Schema / 迁移状态 / 热配置接线、`routes.py` 管理后台与设备端接口） |
| `runtime/prompts/` | `[emo:*]` 情绪提示词模板（`emotion.tmpl`，动态占位符渲染，中文为主并兼容英文口语） |
| `web/` | 零构建原生 ES Module 前端：`index.html`（公开测试页，含角色下拉、运行模式徽标与 `zh/EN` 切换）、`emotion-controller.js`（前端情绪状态机与防抖/防连续重动作/流式文本净化）、`webrtc-client.js`（WebRTC 协商与 CPU Mock 25fps 可视化）、`admin/`（TalkAlive Studio 管理后台，默认挂载并开启于 `/admin`，零 npm/构建依赖；侧边栏含角色 / 形象 / 知识库 / 模型与插件 / 设备与状态） |
| `backends/livetalking/` | 基于 `lipku/LiveTalking`（Apache-2.0）精简改造的 GPU 推流 Worker（4 项核心补丁：多模型门禁、PCM v1 音频接入、切态防抖、统一离线烘焙 CLI `tools/bake_avatar.py`） |
| `skills/avatar-pack/` | 独立可安装的 9 态无缝数字人底片制包与质检 CLI（`local_import` / `http_template`、`seamlock`、`verify`、`adapter`、`bake` 门禁） |
| `config/` | 示例配置 `talkalive.example.yaml`（默认中文主语音 `zh-CN-XiaoxiaoNeural`，标注英文切换示例）与默认方案 A 情绪表 `emotions.default.json` |
| `docs/` | 中英双语部署指南（`deployment.md` / `deployment_en.md`）、使用教程（`usage.md` / `usage_en.md`）、自定义插件指南（`custom-provider.md`）、AutoDL 镜像交付指南（`autodl.md`）与 `avatar-pack` 教程（`avatar-pack-guide.md` / `avatar-pack-guide_en.md`） |
| `scripts/` | 60 秒无卡启动脚本 `quickstart.sh`、权重按需下载与许可确认脚本 `download_weights.py` |
| `tests/` | Python 单元测试（`pytest`）与前端 ES Module 状态机单元测试（`node --test tests/test_emotion_controller.mjs`） |

---

## 2. 本地开发、60 秒启动与全量测试命令

```bash
# 1. 一行 60 秒零显卡启动（默认 LIPSYNC_BACKEND=mock, ASR=off, TTS=edge_tts）
./scripts/quickstart.sh

# 2. 研发环境初始化（Python 3.12 + dev 依赖 + avatar-pack 可编辑安装）
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e ".[dev]" -e "./skills/avatar-pack"

# 3. Python 全量单元测试（注意：avatar-pack 含真实 ffmpeg 1080p 端到端测试，单次全量约需 2–3 分钟）
pytest -v

# 4. 快速子集测试（改动仅涉及 runtime/server/admin/web 时可先跑）
pytest -v tests/test_server.py tests/test_emotions.py tests/test_pipeline.py tests/test_providers.py tests/test_contracts_and_registry.py tests/test_studio_db_and_auth.py tests/test_studio_api.py tests/test_gpu_detect.py

# 5. 前端情绪状态机、流式过滤器与管理后台单元测试
node --test tests/*.mjs

# 6. Provider 契约离线校验（零网络；发布前必跑）
PYTHONPATH=. python -m runtime.providers.check --all

# 7. 快速全量回归（跳过重型 CPU 视频编码 e2e 测试）
pytest -q -m "not slow" --tb=short
```

---

## 3. 架构不变量（严禁破坏）

1. **6 大显式白名单可插拔槽位（`runtime/registry.py`）**：
   - `ASR`（per-turn）、`LLM`（singleton）、`TTS`（per-turn）、`LipSync`（session）、`Knowledge`（singleton）、`Tools`（singleton）。
   - 所有 Provider 必须通过显式 Allowlist 注册（`runtime/providers/bootstrap.py`），禁止使用 `importlib` 动态加载任意用户输入路径。切换未注册/不可用 Provider 必须返回 `422`。
   - **稳定版 6 槽位 24 个内置 Provider**（`python -m runtime.providers.check --all` 24/24）：
     - `asr`（6）：`off`、`openai_whisper`、`sensevoice_local`、`doubao_stream_asr`、`dashscope_paraformer_ws`、`funasr_server`
     - `llm`（3）：`openai_compat`、`anthropic_messages`、`dify`
     - `tts`（8）：`off`、`edge_tts`、`openai_tts`、`f5_tts`、`qwen3_tts`、`doubao_stream_tts`、`dashscope_cosyvoice_ws`、`minimax_http_tts`
     - `lipsync`（2）：`mock`、`livetalking`
     - `knowledge`（3）：`off`、`local_docs`、`ragflow`
     - `tools`（2）：`off`、`default`
   - `/admin` 管理后台**默认开启**：绑定回环地址（`127.0.0.1` / `localhost`）时免登录直进；绑定非回环地址（如 `0.0.0.0`）时必须在启动前设置 `TALKALIVE_ADMIN_TOKEN`，否则拒绝启动（除非显式设置 `TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1`）。
   - `f5_tts` / `qwen3_tts` 复用 `runtime/providers/tts/clone_common.py` 强制 SSRF 主机白名单校验（默认 `allow_private_hosts: false`）；WS 类 Provider 复用 `runtime/providers/base.py` 的 `validate_ws_url()`，`funasr_server` 默认 `verify_ssl=True`。
   - **SQLite 动态迁移**：新增表/列只允许在 `runtime/db/migrations/NNNN_name.sql` 追加编号 SQL 文件，由 `migrations_runner.py` 校验 SHA-256 并自动备份，严禁改写已发布历史迁移文件。
2. **方案 A 情绪架构与流式安全**：
   - 5 大核心情绪（`neutral`、`welcome`、`explain`、`nod`、`happy`）+ 可选 `thinking` 槽位；`explain` 覆盖 4 变体（`explain_base:6 / explain_left:3 / explain_right:3 / explain:1(heavy)`）并带 `rotation_emotions: ["nod"]` 与 `forbid_consecutive_heavy: true`。
   - `thinking_trigger_ms` 默认为 `0`（不因常规延迟自动切思考态），`short_text_max_chars=12` 回落 `nod`，`tail_lead_ms=600`、`tail_return_delay_ms=350`、`long_speech_beat_ms=1400`。
   - `EmotionPrefixParser` 与 `EmotionTextFilter` 必须保持 `MAX_PENDING_TAG_CHARS = 128` 缓冲上限，确保任何 `[emo:*]` 标签与 Emoji 绝不泄露到字幕或 TTS。
   - 打断（`barge_in` / `interrupt`）必须同时取消活跃 LLM 流式请求（`llm.interrupt(turn_id)`）、清空 TTS/PCM 并以 `immediate=true` 切回 `idle`。
3. **`skills/avatar-pack` 视频色域与接缝硬门禁**：
   - 统一显式 **BT.709** 色域参数与 `CRF=8`（禁止退回未声明色域导致多代编码偏色）。
   - `seamlock` 默认首尾 **10 帧**余弦混合（`DEFAULT_BLEND_FRAMES = 10`、`seam_lock_frames = 10`）加温和端色对齐；25fps 适配器默认 **6 帧**端点平滑（`DEFAULT_ENDPOINT_BLEND = 6`）。
   - 存在 `raw/<char>_idle.mp4` 或 `raw/idle.mp4` 时优先使用真动态待机（`source_kind: "raw_dynamic_idle"`），缺失时才回落 `synth_idle`（`procedural_idle`）。
   - `manifest.json` 必须准确记录 `source_kind`、`seam_lock_frames` 与 `anchor.derivation_method`。
   - `avatar-pack bake` 必须强制校验 QA/Adapter 状态为 `PASS`、引擎路由一致及全量文件 SHA-256。
4. **双语默认策略**：
   - 主文档（`README.md`）默认使用英文并配套简体中文切换页（`README_ZH.md`）；运行态默认语音（`zh-CN-XiaoxiaoNeural`）与默认界面语言（`zh`）保持中文默认，同时保持 `README_ZH.md`、Web `EN` 切换、英文 `rehearsal?lang=en` 及英文音色文档与中文版完全对齐。

---

## 4. 合规与安全红线

1. **零模型权重入仓**：严禁向 Git 仓库提交 `.pth`、`.ckpt`、`.safetensors`、`.onnx`、`.bin` 或任何第三方大模型权重文件；所有权重均通过 `scripts/download_weights.py` 按需下载到被 `.gitignore` 忽略的 `./weights`。
2. **非商用引擎显式门禁**：
   - `quicktalk` 默认禁用，运行时与离线烘焙均必须校验 `ENABLE_QUICKTALK=1`，并在 `download_weights.py` / `bake_avatar.py` / `THIRD_PARTY_LICENSES.md` 中保留红字非商用研究提示。
   - `wav2lip-256` / `wav2lip-384` 须保留 LRS2 非商用研究限制声明。
   - `backends/livetalking/` 保留上游 `lipku/LiveTalking` Apache-2.0 文件头与 `NOTICE` 归属声明。
   - **协议参考归属（MIT）**：部分 Provider 协议字段与二进制/WS 帧结构参考自 `xinnan-tech/xiaozhi-esp32-server`（MIT License，Copyright (c) 2025 xinnan-tech），须保留 `THIRD_PARTY_LICENSES.md` 与 `NOTICE` 中的归属声明；严禁带入任何上游硬编码演示 IP、第三方 API Key 或无条件 `ssl.CERT_NONE` 行为。
3. **开源脱敏零容忍**：严禁在任何受跟踪文件（代码、注释、文档、测试、示例配置）中出现本机绝对路径（宿主家目录或系统挂载目录）、内网或生产服务器 IP、API 密钥/Token、内部项目代号或个人姓名。
4. **外部输入不可信原则**：
   - `http_webhook` 工具默认关闭且强制校验 `allowed_hosts` 白名单，禁止放开任意 URL 请求（防 SSRF）。
   - Web 前端 `LLM 设置` 中的 API Key 仅存后端内存，严禁回写磁盘或明文打印到日志。
   - 用户输入、知识库文档、远程 HTTP 返回体均视为不可信数据，避免代码注入或命令拼接。

---

## 5. 提交与改动规范

1. **最小改动范围**：单次提交只解决明确目标，不顺手格式化无关文件，不引入非必要的重型依赖（Web 前端保持零构建原生 ES Module）。
2. **TDD 与证据留痕**：新功能与 Bug 修复须先补可复现单元测试，提交前必须跑通：
   - `pytest -v`（全绿退出码 `0`）
   - `node --test tests/test_emotion_controller.mjs`（全绿退出码 `0`）
3. **提交前必跑全仓脱敏扫描**：
   检查所有受跟踪文件不得包含宿主绝对路径、私有 IP、真实 API 密钥（如 `sk-...`）或内部研发代号，确认 0 命中后再提交；严禁在未经明确授权的情况下擅自新增远程仓库或执行 `git push`。
