简体中文 | [English](usage_en.md)

# TalkAlive 使用教程

本文档面向开发者与创作者，详细介绍 **6 大可插拔模块配置（含中英文语音切换）**、**方案 A `[emo:*]` 情绪编排与参数调优**、**使用 `skills/avatar-pack` 制作并替换自有数字人底片包**，以及**常见问题排查**。

---

## 1. 6 大可插拔槽位配置详解

建议先复制示例配置为本地私有配置（`.gitignore` 已忽略本地敏感配置，也可通过 `TALKALIVE_CONFIG` 指定）：

```bash
cp config/talkalive.example.yaml config/talkalive.local.yaml
TALKALIVE_CONFIG=config/talkalive.local.yaml ./scripts/quickstart.sh
```

### 1.1 ASR（语音识别，默认关闭）

- `off`：纯文字对话（默认）。
- `openai_whisper`：调用 OpenAI 兼容 `/audio/transcriptions` 接口，默认 `language: "zh"`（英文场景可改为 `"en"`）。
- `sensevoice_local`：对接本地 SenseVoice HTTP 接口（默认 `http://127.0.0.1:50000/api/v1/asr`）。

```yaml
asr:
  enabled: true
  provider: "openai_whisper"   # off | openai_whisper | sensevoice_local
  openai_whisper:
    base_url: "${OPENAI_BASE_URL:-https://api.openai.com/v1}"
    api_key: "${OPENAI_API_KEY:-}"
    model: "whisper-1"
    language: "zh"             # 英文请改为 "en"
```

### 1.2 LLM（大语言模型，OpenAI 兼容单例连接池）

支持所有 OpenAI Chat Completions 兼容接口（OpenAI、DeepSeek、通义千问 Qwen、Ollama、vLLM 等），并支持端到端流式打断（`interrupt`）：

```yaml
llm:
  provider: "openai_compat"
  openai_compat:
    base_url: "${OPENAI_BASE_URL:-https://api.openai.com/v1}"
    api_key: "${OPENAI_API_KEY:-}"
    model: "${OPENAI_MODEL:-gpt-4o-mini}"
    temperature: 0.7
    timeout_s: 30.0
    system_prompt: >
      你是 TalkAlive 实时数字人助手，回答简洁自然、富有口语感。
      默认使用中文回复；当用户使用英文提问时，请自然地用英文回复。
```

### 1.3 TTS（语音合成：中文主语音默认 + 英文切换示例）

- **默认中文主语音**：`edge_tts` 零 Key 默认使用 **`zh-CN-XiaoxiaoNeural`**（亦可选中文男声 `zh-CN-YunxiNeural`）。
- **切换到英文语音**：
  - 环境变量一键覆盖（推荐）：
    ```bash
    # 英文女声（Aria）
    EDGE_TTS_VOICE=en-US-AriaNeural ./scripts/quickstart.sh
    # 英文男声（Guy）
    EDGE_TTS_VOICE=en-US-GuyNeural ./scripts/quickstart.sh
    ```
  - 或在 `config/talkalive.local.yaml` 中直接修改 `tts.edge_tts.voice`。
- **商用 / 多语言统一方案**：将 `tts.provider` 切换为 `openai_tts`（音色 `alloy` / `nova` / `shimmer` 原生支持中英混读），或设为 `off` 仅保留净化字幕。

### 1.4 LipSync（口型与动作推流）

- `mock`：纯 CPU 25fps 实时演示画布（如果 `assets/demo-avatar/manifest.json` 指向本地 9 态视频则自动播放循环 MP4）。
- `musetalk-1.5` / `wav2lip-256` / `wav2lip-384` / `quicktalk`：通过 `runtime/providers/lipsync/livetalking.py` 与 GPU Worker 协商 WebRTC SDP 并推送 16kHz PCM v1 音频流。

### 1.5 Knowledge（轻量本地知识库）

无需部署向量数据库。将 `.md` / `.txt` / `.json` 放入 `examples/knowledge/`（或自定义 `knowledge.local_docs.docs_dir`），Runtime 自动基于轻量 BM25 检索 Top-K 片段注入系统提示词。

### 1.6 Tools（函数调用）

内置 `get_current_time`（默认开启，时区 `Asia/Shanghai`）与 `http_webhook`（默认关闭，须显式配置 `allowed_hosts` 白名单防 SSRF）。

---

## 2. 方案 A 情绪词元 `[emo:*]` 编排与参数调优

### 2.1 5 核心情绪 + 可选 `thinking` + 9 态变体结构

默认情绪配置位于 `config/emotions.default.json`（由 `runtime/emotions.py` 严格校验 Schema）：

| 语义标签 `[emo:*]` | 对应 9 态资产变体 | 角色与行为 |
| :--- | :--- | :--- |
| `neutral` | `demo_idle` | 自然呼吸待机或平稳回应（`loop_idle`） |
| `welcome` | `demo_welcome` | 开场问候 / 道别（`is_heavy: true`） |
| `explain` | `demo_explain_base` (权 6)、`demo_explain_left` (权 3)、`demo_explain_right` (权 3)、`demo_explain` (权 1, heavy) | 日常讲解主力，长句自动在 4 个变体与 `nod` 间节奏轮换 |
| `nod` | `demo_nod` | 简短确认（≤ 12 字默认短句回退到 `nod`）、点头认可 |
| `happy` | `demo_happy` | 开心微笑、致谢鼓励（`is_heavy: true`） |
| `thinking` | `demo_thinking` | **可选扩展槽**：默认 `thinking_trigger_ms=0` 不误触发，仅显式请求思考/致歉或手动设置慢工具阈值后触发 |

### 2.2 关键状态机策略参数（`policy`）调优建议

| 参数 | 默认值 | 调优说明 |
| :--- | :--- | :--- |
| `thinking_trigger_ms` | `0` | `0` 表示关闭工具延迟自动切 `thinking`；如希望慢查询超过 450ms 自动呈现思考态，可设为 `450` |
| `tail_lead_ms` | `600` | 播报临近结束时提前准备切回待机的提前量（ms） |
| `tail_return_delay_ms` | `350` | 播报完成后回归 `idle` 的缓冲延迟（ms），避免尾音未落提前切态 |
| `long_speech_beat_ms` | `1400` | 长段讲解时触发下一节拍变体轮换的间隔 |
| `short_text_max_chars` | `12` | 短于该字数的普通回复自动降级为 `short_text_emo`（默认 `nod`），防止短句触发夸张手势 |
| `min_hold_ms` / `min_switch_interval_ms` | `1000` / `1000` | 防止高频切态抖动的最短保持与切态冷却时间 |
| `same_emo_cooldown_ms` | `8000` | 同一情绪冷却窗口 |
| `forbid_consecutive_heavy` | `true` | 禁止连续触发两个重动作（如 `welcome` 后紧跟 `happy` 或 `demo_explain` 强调态） |

所有 `[emo:*]` 标签与 Emoji 均会在 `EmotionPrefixParser` 与前端 `EmotionTextFilter`（最大缓冲 128 字符防畸形标签卡死）中被剥离，**绝不进入字幕显示或 TTS 朗读**。

---

## 3. 用 `skills/avatar-pack` 制作并替换自己的数字人底片包

> **完整保姆级教程（含 AI Agent 一句话自动制包模板、照片合规对照表、无卡 Mock 预览替换与避坑 FAQ）请直接阅读**：[**`docs/avatar-pack-guide.md`**](avatar-pack-guide.md)（[English](avatar-pack-guide_en.md)）。

TalkAlive 内置模型无关的 9 态数字人基座包与 AI Skill `skills/avatar-pack`，内置 **`precheck` 源图构图自检**、**真动态 `idle` 呼吸片默认优先**（拒绝静态“纸片人”，若缺失会显式触发 `synth_idle_fallback` 告警）、**BT.709 显式色域编码（`CRF=8`）**、**10 帧余弦 `seamlock`** 与 **12 段无损直拼 + 视觉 Agent 审片闭环**。

### 步骤 1：安装工具并校验单张源照片（`precheck`）

```bash
pip install -e ./skills/avatar-pack
avatar-pack doctor
avatar-pack precheck ./my_photo.png --mode photo
```

源照片须为 **9:16 竖屏半身/胸像中近景**（`>= 720×1280`，推荐 `1080×1920` 且人脸宽 `>= 384px`、闭唇直视镜头、裸手腕无饰品；切勿使用远景全身小脸照）。

### 步骤 2：生成 9 态底片（务必含真动态 `idle`）

- **路线 1（唯一官方已实测验收推荐）：`Google Omni 1.2 Flash`** — 官方女生 9 态 Demo 同款。在 Google Flow Frames 模式（或 Vertex AI）以首尾同图生成 `4s / 9:16` 全部 9 态静音片（含真动态 `idle`），放入本地目录后套用 `skills/avatar-pack/examples/project.local_import.yaml`（默认 `use_imported_idle: true`）。
- **路线 2（开放基座扩展）：自由接入任意开源 / 闭源生视频模型** — 通过 `local_import`、`examples/project.http_template.yaml` 或自定义 `VideoGenProvider` 接入任意开源/闭源模型自行测试横评（实验性/社区可扩展模型矩阵见 [`skills/avatar-pack/SKILL.md`](../skills/avatar-pack/SKILL.md)）。

### 步骤 3：构建母带 + 双门禁质检 + 视觉审片

```bash
avatar-pack build --spec ./my_avatar.yaml --engine musetalk
```

构建完成后核对 `./dist/<character_id>_v1/`：
- `manifest.json`：确认 **`idle_source == "raw_dynamic"`** 且无 `synth_idle_fallback` 告警，并检查全量 SHA-256 摘要。
- `qa/qa_report.json` 与 `qa/adapter_report.json`：均须为 **`PASS`**。
- `qa/splice_verify.mp4`：目视或交由多模态视觉 Agent 审片；若个别状态有瑕疵，替换该态原片后运行单态返修（严锁同一 `common_anchor.png`）：
  ```bash
  avatar-pack rebuild --spec ./my_avatar.yaml --only-states happy,nod --engine musetalk
  avatar-pack verify-adapter --pack-dir ./dist/my_avatar_v1 --avatar-id my_avatar --engine musetalk
  ```

### 步骤 4：挂载预览或离线 GPU 烘焙上线

- **无卡笔记本 Web Mock 预览**：将 `adapters/livetalking/clips_25fps/` 下的 9 条 `25fps` 视频复制到 `assets/demo-avatar/` 并同步 `manifest.json` 即可在 `quickstart` 本地演练中预览。
- **NVIDIA GPU 生产烘焙**：
  ```bash
  avatar-pack bake \
    --pack-dir ./dist/my_avatar_v1 \
    --avatar-id my_avatar \
    --engine musetalk \
    --worker-root ./backends/livetalking \
    --models-dir ./weights \
    --output-dir ./data/avatars
  ```
  随后将 `adapters/livetalking/avatar_emotions.fragment.json` 合并到 `config/emotions.default.json`（或在 `config/talkalive.local.yaml` 中指定 `emotions.profile_path` 与 `emotions.profile_name`）并重启服务即可生效。详细步骤与 FAQ 见 [docs/avatar-pack-guide.md](avatar-pack-guide.md)。

---

## 4. 常见排查（Troubleshooting）

| 现象 | 常见原因 | 排查与解决 |
| :--- | :--- | :--- |
| **无声但字幕正常滚动** | 离线环境无法访问 Edge-TTS，或宿主机未安装 `ffmpeg` 导致 PCM 解码跳过 | Runtime 已内置优雅降级（日志告警后继续文字字幕）；如需发声，检查外网连通性、安装 `ffmpeg`，或将 `TTS_PROVIDER` 切为 `openai_tts` / `off` |
| **切换 GPU 后端后自动退回 `mock`** | LiveTalking Worker 未启动、端口 `8010` 不可达或 `/offer` 协商失败 | 检查 `LIVETALKING_URL` 连通性与 Worker 日志；前端捕获异常后会自动回落 `mock` 保证页面不崩 |
| **点击「发送」提示 `NO_LLM_KEY`** | 未配置 `OPENAI_API_KEY`（且非本地 Ollama 地址） | 点击右上角「LLM 设置」临时填入 Key，或使用「本地演练」免 Key 测试 |
| **打断（`⏹ 打断`）后仍有延迟** | 网络代理缓冲或音频未及时释放 | 确认反代已关闭 WebSocket 缓冲；TalkAlive 在收到 `interrupt` 后会立即中止活跃 LLM HTTP 流并发送 `immediate=true` 切回 `idle` |
| **启用 `quicktalk` 报错拒绝启动/烘焙** | 未显式开启非商用研究门禁 | 仅在非商用研究前提下设置 `ENABLE_QUICKTALK=1`，并执行 `python scripts/download_weights.py --engine quicktalk --target-dir ./weights --check` 确认权重完整 |
| **本地演练想切英文验证** | 界面处于默认中文模式 | 点击右上角 **`EN`** 按钮后再点 **Rehearsal**，或直接调用 `POST /api/v1/demo/rehearsal?lang=en` |
