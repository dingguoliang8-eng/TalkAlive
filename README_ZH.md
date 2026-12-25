<div align="center">

# TalkAlive

### **Talk with Real Motion — 让实时交互数字人真正“活”起来**

[![License](https://img.shields.io/badge/License-Apache%202.0-38bdf8.svg?style=flat-square)](LICENSE)
[![CI](https://github.com/dingguoliang8-eng/TalkAlive/actions/workflows/ci.yml/badge.svg)](https://github.com/dingguoliang8-eng/TalkAlive/actions/workflows/ci.yml)
[![Status](https://img.shields.io/badge/Status-0.x%20快速迭代中-f59e0b.svg?style=flat-square)](#-roadmap)
[![Try Live Demo](https://img.shields.io/badge/在线试玩-零安装浏览器体验-0ea5e9.svg?style=flat-square&logo=googlechrome&logoColor=white)](https://dingguoliang8-eng.github.io/TalkAlive/)
[![Pinokio](https://img.shields.io/badge/Pinokio-一键安装-a855f7.svg?style=flat-square)](#0-零安装浏览器试玩--pinokio-一键启动--ghcr-镜像)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776ab.svg?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![Quickstart](https://img.shields.io/badge/Zero--GPU%20Quickstart-60s-34d399.svg?style=flat-square)](#-60-秒零显卡快速开始)
[![GPU Verified](https://img.shields.io/badge/RTX%204090%20D-25fps%20WebRTC-76b900.svg?style=flat-square&logo=nvidia&logoColor=white)](#-实机效果演示demo)
[![LipSync](https://img.shields.io/badge/LipSync-5%20Backends-818cf8.svg?style=flat-square)](#-硬件与修嘴引擎选型对照)
[![Motion](https://img.shields.io/badge/Motion-Scheme%20A%209--State-fb7185.svg?style=flat-square)](#-核心亮点与痛点解法)

[English](README.md) | **简体中文**

[效果演示](#-实机效果演示demo) · [核心亮点](#-核心亮点与痛点解法) · [系统架构](#️-系统架构) · [60 秒快速开始](#-60-秒零显卡快速开始) · [定制数字人（1 张/零原照）](#-1-张照片或零原照定制你的专属数字人avatar-pack-skill) · [硬件选型](#-硬件与修嘴引擎选型对照) · [动作编排演进](#-下阶段演进三视图多姿态编排--动作驱动表演) · [交流共建](#-社区交流与共建)

</div>

---

> [!NOTE]
> **快速迭代中（`0.x` 早期开发阶段）**：TalkAlive 目前处于高频迭代期，运行时接口、CLI 参数与 `avatar-pack` 资产流水线在正式 `v1.0.0` 定型前均可能持续调整。此前发布的 `v1.0.0` / `v1.1.0` 标签已标注为 `[Early Preview]` 并保留，确保已有外链正常访问；自 **`v0.2.0`** 起，项目统一采用 `0.x` 语义化版本，待核心架构与母包规范稳定后再发正式版 `v1.0.0`。

**TalkAlive** 是一款基于 **Apache-2.0** 协议的模块化实时交互数字人引擎。它将 **低延迟 WebRTC 口型同步推流**、**LLM 流式 `[emo:*]` 情绪动作编排** 与 **6 大显式白名单可插拔槽位** 彻底解耦：

- 🌐 **[浏览器零安装在线试玩](https://dingguoliang8-eng.github.io/TalkAlive/)**：免 Python 后端、免 GPU、免 API Key，打开即测 9 态动作切换、`[emo:*]` 字幕实时净化、`<50ms` 秒回待机打断，并支持可选**纯前端 BYOK 自由对话**（浏览器直连 OpenAI / DeepSeek / OpenRouter / 本地 Ollama，Key 仅存内存不落盘）。
- 💻 **普通 Windows / macOS / Linux 笔记本 60 秒零显卡冷启动**：免 GPU、免 API Key 即可跑通完整 Web 交互界面、9 态情绪编排与流式字幕净化。
- 🚀 **一键切换 NVIDIA GPU 生产推流**：内置 MuseTalk 1.5 / Wav2Lip-256 / Wav2Lip-384 / QuickTalk 统一适配，RTX 4090 D 实测 **25fps 实时 WebRTC、首情绪响应 ~850ms、常驻显存 ~3.4 GB**。

---

## 🎬 实机效果演示（Demo）

> **RTX 4090 D 实机全链路实录**（`MuseTalk 1.5` 实时修嘴 + `Edge-TTS` 中文自然女声 + 本地大模型流式对话 + 25fps WebRTC 推流）。完整呈现 `idle` 呼吸待机 → `welcome` 挥手问候 → `explain` 帧锚点无痕切态讲解 → `happy` 微笑互动 → 追问句中 **6ms 实时打断回待机**；所有 `[emo:*]` 标签在流式阶段自动剥离，绝不进入语音与字幕。

### 🎙️ 4090 D 实机有声完整演示（23.9s · 页内直接播放，建议开启音量 🔊）

https://github.com/user-attachments/assets/5bc543ad-1c2f-43f1-8045-ece5d012bae9

<details>
<summary>⚡ 5 核心情绪速览（11.5s · explain 4 变体轮换 + 打断回待机 · 点击页内播放）</summary>

https://github.com/user-attachments/assets/3feb5c0c-5011-4f7c-aba7-bb5076da791b

</details>

<details>
<summary>🧩 9 态动作底片全览（7.9s · idle / welcome / thinking / explain ×4 / nod / happy · 点击页内播放）</summary>

https://github.com/user-attachments/assets/731cd79f-e976-41b4-a9e4-26c132a18421

</details>

### 🎭 多角色高清成品展厅（6 条完整演示 · 千问原生 1080p & Google Flow 自然 720p）

> 点击任意封面卡片即可播放或下载托管在 [`demo-assets-v1`](https://github.com/dingguoliang8-eng/TalkAlive/releases/tag/demo-assets-v1) 的完整有声成品（统一 `25fps`、`bt709`、`+faststart`）。写实角色采用 `MuseTalk 1.5` 口型同步，3D 角色采用原生动画动嘴对齐音频区间；Google Flow `v2` 全套底片均采用自然 `idle→idle` 全往返（零加速/零倒放）。

#### 千问 / 万相（`wan2.7-i2v` · 原生 `1080×1920`，25fps）

<table>
  <tr>
    <td align="center" width="50%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_showroom_presenter_showcase_1080p.mp4">
        <img src="assets/demo/showcase_v2/qwen_showroom_presenter.webp" alt="千问展厅主播" width="210" />
      </a><br/>
      <b>展厅主播</b><br/>
      <sub>1080×1920 原生 · 32.7s · MuseTalk 1.5</sub><br/>
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_showroom_presenter_showcase_1080p.mp4">▶ 播放 / 下载（8.1 MB）</a>
    </td>
    <td align="center" width="50%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_livestream_host_showcase_1080p.mp4">
        <img src="assets/demo/showcase_v2/qwen_livestream_host.webp" alt="千问带货直播" width="210" />
      </a><br/>
      <b>带货直播</b><br/>
      <sub>1080×1920 原生 · 31.8s · MuseTalk 1.5</sub><br/>
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_livestream_host_showcase_1080p.mp4">▶ 播放 / 下载（11.7 MB）</a>
    </td>
  </tr>
</table>

#### Google Flow（`omni-1.2-flash` · 原生 `720×1280`，25fps，自然 `idle→idle`）

<table>
  <tr>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_livestream_host_showcase_720p_v2.mp4">
        <img src="assets/demo/showcase_v2/gflow_livestream_host.webp" alt="Google Flow 带货直播" width="165" />
      </a><br/>
      <b>带货直播（`GF-LS-A`）</b><br/>
      <sub>720×1280 原生 · 31.9s</sub><br/>
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_livestream_host_showcase_720p_v2.mp4">▶ 8.3 MB</a>
    </td>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_female_showcase_720p_v2.mp4">
        <img src="assets/demo/showcase_v2/gflow_showroom_female.webp" alt="Google Flow 展厅女" width="165" />
      </a><br/>
      <b>展厅女（`GF-SF-D`）</b><br/>
      <sub>720×1280 原生 · 32.3s</sub><br/>
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_female_showcase_720p_v2.mp4">▶ 5.5 MB</a>
    </td>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_male_showcase_720p_v2.mp4">
        <img src="assets/demo/showcase_v2/gflow_showroom_male.webp" alt="Google Flow 展厅男" width="165" />
      </a><br/>
      <b>展厅男（`GF-SM-D`）</b><br/>
      <sub>720×1280 原生 · 33.9s</sub><br/>
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_male_showcase_720p_v2.mp4">▶ 5.3 MB</a>
    </td>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_stylized_3d_showcase_720p_v3.mp4">
        <img src="assets/demo/showcase_v2/gflow_stylized_3d.webp" alt="Google Flow 成年 3D" width="165" />
      </a><br/>
      <b>成年 3D（`GF-3D-D`）</b><br/>
      <sub>720×1280 · 32.0s · 原生动嘴</sub><br/>
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_stylized_3d_showcase_720p_v3.mp4">▶ 4.7 MB</a>
    </td>
  </tr>
</table>

<details>
<summary>🖥️ TalkAlive 实时交互 Web 控制台截图（点击展开）</summary>

<div align="center">
  <img src="assets/demo/demo-ui-screenshot.png" alt="TalkAlive Web UI 控制台" width="760" />
</div>

</details>

<details>
<summary>📈 多显卡实测指标对比 — RTX 4090 D / 魔改 RTX 4090 48GB / A100 40GB &amp; 80GB（点击展开）</summary>

#### 全链路 WebRTC 实机基线（`RTX 4090 D`，`musetalk-1.5`）

| 实测项 | 实测结果 |
| :--- | :--- |
| **修嘴引擎** | `musetalk-1.5`（GPU 默认推荐，MIT 代码） |
| **推理帧率与输出** | 稳定 **25fps** 实时 WebRTC 推流（1080×1920 渲染 + 48kHz 立体声音轨） |
| **首字 + 首情绪响应** | **~850 ms**（从提问到 `[emo:welcome]` 动作触发与首字流式返回） |
| **流式打断响应** | **< 50 ms**（同步取消上游 LLM 流、清空 TTS/PCM 队列、立即切回 `demo_idle`） |
| **单卡常驻显存** | **~3.4 GB VRAM**（单 24 GB 卡可轻松并行大模型 + TTS + 多路数字人） |
| **9 态底片无缝门禁** | BT.709 显式色域 + 10 帧 `seamlock` 余弦混合，首尾切点色差 `< 0.22`，零闪动 |

#### 同口径 `1080×1920` 推理与烘焙对照（`musetalk-1.5`，未改 `backends/livetalking` 代码，2026-12-21）

> 统一测试素材：`assets/demo-avatar/demo_idle.mp4` Lanczos 升至 `1080×1920`（25fps、100 帧），FP16 `UNet + PE + VAE` 推理 + CPU `LANCZOS4 + USM + blend` 回贴全链路。

| 实测指标 | RTX 4090（魔改 48GB · 单卡 128 SM） | A100-SXM4-40GB（108 SM） | A100-SXM4-80GB High-RAM（108 SM） |
| :--- | :--- | :--- | :--- |
| **CUDA / PyTorch / 宿主机** | CUDA 12.8 · PyTorch 2.9.1 · 32 核 / 62.5 GiB（450W） | CUDA 13.0 · PyTorch 2.14.1 · 12 vCPU / 83.5 GiB（400W） | CUDA 13.0 · PyTorch 2.14.1 · 12 vCPU / 167.1 GiB（400W） |
| **离线烘焙（单段 / 预估 9 态）** | **27.2 s** / ~4.1 min（`125.8 MB`） | 64.7 s / ~9.7 min（`127.2 MB`） | 69.5 s / ~10.4 min（`127.2 MB`） |
| **模型冷启动 / 角色加载** | **4.48 s** / 1.98 s | 11.06 s / 4.32 s | 19.51 s / 4.48 s |
| **显存（PyTorch alloc：模型 / `bs=16` 峰值）** | **1.84 GiB** / 3.85 GiB | **1.84 GiB** / 3.85 GiB | **1.84 GiB** / 3.85 GiB |
| **显存（`nvidia-smi` 增量：模型 / `bs=16` 预热）** | 7.24 / 10.79 GiB *(含缓存预留)* | 7.29 / 10.83 GiB *(含缓存预留)* | 7.29 / 10.83 GiB *(含缓存预留)* |
| **`batch_size=1`（GPU / 全链路 FPS · ms/帧）** | **52.6 / 48.6**（`19.0` / `20.6 ms`，**1.94×**） | 16.9 / 15.6（`59.2` / `64.1 ms`，0.62×） | 15.5 / 14.4（`64.4` / `69.6 ms`，0.57×） |
| **`batch_size=2`（GPU / 全链路 FPS · ms/帧）** | **72.4 / 65.7**（`13.8` / `15.2 ms`，**2.63×**） | 29.6 / 26.2（`33.8` / `38.2 ms`，1.05×） | 27.5 / 24.3（`36.4` / `41.1 ms`，0.97×） |
| **`batch_size=4`（GPU / 全链路 FPS · ms/帧）** | **83.8 / 75.1**（`11.9` / `13.3 ms`，**3.00×**） | **49.3 / 40.8**（`20.3` / `24.5 ms`，**1.63×**） | **46.8 / 38.6**（`21.4` / `25.9 ms`，**1.54×**） |
| **`batch_size=8`（GPU / 全链路 FPS · ms/帧）** | **91.6 / 81.5**（`10.9` / `12.3 ms`，**3.26×**） | **74.3 / 56.9**（`13.5` / `17.6 ms`，**2.28×**） | **72.2 / 54.8**（`13.9` / `18.3 ms`，**2.19×**） |
| **`batch_size=16`（GPU / 全链路 FPS · ms/帧）** | **95.1 / 84.3**（`10.5` / `11.9 ms`，**3.37×**） | **95.7 / 69.2**（`10.5` / `14.4 ms`，**2.77×**） | **93.7 / 66.8**（`10.7` / `15.0 ms`，**2.67×**） |
| **CPU 回贴（`LANCZOS4 + USM`）** | **1.34–1.60 ms/帧** | 3.99–4.94 ms/帧 | 4.30–5.21 ms/帧 |
| **4s Whisper 提特征 / 首帧预估（`bs=1`）** | **11.3 ms** / **20.6 ms** | 74.7 ms / 64.6 ms | 138.9 ms / 70.3 ms |
| **进程内打断清队列（20 次 p50）** | **0.009 ms** | 0.027 ms | 0.027 ms |

> **实测结论与调参建议**：
> - 魔改 RTX 4090 48GB 为单卡标准核心（`128 SM`，CUDA 可见显存 `48,499 MiB`），实测时同卡有其他空闲常驻服务占用 `37,081 MiB`（GPU 利用率 `0%`）；单帧算力与标准 4090 一致，翻倍显存的核心价值是同卡共存更大的本地大模型 / ASR / TTS。
> - **A100 40GB 与 80GB 选型与调参**：两张 A100 算力规格相同（108 SM），`bs=16` 纯 GPU 吞吐基本一致（`95.7` vs `93.7 FPS`，追平 4090 的 `95.1 FPS`）；**单跑 TalkAlive 时选 40GB 即可**（除非同卡共存超大 LLM）。切勿使用 `--batch_size 1/2`，建议设 **`--batch_size >= 4`（推荐 `8` / `16`）**。
> - **魔改 4090 48GB 附测（仅限非商用研究）**：`wav2lip-256`（fp32）烘焙 `19.2 s/段`、加载 `0.25 s`、`216 MiB` alloc（`bs=16` 峰值 `1.20 GiB`），全链路 **`205.8 / 260.9 / 266.4 FPS`**（`bs=1 / 4 / 16`）；`wav2lip-384`（fp16）烘焙 `20.2 s/段`、加载 `1.49 s`、`345 MiB` alloc（`bs=16` 峰值 `1.73 GiB`），全链路 **`103.8 / 135.3 / 138.8 FPS`**（`bs=1 / 4 / 8`）。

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
| **上手门槛极高** | 必须先配 CUDA、下 10GB 权重才能看到画面 | **`quickstart.sh` / `quickstart.bat` 60 秒零显卡启动完整交互** |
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

### 双轨数字人方案（`realistic` vs `stylized_3d`）

TalkAlive 在同一套 9 态状态机、流式标签剥离与毫秒级打断引擎上，同时提供**两条互补数字人轨道**：

| 轨道（`avatar_style`） | 9 态底片形态 | 口型模式（`lip_mode`） | 运行方式与帧率 | 适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| **真人写实轨（`realistic`）** | 9 态闭唇静音底片 → 25fps 适配器 | `closed_lips`（`lip_sync_required: true`） | NVIDIA GPU 实时修嘴（`MuseTalk 1.5` / `QuickTalk` / `Wav2Lip`）+ WebRTC | 真人主播、企业展厅导购、写实客服 |
| **3D 卡通 / IP 轨（`stylized_3d`）** | `idle`/`thinking` 闭唇 + 7 态卡通动嘴尾段闭唇回锚 | `animated_talk`（`lip_sync_required: false`） | **免烘焙、不降帧（原生 30/60fps）、零 GPU 浏览器直出**，TTS 播完/打断瞬间回闭唇 `idle` | 品牌吉祥物、盲盒 IP 角色、零显卡终端与网页内嵌 |

---

## 🚀 60 秒零显卡快速开始

### 0. 零安装浏览器试玩 / Pinokio 一键启动 / GHCR 镜像

- **浏览器在线试玩（零安装）**：直接访问 **[TalkAlive Live Demo](https://dingguoliang8-eng.github.io/TalkAlive/)**，纯静态体验 9 态动作切换、中英双语 `[emo:*]` 流式剥离与 `<50ms` 打断回待机。顶栏支持女主播 / 男主播 / 3D 卡通三角色一键切换（放入 `assets/demo-avatar-3d/` 即可在零 GPU 环境下保留原生帧率体验免烘焙 3D 轨）。
- **Pinokio 一键安装（macOS / Windows / Linux）**：打开 [Pinokio](https://pinokio.computer/)，点击 **Discover → Download from URL** 填入 `https://github.com/dingguoliang8-eng/TalkAlive`，随后点击 **Install → Start (Zero-GPU Rehearsal)** 即可一键拉起。
- **GHCR 预构建镜像（零显卡 Runtime）**：
  ```bash
  docker run --rm -p 8000:8000 ghcr.io/dingguoliang8-eng/talkalive:latest
  ```

### 1. 一行冷启动（需 Python `>= 3.11`）

**macOS / Linux / WSL2**

```bash
git clone https://github.com/dingguoliang8-eng/TalkAlive.git
cd TalkAlive
./scripts/quickstart.sh
```

**Windows (PowerShell / CMD)**

```powershell
git clone https://github.com/dingguoliang8-eng/TalkAlive.git
cd TalkAlive
# CMD / 双击友好（自动绕过 PowerShell ExecutionPolicy 限制）
.\scripts\quickstart.bat

# 或直接在 PowerShell 中运行
powershell -ExecutionPolicy Bypass -File .\scripts\quickstart.ps1
```

脚本自动以 `LIPSYNC_BACKEND=mock`、`TTS_PROVIDER=edge_tts` 启动服务并监听 **`http://localhost:8000`**（可通过 `TALKALIVE_PORT=8080` 或 `$env:TALKALIVE_PORT = "8080"` 自定义端口）。

### 2. 免 Key 体验 & 接入任意大模型

打开浏览器访问 `http://localhost:8000`：
1. **免 Key 秒体验**：点击顶部或对话区右上角 **「本地演练」**，立刻观看 5 核心情绪 + 9 态变体轮换、工具调用与随时 **`⏹ 打断`** 回待机；右上角 **`中文 / EN`** 一键切换双语界面。
2. **接入任意 OpenAI 兼容 LLM**：点击右上角 **「LLM 设置」** 即填即用（仅存内存不落盘），或通过环境变量启动：

**macOS / Linux / WSL2 (Bash)**

```bash
# DeepSeek / OpenAI / 通义千问 / 本地 Ollama / vLLM 均可直接接入
export OPENAI_BASE_URL="https://api.deepseek.com/v1"   # 本地 Ollama: http://127.0.0.1:11434/v1
export OPENAI_API_KEY="sk-your-key"                    # 本地 Ollama 可填 local
export OPENAI_MODEL="deepseek-chat"                    # 本地 Ollama: qwen2.5:7b

./scripts/quickstart.sh
```

**Windows (PowerShell)**

```powershell
# DeepSeek / OpenAI / 通义千问 / 本地 Ollama / vLLM 均可直接接入
$env:OPENAI_BASE_URL = "https://api.deepseek.com/v1"   # 本地 Ollama: http://127.0.0.1:11434/v1
$env:OPENAI_API_KEY  = "sk-your-key"                   # 本地 Ollama 可填 local
$env:OPENAI_MODEL    = "deepseek-chat"                 # 本地 Ollama: qwen2.5:7b

.\scripts\quickstart.bat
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

## 🎨 1 张照片或零原照定制你的专属数字人（`avatar-pack` Skill）

想把自己的形象或全新虚拟角色放进 TalkAlive？**别自己手搓单图视频硬塞**，请直接通过内置的 **`skills/avatar-pack`**（AI Agent Skill + 标准 CLI）生产。支持 **1 张正面照（`generate` / `upload`）** 与 **零原照新建虚拟角色（`cast`）** 两种入口，内置 **`/grill-me` 风格逐题访谈**、四层解耦选角提示词、**默认 `4% / 92% / 4%`（可自定义）全身占高精裁对齐**、真动态 `idle→idle` 往返底片、逐像素运动门控 BT.709 `seamlock`、`wan2.7-i2v` 自动 `[3:-1]` 裁边、4 项结构化 QA 门禁与 `SHA256SUMS` 强制含 `manifest.json`。

- **🤖 最省心方式——直接喂给你的 AI Agent 自动制包**：在 **Claude Code / Cursor / Codex / Antigravity / OpenClaw** 中加载 [`skills/avatar-pack/SKILL.md`](skills/avatar-pack/SKILL.md)，发一句话附上你的照片路径（或 1 句角色描述走 `cast`），Agent 自动按每轮 1 题引导确认（随时回「其余默认」一键跳过）→ `precheck` → Step 0 定妆 / 4 选 1 候选四宫格审脸 → 生成 9 态（自然 `idle→idle` 全往返）→ `build` → `verify` → 视觉审片单态返修 → 导出适配器。
- **✅ 双闭源主推路线（实测打通）**：
  - **Google Flow / Gemini**（**官方男女双主播 Demo 同款**）：`nano3` 2K 定妆 + `Google Omni 1.2 Flash` 首尾同图 4s/9:16 静音底片（默认按原生 `720p` 规划，3D 角色建议 25–28 岁成年比例；[`examples/project.google_gflow.yaml`](skills/avatar-pack/examples/project.google_gflow.yaml) / [`examples/project.google_gemini.yaml`](skills/avatar-pack/examples/project.google_gemini.yaml) / [`examples/project.local_import.yaml`](skills/avatar-pack/examples/project.local_import.yaml)）。
  - **阿里云百炼 Wan2.7 全家桶**（**国内直连原生 API**）：`wan2.7-image-pro`（异步 2K 方案 B 双图严格角色隔离防串衣裤 + 5600K 3:1 暗棚立体光）+ `wan2.7-i2v`（4s/1080P 纯中文闭嘴模板，自动 `[3:-1]` 去亮度跳变；[`examples/project.aliyun_dashscope.yaml`](skills/avatar-pack/examples/project.aliyun_dashscope.yaml)）。
- **🎬 内置官方免版权 9 态样例底片包与 3D 一键合成**：仓库内置**两套**官方写实 9 态底片包——默认女主播 [`assets/demo-avatar/`](assets/demo-avatar/manifest.json) 与男主播 [`assets/demo-avatar-male/`](assets/demo-avatar-male/manifest.json)（均对齐 24 条 MuseTalk 1.5 有声演示片与 3 动作随机讲解轮换）；同时配套零 GPU 合成脚本 [`scripts/build_stylized_3d_showcase.py`](scripts/build_stylized_3d_showcase.py)，可将任意 `stylized_3d` 9 态角色包一键规范化为保留原生帧率的网页轻量包并直拼 24 条 Edge-TTS 中英有声片至 `assets/demo-avatar-3d/`（配置示例见 [`examples/project.aliyun_stylized_3d.yaml`](skills/avatar-pack/examples/project.aliyun_stylized_3d.yaml)）。
- **🧩 开放模型无关基座扩展**：通过 `local_import`、`http_template` 或自定义 `VideoGenProvider` 自由接入任意商业或开源生视频模型横评，统一复用 9 态提示词、去重影首尾锁边、闭嘴/纯黑门禁与视觉审片闭环。

<details>
<summary>📐 快速上手代码：零原照选角提示词 &amp; 自定义占高比例精裁（点击展开）</summary>

```python
from avatar_pack.anchor import normalize_fullbody_framing
from avatar_pack.prompts import demo_casting_prompt, load_prompts

# 四层解耦编译选角提示词（默认 头顶 4% / 人物 92% / 脚底 4%）
prompt = demo_casting_prompt(
    load_prompts(),
    background_preset="showroom_bright",       # 可选 studio_light / livestream_warm / hologram_pure_black
    pose_preset="full_body_natural",           # 可选 full_body_folded / half_body_desk / half_body_relaxed
    subject_description="28岁帅气男讲解员，蓝色修身西装",
    framing_ratios=(0.04, 0.92, 0.04),         # 可自定义任意合计 1.0 的三元组，如 (0.06, 0.88, 0.06)
)

# 任意背景通用等比对齐精裁（防纯文生图占高漂移 ±5%–10%）
report = normalize_fullbody_framing(
    "candidate_A.jpg",
    "candidate_A_aligned.png",
    headroom_ratio=0.04,
    target_fill_ratio=0.92,
    footroom_ratio=0.04,
)
```

</details>

👉 **保姆级教程（含 Agent 一句话提示词模板 + 命令行实操 + 避坑 FAQ）**：**[简体中文指南](docs/avatar-pack-guide.md)** · **[English Guide](docs/avatar-pack-guide_en.md)** · **[`avatar-pack` 使用与稳定性说明](skills/avatar-pack/README.md)** · **[Skill 完整规范与模型矩阵](skills/avatar-pack/SKILL.md)**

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
| **3. TTS** | 每轮 `create()` | `edge_tts`（免 Key 默认）、`openai_tts`、`f5_tts`（零权重 HTTP 克隆）、`qwen3_tts`（零权重 HTTP 克隆） | `tts.enabled=false`（`off`） |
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

- **TalkAlive Studio（管理后台）**：挂载于 `/admin`（零构建原生 ES Module + 单文件 SQLite + `scrypt` 登录与 CSRF）。默认 `TALKALIVE_ADMIN_AUTH=on`，首次访问 `/admin` 自动跳转 `/setup` 创建管理员；本机调试可传 `./scripts/quickstart.sh --no-auth`（强制仅绑定 `127.0.0.1`）。
- **AutoDL 公共镜像交付指南**：[docs/autodl.md](docs/autodl.md) — 明确镜像严禁预置 DB、账号、API Key 或非商用权重，公网代理必须保持 `TALKALIVE_ADMIN_AUTH=on`，并说明 GPU 自动探测与回落机制。

- **1 张照片定制专属 9 态数字人保姆级指南（`avatar-pack` Skill：Agent 自动制包 + 5 步实操 + 避坑 FAQ）**：[中文版](docs/avatar-pack-guide.md) · [English](docs/avatar-pack-guide_en.md)
- **完整部署指南（CPU 无卡 / NVIDIA GPU Docker & 裸机 / 权重下载 / 离线烘焙 / 公网 WebRTC）**：[中文版](docs/deployment.md) · [English](docs/deployment_en.md)
- **完整使用教程（6 大槽位配置 / 方案 A `[emo:*]` 调优 / 定制自有数字人 / 常见排查）**：[中文版](docs/usage.md) · [English](docs/usage_en.md)
- **`avatar-pack` 模型无关 9 态数字人基座包与 Skill**：只需 **1 张合规半身/胸像竖屏照** 即可制作无缝 9 态实时数字人。**唯一官方已实测验收推荐路线**为 **`Google Omni 1.2 Flash`**（Google Flow Frames 首尾帧 / Vertex AI，**官方女生 9 态 Demo 同款**，支持 3–10s 首尾同图硬锁，官方样例 `4s / 9:16`，生成后经 `local_import` 或 `http_template` 一键封装）；同时开放 `VideoGenProvider` / `http_template` / `local_import` 接口自由接入实验性及社区开源/闭源生视频模型横评——完整矩阵与实操见 [skills/avatar-pack/SKILL.md](skills/avatar-pack/SKILL.md) · [skills/avatar-pack/README.md](skills/avatar-pack/README.md)。
  Wan 14B、LightX2V 和 DWPose 权重通过 `scripts/download_weights.py` 按需下载，许可见[权重许可证清单](THIRD_PARTY_LICENSES.md)。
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

## 🚀 下阶段演进：三视图多姿态编排 + 动作驱动表演

> **为什么不再主推「写实真人 3D 白模驱动」**：经过多轮实测验证，为每个真人形象重做 3D 建模/绑骨/蒙皮的周期与成本极高且易触发恐怖谷效应，而下游开源动作迁移在 A100 上单条 4s 底片仍需 15–25 分钟且难以保证无缝切态。纯 3D / Live2D 更适合二次元与风格化虚拟偶像；对于**写实实时交互数字人**，TalkAlive 收敛为更务实、画质与可控性兼得的**三层 2D 原生动作编排演进路线**，在线推理始终只占用单张低延迟 25fps GPU。

```mermaid
flowchart LR
  subgraph Offline["离线资产生产（三层动作编排演进 · 零挤占在线推理卡）"]
    direction LR
    T1["第一层 · 已落地\n1 张正面照 → 2K 立体定妆锚点\n9 态首尾锁定闭嘴底片\n（Google Flow / 阿里云 Wan2.7）"] --> Q["确定性门禁 & Seamlock\n3 帧防重影 · 纯黑 #000000 锁\n口腔暗腔 + 亮齿双拦截闭嘴质检"]
    T2["第二层 · 下一阶段\n三视图（正 / 侧 / 背）生图控大角度\n多姿态关键帧 A / B / C 链式首尾锁\nA → B → C → A（侧身指展品 / 演艺作揖）"] --> Q
    T3["第三层 · 高动态表演\n真人示范视频 → 2D 骨骼序列（DWPose）\n+ 按需 Depth 遮挡消歧 + 首尾零位锁\n（连续舞蹈 / 大幅度交错动作）"] --> Q
  end

  Q --> Pack["标准化状态资产包\nIdle / Listening / Speaking / Happy\n扩展多角度与演艺动作态"]
  Pack --> RT["TalkAlive 实时交互引擎（单卡在线）\nASR · LLM 情绪 & Function Call · 流式 TTS\n25fps 高清口型驱动 · 异步工具调度"]
  RT --> Out["多形态终端输出\nWebRTC 竖屏 · 展厅大屏 · 圆柱全息舱"]
```

### 三层动作编排演进对照（按场景选最稳方案）

| 层级与适用场景 | 控制方式 | 核心优势与工程取舍 |
| :--- | :--- | :--- |
| **第一层 · 标准 9 态迎宾/讲解**（*已落地*） | 1 张正面照 → 2K 明暗立体定妆 + 首尾同图闭嘴 I2V（`Google Flow` / `阿里云 Wan2.7`） | **最快、最稳、写实度最高**；1 张照开箱即用，配合 3 帧去重影 `seamlock` 与闭嘴双门禁，零 3D 绑骨成本 |
| **第二层 · 大角度展厅巡馆 / 演艺编排**（*下一阶段*） | **生图阶段用三视图（正/侧/背）**产齐大角度一致关键帧（`B`、`C`），**生视频阶段走链式首尾帧 `A → B → C → A`** | 侧脸、耳鬓、后领与衣褶 **100% 不穿帮**；把“多图一致性”留在生图、“无缝切态”留在首尾帧，天然绕开视频 API 参数互斥 |
| **第三层 · 连续舞蹈 / 大幅度交错动作**（*探索期*） | 真人实拍示范 → **2D 骨骼序列（DWPose）+ 首尾锚点硬锁**（仅在大幅前后交叉遮挡时叠加 Depth 深度图消歧） | 解决大跨度动作中段发飘与穿模，**无需为新人物重做 3D 绑骨**；离线预烘焙为底片库，上线仍由单卡实时口型引擎承接 |

---

## 🗺️ Roadmap

> **版本策略**：项目在快速迭代期采用 `0.x` 语义化版本（`v0.2.x → v0.3.x → ...`），待核心运行时接口与母包规范定型后再发布正式 `v1.0.0`。

- [x] **v0.1.x（早期预览 · 已作为 `v1.0.0` / `v1.1.0` Pre-release 归档）**：Windows / macOS / Linux 60 秒无卡冷启动 + Scheme A 9 态无缝动作编排 + 6 大可插拔槽位 + 5 修嘴后端适配 + 原生 1080p 极简 `avatar-pack` CLI/Skill 与视觉 Agent 审片闭环 + RTX 4090 D 连续有声实机验证
- [x] **v0.2.0（零安装在线试玩、Pinokio 一键安装与 GHCR 镜像）**：纯静态浏览器在线试玩页（双缓冲零闪黑切态 + 16 条 RTX 4090 D MuseTalk 1.5 实拍有声口型演示）、Pinokio 一键安装脚本、多架构 GHCR Docker 镜像（`linux/amd64` / `linux/arm64`）及 `0.x` 统一发版体系
- [x] **v0.2.1（VACE-14B / MiniMax H3、CI、Web 麦克风闭环与 BYOK 在线自由对话）**：新增实验性 `Wan2.1-VACE-14B` 720p/73f 参考脚本与 `MiniMax H3 V2` 母包后端（#18）、GitHub Actions CI（Python 3.12 `pytest` + Node 22 状态机测试）、本地 Web UI `MediaRecorder` 语音闭环及 Live Demo 纯前端 BYOK 自由对话与 `AbortController` 毫秒打断
- [x] **v0.2.2+（双角色 3 动作讲解、可插拔场景预设与阿里云 Wan2.7 全家桶）**：上线男女双主播 Live Demo 与 3 动作随机讲解轮换（#20、#22）、Step 0.0 看图硬门槛与 Step 0 定妆流程（#21）、可插拔 `showroom_presenter` 场景预设（6 张明暗双光场标准图 + `#000000` 纯黑强锁，#23），以及阿里云 **Wan2.7 全家桶**（`wan2.7-image-pro` 方案 B 双图防串 + `wan2.7-i2v` 纯中文闭嘴模板）、3 帧去重影 `seamlock` 与暗腔/亮齿闭嘴双门禁（#24）
- [x] **v0.2.x 展示站与平台能力升级（#28–#33）**：上线 `livestream_host` 8 态直播场景预设（#28）、`muse2api` 后端与 `scene-pack/v1` 自定义场景规范（#29）、DashScope 4 态修正与 `stylized_3d` 预设（#30）、CPU 双语语音配置（`sensevoice_local` / `edge_tts`）与固定回答兜底 API（#32），以及 ElevenLabs 影音风 A+B 展示站（`index.html` + `studio.html` + `compare.js`）与 1-A/2-A 政策及禁用词 CI 守卫（#33）
- [x] **v0.3.0（浏览器全双工 VAD + AEC、声音克隆插件与播放生命周期同步）**：默认保持 `edge_tts` 并在展示站明确区分 `edge-tts` 本地后端与浏览器预览语音；动作切态与结束严格绑定 `speakText` 真实生命周期（`onStart`/`onEnd`/`onError`/`bargeIn`）+ 双缓冲平滑切态 + `EmotionController` 播报护栏；纯前端 Web Audio VAD（`vad.js`：RMS + 过零率 + 语音频带比 + 双阈值迟滞 + 播报期门限提升 + `echoCooldownMs` + 可选 `vadEngine` 插件钩子）与浏览器 AEC 回音消除（实读 `track.getSettings()` 状态，绝不虚标）；新增零权重 HTTP 声音克隆插件 `f5_tts` / `qwen3_tts`（含 SSRF 防护、参考音频防穿越/大小校验、密钥脱敏与 16kHz 单声道 PCM16LE 契约）
- [ ] **v0.3.x / v0.4.x（高清口型加速、更多场景预设与三视图链式编排）**：
  - [ ] **高清局部口型与推理加速**（*留待后续多 GPU 指标实测期统一推进*）：更清晰口型渲染、TensorRT / CUDA Graph 加速，以及更多免版权行业场景预设（客服 / 讲师）
  - [ ] **第二层 · 三视图多姿态链式编排**：支持正/侧/背三视图生成多姿态关键帧与 `A → B → C → A` 链式首尾帧无缝动作图谱（侧身指展品、舞台迎宾等）
  - [ ] **第三层 · 动作驱动高动态底片库**：支持基于真人参考视频的 DWPose 2D 骨骼（按需叠 Depth）离线预烘焙与零位归位门禁
  - [ ] **全息展示舱 & 多形态显示适配**：纯黑消隐背景（`#000000`）透明显示调优、5600K 3:1 立体轮廓分离光与原地安全边界动作库
  - [ ] **单卡多模型异步资源调度**：在保障 25fps 实时对话与打断优先级的前提下，通过 Function Call 异步调度生图等扩展工具
- [ ] **v1.0.0（正式版与生态发布）**：核心运行时 API 与母包 v1 规范冻结、更多免版权多风格官方样例人物包 & PyPI 一键安装发布

---

## 🤝 社区交流与共建

**TalkAlive 还处于快速演进期，非常欢迎各位开发者、AI 工程师与数字人创作者一起参与优化与共建！**

无论是以下任何方向，都欢迎直接提 **Issue / PR** 或扫码加作者微信深入交流：
- 🎬 **实时口型与画质优化**：MuseTalk / Wav2Lip / 新一代轻量口型模型适配、TensorRT 加速、边缘融合优化
- 🕺 **多姿态编排与动作驱动**：三视图关键帧链式编排、DWPose 骨骼驱动工作流、自动化闭嘴/接缝质检门禁
- 🧊 **全息屏 / 展厅 / 硬件落地**：全息展示舱显示适配、端侧解码、低延迟 WebRTC 与语音打断调优
- 🔌 **生态插件扩展**：更多 ASR / LLM / TTS（如 F5-TTS、Qwen3-TTS）与多模态 Function Call 工具插件

<div align="center">

<img src="assets/community/wechat-qr.jpg" alt="作者微信二维码（备注 TalkAlive）" width="220" />

<br/>
<sub><strong>扫码添加作者微信交流 / 加入技术讨论</strong>（加好友请备注 <code>TalkAlive</code>）</sub>

</div>

---

## ⭐ Star History

<div align="center">
  <a href="https://www.star-history.com/#dingguoliang8-eng/TalkAlive&Date">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=dingguoliang8-eng/talkalive&type=Date&theme=dark" />
      <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=dingguoliang8-eng/talkalive&type=Date" />
      <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=dingguoliang8-eng/talkalive&type=Date" />
    </picture>
  </a>
</div>

---

## 📄 开源协议与上游致谢

- TalkAlive 核心代码遵循 **Apache License, Version 2.0** 协议开源（详见 [LICENSE](LICENSE)）。
- `backends/livetalking/` 下的 GPU 推流 Worker 基于 [lipku/LiveTalking](https://github.com/lipku/LiveTalking)（Apache-2.0）精简与适配，公开演示时请按上游约定致谢 `LiveTalking`。
- 感谢 [TMElyralab/MuseTalk](https://github.com/TMElyralab/MuseTalk) 等优秀开源数字人社区工作。

如果 TalkAlive 对你有帮助，欢迎点一颗 ⭐ **Star** 支持我们持续迭代！
