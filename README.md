<div align="center">

# TalkAlive

### **Talk with Real Motion — 让实时交互数字人真正“活”起来**

[![License](https://img.shields.io/badge/License-Apache%202.0-38bdf8.svg?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776ab.svg?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![Quickstart](https://img.shields.io/badge/Zero--GPU%20Quickstart-60s-34d399.svg?style=flat-square)](#-60-秒零显卡快速开始)
[![GPU Verified](https://img.shields.io/badge/RTX%204090%20D-25fps%20WebRTC-76b900.svg?style=flat-square&logo=nvidia&logoColor=white)](#-实机效果演示demo)
[![LipSync](https://img.shields.io/badge/LipSync-5%20Backends-818cf8.svg?style=flat-square)](#-硬件与修嘴引擎选型对照)
[![Motion](https://img.shields.io/badge/Motion-Scheme%20A%209--State-fb7185.svg?style=flat-square)](#-核心亮点与痛点解法)

**简体中文** | [English](README_EN.md)

[效果演示](#-实机效果演示demo) · [核心亮点](#-核心亮点与痛点解法) · [系统架构](#️-系统架构) · [60 秒快速开始](#-60-秒零显卡快速开始) · [硬件选型](#-硬件与修嘴引擎选型对照) · [使用场景](#-典型使用场景) · [部署文档](#-部署指南与文档入口)

</div>

---

**TalkAlive** 是一款基于 **Apache-2.0** 协议的模块化实时交互数字人引擎。它将 **低延迟 WebRTC 口型同步推流**、**LLM 流式 `[emo:*]` 情绪动作编排** 与 **6 大显式白名单可插拔槽位** 彻底解耦：

- 💻 **普通 Mac / Linux 笔记本 60 秒零显卡冷启动**：免 GPU、免 API Key 即可跑通完整 Web 交互界面、9 态情绪编排与流式字幕净化。
- 🚀 **一键切换 NVIDIA GPU 生产推流**：内置 MuseTalk 1.5 / Wav2Lip-256 / Wav2Lip-384 / QuickTalk 统一适配，RTX 4090 D 实测 **25fps 实时 WebRTC、首情绪响应 ~850ms、常驻显存 ~3.4 GB**。

---

## 🎬 实机效果演示（Demo）

> 下方为 **RTX 4090 D 实机全链路实录**（`MuseTalk 1.5` 实时修嘴 + `Edge-TTS` 中文自然女声 + 本地大模型流式对话 + 25fps WebRTC 推流）。所有 `[emo:*]` 情绪标签在流式阶段自动剥离，仅驱动动作状态机，绝不进入语音与字幕。

<table>
  <tr>
    <td align="center" width="38%">
      <strong>4090 D 实机说话 &amp; 情绪无缝切态（动态预览）</strong><br/><br/>
      <img src="assets/demo/demo-live-preview.gif" alt="TalkAlive RTX 4090 D 实机动态预览" width="270" />
    </td>
    <td align="center" width="62%">
      <strong>TalkAlive 实时交互 Web 控制台</strong><br/><br/>
      <img src="assets/demo/demo-ui-screenshot.png" alt="TalkAlive Web UI 控制台" width="560" />
    </td>
  </tr>
</table>

### 🔊 完整有声实机演示 & 动作分镜

| 演示视频 | 时长 & 规格 | 展示内容 | 观看入口 |
| :--- | :--- | :--- | :--- |
| **🎙️ 4090 D 实机有声完整演示（推荐）** | 23.9s · 540×960 · 25fps · **含真实人声** | `idle` 呼吸待机 → `welcome` 挥手问候 → `explain` 帧锚点无痕切态讲解 → `happy` 微笑拍手 → 追问句中 **6ms 实时打断回待机** | [▶ 点击观看有声原片 (`demo-live-gpu.mp4`)](assets/demo/demo-live-gpu.mp4) |
| **⚡ 5 核心情绪速览** | 11.5s · 540×960 · 25fps · 静音 | 5 核心情绪 + `explain` 4 变体轮换 + 打断回待机 | [▶ 观看速览 (`demo-showcase.mp4`)](assets/demo/demo-showcase.mp4) |
| **🧩 9 态底片全览** | 7.9s · 540×960 · 25fps · 静音 | `idle` / `welcome` / `thinking` / `explain ×4` / `nod` / `happy` 全部 9 个动作循环 | [▶ 观看全览 (`demo-9states.mp4`)](assets/demo/demo-9states.mp4) |

<details>
<summary>📈 RTX 4090 D 实机实测指标一览（点击展开）</summary>

| 实测项 | 实测结果 |
| :--- | :--- |
| **修嘴引擎** | `musetalk-1.5`（GPU 默认推荐，MIT 代码） |
| **推理帧率与输出** | 稳定 **25fps** 实时 WebRTC 推流（1080×1920 渲染 + 48kHz 立体声音轨） |
| **首字 + 首情绪响应** | **~850 ms**（从提问到 `[emo:welcome]` 动作触发与首字流式返回） |
| **流式打断响应** | **< 50 ms**（同步取消上游 LLM 流、清空 TTS/PCM 队列、立即切回 `demo_idle`） |
| **单卡常驻显存** | **~3.4 GB VRAM**（单 24 GB 卡可轻松并行大模型 + TTS + 多路数字人） |
| **9 态底片无缝门禁** | BT.709 显式色域 + 10 帧 `seamlock` 余弦混合，首尾切点色差 `< 0.22`，零闪动 |

</details>

---

## ✨ 核心亮点与痛点解法

- ⚡ **60 秒零显卡冷启动**：内置免版权 9 态 Web Mock 样例人物与「本地演练」模式，普通笔记本无 GPU、无 LLM Key 也能立刻跑通全界面。
- 🎭 **Scheme A 9 态无缝动作编排**：以 `neutral / welcome / explain / nod / happy` 5 核心情绪为主，`explain` 自动按权重（`6:3:3:1`）在 4 套手势变体间防重复轮换；`thinking` 默认 `thinking_trigger_ms=0` 仅按语义或慢工具触发，告别机械歪头。
- 🧩 **6 大显式白名单可插拔槽位**：ASR、LLM、TTS、LipSync、Knowledge、Tools 全部面向接口解耦，不绑定任何云厂商或闭源 SDK。
- 🎬 **5 套修嘴后端统一接入 + 零权重合规边界**：默认推荐 `musetalk-1.5`，同时支持 `mock`、`wav2lip-256`、`wav2lip-384`、`quicktalk`；仓库**零权重入仓**，下载脚本显式提示各上游协议边界。
- ⏹ **端到端真流式打断（Barge-In）**：前端触发 `interrupt` 后，同步中止后端 LLM 流式 HTTP 请求、清空 TTS/PCM 推流队列，并平滑退回真动态呼吸待机（`idle`）。
- 🛠️ **自带 `avatar-pack` 9 态制包工具链**：把“如何把素材做成不闪动、不色偏、可无缝循环的 9 态数字人包”沉淀为标准 CLI 与 AI Skill（`skills/avatar-pack`）。

| 做实时数字人常见痛点 | 传统开源项目现状 | TalkAlive 解法 |
| :--- | :--- | :--- |
| **上手门槛极高** | 必须先配 CUDA、下 10GB 权重才能看到画面 | **`./scripts/quickstart.sh` 60 秒零显卡启动完整交互** |
| **说话像“僵尸脸”或动作跳帧** | 单段视频硬循环，切动作明显闪屏/色偏 | **Scheme A 9 态变体轮换 + BT.709 10 帧 `seamlock` 零闪动** |
| **情绪标签/Emoji 被念出来** | 正则粗糙，经常把 `[happy]` 或表情读进语音 | **128 字符流式前缀解析器 + 净化过滤器，100% 剥离** |
| **打断不彻底、一直自说自话** | 只停前端音频，后端 LLM/TTS 还在空跑 | **按 `turn_id` 端到端取消 LLM 流 + 清空 PCM 队列 + 秒回 `idle`** |
| **商用协议踩雷** | 混装 LRS2/InsightFace 等非商用权重无提示 | **零权重入仓 + 下载门禁显式标明商用/非商用边界** |

---

## 🏗️ 系统架构

```mermaid
flowchart LR
    subgraph Client["🌐 Browser Web UI (原生 ES Module · 中英双语)"]
        UI["Chat / Subtitles / Barge-In"]
        EC["EmotionController<br/>(N-1 帧锚点防抖)"]
        RTC["WebRTC / Mock 画布"]
    end

    subgraph Runtime["⚙️ TalkAlive Runtime (FastAPI)"]
        TP["TurnPipeline<br/>流式对话状态机 &amp; 真打断"]
        EP["EmotionPrefixParser<br/>剥离 [emo:*] 与 Emoji"]
        REG["6 大可插拔 Registry"]
    end

    subgraph Slots["🧩 6 Pluggable Slots"]
        ASR["1. ASR<br/>Whisper / SenseVoice / off"]
        LLM["2. LLM<br/>OpenAI / DeepSeek / Qwen / Ollama"]
        TTS["3. TTS<br/>Edge-TTS / OpenAI TTS"]
        KB["5. Knowledge<br/>本地 Markdown BM25"]
        TL["6. Tools<br/>Time / Webhook"]
    end

    subgraph GPU["🚀 4. LipSync GPU Worker (WebRTC + PCM v1)"]
        MT["MuseTalk 1.5 (默认推荐)"]
        W2L["Wav2Lip 256 / 384"]
        QT["QuickTalk (研究可选)"]
    end

    UI <-->|"HTTP / WS (/ws/chat)"| TP
    TP --> EP --> EC
    TP <--> REG
    REG --- ASR & LLM & TTS & KB & TL
    TTS -->|"PCM v1 实时音频流"| GPU
    EC -->|"无缝切态指令"| GPU
    GPU -->|"25fps WebRTC 音视频流"| RTC
```

---

## 🚀 60 秒零显卡快速开始

### 1. 一行冷启动（macOS / Linux / WSL2，需 Python `>= 3.11`）

```bash
git clone https://github.com/dingguoliang8-eng/TalkAlive.git
cd TalkAlive
./scripts/quickstart.sh
```

脚本自动以 `LIPSYNC_BACKEND=mock`、`TTS_PROVIDER=edge_tts` 启动服务并监听 **`http://localhost:8000`**（可通过 `TALKALIVE_PORT=8080` 自定义端口）。

### 2. 免 Key 体验 & 接入任意大模型

打开浏览器访问 `http://localhost:8000`：
1. **免 Key 秒体验**：点击顶部或对话区右上角 **「本地演练」**，立刻观看 5 核心情绪 + 9 态变体轮换、工具调用与随时 **`⏹ 打断`** 回待机；右上角 **`中文 / EN`** 一键切换双语界面。
2. **接入任意 OpenAI 兼容 LLM**：点击右上角 **「LLM 设置」** 即填即用（仅存内存不落盘），或通过环境变量启动：

```bash
# DeepSeek / OpenAI / 通义千问 / 本地 Ollama / vLLM 均可直接接入
export OPENAI_BASE_URL="https://api.deepseek.com/v1"   # 本地 Ollama: http://127.0.0.1:11434/v1
export OPENAI_API_KEY="sk-your-key"                    # 本地 Ollama 可填 local
export OPENAI_MODEL="deepseek-chat"                    # 本地 Ollama: qwen2.5:7b

./scripts/quickstart.sh
```

### 3. NVIDIA GPU 生产部署速览（Docker Compose）

```bash
# 1. 按需下载并校验 MuseTalk 1.5 权重（自动展示上游许可条款，落盘 ./weights）
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights --check

# 2. 离线烘焙 9 态数字人资产到 ./data/avatars
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk \
  --worker-root ./backends/livetalking --models-dir ./weights --output-dir ./data/avatars

# 3. 启动 GPU Worker (:8010) + TalkAlive Runtime (:8000)
docker compose --profile gpu up -d --build
curl http://127.0.0.1:8000/api/v1/health
```

> 裸机双进程部署与公网 WebRTC / HTTPS 配置详见 [完整部署指南](docs/deployment.md)。

---

## 🎯 典型使用场景

| 场景 | 推荐组合 | 核心价值 |
| :--- | :--- | :--- |
| **AI 数字人客服 / 导购** | `MuseTalk 1.5` + `local_docs` 知识库 + `http_webhook` | 接入企业文档，支持实时语音打断、查单工具调用与自然微笑回应 |
| **展厅大屏 / 活动讲解** | `MuseTalk 1.5` + 9 态讲解变体轮换 | 告别循环僵硬感，讲解时自动在基础/左向/右向/强调 4 种手势间平滑切换 |
| **虚拟主播 / 24h 互动直播** | `MuseTalk 1.5` + `Edge-TTS` / 云端 TTS | 实时响应弹幕与观众提问，低延迟 WebRTC 推流输出 |
| **在线教育 / AI 讲师** | `MuseTalk 1.5` + 学科知识库 + 双语语音 | 支持中文主语音与英文一键切换，适配中英双语教学场景 |
| **开源二次开发 / Agent 具身前端** | `mock`（开发期）→ `MuseTalk 1.5`（生产期） | 6 大槽位白名单解耦，笔记本无卡开发调试，上线无缝切 GPU |

---

## 📊 硬件与修嘴引擎选型对照

本仓库 **零模型权重入仓**，所有 GPU 权重均通过 `scripts/download_weights.py` 按需下载并确认许可条款（详见 [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) 与 [NOTICE](NOTICE)）。

| 后端方案 | GPU 要求 | 显存 VRAM（最低 / 推荐） | 系统内存 | 磁盘空间（权重 + 9 态烘焙） | 性能与适用场景 | 许可与商用边界 |
| :--- | :---: | :--- | :--- | :--- | :--- | :--- |
| **`mock`** | 无需 GPU | 0 GB | ≥ 1 GB | 0 GB + 演示底片 < 50 MB | 25fps 循环预览；60 秒冷启动、前端与对话状态机开发 | **Apache-2.0**，可自由商用 |
| **`musetalk-1.5`** | NVIDIA CUDA | 6 GB / 8–12 GB+（实测常驻 ~3.4 GB） | ≥ 8 GB | ~4.2 GB + ~2.0 GB | **≥ 25fps 实时推流**，画质与口型最均衡，**GPU 默认推荐** | 代码 MIT；商用前需自核 HDTF 与 `face-parsing` 条款 |
| **`wav2lip-256`** | NVIDIA CUDA | 4 GB / 6 GB+ | ≥ 8 GB | ~0.5 GB + ~1.0 GB | 极快（~6–10ms/帧），适合低显存研究测试 | **仅限非商用研究**（LRS2 限制） |
| **`wav2lip-384`** | NVIDIA CUDA | 6 GB / 8 GB+ | ≥ 8 GB | ~0.6 GB + ~1.5 GB | ~12–18ms/帧，嘴部清晰度明显高于 256 | **仅限非商用研究**（LRS2 限制） |
| **`quicktalk`** | NVIDIA CUDA | 8 GB / 12 GB+ | ≥ 12 GB | ~3.0 GB + ~1.8 GB | 25fps 实时口型，默认关闭，须设 `ENABLE_QUICKTALK=1` | **仅限学习与非商用研究**（含非商用 InsightFace） |

<details>
<summary>🔌 6 大可插拔模块槽位与中英文语音配置（点击展开）</summary>

### 6 大可插拔模块槽位

| 槽位 | 生命周期 | 内置实现 | 关闭 / 降级方式 |
| :--- | :--- | :--- | :--- |
| **1. ASR** | 每轮 `create()` | `openai_whisper`、`sensevoice_local` | `asr.enabled=false`（`off`） |
| **2. LLM** | 应用单例 | `openai_compat`（OpenAI / DeepSeek / Qwen / Ollama / vLLM） | 必选（支持本地或云端） |
| **3. TTS** | 每轮 `create()` | `edge_tts`（免 Key 默认）、`openai_tts`（预留 `f5_tts`、`qwen3_tts`） | `tts.enabled=false`（`off`） |
| **4. LipSync** | 会话级 | `mock`（CPU 默认）、`livetalking`（GPU Worker 客户端） | 不可达时自动回落 `mock` |
| **5. Knowledge** | 应用单例 | `local_docs`（零外置库 Markdown/JSON BM25 检索） | `knowledge.enabled=false`（`off`） |
| **6. Tools** | 应用单例 | `get_current_time`、`http_webhook` | `tools.enabled=false`（`off`） |

### 中英文双语与语音配置

- **主语言默认中文**：默认中文女声 `zh-CN-XiaoxiaoNeural`（Whisper 语言 `zh`），同时支持英文提问自动英文回复。
- **一键切换英文语音**：
  ```bash
  EDGE_TTS_VOICE=en-US-AriaNeural ./scripts/quickstart.sh
  # 或英文男声：EDGE_TTS_VOICE=en-US-GuyNeural ./scripts/quickstart.sh
  ```

</details>

---

## 📚 部署指南与文档入口

- **完整部署指南（CPU 无卡 / NVIDIA GPU Docker & 裸机 / 权重下载 / 离线烘焙 / 公网 WebRTC）**：[中文版](docs/deployment.md) · [English](docs/deployment_en.md)
- **完整使用教程（6 大槽位配置 / 方案 A `[emo:*]` 调优 / 定制自有数字人 / 常见排查）**：[中文版](docs/usage.md) · [English](docs/usage_en.md)
- **`avatar-pack` 9 态制包工具链与 Skill 文档**：[skills/avatar-pack/README.md](skills/avatar-pack/README.md) · [skills/avatar-pack/SKILL.md](skills/avatar-pack/SKILL.md)
- **AI 编码助手 / 开发者协作规范**：[AGENTS.md](AGENTS.md)

<details>
<summary>🧪 开发与自动化测试命令（点击展开）</summary>

```bash
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e ".[dev]" -e "./skills/avatar-pack"

# Python 全量单元测试（Runtime、双语演练、LiveTalking 补丁与 avatar-pack 门禁）
pytest -v

# 前端情绪状态机与流式标签过滤器单元测试
node --test tests/test_emotion_controller.mjs
```

</details>

---

## 🗺️ Roadmap

- [x] v1.0：60 秒无卡冷启动 + Scheme A 9 态无缝动作编排 + 6 大可插拔槽位 + 5 修嘴后端适配 + `avatar-pack` CLI/Skill + RTX 4090 D 实机验证
- [ ] v1.1：内置 `f5_tts` / `qwen3_tts` 声音克隆插件实装 & 浏览器端双工语音打断（VAD）
- [ ] v1.2：更多免版权多风格官方样例人物包 & PyPI 一键安装发布

---

## 📄 开源协议与上游致谢

- TalkAlive 核心代码遵循 **Apache License, Version 2.0** 协议开源（详见 [LICENSE](LICENSE)）。
- `backends/livetalking/` 下的 GPU 推流 Worker 基于 [lipku/LiveTalking](https://github.com/lipku/LiveTalking)（Apache-2.0）精简与适配，公开演示时请按上游约定致谢 `LiveTalking`。
- 感谢 [TMElyralab/MuseTalk](https://github.com/TMElyralab/MuseTalk) 等优秀开源数字人社区工作。

如果 TalkAlive 对你有帮助，欢迎点一颗 ⭐ **Star** 支持我们持续迭代！
