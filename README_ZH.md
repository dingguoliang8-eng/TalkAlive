<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/talkalive-hero-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="assets/readme/talkalive-hero-light.svg" />
  <img src="assets/readme/talkalive-hero-light.svg" alt="TalkAlive — 让实时交互数字人真正活起来" width="680" />
</picture>

<br/>

[![License](https://img.shields.io/badge/License-Apache%202.0-1D1D1F.svg?style=flat-square)](LICENSE)
[![CI](https://github.com/dingguoliang8-eng/TalkAlive/actions/workflows/ci.yml/badge.svg)](https://github.com/dingguoliang8-eng/TalkAlive/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/Release-v1.0.0%20Studio-16A34A.svg?style=flat-square)](CHANGELOG.md)
[![在线试玩](https://img.shields.io/badge/在线试玩-零安装浏览器体验-0EA5E9.svg?style=flat-square&logo=googlechrome&logoColor=white)](https://dingguoliang8-eng.github.io/TalkAlive/)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg?style=flat-square&logo=python&logoColor=white)](pyproject.toml)

[English](README.md) · **简体中文**

[60 秒启动](#quickstart) · [客观对照](#compare) · [实机演示](#live-demo) · [核心亮点](#why-talkalive) · [系统架构](#architecture) · [实测基准](#benchmarks) · [定制数字人](#custom-avatar) · [路线图](#roadmap) · [常见问题](#faq)

</div>

<div align="center">
  <img src="assets/readme/talkalive-hero-demo.gif" alt="TalkAlive 实时口型、句中打断与 WebGL2 绿幕换景实机演示" width="720" />
</div>

**TalkAlive** 是一款 **Apache-2.0** 协议的模块化实时交互数字人引擎，将 **低延迟 WebRTC 口型同步推流**、**LLM 流式 `[emo:*]` 情绪动作编排**、**6 大显式白名单槽位（25 个内置 Provider）** 与零构建管理后台 **TalkAlive Studio（`/admin`）** 彻底解耦。

- **[浏览器零安装在线试玩](https://dingguoliang8-eng.github.io/TalkAlive/)**：免安装、免 GPU，打开即测全部 **10 套开源免费形象**、9 态动作切换、WebGL2 绿幕实时换背景、`[emo:*]` 字幕实时净化、`<50 ms` 打断回待机，并支持纯前端 BYOK 自由对话（直连 OpenAI / DeepSeek / OpenRouter / 本地 Ollama，Key 仅存内存）。
- **普通笔记本 60 秒零显卡冷启动**：Windows / macOS / Linux 免 GPU 一键跑通完整交互舞台、Studio 后台与演练模式。
- **单卡满载稳守实时线**：一行参数切换 **MuseTalk 1.5** WebRTC 推流——在 RTX 4090（48 GB）上与 27B LLM + 1.7B TTS 三并发满载时仍稳守 **29.6 FPS**（`sd-vae fp16, bs=8`）。

<a id="compare"></a>

## 开源方案客观对照

| 项目 | 协议边界 | 打断机制与实测口径 | 前端 WebGL2 绿幕换景 | 60s 零 GPU 体验 |
| :--- | :--- | :--- | :--- | :--- |
| **TalkAlive** | 核心 **Apache-2.0**（零权重入仓；上游修嘴/TTS/ASR 权重逐项按 [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md) 另算） | `turn_id` 打断（单次实测事件 `6 ms`；端到端目标 `<50 ms`）· RTX 4090 `MuseTalk 1.5`（`bs=8`, `sd-vae fp16`）：单跑 `92.2 FPS` / 三并发满载 `29.6 FPS` *（与单跑及历史基线分开计）* | 内置 WebGL2 浏览器实时抠像 + 5 景自动轮播 | 浏览器静态 Demo + 60s CPU 一键启动（`mock` / `stylized_3d`） |
| **[LiveTalking](https://github.com/lipku/LiveTalking)** *（GPU Worker 上游）* | **Apache-2.0**（上游口型模型权重许可另算） | WebRTC / RTMP 实时推流与语音打断 *（具体延迟与帧率以官方仓库及所选后端为准）* | 服务端全身视频叠加拼接；无内置浏览器 WebGL2 绿幕换景台 | 面向 GPU 实时推流 Worker *（以官方仓库为准）* |
| **[Open-LLM-VTuber](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber)** | 后端 **MIT**；前端自 `v1.2+` 采用自定义 **Open-LLM-VTuber License 1.0**；Live2D 样例受 Live2D 专有条款约束 | Live2D Cubism 5.0 表情与 VAD 免提语音打断 *（具体延迟以官方仓库为准）* | Live2D 2D 画布渲染 *（非写实绿幕 WebGL2 抠像）* | 跨平台 CPU / Live2D 桌面与网页快速上手 |
| **[Duix-Avatar](https://github.com/duixcom/Duix-Avatar)** | 自定义 **DUIX.COM 社区协议**（要求署名标注；超 MAU/营收门槛需另签商授，以官方仓库为准） | 离线写实数字人视频生成与克隆 *（非实时 WebRTC 对话打断，以官方仓库为准）* | 离线视频合成管线 *（以官方仓库为准）* | 本地 Docker / 面向 GPU 离线合成管线 *（以官方仓库为准）* |

<a id="quickstart"></a>

## 60 秒快速开始

```bash
# 1) 本地源码 — 零显卡 CPU 演练模式（Python >= 3.11；Windows：.\scripts\quickstart.bat）
git clone https://github.com/dingguoliang8-eng/TalkAlive.git && cd TalkAlive
./scripts/quickstart.sh
# 交互舞台：http://localhost:8000  |  TalkAlive Studio：http://localhost:8000/admin
```

```bash
# 2) 预构建 Docker（GHCR）— 本机回环体验 或 公网/局域网强令牌启动
docker run --rm -p 127.0.0.1:8000:8000 -e TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1 ghcr.io/dingguoliang8-eng/talkalive:latest
docker run --rm -p 8000:8000 -e TALKALIVE_ADMIN_TOKEN=<your-strong-secret> ghcr.io/dingguoliang8-eng/talkalive:latest
```

> 同时支持 **[浏览器零安装试玩](https://dingguoliang8-eng.github.io/TalkAlive/)**、**Pinokio 一键安装**、**Docker Compose** 与 **CUDA / Apple Silicon GPU 模式**，详见下方 [更多部署方式（Pinokio / Docker / GPU）](#quickstart-gpu)。
>
> **AI Agent Skill（`avatar-pack`）**：支持在 Claude Code / Codex / OpenClaw / Cursor / Antigravity 中直接加载 [`skills/avatar-pack/SKILL.md`](skills/avatar-pack/SKILL.md) 用 1 张照片生成 9 态数字人包（英文快速上手见 [`skills/avatar-pack/README_EN.md`](skills/avatar-pack/README_EN.md)）。

---

<a id="live-demo"></a>

## 实机演示

> **RTX 4090 D 实机全链路实录**（`MuseTalk 1.5` 实时修嘴 + `Edge-TTS` + 本地大模型流式对话 + 25fps WebRTC）。完整呈现 `idle` 呼吸待机 → `welcome` 挥手问候 → `explain` N-1 帧锚点无痕切态 → `happy` 微笑 → 追问句中**实时打断回待机**（单次实测事件 `6 ms`；端到端含 LLM 取消与 PCM 清队列目标上限 `<50 ms`）；所有 `[emo:*]` 标签在流式阶段自动剥离，绝不进入语音与字幕。

https://github.com/user-attachments/assets/5bc543ad-1c2f-43f1-8045-ece5d012bae9

<details>
<summary>更多实录 — 5 核心情绪速览（11.5s）与 9 态动作全览（7.9s）</summary>

**5 核心情绪速览（11.5s · 4 组 `explain` 轮换 + 实时打断）**

https://github.com/user-attachments/assets/3feb5c0c-5011-4f7c-aba7-bb5076da791b

**9 态动作底片全览（7.9s · `idle / welcome / thinking / explain ×4 / nod / happy`）**

https://github.com/user-attachments/assets/731cd79f-e976-41b4-a9e4-26c132a18421

</details>

### 新版 4 套旗舰形象矩阵（1080×1920 · 9 态闭唇 · 全部开源免费）

TalkAlive 现共内置 **10 套全部开源免费的形象包**——**完整保留既有 6 套**，增量追加 **4 套原生 1080p 新版旗舰形象**（2 套实景展厅顾问 + 2 套纯绿幕主播，随仓附带 5 张官方 9:16 背景，支持 WebGL2 浏览器实时换景与暗发去溢绿）。

<div align="center">
  <img src="assets/readme/flagship_4_grid_1920x1080.png" alt="TalkAlive 4 套新版旗舰数字人（原生 1080p · 实景展厅 + 绿幕实时抠像）" width="100%" />
</div>

<br/>

点击下方任意封面播放或下载托管在 [`demo-assets-v2`](https://github.com/dingguoliang8-eng/TalkAlive/releases/tag/demo-assets-v2) 的原生 **1080p** 有声成片（RTX 4090 `MuseTalk 1.5` · 25fps · BT.709 · `+faststart`）：

<table>
  <tr>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/showroom_female_v4_voiced_1080p.mp4">
        <img src="assets/demo/showcase_v2/showroom_female_v4.webp" alt="旗舰展厅女顾问 v4（1080p）" width="155" />
      </a><br/>
      <b>旗舰展厅女顾问 v4</b><br/>
      <sub>1080×1920 · 28.0s · 7.2 MiB</sub>
    </td>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/showroom_male_v4_voiced_1080p.mp4">
        <img src="assets/demo/showcase_v2/showroom_male_v4.webp" alt="旗舰展厅男顾问 v4（1080p）" width="155" />
      </a><br/>
      <b>旗舰展厅男顾问 v4</b><br/>
      <sub>1080×1920 · 28.0s · 7.7 MiB</sub>
    </td>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_female_v4_showcase_autoswitch_1080p.mp4">
        <img src="assets/demo/showcase_v2/greenscreen_female_v4.webp" alt="旗舰绿幕女主播 v4（1080p 5景轮切）" width="155" />
      </a><br/>
      <b>旗舰绿幕女主播 v4</b><br/>
      <sub>1080×1920 · 28.2s · 7.6 MiB（5景轮切）</sub>
    </td>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_male_v4_showcase_autoswitch_1080p.mp4">
        <img src="assets/demo/showcase_v2/greenscreen_male_v4.webp" alt="旗舰绿幕男主播 v4（1080p 5景轮切）" width="155" />
      </a><br/>
      <b>旗舰绿幕男主播 v4</b><br/>
      <sub>1080×1920 · 28.6s · 8.4 MiB（5景轮切）</sub>
    </td>
  </tr>
</table>

| 旗舰形象包 | 类型 | 分辨率与态数 | 配音与 1080p 成片下载（`demo-assets-v2`） |
| :--- | :--- | :--- | :--- |
| **[`showroom_female_v4`](assets/demo-avatar-showroom-female/manifest.json)** | 实景展厅（女） | `1080×1920` · 9 态闭唇 | `zh-CN-XiaoxiaoNeural` · [1080p 有声整片（7.2 MiB）](https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/showroom_female_v4_voiced_1080p.mp4) |
| **[`showroom_male_v4`](assets/demo-avatar-showroom-male/manifest.json)** | 实景展厅（男） | `1080×1920` · 9 态闭唇 | `zh-CN-YunxiNeural` · [1080p 有声整片（7.7 MiB）](https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/showroom_male_v4_voiced_1080p.mp4) |
| **[`greenscreen_female_v4`](assets/demo-avatar-greenscreen-female/manifest.json)** | 纯绿幕（女） | `1080×1920` · 9 态闭唇 | `zh-CN-XiaoxiaoNeural` · [轨 B 5 景轮切（7.6 MiB）](https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_female_v4_showcase_autoswitch_1080p.mp4) · [轨 A 纯绿原片（9.1 MiB）](https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_female_v4_voiced_1080p.mp4) |
| **[`greenscreen_male_v4`](assets/demo-avatar-greenscreen-male/manifest.json)** | 纯绿幕（男） | `1080×1920` · 9 态闭唇 | `zh-CN-YunxiNeural` · [轨 B 5 景轮切（8.4 MiB）](https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_male_v4_showcase_autoswitch_1080p.mp4) · [轨 A 纯绿原片（9.8 MiB）](https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_male_v4_voiced_1080p.mp4) |

<details>
<summary>绿幕自动轮切 5 背景 · 实帧抠像验证（暗发不溢绿）</summary>

入包/仓库 **轨 A** 保留**纯绿幕有声原片**（避免前端 WebGL2 实时抠像时双重叠加穿帮）；文档/Release/宣发 **轨 B** 自动按时间轴轮切 **原纯绿幕 → 5 张官方 9:16 背景图**（随仓内置于 `assets/backgrounds/`），算法 1:1 对齐 `web/chroma-key.js`（YCbCr 抠像 + 暖肤色保护 + 暗发防溢绿）。

<table>
  <tr>
    <td align="center" width="50%">
      <img src="assets/readme/greenscreen_female_autoswitch_preview.jpg" alt="greenscreen_female_v4 六宫格换景预览" width="100%" /><br/>
      <sub><b><code>greenscreen_female_v4</code></b> — 原纯绿幕 + 5 张官方 9:16 场景</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/readme/greenscreen_male_autoswitch_preview.jpg" alt="greenscreen_male_v4 六宫格换景预览" width="100%" /><br/>
      <sub><b><code>greenscreen_male_v4</code></b> — 原纯绿幕 + 5 张官方 9:16 场景</sub>
    </td>
  </tr>
</table>

</details>

### 既有 6 套高清成品展厅

点击任意封面播放或下载托管在 [`demo-assets-v1`](https://github.com/dingguoliang8-eng/TalkAlive/releases/tag/demo-assets-v1) 的完整有声 MP4（25fps、BT.709、`+faststart`）。写实角色使用 `MuseTalk 1.5` 实时口型同步，3D 角色使用原生动画动嘴对齐音频区间。

<table>
  <tr>
    <td align="center" width="33%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_showroom_presenter_showcase_1080p.mp4">
        <img src="assets/demo/showcase_v2/qwen_showroom_presenter.webp" alt="展厅主播（1080p）" width="175" />
      </a><br/>
      <b>展厅主播</b><br/>
      <sub>Wan 2.7 · 1080×1920 · 32.7s · 10.5 MiB</sub>
    </td>
    <td align="center" width="33%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_livestream_host_showcase_1080p.mp4">
        <img src="assets/demo/showcase_v2/qwen_livestream_host.webp" alt="带货直播（1080p）" width="175" />
      </a><br/>
      <b>带货直播</b><br/>
      <sub>Wan 2.7 · 1080×1920 · 31.8s · 19.1 MiB</sub>
    </td>
    <td align="center" width="33%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_livestream_host_showcase_720p_v2.mp4">
        <img src="assets/demo/showcase_v2/gflow_livestream_host.webp" alt="自然往返带货直播（720p）" width="175" />
      </a><br/>
      <b>带货直播（自然往返）</b><br/>
      <sub>Omni 1.2 Flash · 720×1280 · 31.9s · 9.2 MiB</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="33%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_female_showcase_720p_v2.mp4">
        <img src="assets/demo/showcase_v2/gflow_showroom_female.webp" alt="展厅女主播（720p）" width="175" />
      </a><br/>
      <b>展厅女主播</b><br/>
      <sub>Omni 1.2 Flash · 720×1280 · 32.3s · 6.4 MiB</sub>
    </td>
    <td align="center" width="33%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_male_showcase_720p_v2.mp4">
        <img src="assets/demo/showcase_v2/gflow_showroom_male.webp" alt="展厅男主播（720p）" width="175" />
      </a><br/>
      <b>展厅男主播</b><br/>
      <sub>Omni 1.2 Flash · 720×1280 · 33.9s · 6.0 MiB</sub>
    </td>
    <td align="center" width="33%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_stylized_3d_showcase_720p_v3.mp4">
        <img src="assets/demo/showcase_v2/gflow_stylized_3d.webp" alt="风格化 3D 角色（720p）" width="175" />
      </a><br/>
      <b>风格化 3D 角色</b><br/>
      <sub>Omni 1.2 Flash · 720×1280 · 32.0s · 5.9 MiB</sub>
    </td>
  </tr>
</table>

### TalkAlive Studio（`/admin`）与前台舞台（`/`）实机界面

<table>
  <tr>
    <td align="center" width="50%">
      <img src="assets/readme/studio-stage-live.png" alt="前台交互舞台（/）：旗舰绿幕实时换景、工具胶囊、净化字幕与实时打断" width="100%" /><br/>
      <sub><b>前台交互舞台（<code>/</code>）</b> — 旗舰绿幕 WebGL2 实时换景、工具调用胶囊、零泄漏字幕与一键停止打断</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/readme/studio-avatars-greenscreen.png" alt="管理后台 /admin#avatars 10 套形象矩阵与绿幕实时换背景灯箱" width="100%" /><br/>
      <sub><b>数字人形象（<code>/admin#avatars</code>）</b> — 10 套全开源形象矩阵、1080p 有声灯箱与 5 景自动轮播</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="assets/readme/studio-emotion-mapping.png" alt="可视化 [emo:*] 情绪映射编辑器" width="100%" /><br/>
      <sub><b>情绪映射编辑器</b> — 可视化配置 <code>[emo:*]</code> 动作映射、多变体轮换与实时提示词预览</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/readme/studio-models-plugins.png" alt="管理后台 /admin#models 6 大槽位 25 个 Provider 总览" width="100%" /><br/>
      <sub><b>模型与插件（<code>/admin#models</code>）</b> — 6 大槽位 25 个内置 Provider 卡片总览与纯内存密钥保护</sub>
    </td>
  </tr>
</table>

---

<a id="why-talkalive"></a>

## 为什么选择 TalkAlive

| 核心能力 | 实际体验 |
| :--- | :--- |
| **TalkAlive Studio（`/admin`）** | 内置零构建原生 ES Module + SQLite 管理后台：一站式管理**角色、形象、知识库、模型与插件、设备令牌（`tad_*`）**，密钥仅驻留内存零落盘。 |
| **情绪映射编辑器 & 一键烘焙** | 可视化编辑 **`[emo:*]` 情绪与底片映射**（形象默认模板 + 角色按需覆写），支持后台直接上传单底片或整套底片并异步调用 **MuseTalk 1.5** 完成烘焙。 |
| **WebGL2 绿幕实时换背景** | 提供绿幕类型门禁、5 张官方 9:16 背景图库（`assets/backgrounds/`）与浏览器端 **WebGL2 实时抠像工作台及自动轮播**（含暗发去绿边溢色修复）。 |
| **9 态动作编排 & 端到端真打断** | `explain` 四变体按 `6:3:3:1` 防重复轮换，BT.709 `seamlock` 无痕过渡，流式剥离 `[emo:*]` 与 `<think>`，按 `turn_id` **`<50 ms` 中止 LLM 并清空 PCM 回待机**。 |
| **浏览器全双工 VAD + AEC** | 纯前端 Web Audio VAD（双阈值迟滞 + 回声冷却）、真实 `track.getSettings()` AEC 回报与播放生命周期动作护栏。 |
| **零权重合规入仓** | 仓库**不提交任何模型权重**；`scripts/download_weights.py` 按需下载并显式提示各上游许可边界。 |

---

<a id="architecture"></a>

## 系统架构

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/talkalive-architecture-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="assets/readme/talkalive-architecture-light.svg" />
  <img src="assets/readme/talkalive-architecture-light.svg" alt="TalkAlive v1.0.0 系统架构图" width="100%" />
</picture>

<details>
<summary>查看可编辑 Mermaid 源码</summary>

```mermaid
flowchart LR
    subgraph Client["浏览器与 Studio"]
        Stage["交互舞台 (/) · VAD + AEC · WebGL2"]
        Studio["TalkAlive Studio (/admin) · SQLite"]
    end
    subgraph Core["TalkAlive Runtime (FastAPI)"]
        TP["TurnPipeline · 端到端真打断"]
        EP["EmotionPrefixParser ([emo:*] / <think>)"]
        REG["6 显式白名单槽位 (25 Provider)"]
    end
    subgraph Out["双轨输出"]
        GPU["轨道 A：GPU WebRTC (MuseTalk 1.5 / Wav2Lip / QuickTalk)"]
        CPU["轨道 B：零显卡 (mock / stylized_3d 原生帧率)"]
    end
    Stage <-->|"HTTP / WS"| TP
    Studio <-->|"REST"| REG
    TP --> EP --> Stage
    TP <--> REG
    REG -->|"PCM v1"| GPU
    GPU -->|"25fps WebRTC"| Stage
    TP -.->|"状态同步"| CPU
```

</details>

### 双轨数字人方案

| 轨道 | 底片形态 | 口型模式 | 运行方式与帧率 | 适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| **真人写实轨（`realistic`）** | 9 态闭唇静音底片 | `closed_lips` | GPU 实时修嘴（默认 `MuseTalk 1.5`）+ WebRTC（25fps） | 真人主播、展厅导购、企业客服 |
| **3D 卡通 / IP（`stylized_3d`）** | `idle`/`thinking` 闭唇 + 7 态动嘴尾段闭唇 | `animated_talk` | **浏览器原生帧率（30/60fps）、零 GPU** 对齐 TTS 起止 | 品牌吉祥物、盲盒 IP、无卡终端 |

---

<a id="benchmarks"></a>

## 双平台实测与选型

基于 **Apple M5（32 GB 统一内存，MPS/MLX）** 与 **NVIDIA RTX 4090（48 GB 显存，CUDA 12.8）** 同口径实测，完整方法与数据见 **[docs/benchmarks.md](docs/benchmarks.md)**。

### 核心并发矩阵

| 引擎 / 组件 | Apple M5（32 GB） | RTX 4090（48 GB） | 选型结论 |
| :--- | :--- | :--- | :--- |
| **`MuseTalk 1.5`**（单跑） | **32.6–34.0 FPS**（`TAESD fp16, bs=4`） | **92.2 FPS**（`sd-vae fp16, bs=8`） | 可商用友好默认首选 |
| **`MuseTalk 1.5`**（+ LLM + TTS 满载） | 16.2–20.8 FPS（4B + 0.5B） | **29.6 FPS**（27B + 1.7B，100% 满载） | 满载仍**高于 25 FPS 实时线** |
| **`QuickTalk`**（单跑 → 满载） | 24.9–25.2 FPS（LSTM `bs=1`） | **307.5 FPS** → **22.0 FPS** | 空闲极快；多并发争抢暴跌 14× |
| **`Edge-TTS`** *（默认）* | ~3.55s / 24 字 · 0 GPU | 2.10s / 24 字 · 0 GPU | 免 Key、零显存默认方案 |
| **`kokoro_local`**（CPU `sherpa-onnx`） | 3.90–4.23s（`RTF 0.58–0.75`）· `140 MB` | CPU 离线 · 0 GPU | 离线零显卡首选 TTS（`pip install -e ".[kokoro]"`） |
| **本地 GPU TTS**（24 字） | 1.82–2.15s（`CosyVoice3-0.5B` MLX） | **0.66–0.76s**（`Qwen3-TTS-1.7B`，`67 ms` TTFB） | 高速声音克隆 |
| **本地 ASR** | `SenseVoice int8`（`233 MB`，0 GPU） | **`Qwen3-ASR-0.6B`**（`0.15s` / 5.3s，**`RTF 0.028`**） | 35× 实时识别 |

### 推荐分档部署方案

| 档位 | 目标硬件 | LLM | TTS | ASR | 口型引擎 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1. 零显卡快速体验** | 任意笔记本 / CPU 服务器 | 演练模式 / 云端 API | `edge_tts` *（默认）* 或 `kokoro_local` | `sensevoice_local`（CPU） | `mock` |
| **2. 甜点推荐档** | Apple Silicon / 8–12 GB 显卡 | 云端 OpenAI 兼容 API | `edge_tts` 或 `kokoro_local` | `sensevoice_local`（CPU） | **`MuseTalk 1.5`**（GPU 独享） |
| **3. 全本地离线旗舰** | RTX 4090 / 24 GB+ 显存 | 本地大模型（Ollama / vLLM） | `Qwen3-TTS-1.7B` / `CosyVoice3-0.5B` | `Qwen3-ASR-0.6B` / `SenseVoice` | **`MuseTalk 1.5`**（`bs=8`） |

<details>
<summary>修嘴引擎显存与许可边界</summary>

| 后端方案 | GPU | 显存（最低 / 推荐） | 许可边界 |
| :--- | :---: | :--- | :--- |
| **`mock`** | 无需 | 0 GB | **Apache-2.0**，可自由商用 |
| **`musetalk-1.5`** *（默认）* | CUDA / MPS | 6 GB / 8–12 GB+ | MIT 代码；商用前自核 HDTF 与 `face-parsing` 条款 |
| **`wav2lip-256`** | CUDA | 4 GB / 6 GB+ | **仅限非商用研究**（LRS2） |
| **`wav2lip-384`** | CUDA | 6 GB / 8 GB+ | **仅限非商用研究**（LRS2） |
| **`quicktalk`** | CUDA / MPS | 8 GB / 12 GB+ | **仅限研究**（`ENABLE_QUICKTALK=1`，含非商用 InsightFace） |

</details>

---

<a id="quickstart-gpu"></a>

## 更多部署方式（Pinokio / Docker / GPU）

### 最快体验路径（零显卡）

- **浏览器在线试玩（零安装）**：直接打开 **[TalkAlive Live Demo](https://dingguoliang8-eng.github.io/TalkAlive/)**。
- **Pinokio 一键安装**：**Discover → Download from URL** → 填入 `https://github.com/dingguoliang8-eng/TalkAlive` → **Install → Start**。
- **Docker Compose（CPU）**：`docker compose --profile mock up`。
- **GHCR 鉴权护栏说明**：容器内默认监听 `0.0.0.0:8000`（见 `Dockerfile`），直接 `docker run` 会触发非回环鉴权护栏拒启：公网/局域网请传 `-e TALKALIVE_ADMIN_TOKEN=<your-strong-secret>`，仅限本机回环 `-p 127.0.0.1:8000:8000` 演练时传 `-e TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1`。

### 本地源码 — GPU 全开源模式（CUDA & Apple Silicon MPS）

自动加载 `config/talkalive.gpu.yaml`（`sensevoice_local` + Ollama `qwen3.5:4b` + `edge_tts` + `musetalk-1.5` + `local_docs` + 4 项默认开启工具，`http_webhook` 默认关闭），自带非阻断就绪探测；Worker 离线时平滑回落 `mock`（亦支持 `LIPSYNC_BACKEND=auto` 自动探测）。

```bash
# macOS / Linux / WSL2（Windows：powershell -ExecutionPolicy Bypass -File .\scripts\quickstart.ps1 -Mode gpu）
./scripts/quickstart.sh --gpu
```

**Docker Compose（GPU 完整栈）**

```bash
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk \
  --worker-root ./backends/livetalking --models-dir ./weights --output-dir ./data/avatars
docker compose --profile gpu up -d --build
```

<details>
<summary>接入任意 OpenAI 兼容大模型 &amp; 切换中英文语音</summary>

可在 **`/admin#models`** 持久化配置、点右上角 **「LLM 设置」**（仅存内存），或直接通过环境变量注入：

```bash
# DeepSeek / OpenAI / 通义千问 / 本地 Ollama / vLLM 均可
export OPENAI_BASE_URL="https://api.deepseek.com/v1"   # 本地 Ollama: http://127.0.0.1:11434/v1
export OPENAI_API_KEY="sk-your-key"                    # 本地 Ollama: ollama
export OPENAI_MODEL="deepseek-chat"                    # 本地 Ollama: qwen3.5:4b

# 一键切换英文语音（默认中文：zh-CN-XiaoxiaoNeural）
export EDGE_TTS_VOICE="en-US-AriaNeural"
./scripts/quickstart.sh
```

> 裸机双进程、公网 HTTPS/WebRTC 与 AutoDL 交付详见：[docs/deployment.md](docs/deployment.md) · [docs/autodl.md](docs/autodl.md)。

</details>

---

<a id="custom-avatar"></a>

## 定制你的专属数字人

通过内置的 **`skills/avatar-pack`**（AI Agent Skill + CLI），从 **1 张清晰正面照**（`generate` / `upload`）或 **零原照**（`cast`）即可生成无缝 9 态数字人底片包：自动对齐构图比例（默认 `4% / 92% / 4%`）、执行 BT.709 `seamlock` 去闪锁边与闭嘴质检门禁，并输出含 `manifest.json` 的 `SHA256SUMS`。

- **最快方式（AI Agent 自动制包）**：在 Claude Code / Cursor / Codex / Antigravity / OpenClaw 中加载 [`skills/avatar-pack/SKILL.md`](skills/avatar-pack/SKILL.md)，发送照片路径（或 1 句角色描述），Agent 自动引导确认 → 定妆审脸 → 生成 9 态 → `build` → `verify` → 导出。
- **两条实测打通的视频路线**：
  - **Google Flow / Gemini**（`nano3` 2K 定妆 + `Omni 1.2 Flash` 首尾同图 `4s / 9:16 @ 720p`）：[`project.google_gflow.yaml`](skills/avatar-pack/examples/project.google_gflow.yaml)
  - **阿里云百炼 Wan 2.7**（`wan2.7-image-pro` 2K + `wan2.7-i2v` `4s / 1080p`）：[`project.aliyun_dashscope.yaml`](skills/avatar-pack/examples/project.aliyun_dashscope.yaml)
- **开放扩展**：支持通过 `local_import`、`http_template` 或自定义 `VideoGenProvider` 接入任意生视频模型。
- **10 套全部开源免费内置示例形象**（**保留既有 6 套 + 增量追加新版 4 套旗舰形象**，另附 5 张官方 9:16 绿幕背景 [`assets/backgrounds/`](assets/backgrounds/manifest.json)）：
  - **既有 6 套（`assets/`）**：[`demo-avatar/`](assets/demo-avatar/manifest.json)（写实 9 态）、[`demo-avatar-male/`](assets/demo-avatar-male/manifest.json)（写实 9 态）、[`demo-avatar-3d/`](assets/demo-avatar-3d/manifest.json)（`stylized_3d` 9 态）、[`demo-avatar-qwen-showroom/`](assets/demo-avatar-qwen-showroom/manifest.json)（写实 9 态）、[`demo-avatar-qwen-livestream/`](assets/demo-avatar-qwen-livestream/manifest.json)（写实 8 态）与 [`demo-avatar-gflow-livestream/`](assets/demo-avatar-gflow-livestream/manifest.json)（写实 8 态）。
  - **新增 4 套旗舰 v4（`assets/`）**：[`demo-avatar-showroom-female/`](assets/demo-avatar-showroom-female/manifest.json)（`showroom_female_v4`，实景展厅女）、[`demo-avatar-showroom-male/`](assets/demo-avatar-showroom-male/manifest.json)（`showroom_male_v4`，实景展厅男）、[`demo-avatar-greenscreen-female/`](assets/demo-avatar-greenscreen-female/manifest.json)（`greenscreen_female_v4`，纯绿幕女）、[`demo-avatar-greenscreen-male/`](assets/demo-avatar-greenscreen-male/manifest.json)（`greenscreen_male_v4`，纯绿幕男）。

教程入口：**[简体中文指南](docs/avatar-pack-guide.md)** · **[English Guide](docs/avatar-pack-guide_en.md)** · **[英文快速上手](skills/avatar-pack/README_EN.md)** · **[`avatar-pack` README](skills/avatar-pack/README.md)** · **[SKILL.md](skills/avatar-pack/SKILL.md)**

---

## 6 大可插拔槽位 · 25 个内置 Provider

已通过离线契约校验 `python -m runtime.providers.check --all`（**25/25 passed**：21 项功能实现 + 4 项显式 `off` 占位）。

| 槽位 | 数量 | 内置 Provider |
| :--- | :---: | :--- |
| **1. ASR** | 6 | `openai_whisper`（3 组预设）、`sensevoice_local`、`doubao_stream_asr`、`dashscope_paraformer_ws`、`funasr_server`、`off` |
| **2. LLM** | 3 | `openai_compat`（17 组预设）、`anthropic_messages`、`dify` |
| **3. TTS** | 9 | `edge_tts` *（默认）*、`kokoro_local` *（CPU 离线）*、`openai_tts`（5 组预设）、`f5_tts`、`qwen3_tts`、`doubao_stream_tts`、`dashscope_cosyvoice_ws`、`minimax_http_tts`、`off` |
| **4. LipSync** | 2 | `mock` *（CPU 默认）*、`livetalking` *（GPU Worker）* |
| **5. Knowledge** | 3 | `local_docs` *（Markdown/JSON BM25）*、`ragflow`、`off` |
| **6. Tools** | 2 | `default`（默认开启 4 项：`get_current_time`、`web_search`、`get_weather`、`get_news`；默认关闭：`http_webhook`）、`off` |

> **启用 `kokoro_local`（纯 CPU 离线 TTS）**：
> ```bash
> pip install -e ".[kokoro]"
> python scripts/download_weights.py --engine kokoro-local --target-dir ./weights
> ```
> 按提示解压 `kokoro-int8-multi-lang-v1_1.tar.bz2` 至 `weights/kokoro-onnx/` 后，可加 `--check --accept-license` 校验（默认路径：`weights/kokoro-onnx/kokoro-int8-multi-lang-v1_1`，环境变量：`KOKORO_MODEL_DIR`）。

<details>
<summary>预设、配置优先级、Studio 鉴权、API 速查与测试命令</summary>

- **通用预设**：`openai_compat` 后端内置 17 组 LLM 预设（OpenAI、DeepSeek、通义千问、OpenRouter、火山方舟、智谱 GLM、硅基流动、月之暗面、MiniMax、Gemini、讯飞星火、火山边缘网关、Ollama、vLLM、SGLang、LM Studio、Xinference）；`openai_tts` 后端注册 5 组预设（Studio 快捷卡片展示 3 组，其余 2 组可通过自定义 OpenAI TTS 端点填入）。
- **配置优先级**：`ENV`（最高）→ `/admin#models` SQLite 默认项（密钥通过 `InMemorySecretStore` 仅存内存）→ 启动模式 YAML 基线（`config/talkalive.example.yaml` / `talkalive.gpu.yaml`）。
- **Studio 安全**：回环（`127.0.0.1` / `localhost`）免登录直进；非回环监听（`0.0.0.0`）强制要求 `TALKALIVE_ADMIN_TOKEN`。
- **`thinking` 控制**：默认 `thinking_mode: "off"` 保障低延迟响应；支持 `on` / `auto`，流式剥离 `<think>...</think>` 防思考文本进入 TTS。
- **核心接口**：
  - `GET /api/v1/health` · `GET /api/v1/status` · `POST /api/v1/session`
  - `WS /ws/chat/{session_id}`（`chat`、`interrupt`、`set_avatar`、`set_role`、`rehearsal`、`config`）
  - `POST /api/v1/admin/avatars/{id}/clips`（单底片上传与烘焙）· `POST /api/v1/asr/transcribe` · `POST /api/v1/tts/preview`
  - `POST /api/v1/device/heartbeat` · `GET /api/v1/device/role`（Bearer `tad_*`）
- **开发与自动化测试**：
  ```bash
  uv venv --python 3.12 .venv && source .venv/bin/activate
  uv pip install -e ".[dev]" -e "./skills/avatar-pack"
  PYTHONPATH=. python3 -m runtime.providers.check --all
  pytest -m "not slow" -v
  node --test tests/*.mjs
  ```

</details>

---

## 文档导航

| 主题 | 链接 |
| :--- | :--- |
| **部署指南**（CPU / GPU / Docker / WebRTC） | [中文](docs/deployment.md) · [English](docs/deployment_en.md) |
| **使用教程**（槽位配置 / `[emo:*]` / 排障） | [中文](docs/usage.md) · [English](docs/usage_en.md) |
| **双平台实测基准**（M5 + RTX 4090） | [docs/benchmarks.md](docs/benchmarks.md) |
| **定制数字人指南**（`avatar-pack`） | [中文](docs/avatar-pack-guide.md) · [English](docs/avatar-pack-guide_en.md) |
| **自定义 Provider 开发** | [docs/custom-provider.md](docs/custom-provider.md) |
| **AutoDL 镜像交付规范** | [docs/autodl.md](docs/autodl.md) |
| **开发者与 Agent 规范** | [AGENTS.md](AGENTS.md) |
| **版本更新记录** | [CHANGELOG.md](CHANGELOG.md) |

---

<a id="roadmap"></a>

## 路线图

**`v1.0.0` Studio 已交付**：TalkAlive Studio 管理后台（`/admin`）· 6 槽位 25 个已验证 Provider（含 `kokoro_local` 与 5 项内置工具）· 10 套全开源免费内置形象包（既有 6 套 + 4 套旗舰 1080p v4）与 5 张官方 9:16 绿幕背景 · 可视化 `[emo:*]` 情绪映射编辑器 · 单底片 / 全量 MuseTalk 1.5 一键烘焙 · WebGL2 绿幕实时换背景与 5 景自动轮播 · 浏览器全双工 VAD + AEC · Apple M5 + RTX 4090 双平台实测。

**下一阶段 — `v1.1`**
- [ ] **MCP Client**（Streamable HTTP / SSE）及按角色工具权限开关
- [ ] **轻场景模板与嵌入模式**：智能客服 / 双语讲师模板 + `embed=1` 展厅大屏嵌入
- [ ] **高清局部口型与推理加速**：更清晰口型渲染、TensorRT / CUDA Graph 与单卡多模型异步调度

**更远期**
- [ ] PyPI 发布、稳定核心 API 与 `avatar-pack` 规范、扩充更多免版权官方样例角色包

---

<a id="faq"></a>

## 常见问题（FAQ）

### 1. TalkAlive 和 LiveTalking / Open-LLM-VTuber / Duix-Avatar 有什么区别，怎么选？

- **TalkAlive**（核心 Apache-2.0，零权重入仓）：适合需要模块化 WebRTC 实时推流、6 槽位 25 个内置 Provider、零构建管理后台 TalkAlive Studio（`/admin`）、9 态 `[emo:*]` 情绪动作编排以及浏览器 WebGL2 绿幕实时换景的团队；同时提供静态浏览器 Demo 与 60s CPU 演练模式。
- **[LiveTalking](https://github.com/lipku/LiveTalking)**（Apache-2.0，TalkAlive GPU Worker 上游）：适合只需要轻量 GPU WebRTC/RTMP 实时推流 Worker、服务端视频拼接，且不需要内置浏览器 WebGL2 抠像台与 Studio 后台的场景。
- **[Open-LLM-VTuber](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber)**（后端 MIT；前端自 `v1.2+` 为自定义 Open-LLM-VTuber License 1.0；Live2D 素材受 Live2D 条款约束）：适合偏好 Live2D 2D 动漫角色与跨平台桌面/网页对话的场景（非写实绿幕 WebGL2 抠像）。
- **[Duix-Avatar](https://github.com/duixcom/Duix-Avatar)**（自定义 DUIX.COM 社区协议，须署名，超 MAU/营收门槛需另签商授）：适合离线写实数字人视频生成与克隆管线，不主打实时 WebRTC 对话打断。

### 2. 没有 GPU 能不能跑？浏览器 Demo 和本地 CPU 启动分别能体验到什么？

可以。**[浏览器零安装在线试玩](https://dingguoliang8-eng.github.io/TalkAlive/)** 无需安装和显卡，可直接体验全部 10 套开源免费形象、9 态动作切换、WebGL2 绿幕实时换景、`[emo:*]` 字幕净化、实时打断与纯前端 BYOK 对话（未开启 BYOK 时播放预录演示语音）。本地 CPU 运行 **`./scripts/quickstart.sh`**（Python >= 3.11，约 60 秒）可启动完整交互舞台（`/`）、TalkAlive Studio（`/admin`）与演练模式（`mock` 后端或原生帧率 `stylized_3d`，并可搭配 `edge_tts` / 纯 CPU 离线 `kokoro_local` 与 `sensevoice_local`）。真人写实实时修嘴（`MuseTalk 1.5`）仍需 CUDA 或 Apple Silicon MPS GPU。

### 3. 商用许可边界是什么？

TalkAlive 核心代码（`runtime/`、`web/`、`scripts/`、`config/`、`skills/avatar-pack/`）采用 **Apache-2.0** 协议，Git 仓库与 Docker 镜像**零模型权重入仓**。各上游权重与在线接口许可须按 [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md) 逐项自核：

- `musetalk-1.5`：代码 MIT；商用前须核查 HDTF、`face-parsing`（CelebAMask-HQ）、`sd-vae-ft-mse`（CreativeML Open RAIL-M）与 `s3fd.pth`（WIDER FACE 非商用）条款。
- `wav2lip-256` / `wav2lip-384`：**仅限非商用研究**（LRS2）。
- `quicktalk`：**仅限研究评估**（需显式开启 `ENABLE_QUICKTALK=1`，含非商用 InsightFace）。
- `edge_tts`：LGPL-3.0 + 非官方 Microsoft Edge 接口（无商用 SLA，商用请替换为 `openai_tts` 或合规商用 TTS）。
- `kokoro_local`：权重 Apache-2.0 + 随包 `espeak-ng-data`（`GPL-3.0-or-later`）；`f5_tts`：代码 MIT + Emilia `CC-BY-NC-4.0` 权重。

### 4. 实时打断延迟是多少？

在 RTX 4090 D 实机演示录屏中，**`6 ms`** 是**单次实测的 `turn_id` 取消事件耗时**；**`<50 ms`** 是包含取消大模型流式输出并清空 PCM 队列回待机在内的**端到端目标上限**，不等同于任意公网或云端 API 场景下的最坏延迟保证。

### 5. 如何接入自己的大模型或自定义数字人形象？

- **大模型（BYOK / 自托管）**：在浏览器体验台（`studio.html`）点击「**配置 → BYOK 自由对话**」（支持 `OpenAI` / `DeepSeek` / `OpenRouter` / 本地 `Ollama`），API Key **仅驻留当前标签页浏览器内存**，绝不写入 `localStorage`、`sessionStorage` 或 Cookie。自托管实例可在 `/admin#models`（纯内存 `InMemorySecretStore`）配置 17 组 `openai_compat` 预设（另有 `anthropic_messages` / `dify`），或设置 `OPENAI_BASE_URL` / `OPENAI_API_KEY` / `OPENAI_MODEL`。
- **自定义数字人**：使用 `skills/avatar-pack`（AI Agent Skill + CLI），从 1 张正面照或零原照（`cast`）制作 9 态角色包，详见 [简体中文定制指南](docs/avatar-pack-guide.md)（[English Guide](docs/avatar-pack-guide_en.md)）与 [`skills/avatar-pack/SKILL.md`](skills/avatar-pack/SKILL.md)。

### 6. 生产 GPU 推荐什么配置？

以下数据均取自 [`docs/benchmarks.md`](docs/benchmarks.md) 实测基准：

- **全本地离线旗舰 — NVIDIA RTX 4090（48 GB 显存，CUDA 12.8；或 24 GB+ 档位）**：`MuseTalk 1.5`（`sd-vae fp16, bs=8`）单跑 **`92.2 FPS`**，与 27B LLM + `Qwen3-TTS-1.7B`（`0.66–0.76s` / 24 字，`67 ms` TTFB）三并发 100% 满载时仍稳守 **`29.6 FPS`**；`Qwen3-ASR-0.6B` 为 `0.15s` / 5.3s（`RTF 0.028`）。
- **甜点推荐档 — Apple M5（32 GB 统一内存，MPS/MLX）或 8–12 GB 显卡**：建议**仅将 `MuseTalk 1.5` 放在 GPU**（`TAESD fp16, bs=4`：单跑 **`32.6–34.0 FPS`**，搭配云端 LLM + `Edge-TTS` / CPU `kokoro_local` 为 **`29.5–34.0 FPS`**）；若在 M5 同卡跑 4B LLM + 0.5B TTS，`MuseTalk 1.5` 会降至 `16.2–20.8 FPS`。
- **最低显存参考**：`musetalk-1.5` 最低 6 GB（推荐 8–12 GB+）；`mock` 需 0 GB。

---

## 社区交流与开源协议

欢迎提交 **Issue / PR** 共同打磨 TalkAlive，或扫码加作者微信交流：

<div align="center">
  <img src="assets/community/wechat-qr.jpg" alt="作者微信二维码（备注 TalkAlive）" width="190" /><br/>
  <sub><strong>扫码添加作者微信交流</strong>（加好友请备注 <code>TalkAlive</code>）</sub>
</div>

<br/>

<div align="center">
  <a href="https://www.star-history.com/#dingguoliang8-eng/TalkAlive&Date">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=dingguoliang8-eng/TalkAlive&type=Date&theme=dark" />
      <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=dingguoliang8-eng/TalkAlive&type=Date" />
      <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=dingguoliang8-eng/TalkAlive&type=Date" width="680" />
    </picture>
  </a>
</div>

---

- 核心代码遵循 **Apache License 2.0**（[LICENSE](LICENSE)），第三方与权重许可见 [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) · [NOTICE](NOTICE)。
- `backends/livetalking/` 下的 GPU Worker 基于 [lipku/LiveTalking](https://github.com/lipku/LiveTalking)（Apache-2.0）演进；感谢 [TMElyralab/MuseTalk](https://github.com/TMElyralab/MuseTalk) 与开源数字人社区。
- 异构协议字段参考自 [xinnan-tech/xiaozhi-esp32-server](https://github.com/xinnan-tech/xiaozhi-esp32-server)（MIT）。

如果 TalkAlive 对你有帮助，欢迎点一颗 Star！
