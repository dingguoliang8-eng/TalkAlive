简体中文 | [English](README_EN.md)

# TalkAlive

> **Talk with Real Motion** — 面向实时交互数字人的模块化开源引擎，内置方案 A（5 核心情绪 + 9 态变体轮换）`[emo:*]` 无缝动作编排与 60 秒零显卡冷启动体验。

TalkAlive 采用 **Apache-2.0** 开源协议，将低延迟口型同步推流、LLM 驱动的 `[emo:*]` 情绪状态机与 6 大显式白名单可插拔槽位解耦。你可以在普通 Mac / Linux 笔记本上 **60 秒零显卡** 启动完整交互界面，也可以在生产环境一键切换到 NVIDIA GPU 实时数字人推流。

---

## 效果预览（Demo）

**效果速览 —— 5 核心情绪、4 变体轮换、随时打断回待机（11.5 秒，静音）：**

<video src="https://raw.githubusercontent.com/dingguoliang8-eng/TalkAlive/main/assets/demo/demo-showcase.mp4" width="300" autoplay muted loop playsinline controls></video>

**9 态底片全览 —— idle / welcome / thinking / explain ×4 / nod / happy（7.9 秒，静音）：**

<video src="https://raw.githubusercontent.com/dingguoliang8-eng/TalkAlive/main/assets/demo/demo-9states.mp4" width="300" autoplay muted loop playsinline controls></video>

如视频未自动播放，可点开原片：[效果速览](assets/demo/demo-showcase.mp4) · [9 态全览](assets/demo/demo-9states.mp4)。两段均由仓库内真实 Web Mock 底片剪辑而成，无音频、无第三方素材、零模型权重入仓。

---

## 目录导航

- [效果预览（Demo）](#效果预览demo)

- [60 秒零显卡快速开始（Quickstart）](#60-秒零显卡快速开始quickstart)
- [核心特性与方案 A 架构](#核心特性与方案-a-架构)
- [各方案硬件与资源需求对照表](#各方案硬件与资源需求对照表)
- [6 大可插拔模块槽位](#6-大可插拔模块槽位)
- [中英文双语与语音默认配置](#中英文双语与语音默认配置)
- [部署指南与使用教程入口](#部署指南与使用教程入口)
- [开发与自动化测试](#开发与自动化测试)
- [开源协议与上游致谢](#开源协议与上游致谢)

---

## 60 秒零显卡快速开始（Quickstart）

### 1. 环境前置

- **操作系统**：macOS / Linux（Windows 建议使用 WSL2）
- **Python**：`>= 3.11`（推荐 `3.12`，脚本自动优先使用 `uv`，未安装时自动回落 `python3 -m venv`）
- **可选工具**：`ffmpeg`（仅 Edge-TTS 解码 PCM 推流或使用 `avatar-pack` 制包时需要；纯浏览器 Mock 演示不强依赖）

### 2. 一行无卡冷启动

```bash
git clone <your-talkalive-repo-url>
cd TalkAlive
./scripts/quickstart.sh
```

脚本会默认以 `LIPSYNC_BACKEND=mock`、`ASR_PROVIDER=off`、`TTS_PROVIDER=edge_tts` 启动服务，监听 `http://localhost:8000`（可通过 `TALKALIVE_PORT=8080 ./scripts/quickstart.sh` 自定义端口）。

### 3. 免 Key 体验本地演练

打开浏览器访问 `http://localhost:8000`：

1. 顶部栏默认中文界面，点击右上角 **`中文 / EN`** 可一键切换中英双语界面并持久化到浏览器。
2. 未配置 LLM Key 时，点击顶部提示条或对话区右上角的 **「本地演练」**（英文模式为 **Rehearsal**）：
   - 实时演示方案 A 情绪切换（`welcome` → `explain` 4 变体轮换 → 工具调用 `thinking` → `nod` → `happy` → `idle`）。
   - 演示流式 `[emo:*]` 控制标签与 Emoji 净化（只驱动动作，绝不进入字幕与 TTS）。
   - 随时点击底部 **`⏹ 打断`**，立即取消当前播报并秒级回退到呼吸待机态（`idle`）。

### 4. 接入任意 OpenAI 兼容 LLM

**方式 A（推荐，界面即填即用，仅存内存不落盘）**：点击页面右上角 **「LLM 设置」**，填写 `Base URL`、`Model` 与 `API Key`（本地 Ollama 可留空 Key）。

**方式 B（环境变量启动）**：

```bash
# OpenAI
export OPENAI_BASE_URL="https://api.openai.com/v1"
export OPENAI_API_KEY="sk-your-key"
export OPENAI_MODEL="gpt-4o-mini"

# DeepSeek 示例
# export OPENAI_BASE_URL="https://api.deepseek.com/v1"
# export OPENAI_MODEL="deepseek-chat"

# 通义千问 Qwen 示例
# export OPENAI_BASE_URL="https://dashscope.aliyuncs.com/compatible-mode/v1"
# export OPENAI_MODEL="qwen-plus"

# 本地 Ollama 示例（免 Key）
# export OPENAI_BASE_URL="http://127.0.0.1:11434/v1"
# export OPENAI_MODEL="qwen2.5:7b"

./scripts/quickstart.sh
```

---

## 核心特性与方案 A 架构

```text
Browser (web/ 原生 ES Module · 中英双语切换 · EmotionController · WebRTC / Mock 画布)
   │  HTTP + WebSocket (/ws/chat/{session_id})
   ▼
TalkAlive Runtime (runtime/ FastAPI)
   ├── TurnPipeline（流式对话状态机 · 真流式 LLM 打断 interrupt · 工具调用回调）
   ├── EmotionPrefixParser & EmotionTextFilter（128 字符缓冲上限 · 彻底剥离 [emo:*] 与 Emoji）
   ├── Scheme A 情绪配置（5 核心情绪 + explain 4 变体加权轮换 + 可选 thinking，默认 thinking_trigger_ms=0）
   └── 显式白名单 Registry[T]（6 大可插拔模块槽位）
         ├── 1. ASR       : openai_whisper | sensevoice_local | off         (per-turn)
         ├── 2. LLM       : openai_compat (OpenAI/DeepSeek/Qwen/Ollama/vLLM) (singleton)
         ├── 3. TTS       : edge_tts | openai_tts | off (预留 f5_tts/qwen3_tts) (per-turn)
         ├── 4. LipSync   : mock | livetalking (musetalk-1.5 / wav2lip / quicktalk) (session)
         ├── 5. Knowledge : local_docs (Markdown/JSON BM25 零外置库) | off   (singleton)
         └── 6. Tools     : get_current_time | http_webhook | off            (singleton)
```

**最新方案 A 工程亮点**：
- **5 核心情绪 + 9 态变体轮换**：以 `neutral`、`welcome`、`explain`、`nod`、`happy` 5 大核心语义为主，其中 `explain` 自动在 `explain_base / explain_left / explain_right / explain` 4 套动作变体间按权重（`6:3:3:1`）和防连续重动作规则轮换；`thinking` 作为可选扩展槽，默认 `thinking_trigger_ms=0`（不因普通延迟误触发，仅显式语义或按需开启慢工具阈值触发）。
- **真动态 `idle` 优先**：`skills/avatar-pack` 在存在 `raw/<char>_idle.mp4` 或 `raw/idle.mp4` 时优先保留真动态呼吸待机（`source_kind: raw_dynamic_idle`），仅在缺失时退回程序合成待机（`procedural_idle`）。
- **10 帧 BT.709 `seamlock` 防闪动**：统一显式 BT.709 色域矩阵（`CRF=8`）、首尾 10 帧余弦混合（`seam_lock_frames=10`）加温和端色对齐，以及 25fps 适配器 6 帧端点平滑，根除多代重编码色偏与接缝闪动。
- **端到端流式打断**：前端触发 `interrupt` 后，同步中止后端正在进行的 LLM 流式请求、清空 TTS/PCM 推流队列，并立即切回 `idle`。

---

## 各方案硬件与资源需求对照表

本仓库 **零模型权重入仓**。所有可选 GPU 权重均由用户通过 `scripts/download_weights.py` 按需下载并显式确认上游许可条款。

| 后端方案 | 是否需要 GPU | 显存 VRAM（最低 / 推荐） | 系统内存 RAM | 磁盘空间（权重 + 单人物 9 态烘焙缓存） | 大致性能与适用场景 | 许可与商用边界 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`mock`** | 否（纯 CPU） | 0 GB | ≥ 1 GB（推荐 2 GB） | 权重 0 GB + 演示素材 < 50 MB | 25fps 画布/循环预览；60 秒冷启动、前端与对话状态机联调 | **Apache-2.0**，零权重，可自由商用 |
| **`musetalk-1.5`** | 是（NVIDIA CUDA） | 6 GB / 8–12 GB+（实测常驻约 3.3–5 GB） | ≥ 8 GB（推荐 16 GB） | 权重约 4.0–4.5 GB + 9 态烘焙约 1.8–2.5 GB | ≥ 25fps 实时推流（高端卡可达 40–50fps），画质与口型最均衡，**GPU 默认推荐** | 代码 MIT；商用前须自行核验 HDTF 与 `face-parsing`（CelebAMask-HQ）训练数据条款 |
| **`wav2lip-256`** | 是（NVIDIA CUDA） | 4 GB / 6 GB+ | ≥ 8 GB | 权重约 0.5 GB + 9 态烘焙约 0.8–1.2 GB | 推理极快（约 6–10ms/帧），适合低显存研究验证；256 分辨率唇周易有细节软化 | **仅限非商用研究**（LRS2 数据集非商用限制） |
| **`wav2lip-384`** | 是（NVIDIA CUDA） | 6 GB / 8 GB+ | ≥ 8 GB | 权重约 0.6 GB + 9 态烘焙约 1.2–1.8 GB | 约 12–18ms/帧，嘴部清晰度明显高于 256，适合非商用高清晰度实验 | **仅限非商用研究**（LRS2 数据集非商用限制） |
| **`quicktalk`** | 是（NVIDIA CUDA） | 8 GB / 12 GB+ | ≥ 12 GB（推荐 16 GB） | 权重约 2.5–3.5 GB（含 HuBERT）+ 9 态烘焙约 1.5–2.2 GB | 25fps 实时口型，默认禁用，须显式 `ENABLE_QUICKTALK=1` 开启 | **仅限学习与非商用研究**（无明确商用权重授权 + 依赖非商用 InsightFace） |

**可选组件额外资源开销参考**：
- **本地 `sensevoice_local` ASR**：额外约 1–2 GB RAM（CPU 模式）或 ~1.5 GB VRAM（GPU 模式），磁盘约 1 GB。
- **本地 Ollama LLM（7B/8B 4-bit 量化）**：额外约 6–8 GB VRAM（或 ≥ 8 GB 系统/统一内存），磁盘约 4–5 GB。
- **外接云端 LLM / `edge_tts` / `openai_tts` / `openai_whisper`**：本地额外显存 `0 GB`、内存 `< 100 MB`，仅需稳定网络出站。

完整许可清单见 [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) 与 [NOTICE](NOTICE)。

---

## 6 大可插拔模块槽位

| 槽位 | 生命周期 | 内置实现 | 关闭方式 |
| :--- | :--- | :--- | :--- |
| **ASR** | 每轮 `create()` | `openai_whisper`、`sensevoice_local` | `asr.enabled=false`（`off`） |
| **LLM** | 应用单例 | `openai_compat`（OpenAI / DeepSeek / Qwen / Ollama / vLLM） | 必选（支持本地或云端） |
| **TTS** | 每轮 `create()` | `edge_tts`（免 Key 默认）、`openai_tts`（预留 `f5_tts`、`qwen3_tts`） | `tts.enabled=false`（`off`） |
| **LipSync** | 会话级 | `mock`（CPU 默认）、`livetalking`（GPU Worker 客户端） | 无法连通时前端自动回落 `mock` |
| **Knowledge** | 应用单例 | `local_docs`（零外置库 Markdown/JSON BM25 检索） | `knowledge.enabled=false`（`off`） |
| **Tools** | 应用单例 | `get_current_time`、`http_webhook` | `tools.enabled=false`（`off`） |

---

## 中英文双语与语音默认配置

- **主语言默认中文**：默认配置（`config/talkalive.example.yaml`、`runtime/config.py`、`runtime/prompts/emotion.tmpl`）以中文口语为主，默认 TTS 语音为 **`zh-CN-XiaoxiaoNeural`**，默认 Whisper 语言为 `zh`。
- **英文开箱切换**：
  - Web 前端右上角点击 **`中文 / EN`** 即时切换界面语言与本地演练台词（支持 `lang=zh|en`）。
  - 英文语音只需设置环境变量或修改配置中的 `tts.edge_tts.voice`：
    ```bash
    # 切换英文女声（Aria）或英文男声（Guy）
    EDGE_TTS_VOICE=en-US-AriaNeural ./scripts/quickstart.sh
    # 或 EDGE_TTS_VOICE=en-US-GuyNeural ./scripts/quickstart.sh
    ```
  - 如使用 `openai_tts`，默认多语言音色 `alloy`（亦可选 `nova`、`shimmer` 等）可同时播报中英文。

---

## 部署指南与使用教程入口

- **完整部署指南（CPU 无卡演示 + NVIDIA GPU Docker Compose / 裸机 + 权重下载 + 离线烘焙 + 公网 WebRTC/HTTPS）**：
  - 中文版：[docs/deployment.md](docs/deployment.md)
  - English：[docs/deployment_en.md](docs/deployment_en.md)
- **完整使用教程（6 大槽位配置 + 方案 A `[emo:*]` 调优 + `skills/avatar-pack` 定制自有数字人 + 常见排查）**：
  - 中文版：[docs/usage.md](docs/usage.md)
  - English：[docs/usage_en.md](docs/usage_en.md)
- **AI 编码助手 / 开发者协作规范**：[AGENTS.md](AGENTS.md)
- **`avatar-pack` 9 态制包技能文档**：[skills/avatar-pack/README.md](skills/avatar-pack/README.md) · [skills/avatar-pack/SKILL.md](skills/avatar-pack/SKILL.md)

### GPU 生产部署速览（Docker Compose）

```bash
# 1. 下载并校验 MuseTalk 1.5 权重（自动展示许可条款并落盘到 ./weights -> 容器 /app/models）
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights --check

# 2. 离线烘焙 9 态数字人资产到 ./data/avatars
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk \
  --worker-root ./backends/livetalking --models-dir ./weights --output-dir ./data/avatars

# 3. 启动 GPU Worker + TalkAlive Runtime
docker compose --profile gpu up -d --build
curl http://127.0.0.1:8000/api/v1/health
```

---

## 开发与自动化测试

```bash
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e ".[dev]" -e "./skills/avatar-pack"

# Python 全量单元测试（含 Runtime、双语演练、LiveTalking 补丁与 avatar-pack 门禁）
pytest -v

# 前端状态机与流式标签过滤器单元测试
node --test tests/test_emotion_controller.mjs
```

---

## 开源协议与上游致谢

- TalkAlive 核心代码遵循 **Apache License, Version 2.0** 协议开源（详见 [LICENSE](LICENSE)）。
- `backends/livetalking/` 下的 GPU 推流 Worker 基于 [lipku/LiveTalking](https://github.com/lipku/LiveTalking)（Apache-2.0）精简与适配，公开演示时请按上游约定致谢 `LiveTalking`。
