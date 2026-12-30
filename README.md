<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/talkalive-hero-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="assets/readme/talkalive-hero-light.svg" />
  <img src="assets/readme/talkalive-hero-light.svg" alt="TalkAlive — Talk with Real Motion" width="680" />
</picture>

<br/>

[![License](https://img.shields.io/badge/License-Apache%202.0-1D1D1F.svg?style=flat-square)](LICENSE)
[![CI](https://github.com/dingguoliang8-eng/TalkAlive/actions/workflows/ci.yml/badge.svg)](https://github.com/dingguoliang8-eng/TalkAlive/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/Release-v1.0.0%20Studio-16A34A.svg?style=flat-square)](CHANGELOG.md)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-Try%20in%20Browser-0EA5E9.svg?style=flat-square&logo=googlechrome&logoColor=white)](https://dingguoliang8-eng.github.io/TalkAlive/)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg?style=flat-square&logo=python&logoColor=white)](pyproject.toml)

**English** · [简体中文](README_ZH.md)

[Quickstart](#quickstart) · [Compare](#compare) · [Demo](#live-demo) · [Highlights](#why-talkalive) · [Architecture](#architecture) · [Benchmarks](#benchmarks) · [Custom Avatar](#custom-avatar) · [Roadmap](#roadmap) · [FAQ](#faq)

</div>

<div align="center">
  <img src="assets/readme/talkalive-hero-demo.gif" alt="TalkAlive live lip-sync, barge-in &amp; WebGL2 green-screen swap" width="720" />
</div>

**TalkAlive** is an **Apache-2.0** modular real-time digital human runtime that cleanly decouples **low-latency WebRTC lip-sync streaming**, **LLM-driven `[emo:*]` emotion choreography**, **6 explicit-allowlist module slots (25 providers)**, and a built-in zero-build **TalkAlive Studio (`/admin`)** console.

- **[Try Live Demo in Browser](https://dingguoliang8-eng.github.io/TalkAlive/)**: Zero install, zero GPU — test all **10 open-source characters**, 9-state motion switching, real-time WebGL2 green-screen background swapping, `[emo:*]` subtitle sanitization, `<50 ms` barge-in, and optional pure-frontend BYOK chat (OpenAI / DeepSeek / OpenRouter / local Ollama, memory-only key).
- **60-Second Zero-GPU Start**: Launch the full interactive stage, Studio console, and rehearsal mode on any Windows / macOS / Linux laptop.
- **Production GPU Streaming**: Switch to **MuseTalk 1.5** via WebRTC with one config flag — holding **29.6 FPS under 3-way GPU saturation** (`sd-vae fp16, bs=8`) on RTX 4090 (48 GB) alongside a 27B LLM and 1.7B TTS.

<a id="compare"></a>

## How TalkAlive Compares

| Project | License Boundary | Interrupt / Streaming Latency | Browser WebGL2 Chroma-Key | 60s Zero-GPU Experience |
| :--- | :--- | :--- | :--- | :--- |
| **TalkAlive** | Core **Apache-2.0** (0 weights bundled; upstream lip-sync/TTS/ASR weights licensed separately per [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md)) | `turn_id` barge-in (`6 ms` recorded event; `<50 ms` E2E target) · RTX 4090 `MuseTalk 1.5` (`bs=8`, `sd-vae fp16`): `92.2 FPS` solo / `29.6 FPS` 3-way saturated *(distinct from standalone/historical baselines)* | Built-in WebGL2 real-time keying + 5-scene auto-cycle | Static Browser Demo + 60s CPU start (`mock` / `stylized_3d`) |
| **[LiveTalking](https://github.com/lipku/LiveTalking)** *(GPU worker upstream)* | **Apache-2.0** (upstream lip-sync weights licensed separately) | WebRTC / RTMP real-time streaming & voice interrupt *(metrics per official repo & backend)* | Server-side full-body stitching; no built-in browser WebGL2 keying studio | GPU-oriented real-time streaming worker *(per official repo)* |
| **[Open-LLM-VTuber](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber)** | Backend **MIT**; Web UI custom **Open-LLM-VTuber License 1.0** (`v1.2+`); Live2D models under Live2D terms | Live2D Cubism 5.0 expressions + VAD hands-free interrupt *(metrics per official repo)* | Live2D 2D canvas *(not photorealistic green-screen WebGL2 keying)* | Cross-platform CPU / Live2D desktop & web quickstart |
| **[Duix-Avatar](https://github.com/duixcom/Duix-Avatar)** | Custom **DUIX.COM Community License** (attribution required; commercial agreement above MAU/revenue thresholds; per official repo) | Offline photorealistic avatar video generation / cloning *(not WebRTC live barge-in; per official repo)* | Offline video synthesis pipeline *(per official repo)* | Local Docker / GPU-oriented offline pipeline *(per official repo)* |

<a id="quickstart"></a>

## 60-Second Quickstart

```bash
# 1) Local source — zero-GPU CPU rehearsal mode (Python >= 3.11; Windows: .\scripts\quickstart.bat)
git clone https://github.com/dingguoliang8-eng/TalkAlive.git && cd TalkAlive
./scripts/quickstart.sh
# Stage: http://localhost:8000  |  TalkAlive Studio: http://localhost:8000/admin
```

```bash
# 2) Prebuilt Docker (GHCR) — loopback-only demo OR public/LAN with strong admin token
docker run --rm -p 127.0.0.1:8000:8000 -e TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1 ghcr.io/dingguoliang8-eng/talkalive:latest
docker run --rm -p 8000:8000 -e TALKALIVE_ADMIN_TOKEN=<your-strong-secret> ghcr.io/dingguoliang8-eng/talkalive:latest
```

> Also available via **[Browser Live Demo](https://dingguoliang8-eng.github.io/TalkAlive/)**, **Pinokio**, **Docker Compose**, and **CUDA / Apple Silicon GPU mode** — see [Full Quickstart & GPU Deployment](#quickstart-gpu).
>
> **AI Agent Skill (`avatar-pack`)**: Build a seamless 9-state avatar pack from 1 photo with Claude Code, Codex, OpenClaw, Cursor, or Antigravity — load [`skills/avatar-pack/SKILL.md`](skills/avatar-pack/SKILL.md) (see [English Quick Start](skills/avatar-pack/README_EN.md)).

---

<a id="live-demo"></a>

## Live Demo

> Captured end-to-end on an **RTX 4090 D** (`MuseTalk 1.5` lip-sync + `Edge-TTS` + local LLM streaming + 25fps WebRTC). Watch `idle` breathing → `welcome` wave → `explain` N-1 frame-anchor transition → `happy` smile → mid-sentence **barge-in back to idle** (6 ms recorded event; `<50 ms` end-to-end target incl. LLM cancel & PCM queue flush). All `[emo:*]` tags are stripped on the fly and never leak into speech or subtitles.

https://github.com/user-attachments/assets/5bc543ad-1c2f-43f1-8045-ece5d012bae9

<details>
<summary>More captures — 5-Emotion Showcase (11.5s) &amp; 9-State Overview (7.9s)</summary>

**5-Emotion Quick Showcase (11.5s · 4 `explain` rotations + interrupt)**

https://github.com/user-attachments/assets/3feb5c0c-5011-4f7c-aba7-bb5076da791b

**All 9 Avatar States Overview (7.9s · `idle / welcome / thinking / explain ×4 / nod / happy`)**

https://github.com/user-attachments/assets/731cd79f-e976-41b4-a9e4-26c132a18421

</details>

### Flagship v4 Avatar Lineup (1080×1920 · 9-State · Free & Open Source)

TalkAlive ships **10 free open-source built-in avatar packs** — retaining all **6 existing packs** and incrementally adding **4 new native 1080p flagship packs** (2 real-scene showroom presenters + 2 pure green-screen hosts with 5 official 9:16 backgrounds for real-time WebGL2 chroma-key swapping).

<div align="center">
  <img src="assets/readme/flagship_4_grid_1920x1080.png" alt="TalkAlive 4 Flagship Digital Humans (1080p Native · Showroom + Green-Screen Keyed)" width="100%" />
</div>

<br/>

Click any poster below to play or download the voiced native **1080p** MP4 (`MuseTalk 1.5` on RTX 4090 · 25fps · BT.709 · `+faststart`) hosted under [`demo-assets-v2`](https://github.com/dingguoliang8-eng/TalkAlive/releases/tag/demo-assets-v2):

<table>
  <tr>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/showroom_female_v4_voiced_1080p.mp4">
        <img src="assets/demo/showcase_v2/showroom_female_v4.webp" alt="Showroom Female v4 (1080p)" width="155" />
      </a><br/>
      <b>Showroom Female v4</b><br/>
      <sub>1080×1920 · 28.0s · 7.2 MiB</sub>
    </td>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/showroom_male_v4_voiced_1080p.mp4">
        <img src="assets/demo/showcase_v2/showroom_male_v4.webp" alt="Showroom Male v4 (1080p)" width="155" />
      </a><br/>
      <b>Showroom Male v4</b><br/>
      <sub>1080×1920 · 28.0s · 7.7 MiB</sub>
    </td>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_female_v4_showcase_autoswitch_1080p.mp4">
        <img src="assets/demo/showcase_v2/greenscreen_female_v4.webp" alt="Green-Screen Female v4 (1080p Auto-Switch)" width="155" />
      </a><br/>
      <b>Green-Screen Female v4</b><br/>
      <sub>1080×1920 · 28.2s · 7.6 MiB (5-BG)</sub>
    </td>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_male_v4_showcase_autoswitch_1080p.mp4">
        <img src="assets/demo/showcase_v2/greenscreen_male_v4.webp" alt="Green-Screen Male v4 (1080p Auto-Switch)" width="155" />
      </a><br/>
      <b>Green-Screen Male v4</b><br/>
      <sub>1080×1920 · 28.6s · 8.4 MiB (5-BG)</sub>
    </td>
  </tr>
</table>

| Flagship Pack | Type | Resolution & States | Voice / Showcase Downloads (`demo-assets-v2`) |
| :--- | :--- | :--- | :--- |
| **[`showroom_female_v4`](assets/demo-avatar-showroom-female/manifest.json)** | Real Showroom (Female) | `1080×1920` · 9-state closed-lip | `zh-CN-XiaoxiaoNeural` · [1080p Voiced MP4 (7.2 MiB)](https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/showroom_female_v4_voiced_1080p.mp4) |
| **[`showroom_male_v4`](assets/demo-avatar-showroom-male/manifest.json)** | Real Showroom (Male) | `1080×1920` · 9-state closed-lip | `zh-CN-YunxiNeural` · [1080p Voiced MP4 (7.7 MiB)](https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/showroom_male_v4_voiced_1080p.mp4) |
| **[`greenscreen_female_v4`](assets/demo-avatar-greenscreen-female/manifest.json)** | Pure Green-Screen (Female) | `1080×1920` · 9-state closed-lip | `zh-CN-XiaoxiaoNeural` · [Track B 5-BG Auto-Switch (7.6 MiB)](https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_female_v4_showcase_autoswitch_1080p.mp4) · [Track A Pure Green (9.1 MiB)](https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_female_v4_voiced_1080p.mp4) |
| **[`greenscreen_male_v4`](assets/demo-avatar-greenscreen-male/manifest.json)** | Pure Green-Screen (Male) | `1080×1920` · 9-state closed-lip | `zh-CN-YunxiNeural` · [Track B 5-BG Auto-Switch (8.4 MiB)](https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_male_v4_showcase_autoswitch_1080p.mp4) · [Track A Pure Green (9.8 MiB)](https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_male_v4_voiced_1080p.mp4) |

<details>
<summary>Green-screen auto-switch 5-background chroma-key verification (dark-hair anti-spill)</summary>

Track A keeps the **pure green-screen voiced MP4** inside each avatar pack so browser WebGL2 chroma-keying never double-composites. Track B auto-cycles **Raw Green → 5 Official 9:16 Backgrounds** (`assets/backgrounds/`) using the exact YCbCr chroma-key, warm-skin protection, and dark-hair spill-suppression parameters of `web/chroma-key.js`.

<table>
  <tr>
    <td align="center" width="50%">
      <img src="assets/readme/greenscreen_female_autoswitch_preview.jpg" alt="greenscreen_female_v4 6-panel chroma-key preview" width="100%" /><br/>
      <sub><b><code>greenscreen_female_v4</code></b> — 1 pure green + 5 official 9:16 scenes</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/readme/greenscreen_male_autoswitch_preview.jpg" alt="greenscreen_male_v4 6-panel chroma-key preview" width="100%" /><br/>
      <sub><b><code>greenscreen_male_v4</code></b> — 1 pure green + 5 official 9:16 scenes</sub>
    </td>
  </tr>
</table>

</details>

### Existing 6-Avatar Showcase Gallery

Click any poster to play or download the voiced HD MP4 from [`demo-assets-v1`](https://github.com/dingguoliang8-eng/TalkAlive/releases/tag/demo-assets-v1) (25fps, BT.709, `+faststart`). Realistic characters use `MuseTalk 1.5`; 3D characters use native animated talking clips aligned to speech spans.

<table>
  <tr>
    <td align="center" width="33%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_showroom_presenter_showcase_1080p.mp4">
        <img src="assets/demo/showcase_v2/qwen_showroom_presenter.webp" alt="Showroom Presenter (1080p)" width="175" />
      </a><br/>
      <b>Showroom Presenter</b><br/>
      <sub>Wan 2.7 · 1080×1920 · 32.7s · 10.5 MiB</sub>
    </td>
    <td align="center" width="33%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_livestream_host_showcase_1080p.mp4">
        <img src="assets/demo/showcase_v2/qwen_livestream_host.webp" alt="Livestream Host (1080p)" width="175" />
      </a><br/>
      <b>Livestream Host</b><br/>
      <sub>Wan 2.7 · 1080×1920 · 31.8s · 19.1 MiB</sub>
    </td>
    <td align="center" width="33%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_livestream_host_showcase_720p_v2.mp4">
        <img src="assets/demo/showcase_v2/gflow_livestream_host.webp" alt="Livestream Host (720p)" width="175" />
      </a><br/>
      <b>Livestream Host (Natural)</b><br/>
      <sub>Omni 1.2 Flash · 720×1280 · 31.9s · 9.2 MiB</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="33%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_female_showcase_720p_v2.mp4">
        <img src="assets/demo/showcase_v2/gflow_showroom_female.webp" alt="Showroom Female (720p)" width="175" />
      </a><br/>
      <b>Showroom Female</b><br/>
      <sub>Omni 1.2 Flash · 720×1280 · 32.3s · 6.4 MiB</sub>
    </td>
    <td align="center" width="33%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_male_showcase_720p_v2.mp4">
        <img src="assets/demo/showcase_v2/gflow_showroom_male.webp" alt="Showroom Male (720p)" width="175" />
      </a><br/>
      <b>Showroom Male</b><br/>
      <sub>Omni 1.2 Flash · 720×1280 · 33.9s · 6.0 MiB</sub>
    </td>
    <td align="center" width="33%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_stylized_3d_showcase_720p_v3.mp4">
        <img src="assets/demo/showcase_v2/gflow_stylized_3d.webp" alt="Stylized 3D Character (720p)" width="175" />
      </a><br/>
      <b>Stylized 3D Character</b><br/>
      <sub>Omni 1.2 Flash · 720×1280 · 32.0s · 5.9 MiB</sub>
    </td>
  </tr>
</table>

### TalkAlive Studio (`/admin`) & Interactive Stage (`/`)

<table>
  <tr>
    <td align="center" width="50%">
      <img src="assets/readme/studio-stage-live.png" alt="Interactive Stage (/) with Live WebGL2 Chroma-Key, Clean Subtitles & Stop/Barge-in" width="100%" /><br/>
      <sub><b>Interactive Stage (<code>/</code>)</b> — Flagship avatar, live WebGL2 background swap, tool pill, clean subtitles &amp; instant Stop</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/readme/studio-avatars-greenscreen.png" alt="Studio #avatars 10-Avatar Gallery & WebGL2 Green-Screen Lightbox" width="100%" /><br/>
      <sub><b>Avatars &amp; Green-Screen (<code>/admin#avatars</code>)</b> — 10-avatar matrix, voiced 1080p lightbox &amp; 5-scene auto-cycle</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="assets/readme/studio-emotion-mapping.png" alt="Visual [emo:*] Emotion Mapping Editor" width="100%" /><br/>
      <sub><b>Emotion Mapping Editor</b> — Visual <code>[emo:*]</code> slot rules, weighted <code>explain</code> rotation &amp; live prompt preview</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/readme/studio-models-plugins.png" alt="Studio #models 6 Slots / 25 Providers Overview" width="100%" /><br/>
      <sub><b>Models &amp; Plugins (<code>/admin#models</code>)</b> — 6 pluggable slots, 25 verified providers &amp; RAM-only secret store</sub>
    </td>
  </tr>
</table>

---

<a id="why-talkalive"></a>

## Why TalkAlive

| Capability | What It Delivers |
| :--- | :--- |
| **TalkAlive Studio (`/admin`)** | Built-in zero-build ES Module console backed by SQLite: manage **Roles, Avatars, Knowledge Bases, Models & Plugins, and Devices (`tad_*`)** with RAM-only secret storage. |
| **Emotion Mapping & 1-Click Baking** | Visual **`[emo:*]` emotion-to-clip editor** (avatar defaults + per-role Copy-on-Override), single-clip or full-pack upload, and async **MuseTalk 1.5** baking straight from Studio. |
| **WebGL2 Real-Time Chroma-Key** | Asset-level green-screen gating, 5 official 9:16 backgrounds (`assets/backgrounds/`), and real-time **WebGL2 green-screen removal** with dark-hair anti-spill shader compositing & 5-scene auto-cycle right in the browser. |
| **9-State Choreography & True Barge-In** | Weighted (`6:3:3:1`) `explain` gesture rotation, BT.709 `seamlock` transitions, streaming `[emo:*]`/`<think>` sanitization, and **`<50 ms` `turn_id` cancellation** with PCM queue flush. |
| **Browser Full-Duplex VAD + AEC** | Pure-frontend Web Audio VAD with hysteresis + echo cooldown, real `track.getSettings()` AEC reporting, and playback-lifecycle motion guards. |
| **Zero-Weight Compliance** | **Zero model weights committed.** Weights download on demand via `scripts/download_weights.py` with explicit upstream license prompts. |

---

<a id="architecture"></a>

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/talkalive-architecture-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="assets/readme/talkalive-architecture-light.svg" />
  <img src="assets/readme/talkalive-architecture-light.svg" alt="TalkAlive v1.0.0 System Architecture" width="100%" />
</picture>

<details>
<summary>View editable Mermaid source</summary>

```mermaid
flowchart LR
    subgraph Client["Browser & Studio"]
        Stage["Interactive Stage (/) · VAD + AEC · WebGL2"]
        Studio["TalkAlive Studio (/admin) · SQLite"]
    end
    subgraph Core["TalkAlive Runtime (FastAPI)"]
        TP["TurnPipeline · True Barge-In"]
        EP["EmotionPrefixParser ([emo:*] / <think>)"]
        REG["6 Explicit-Allowlist Slots (25 Providers)"]
    end
    subgraph Out["Dual-Track Output"]
        GPU["Track A: GPU WebRTC (MuseTalk 1.5 / Wav2Lip / QuickTalk)"]
        CPU["Track B: Zero-GPU (mock / stylized_3d native FPS)"]
    end
    Stage <-->|"HTTP / WS"| TP
    Studio <-->|"REST"| REG
    TP --> EP --> Stage
    TP <--> REG
    REG -->|"PCM v1"| GPU
    GPU -->|"25fps WebRTC"| Stage
    TP -.->|"state sync"| CPU
```

</details>

### Dual-Track Avatar Pipeline

| Track | Assets | Lip-Sync Mode | Runtime & FPS | Best Fit |
| :--- | :--- | :--- | :--- | :--- |
| **Photorealistic (`realistic`)** | 9 closed-lip silent clips | `closed_lips` | GPU real-time lip-sync (`MuseTalk 1.5` default) over WebRTC (25fps) | Human hosts, concierge, enterprise avatars |
| **Stylized 3D (`stylized_3d`)** | `idle`/`thinking` closed-lip + 7 talking clips | `animated_talk` | **Browser native FPS (30/60fps), 0 GPU** synced to TTS start/stop | Mascots, IP characters, zero-GPU kiosks |

---

<a id="benchmarks"></a>

## Benchmarks & Model Selection

Measured end-to-end on **Apple M5 (32 GB unified memory, MPS/MLX)** and **NVIDIA RTX 4090 (48 GB VRAM, CUDA 12.8)**. Full methodology and logs live in **[docs/benchmarks.md](docs/benchmarks.md)**.

### Dual-Platform Concurrency Matrix

| Engine / Component | Apple M5 (32 GB) | RTX 4090 (48 GB) | Key Takeaway |
| :--- | :--- | :--- | :--- |
| **`MuseTalk 1.5`** (standalone) | **32.6–34.0 FPS** (`TAESD fp16, bs=4`) | **92.2 FPS** (`sd-vae fp16, bs=8`) | Commercial-friendly default |
| **`MuseTalk 1.5`** (+ local LLM + TTS) | 16.2–20.8 FPS (4B + 0.5B) | **29.6 FPS** (27B + 1.7B, 100% sat.) | Stays **above 25 FPS** under saturation |
| **`QuickTalk`** (standalone → saturated) | 24.9–25.2 FPS (LSTM `bs=1`) | **307.5 FPS** → **22.0 FPS** | Fast idle; drops 14× under contention |
| **`Edge-TTS`** *(Default)* | ~3.55s / 24 chars · 0 GPU | 2.10s / 24 chars · 0 GPU | Zero-key, zero VRAM default |
| **`kokoro_local`** (CPU `sherpa-onnx`) | 3.90–4.23s (`RTF 0.58–0.75`) · `140 MB` | CPU offline · 0 GPU | Offline zero-GPU TTS (`pip install -e ".[kokoro]"`) |
| **Local GPU TTS** (24 chars) | 1.82–2.15s (`CosyVoice3-0.5B` MLX) | **0.66–0.76s** (`Qwen3-TTS-1.7B`, `67 ms` TTFB) | Production voice cloning |
| **Local ASR** | `SenseVoice int8` (`233 MB`, 0 GPU) | **`Qwen3-ASR-0.6B`** (`0.15s` / 5.3s, **`RTF 0.028`**) | 35× real-time on 4090 |

### Recommended Deployment Tiers

| Tier | Target Hardware | LLM | TTS | ASR | Lip-Sync |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1. Zero-GPU Start** | Any laptop / CPU server | Rehearsal / Cloud API | `edge_tts` *(default)* or `kokoro_local` | `sensevoice_local` (CPU) | `mock` |
| **2. Sweet Spot** | Apple Silicon / 8–12 GB GPU | Cloud OpenAI-compat API | `edge_tts` or `kokoro_local` | `sensevoice_local` (CPU) | **`MuseTalk 1.5`** (GPU dedicated) |
| **3. Full Offline Local** | RTX 4090 / 24 GB+ VRAM | Local LLM (e.g. Ollama / vLLM) | `Qwen3-TTS-1.7B` / `CosyVoice3-0.5B` | `Qwen3-ASR-0.6B` / `SenseVoice` | **`MuseTalk 1.5`** (`bs=8`) |

<details>
<summary>Lip-sync backend hardware requirements &amp; licenses</summary>

| Backend | GPU | VRAM (Min / Rec.) | License Boundary |
| :--- | :---: | :--- | :--- |
| **`mock`** | No | 0 GB | **Apache-2.0**, commercial-friendly |
| **`musetalk-1.5`** *(default)* | CUDA / MPS | 6 GB / 8–12 GB+ | MIT code; verify HDTF & `face-parsing` terms |
| **`wav2lip-256`** | CUDA | 4 GB / 6 GB+ | **Non-commercial research only** (LRS2) |
| **`wav2lip-384`** | CUDA | 6 GB / 8 GB+ | **Non-commercial research only** (LRS2) |
| **`quicktalk`** | CUDA / MPS | 8 GB / 12 GB+ | **Research only** (`ENABLE_QUICKTALK=1`, InsightFace) |

</details>

---

<a id="quickstart-gpu"></a>

## Deployment Options (Pinokio / Docker / GPU)

### Fastest Paths (Zero GPU)

- **Browser Playground (Zero Install)**: Open **[TalkAlive Live Demo](https://dingguoliang8-eng.github.io/TalkAlive/)**.
- **Pinokio (1-Click)**: **Discover → Download from URL** → paste `https://github.com/dingguoliang8-eng/TalkAlive` → **Install → Start**.
- **Docker Compose (CPU)**: `docker compose --profile mock up`.
- **GHCR Auth Guard Note**: Because the container listens on `0.0.0.0:8000` internally (`Dockerfile`), standalone `docker run` fails closed at startup unless you pass `-e TALKALIVE_ADMIN_TOKEN=<your-strong-secret>` (public/LAN) or explicitly opt in with `-e TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1` on a loopback-only `-p 127.0.0.1:8000:8000` port mapping.

### Local Source — GPU Mode (CUDA & Apple Silicon MPS)

Auto-loads `config/talkalive.gpu.yaml` (`sensevoice_local` + Ollama `qwen3.5:4b` + `edge_tts` + `musetalk-1.5` + `local_docs` + 4 default tools enabled with `http_webhook` off) with non-blocking readiness checks and graceful `mock` fallback (`LIPSYNC_BACKEND=auto` also supported) if the Worker is offline.

```bash
# macOS / Linux / WSL2 (Windows: powershell -ExecutionPolicy Bypass -File .\scripts\quickstart.ps1 -Mode gpu)
./scripts/quickstart.sh --gpu
```

**Docker Compose (Full GPU Stack)**

```bash
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk \
  --worker-root ./backends/livetalking --models-dir ./weights --output-dir ./data/avatars
docker compose --profile gpu up -d --build
```

<details>
<summary>Connect any OpenAI-compatible LLM &amp; switch bilingual voices</summary>

Configure persistently in **`/admin#models`**, use **LLM Settings** in the stage header (RAM-only), or pass environment variables:

```bash
# OpenAI / DeepSeek / Qwen / Ollama / vLLM
export OPENAI_BASE_URL="https://api.openai.com/v1"     # Ollama: http://127.0.0.1:11434/v1
export OPENAI_API_KEY="sk-your-key"                    # Ollama: ollama
export OPENAI_MODEL="gpt-4o-mini"                      # Ollama: qwen3.5:4b

# Optional English voice (default: zh-CN-XiaoxiaoNeural)
export EDGE_TTS_VOICE="en-US-AriaNeural"
./scripts/quickstart.sh
```

> Full bare-metal, public HTTPS/WebRTC, and AutoDL setup: [docs/deployment_en.md](docs/deployment_en.md) · [docs/autodl.md](docs/autodl.md).

</details>

---

<a id="custom-avatar"></a>

## Build Your Own Avatar

Use the built-in **`skills/avatar-pack`** (AI Agent Skill + CLI) to turn **1 clear frontal photo** (`generate` / `upload`) or **zero photos** (`cast`) into a flicker-free, BT.709-locked 9-state avatar pack with automatic framing alignment (`4% / 92% / 4%` default), closed-lip QA gates, and `SHA256SUMS`.

- **Fastest (AI Agent)**: Load [`skills/avatar-pack/SKILL.md`](skills/avatar-pack/SKILL.md) in Claude Code / Cursor / Codex / Antigravity / OpenClaw and send your photo path (or a 1-sentence character brief). It runs guided intake → anchor review → 9-state generation → `build` → `verify` → export automatically.
- **Two Live-Verified Video Routes**:
  - **Google Flow / Gemini** (`nano3` 2K anchor + `Omni 1.2 Flash` start/end locked `4s / 9:16` @ `720p`): [`project.google_gflow.yaml`](skills/avatar-pack/examples/project.google_gflow.yaml)
  - **Aliyun DashScope Wan 2.7** (`wan2.7-image-pro` 2K + `wan2.7-i2v` `4s / 1080p`): [`project.aliyun_dashscope.yaml`](skills/avatar-pack/examples/project.aliyun_dashscope.yaml)
- **Open & Extensible**: Plug in any video model via `local_import`, `http_template`, or a custom `VideoGenProvider`.
- **10 Free Open-Source Built-in Avatar Packs** (**6 existing + 4 new 1080p v4 flagship packs**, plus 5 official 9:16 backgrounds in [`assets/backgrounds/`](assets/backgrounds/manifest.json)):
  - **Existing 6 packs (`assets/`)**: [`demo-avatar/`](assets/demo-avatar/manifest.json) (9-state realistic), [`demo-avatar-male/`](assets/demo-avatar-male/manifest.json) (9-state realistic), [`demo-avatar-3d/`](assets/demo-avatar-3d/manifest.json) (9-state `stylized_3d`), [`demo-avatar-qwen-showroom/`](assets/demo-avatar-qwen-showroom/manifest.json) (9-state realistic), [`demo-avatar-qwen-livestream/`](assets/demo-avatar-qwen-livestream/manifest.json) (8-state realistic), and [`demo-avatar-gflow-livestream/`](assets/demo-avatar-gflow-livestream/manifest.json) (8-state realistic).
  - **New 4 flagship v4 packs (`assets/`)**: [`demo-avatar-showroom-female/`](assets/demo-avatar-showroom-female/manifest.json) (`showroom_female_v4`, real showroom), [`demo-avatar-showroom-male/`](assets/demo-avatar-showroom-male/manifest.json) (`showroom_male_v4`, real showroom), [`demo-avatar-greenscreen-female/`](assets/demo-avatar-greenscreen-female/manifest.json) (`greenscreen_female_v4`, pure green-screen), and [`demo-avatar-greenscreen-male/`](assets/demo-avatar-greenscreen-male/manifest.json) (`greenscreen_male_v4`, pure green-screen).

Guides: **[English Guide](docs/avatar-pack-guide_en.md)** · **[简体中文指南](docs/avatar-pack-guide.md)** · **[`avatar-pack` English Quick Start](skills/avatar-pack/README_EN.md)** · **[Full README](skills/avatar-pack/README.md)** · **[SKILL.md](skills/avatar-pack/SKILL.md)**

---

## 6 Pluggable Slots · 25 Built-in Providers

Verified offline via `python -m runtime.providers.check --all` (**25/25 passed**: 21 functional + 4 explicit `off` providers).

| Slot | Count | Built-in Providers |
| :--- | :---: | :--- |
| **1. ASR** | 6 | `openai_whisper` (3 presets), `sensevoice_local`, `doubao_stream_asr`, `dashscope_paraformer_ws`, `funasr_server`, `off` |
| **2. LLM** | 3 | `openai_compat` (17 presets), `anthropic_messages`, `dify` |
| **3. TTS** | 9 | `edge_tts` *(default)*, `kokoro_local` *(CPU)*, `openai_tts` (5 presets), `f5_tts`, `qwen3_tts`, `doubao_stream_tts`, `dashscope_cosyvoice_ws`, `minimax_http_tts`, `off` |
| **4. LipSync** | 2 | `mock` *(CPU default)*, `livetalking` *(GPU worker)* |
| **5. Knowledge** | 3 | `local_docs` *(Markdown/JSON BM25)*, `ragflow`, `off` |
| **6. Tools** | 2 | `default` (4 on by default: `get_current_time`, `web_search`, `get_weather`, `get_news`; `http_webhook` off by default), `off` |

> **Enable `kokoro_local` (offline CPU TTS)**:
> ```bash
> pip install -e ".[kokoro]"
> python scripts/download_weights.py --engine kokoro-local --target-dir ./weights
> ```
> After extracting `kokoro-int8-multi-lang-v1_1.tar.bz2` into `weights/kokoro-onnx/`, verify with `--check --accept-license` (default path: `weights/kokoro-onnx/kokoro-int8-multi-lang-v1_1`, env: `KOKORO_MODEL_DIR`).

<details>
<summary>Presets, config precedence, Studio auth, API quickref &amp; tests</summary>

- **Presets**: `openai_compat` registers 17 LLM endpoints (OpenAI, DeepSeek, DashScope, OpenRouter, Doubao Ark, Zhipu GLM, SiliconFlow, Moonshot, MiniMax, Gemini, iFlytek Spark, Volcengine Edge Gateway, Ollama, vLLM, SGLang, LM Studio, Xinference). `openai_tts` registers 5 backend presets (Studio quick-add cards surface 3; the other 2 work via custom OpenAI TTS endpoint).
- **Config precedence**: `ENV` (highest) → SQLite `/admin#models` defaults (RAM-only secrets via `InMemorySecretStore`) → Startup YAML baseline (`config/talkalive.example.yaml` / `talkalive.gpu.yaml`).
- **Studio security**: Loopback (`127.0.0.1` / `localhost`) opens directly; non-loopback (`0.0.0.0`) requires `TALKALIVE_ADMIN_TOKEN`.
- **`thinking` control**: Defaults to `thinking_mode: "off"` for crisp latency; supports `on` / `auto` with streaming `<think>...</think>` stripping so reasoning never leaks into TTS.
- **Core API**:
  - `GET /api/v1/health` · `GET /api/v1/status` · `POST /api/v1/session`
  - `WS /ws/chat/{session_id}` (`chat`, `interrupt`, `set_avatar`, `set_role`, `rehearsal`, `config`)
  - `POST /api/v1/admin/avatars/{id}/clips` (single-clip upload & baking) · `POST /api/v1/asr/transcribe` · `POST /api/v1/tts/preview`
  - `POST /api/v1/device/heartbeat` · `GET /api/v1/device/role` (Bearer `tad_*`)
- **Automated tests**:
  ```bash
  uv venv --python 3.12 .venv && source .venv/bin/activate
  uv pip install -e ".[dev]" -e "./skills/avatar-pack"
  PYTHONPATH=. python3 -m runtime.providers.check --all
  pytest -m "not slow" -v
  node --test tests/*.mjs
  ```

</details>

---

## Documentation

| Topic | Links |
| :--- | :--- |
| **Deployment** (CPU / GPU / Docker / WebRTC) | [English](docs/deployment_en.md) · [中文](docs/deployment.md) |
| **Usage** (Slots / `[emo:*]` / Troubleshooting) | [English](docs/usage_en.md) · [中文](docs/usage.md) |
| **Hardware Benchmarks** (M5 + RTX 4090) | [docs/benchmarks.md](docs/benchmarks.md) |
| **Custom Avatar Guide** (`avatar-pack`) | [English](docs/avatar-pack-guide_en.md) · [中文](docs/avatar-pack-guide.md) |
| **Custom Provider Guide** | [docs/custom-provider.md](docs/custom-provider.md) |
| **AutoDL Deployment Hygiene** | [docs/autodl.md](docs/autodl.md) |
| **Contributor / Agent Guide** | [AGENTS.md](AGENTS.md) |
| **Release History** | [CHANGELOG.md](CHANGELOG.md) |

---

<a id="roadmap"></a>

## Roadmap

**Shipped in `v1.0.0` Studio**: TalkAlive Studio (`/admin`) · 6 slots / 25 verified providers (incl. `kokoro_local` & 5 built-in tools) · 10 free open-source built-in avatar packs (6 existing + 4 flagship 1080p v4) + 5 official 9:16 backgrounds · Visual `[emo:*]` mapping editor · 1-click clip/pack MuseTalk 1.5 baking · WebGL2 real-time green-screen chroma-key & 5-scene auto-cycle · Full-duplex browser VAD + AEC · Dual-platform M5 + RTX 4090 benchmarks.

**Next — `v1.1`**
- [ ] **MCP Client** (Streamable HTTP / SSE) with per-role tool permissions
- [ ] **Lightweight Scenario Templates & Embed Mode** (Customer Support / Bilingual Lecturer presets + `embed=1` kiosk iframe)
- [ ] **HD Lip-Sync & Acceleration** (sharper mouth rendering, TensorRT / CUDA Graph, async multi-model GPU scheduling)

**Future**
- [ ] PyPI release, stabilized public API & `avatar-pack` spec, and more royalty-free official avatar packs

---

<a id="faq"></a>

## FAQ

### 1. How does TalkAlive differ from LiveTalking, Open-LLM-VTuber, and Duix-Avatar — and which should I choose?

- **TalkAlive** (core Apache-2.0, zero weights bundled): Choose it if you want a modular WebRTC runtime with 6 pluggable slots (25 providers), built-in zero-build TalkAlive Studio (`/admin`), LLM-driven 9-state `[emo:*]` choreography, browser WebGL2 green-screen chroma-key, and both a static browser demo and 60s CPU rehearsal start.
- **[LiveTalking](https://github.com/lipku/LiveTalking)** (Apache-2.0; TalkAlive's GPU worker upstream): Choose it if you only need a lightweight GPU-oriented WebRTC/RTMP lip-sync streaming worker with server-side stitching and no browser WebGL2 keying studio or Studio control plane.
- **[Open-LLM-VTuber](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber)** (MIT backend; custom Open-LLM-VTuber License 1.0 Web UI on `v1.2+`; Live2D assets under Live2D terms): Choose it if you prefer Live2D 2D anime characters and cross-platform desktop/web chat rather than photorealistic green-screen WebGL2 keying.
- **[Duix-Avatar](https://github.com/duixcom/Duix-Avatar)** (custom DUIX.COM Community License; attribution required, commercial agreement above MAU/revenue thresholds): Choose it for offline photorealistic avatar video generation/cloning rather than live WebRTC dialogue with barge-in.

### 2. Can I run TalkAlive without a GPU? What works in the Browser Demo vs. local CPU start?

Yes. The **[Browser Live Demo](https://dingguoliang8-eng.github.io/TalkAlive/)** requires zero installation and zero GPU — you can test all 10 open-source characters, 9-state motion switching, WebGL2 green-screen background swapping, `[emo:*]` subtitle sanitization, barge-in, and optional pure-frontend BYOK chat (pre-recorded voice replies play in demo mode when BYOK is off). Running **`./scripts/quickstart.sh`** locally on CPU (Python >= 3.11, ~60 seconds) launches the full stage (`/`), TalkAlive Studio (`/admin`), and CPU rehearsal mode (`mock` backend, native-FPS `stylized_3d`, plus optional `edge_tts` / offline CPU `kokoro_local` and `sensevoice_local`). Real-time lip-sync for photorealistic avatars (`MuseTalk 1.5`) still requires a CUDA or Apple Silicon MPS GPU.

### 3. What is the commercial license boundary?

TalkAlive's core runtime (`runtime/`, `web/`, `scripts/`, `config/`, `skills/avatar-pack/`) is licensed under **Apache-2.0**, and **zero model weights** are committed to Git or bundled in Docker images. Optional upstream weights and endpoints carry separate terms that you must audit in [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md) before commercial deployment:

- `musetalk-1.5`: MIT code; verify HDTF, `face-parsing` (CelebAMask-HQ), `sd-vae-ft-mse` (CreativeML Open RAIL-M), and `s3fd.pth` (WIDER FACE non-commercial).
- `wav2lip-256` / `wav2lip-384`: **non-commercial research only** (LRS2).
- `quicktalk`: **research/evaluation only** (opt-in `ENABLE_QUICKTALK=1`, InsightFace non-commercial).
- `edge_tts`: LGPL-3.0 + unofficial Microsoft Edge endpoint (no commercial SLA; swap to `openai_tts` or a licensed TTS in production).
- `kokoro_local`: Apache-2.0 weights + bundled `espeak-ng-data` (`GPL-3.0-or-later`); `f5_tts`: MIT code + Emilia `CC-BY-NC-4.0` weights.

### 4. What is the real-time barge-in (interrupt) latency?

In our RTX 4090 D demo capture, **`6 ms`** is a single recorded `turn_id` cancellation event. **`<50 ms`** is the **end-to-end target** including LLM stream cancellation and PCM queue flush back to `idle` — not a guaranteed worst-case SLA across arbitrary networks or cloud providers.

### 5. How do I connect my own LLM or build a custom digital human avatar?

- **LLM (BYOK / Self-Hosted)**: In the browser Live Demo (`studio.html`), open **Config → BYOK** (`OpenAI`, `DeepSeek`, `OpenRouter`, or local `Ollama`); your API key lives **only in browser tab memory** and is never written to `localStorage`, `sessionStorage`, or cookies. When self-hosting, configure any of the 17 `openai_compat` presets (plus `anthropic_messages` / `dify`) in `/admin#models` (RAM-only `InMemorySecretStore`) or via `OPENAI_BASE_URL` / `OPENAI_API_KEY` / `OPENAI_MODEL`.
- **Custom Avatar**: Use `skills/avatar-pack` (AI Agent Skill + CLI) from 1 frontal photo or zero photos (`cast`). Follow the [English Avatar Pack Guide](docs/avatar-pack-guide_en.md) ([中文指南](docs/avatar-pack-guide.md)) and [`skills/avatar-pack/SKILL.md`](skills/avatar-pack/SKILL.md).

### 6. What GPU hardware is recommended for production?

Based on the measurements in [`docs/benchmarks.md`](docs/benchmarks.md):

- **Full Offline Local — NVIDIA RTX 4090 (48 GB VRAM, CUDA 12.8; or 24 GB+ tier)**: `MuseTalk 1.5` (`sd-vae fp16, bs=8`) runs at **`92.2 FPS` solo** and holds **`29.6 FPS` under 3-way 100% GPU saturation** alongside a 27B LLM and `Qwen3-TTS-1.7B` (`0.66–0.76s` / 24 chars, `67 ms` TTFB), with `Qwen3-ASR-0.6B` (`0.15s` / 5.3s, `RTF 0.028`).
- **Sweet Spot — Apple M5 (32 GB unified memory, MPS/MLX) or 8–12 GB GPU**: keep **only `MuseTalk 1.5` on the GPU** (`TAESD fp16, bs=4`: **`32.6–34.0 FPS` solo**, **`29.5–34.0 FPS`** with cloud LLM + `Edge-TTS` / CPU `kokoro_local`). Co-locating a 4B LLM + 0.5B TTS on M5 drops `MuseTalk 1.5` to `16.2–20.8 FPS`.
- **Minimum VRAM** (backend spec): `musetalk-1.5` needs 6 GB minimum (8–12 GB+ recommended); `mock` needs 0 GB.

---

## Community & License

Contributions, Issues, and PRs are welcome! Join technical discussions on WeChat:

<div align="center">
  <img src="assets/community/wechat-qr.jpg" alt="Author WeChat QR Code (Note: TalkAlive)" width="190" /><br/>
  <sub><strong>Scan to connect on WeChat</strong> (please note <code>TalkAlive</code>)</sub>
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

- Core runtime licensed under **Apache License 2.0** ([LICENSE](LICENSE)). Third-party & weight terms: [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) · [NOTICE](NOTICE).
- GPU worker under `backends/livetalking/` builds on [lipku/LiveTalking](https://github.com/lipku/LiveTalking) (Apache-2.0). Thanks to [TMElyralab/MuseTalk](https://github.com/TMElyralab/MuseTalk) and the open-source digital human community.
- Protocol field mappings reference [xinnan-tech/xiaozhi-esp32-server](https://github.com/xinnan-tech/xiaozhi-esp32-server) (MIT).

If TalkAlive helps you build better real-time avatars, please consider leaving a Star!
