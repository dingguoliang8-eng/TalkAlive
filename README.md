<div align="center">

# TalkAlive

### **Talk with Real Motion — Modular Real-Time Digital Human Runtime**

[![License](https://img.shields.io/badge/License-Apache%202.0-38bdf8.svg?style=flat-square)](LICENSE)
[![CI](https://github.com/dingguoliang8-eng/TalkAlive/actions/workflows/ci.yml/badge.svg)](https://github.com/dingguoliang8-eng/TalkAlive/actions/workflows/ci.yml)
[![Status](https://img.shields.io/badge/Status-Active%200.x%20Development-f59e0b.svg?style=flat-square)](#-roadmap)
[![Try Live Demo](https://img.shields.io/badge/Try%20Live%20Demo-In%20Browser-0ea5e9.svg?style=flat-square&logo=googlechrome&logoColor=white)](https://dingguoliang8-eng.github.io/TalkAlive/)
[![Pinokio](https://img.shields.io/badge/Pinokio-1--Click%20Install-a855f7.svg?style=flat-square)](#0-try-in-browser-zero-install-or-1-click-install-via-pinokio--prebuilt-docker)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776ab.svg?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![Quickstart](https://img.shields.io/badge/Zero--GPU%20Quickstart-60s-34d399.svg?style=flat-square)](#-60-second-zero-gpu-quickstart)
[![GPU Verified](https://img.shields.io/badge/RTX%204090%20D-25fps%20WebRTC-76b900.svg?style=flat-square&logo=nvidia&logoColor=white)](#-live-demo)
[![LipSync](https://img.shields.io/badge/LipSync-5%20Backends-818cf8.svg?style=flat-square)](#-hardware--lip-sync-backend-comparison)
[![Motion](https://img.shields.io/badge/Motion-Scheme%20A%209--State-fb7185.svg?style=flat-square)](#-key-highlights--why-talkalive)

**English** | [简体中文](README_ZH.md)

[Live Demo](#-live-demo) · [Why TalkAlive](#-key-highlights--why-talkalive) · [Architecture](#️-system-architecture) · [60s Quickstart](#-60-second-zero-gpu-quickstart) · [Custom Avatar (1 Photo / Zero Photo)](#-build-your-own-avatar-from-1-photo-or-zero-photos-avatar-pack-skill) · [Hardware](#-hardware--lip-sync-backend-comparison) · [Choreography Evolution](#-next-gen-choreography-evolution-multi-view-keyframes--action-driven-motion) · [Community](#-community--contributing)

</div>

---

> [!NOTE]
> **Active Early Development (`0.x`)**: TalkAlive is under rapid iteration — runtime interfaces, CLI options, and the `avatar-pack` pipeline are actively evolving and may change before a formal `v1.0.0`. Earlier `v1.0.0` / `v1.1.0` tags are preserved as `[Early Preview]` releases so existing links keep working; starting with **`v0.2.0`**, releases follow `0.x` semantic versioning until core architecture and avatar-pack specs stabilize.

**TalkAlive** is an **Apache-2.0** modular real-time interactive digital human engine that cleanly decouples **low-latency WebRTC lip-sync streaming**, **LLM-driven `[emo:*]` emotion choreography**, and **6 explicit-allowlist pluggable module slots**:

- 🌐 **[Try Live Demo in Browser](https://dingguoliang8-eng.github.io/TalkAlive/)**: Zero install, zero Python backend, zero GPU — test 9-state motion switching, `[emo:*]` subtitle sanitization, `<50ms` barge-in, and optional **pure-frontend BYOK free chat** (direct browser SSE to OpenAI / DeepSeek / OpenRouter / local Ollama, memory-only API key).
- 💻 **60-Second Zero-GPU Quickstart**: Run the full interactive web console, 9-state motion choreography, and streaming subtitle sanitizer on any Windows / macOS / Linux laptop with zero GPU and no API key.
- 🚀 **Seamless Switch to NVIDIA GPU Streaming**: Unified adapters for MuseTalk 1.5, Wav2Lip-256/384, and QuickTalk — verified on RTX 4090 D at **25fps live WebRTC, ~850ms first-emotion latency, and ~3.4 GB steady VRAM**.

---

## 🎬 Live Demo

> **Captured end-to-end on an RTX 4090 D** (`MuseTalk 1.5` real-time lip-sync + `Edge-TTS` voice + local LLM streaming + 25fps WebRTC). Watch `idle` breathing → `welcome` wave → `explain` N-1 frame-anchor transition → `happy` smile → mid-sentence **6ms barge-in back to idle**. All `[emo:*]` control tags are stripped on the fly so they drive body motion without ever leaking into speech or subtitles.

### 🎙️ RTX 4090 D Full Live Audiovisual Demo (23.9s · Play Inline, Unmute 🔊)

https://github.com/user-attachments/assets/5bc543ad-1c2f-43f1-8045-ece5d012bae9

<details>
<summary>⚡ 5-Emotion Quick Showcase (11.5s · 4 explain rotations + interrupt · Play Inline)</summary>

https://github.com/user-attachments/assets/3feb5c0c-5011-4f7c-aba7-bb5076da791b

</details>

<details>
<summary>🧩 All 9 Avatar States Overview (7.9s · idle / welcome / thinking / explain ×4 / nod / happy · Play Inline)</summary>

https://github.com/user-attachments/assets/731cd79f-e976-41b4-a9e4-26c132a18421

</details>

### 🎭 Multi-Character Showcase Gallery (6 HD Showcases · Qwen / Wan Native 1080p & Google Flow Natural 720p)

> Click any poster card to play or download the voiced HD MP4 hosted on [`demo-assets-v1`](https://github.com/dingguoliang8-eng/TalkAlive/releases/tag/demo-assets-v1) (25fps, BT.709, `+faststart`). Realistic characters use `MuseTalk 1.5` lip-sync; 3D characters use native animated talking clips aligned to speech spans. All Google Flow `v2` clips use natural `idle→idle` full round-trips (no reverse/ping-pong looping).

#### Qwen / Wan (`wan2.7-i2v` · Native `1080×1920`, 25fps)

<table>
  <tr>
    <td align="center" width="50%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_showroom_presenter_showcase_1080p.mp4">
        <img src="assets/demo/showcase_v2/qwen_showroom_presenter.webp" alt="Qwen Showroom Presenter" width="210" />
      </a><br/>
      <b>Showroom Presenter</b><br/>
      <sub>1080×1920 Native · 32.7s · MuseTalk 1.5</sub><br/>
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_showroom_presenter_showcase_1080p.mp4">▶ Play / Download (8.1 MB)</a>
    </td>
    <td align="center" width="50%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_livestream_host_showcase_1080p.mp4">
        <img src="assets/demo/showcase_v2/qwen_livestream_host.webp" alt="Qwen Livestream Host" width="210" />
      </a><br/>
      <b>Livestream Host</b><br/>
      <sub>1080×1920 Native · 31.8s · MuseTalk 1.5</sub><br/>
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_livestream_host_showcase_1080p.mp4">▶ Play / Download (11.7 MB)</a>
    </td>
  </tr>
</table>

#### Google Flow (`omni-1.2-flash` · Native `720×1280`, 25fps, natural `idle→idle`)

<table>
  <tr>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_livestream_host_showcase_720p_v2.mp4">
        <img src="assets/demo/showcase_v2/gflow_livestream_host.webp" alt="Google Flow Livestream Host" width="165" />
      </a><br/>
      <b>Livestream (`GF-LS-A`)</b><br/>
      <sub>720×1280 Native · 31.9s</sub><br/>
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_livestream_host_showcase_720p_v2.mp4">▶ 8.3 MB</a>
    </td>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_female_showcase_720p_v2.mp4">
        <img src="assets/demo/showcase_v2/gflow_showroom_female.webp" alt="Google Flow Showroom Female" width="165" />
      </a><br/>
      <b>Showroom F (`GF-SF-D`)</b><br/>
      <sub>720×1280 Native · 32.3s</sub><br/>
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_female_showcase_720p_v2.mp4">▶ 5.5 MB</a>
    </td>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_male_showcase_720p_v2.mp4">
        <img src="assets/demo/showcase_v2/gflow_showroom_male.webp" alt="Google Flow Showroom Male" width="165" />
      </a><br/>
      <b>Showroom M (`GF-SM-D`)</b><br/>
      <sub>720×1280 Native · 33.9s</sub><br/>
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_male_showcase_720p_v2.mp4">▶ 5.3 MB</a>
    </td>
    <td align="center" width="25%">
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_stylized_3d_showcase_720p_v3.mp4">
        <img src="assets/demo/showcase_v2/gflow_stylized_3d.webp" alt="Google Flow Adult 3D" width="165" />
      </a><br/>
      <b>Adult 3D (`GF-3D-D`)</b><br/>
      <sub>720×1280 · 32.0s · Animated Talk</sub><br/>
      <a href="https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_stylized_3d_showcase_720p_v3.mp4">▶ 4.7 MB</a>
    </td>
  </tr>
</table>

<details>
<summary>🖥️ TalkAlive Interactive Web Console Screenshot (click to expand)</summary>

<div align="center">
  <img src="assets/demo/demo-ui-screenshot.png" alt="TalkAlive Web Console" width="760" />
</div>

</details>

<details>
<summary>📈 Verified Multi-GPU Benchmarks — RTX 4090 D / Modded RTX 4090 48GB / A100 40GB &amp; 80GB (click to expand)</summary>

#### End-to-End Live WebRTC Baseline (`RTX 4090 D`, `musetalk-1.5`)

| Metric | Measured Result |
| :--- | :--- |
| **Lip-Sync Backend** | `musetalk-1.5` (default GPU recommendation, MIT code) |
| **Streaming Output** | Steady **25fps** live WebRTC (1080×1920 render + 48kHz stereo audio) |
| **First Token + Emotion Latency** | **~850 ms** (from user prompt to `[emo:welcome]` switch & first streaming delta) |
| **Barge-In Interrupt Latency** | **< 50 ms** (cancels upstream LLM stream, flushes PCM queue, snaps to `demo_idle`) |
| **Steady GPU Memory** | **~3.4 GB VRAM** (easily co-hosted with local LLM + TTS on a single 24 GB GPU) |
| **9-State Seam Quality** | Explicit BT.709 matrix + 10-frame cosine `seamlock`, `< 0.22` drift, zero flicker |

#### Controlled `1080×1920` Inference & Bake Comparison (`musetalk-1.5`, unmodified `backends/livetalking`, 2026-12-21)

> Same clip (`assets/demo-avatar/demo_idle.mp4` Lanczos-upscaled to `1080×1920`, 25fps, 100 frames), PyTorch FP16 `UNet + PE + VAE` + full CPU `LANCZOS4 + USM + blend` paste-back.

| Metric | RTX 4090 (Modded 48GB · 128 SM) | A100-SXM4-40GB (108 SM) | A100-SXM4-80GB High-RAM (108 SM) |
| :--- | :--- | :--- | :--- |
| **CUDA / PyTorch / Host** | CUDA 12.8 · PyTorch 2.9.1 · 32 CPU / 62.5 GiB (450W) | CUDA 13.0 · PyTorch 2.14.1 · 12 vCPU / 83.5 GiB (400W) | CUDA 13.0 · PyTorch 2.14.1 · 12 vCPU / 167.1 GiB (400W) |
| **Offline Bake (1 clip / est. 9-state)** | **27.2 s** / ~4.1 min (`125.8 MB`) | 64.7 s / ~9.7 min (`127.2 MB`) | 69.5 s / ~10.4 min (`127.2 MB`) |
| **Model Load / Avatar Load** | **4.48 s** / 1.98 s | 11.06 s / 4.32 s | 19.51 s / 4.48 s |
| **VRAM (PyTorch alloc: model / `bs=16` peak)** | **1.84 GiB** / 3.85 GiB | **1.84 GiB** / 3.85 GiB | **1.84 GiB** / 3.85 GiB |
| **VRAM (`nvidia-smi` delta: model / `bs=16` warmup)** | 7.24 / 10.79 GiB *(reserved)* | 7.29 / 10.83 GiB *(reserved)* | 7.29 / 10.83 GiB *(reserved)* |
| **`batch_size=1` (GPU / E2E FPS · ms/f)** | **52.6 / 48.6** (`19.0` / `20.6 ms`, **1.94×**) | 16.9 / 15.6 (`59.2` / `64.1 ms`, 0.62×) | 15.5 / 14.4 (`64.4` / `69.6 ms`, 0.57×) |
| **`batch_size=2` (GPU / E2E FPS · ms/f)** | **72.4 / 65.7** (`13.8` / `15.2 ms`, **2.63×**) | 29.6 / 26.2 (`33.8` / `38.2 ms`, 1.05×) | 27.5 / 24.3 (`36.4` / `41.1 ms`, 0.97×) |
| **`batch_size=4` (GPU / E2E FPS · ms/f)** | **83.8 / 75.1** (`11.9` / `13.3 ms`, **3.00×**) | **49.3 / 40.8** (`20.3` / `24.5 ms`, **1.63×**) | **46.8 / 38.6** (`21.4` / `25.9 ms`, **1.54×**) |
| **`batch_size=8` (GPU / E2E FPS · ms/f)** | **91.6 / 81.5** (`10.9` / `12.3 ms`, **3.26×**) | **74.3 / 56.9** (`13.5` / `17.6 ms`, **2.28×**) | **72.2 / 54.8** (`13.9` / `18.3 ms`, **2.19×**) |
| **`batch_size=16` (GPU / E2E FPS · ms/f)** | **95.1 / 84.3** (`10.5` / `11.9 ms`, **3.37×**) | **95.7 / 69.2** (`10.5` / `14.4 ms`, **2.77×**) | **93.7 / 66.8** (`10.7` / `15.0 ms`, **2.67×**) |
| **CPU Paste-Back (`LANCZOS4 + USM`)** | **1.34–1.60 ms/f** | 3.99–4.94 ms/f | 4.30–5.21 ms/f |
| **Audio Feature (4s Whisper) / First Frame (`bs=1`)** | **11.3 ms** / **20.6 ms** | 74.7 ms / 64.6 ms | 138.9 ms / 70.3 ms |
| **In-Process Queue Flush (20 trials, p50)** | **0.009 ms** | 0.027 ms | 0.027 ms |

> **Notes**:
> - The modded RTX 4090 48GB uses a single standard 128-SM core (`48,499 MiB` CUDA-visible VRAM) with idle co-hosted services occupying `37,081 MiB` at `0%` GPU util during the run. Its per-frame speed matches standard RTX 4090; the extra 24 GB VRAM is for co-hosting large local LLMs / ASR / TTS on one card.
> - **A100 40GB & 80GB tuning tip**: Both A100 variants share identical 108-SM Ampere compute and produce virtually identical throughput (`95.7` vs `93.7 GPU FPS` at `bs=16`, matching RTX 4090's `95.1 FPS`; `A100 40GB` is already sufficient unless co-hosting huge LLMs). Do **not** run `--batch_size 1` or `2` on A100 — set **`--batch_size >= 4` (recommended `8` / `16`)**.
> - **Modded RTX 4090 48GB extra engine measurements** (`1080×1920`, non-commercial research only): `wav2lip-256` (fp32) baked in `19.2 s/clip`, loaded in `0.25 s`, `216 MiB` alloc (`1.20 GiB` peak @ `bs=16`), **205.8 / 260.9 / 266.4 E2E FPS** (`bs=1 / 4 / 16`); `wav2lip-384` (fp16) baked in `20.2 s/clip`, loaded in `1.49 s`, `345 MiB` alloc (`1.73 GiB` peak @ `bs=16`), **103.8 / 135.3 / 138.8 E2E FPS** (`bs=1 / 4 / 8`).

</details>

---

## ✨ Key Highlights & Why TalkAlive

- ⚡ **60-Second Zero-GPU Quickstart**: Ships with a royalty-free 9-state Web Mock avatar pack and a zero-key **Local Rehearsal** mode for instant laptop evaluation.
- 🎭 **Scheme A 9-State Seamless Choreography**: Centers on 5 core emotions (`neutral / welcome / explain / nod / happy`) with weighted (`6:3:3:1`) anti-repeat rotation across 4 `explain` gesture variants and an optional `thinking` slot (`thinking_trigger_ms=0` by default).
- 🧩 **6 Explicit-Allowlist Pluggable Slots**: Swap ASR, LLM, TTS, LipSync, Knowledge, and Tools independently with zero vendor lock-in.
- 🎬 **5 Lip-Sync Backends + Zero-Weight Compliance**: Unified runtime for `mock`, `musetalk-1.5`, `wav2lip-256`, `wav2lip-384`, and `quicktalk`. **Zero model weights are committed**; download scripts surface upstream license terms explicitly.
- ⏹ **True End-to-End Streaming Barge-In**: Triggering `interrupt` cancels the live LLM HTTP stream (`llm.interrupt(turn_id)`), flushes TTS/PCM queues, and smoothly returns to natural dynamic `idle`.
- 🛠️ **Built-In `avatar-pack` Toolchain & Skill**: Standard CLI + AI Skill (`skills/avatar-pack`) to turn custom footage into flicker-free, BT.709-locked 9-state avatar packs.

| Common Digital Human Pain Point | Typical Open-Source Projects | How TalkAlive Solves It |
| :--- | :--- | :--- |
| **High Setup Barrier** | Requires CUDA + 10 GB weights just to see a UI | **`quickstart.sh` / `quickstart.bat` launches full UI in 60s on CPU** |
| **Stiff Loops & Flickering Cuts** | Single-clip loop or harsh color jumps on switch | **Scheme A 9-state rotation + 10-frame BT.709 `seamlock`** |
| **Control Tags Spoken Aloud** | Fragile regex leaks `[happy]` or emojis into TTS | **128-char streaming prefix parser & sanitizer** |
| **Half-Baked Interruption** | Mutes browser audio while LLM/TTS keep burning | **End-to-end `turn_id` cancellation + PCM flush + instant `idle`** |
| **Hidden License Traps** | Bundles non-commercial weights silently | **Zero weights in repo + explicit license gate per engine** |

---

## 🏗️ System Architecture

```mermaid
flowchart LR
    subgraph Client["🌐 Browser Web UI (Zero-Build ES Module · zh/EN)"]
        UI["Chat / Subtitles / Barge-In"]
        EC["EmotionController<br/>(N-1 Frame-Anchor FSM)"]
        RTC["WebRTC / Mock Canvas"]
    end

    subgraph Runtime["⚙️ TalkAlive Runtime (FastAPI)"]
        TP["TurnPipeline<br/>Streaming FSM &amp; True Barge-In"]
        EP["EmotionPrefixParser<br/>Strips [emo:*] &amp; Emojis"]
        REG["6 Explicit-Allowlist Registries"]
    end

    subgraph Slots["🧩 6 Pluggable Slots"]
        ASR["1. ASR<br/>Whisper / SenseVoice / off"]
        LLM["2. LLM<br/>OpenAI / DeepSeek / Qwen / Ollama"]
        TTS["3. TTS<br/>Edge-TTS / OpenAI TTS"]
        KB["5. Knowledge<br/>Local Markdown BM25"]
        TL["6. Tools<br/>Time / Webhook"]
    end

    subgraph GPU["🚀 4. LipSync GPU Worker (WebRTC + PCM v1)"]
        MT["MuseTalk 1.5 (Default)"]
        W2L["Wav2Lip 256 / 384"]
        QT["QuickTalk (Research)"]
    end

    UI <-->|"HTTP / WS (/ws/chat)"| TP
    TP --> EP --> EC
    TP <--> REG
    REG --- ASR & LLM & TTS & KB & TL
    TTS -->|"PCM v1 Audio Stream"| GPU
    EC -->|"Seamless Avatar Switch"| GPU
    GPU -->|"25fps WebRTC Audio + Video"| RTC
```

### Dual-Track Avatar Pipeline (`realistic` vs `stylized_3d`)

TalkAlive supports **two complementary avatar tracks** sharing the same 9-state FSM, streaming tag sanitizer, and barge-in runtime:

| Track (`avatar_style`) | Base 9-State Assets | Lip-Sync Mode (`lip_mode`) | Runtime / Frame Rate | Best Fit |
| :--- | :--- | :--- | :--- | :--- |
| **Photorealistic (`realistic`)** | 9 closed-lip silent clips → 25fps adapter | `closed_lips` (`lip_sync_required: true`) | NVIDIA GPU real-time lip-sync (`MuseTalk 1.5` / `QuickTalk` / `Wav2Lip`) via WebRTC | Human presenters, enterprise concierge, photorealistic hosts |
| **3D Cartoon / IP (`stylized_3d`)** | `idle`/`thinking` closed-lip + 7 states with cartoon talking mouth & closed-lip tail | `animated_talk` (`lip_sync_required: false`) | **Zero-bake, native FPS preserved (30/60fps), 0 GPU** direct browser playback with TTS start/stop snap-to-idle | Brand mascots, blind-box IP characters, zero-GPU kiosks & web embeds |

---

## 🚀 60-Second Zero-GPU Quickstart

### 0. Try in Browser (Zero Install) or 1-Click Install via Pinokio / Prebuilt Docker

- **Browser Playground (Zero Install)**: Open **[TalkAlive Live Demo](https://dingguoliang8-eng.github.io/TalkAlive/)** to preview all 9 avatar states, simulated bilingual `[emo:*]` streaming tag stripping, and instant `<50ms` interrupt without installing anything. Switch between Female / Male / 3D Cartoon tracks right in the top bar (drop a `stylized_3d` pack into `assets/demo-avatar-3d/` to enable the zero-bake 3D track at native FPS with 0 GPU).
- **Pinokio 1-Click Install (macOS / Windows / Linux)**: In [Pinokio](https://pinokio.computer/), click **Discover → Download from URL** and paste `https://github.com/dingguoliang8-eng/TalkAlive`, then click **Install → Start (Zero-GPU Rehearsal)**.
- **Prebuilt GHCR Docker (Zero-GPU Runtime)**:
  ```bash
  docker run --rm -p 8000:8000 ghcr.io/dingguoliang8-eng/talkalive:latest
  ```

### 1. One-Line Launch (Python `>= 3.11`)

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
# CMD / double-click friendly (bypasses PowerShell ExecutionPolicy automatically)
.\scripts\quickstart.bat

# Or run directly in PowerShell
powershell -ExecutionPolicy Bypass -File .\scripts\quickstart.ps1
```

Starts with `LIPSYNC_BACKEND=mock` and `TTS_PROVIDER=edge_tts` at **`http://localhost:8000`** (override via `TALKALIVE_PORT=8080` or `$env:TALKALIVE_PORT = "8080"`).

### 2. Try Without an API Key or Connect Any LLM

Open `http://localhost:8000` in your browser:
1. **Zero-Key Rehearsal**: Toggle **`中文 / EN`** in the header and click **Rehearsal** to preview 5 core emotions, 9-state rotation, tool calls, and instant **`⏹ Interrupt`**.
2. **Connect Any OpenAI-Compatible LLM**: Use **LLM Settings** (memory-only, never written to disk) or export environment variables:

**macOS / Linux / WSL2 (Bash)**

```bash
# Works with OpenAI, DeepSeek, Qwen, Ollama, vLLM, etc.
export OPENAI_BASE_URL="https://api.openai.com/v1"     # Local Ollama: http://127.0.0.1:11434/v1
export OPENAI_API_KEY="sk-your-key"                    # Local Ollama: local
export OPENAI_MODEL="gpt-4o-mini"                      # Local Ollama: qwen2.5:7b

./scripts/quickstart.sh
```

**Windows (PowerShell)**

```powershell
# Works with OpenAI, DeepSeek, Qwen, Ollama, vLLM, etc.
$env:OPENAI_BASE_URL = "https://api.openai.com/v1"     # Local Ollama: http://127.0.0.1:11434/v1
$env:OPENAI_API_KEY  = "sk-your-key"                   # Local Ollama: local
$env:OPENAI_MODEL    = "gpt-4o-mini"                   # Local Ollama: qwen2.5:7b

.\scripts\quickstart.bat
```

### 3. NVIDIA GPU Production Deployment (Docker Compose)

```bash
# 1. Download & verify MuseTalk 1.5 weights (explicit license prompt -> ./weights)
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights --check

# 2. Bake a 9-state avatar pack into ./data/avatars
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk \
  --worker-root ./backends/livetalking --models-dir ./weights --output-dir ./data/avatars

# 3. Launch GPU Worker (:8010) + TalkAlive Runtime (:8000)
docker compose --profile gpu up -d --build
curl http://127.0.0.1:8000/api/v1/health
```

> See [docs/deployment_en.md](docs/deployment_en.md) for bare-metal setup and public HTTPS/WebRTC guides.

---

## 🎨 Build Your Own Avatar from 1 Photo or Zero Photos (`avatar-pack` Skill)

Want to put **your own character** into TalkAlive? **Don't hand-craft loose single-clip videos** — always generate your 9-state avatar pack through the built-in **`skills/avatar-pack`** (AI Agent Skill + standard CLI). Start from **1 clear frontal photo** (`generate` / `upload`) or **zero photos** (`cast` virtual character casting). It guides a **`/grill-me` one-question-at-a-time interview**, compiles 4-layer decoupled prompts, deterministically aligns full-body framing to **`4% / 92% / 4%`** (or any custom ratio), enforces real dynamic breathing `idle`, per-pixel motion-gated BT.709 `seamlock`, `wan2.7-i2v` `[3:-1]` auto edge trim, 4 structured QA checks, closed-lip gates, and mandatory `manifest.json` in `SHA256SUMS`.

- **🤖 Fastest Way — Feed the Skill to Your AI Agent**: Load [`skills/avatar-pack/SKILL.md`](skills/avatar-pack/SKILL.md) in **Claude Code, Cursor, Codex, Antigravity, or OpenClaw** and send one prompt (with your photo path, or a 1-sentence character description for `cast`). Your agent runs one-question-at-a-time intake (reply `default` to skip remaining questions) → `precheck` → Step 0 anchor / 4-up candidate grid review → 9-state generation (natural `idle→idle` round-trip) → `build` → `verify` → visual review & single-state re-roll → adapter export automatically.
- **✅ Primary Closed-Source Routes (Live-Verified)**:
  - **Google Flow / Gemini** *(Official Dual Female/Male Demo Route)*: `nano3` 2K anchor + `Google Omni 1.2 Flash` start/end same-image locked `4s / 9:16` silent clips (capped at native `720p`; 25–28 adult proportions recommended for 3D avatars; [`examples/project.google_gflow.yaml`](skills/avatar-pack/examples/project.google_gflow.yaml) / [`examples/project.google_gemini.yaml`](skills/avatar-pack/examples/project.google_gemini.yaml) / [`examples/project.local_import.yaml`](skills/avatar-pack/examples/project.local_import.yaml)).
  - **Aliyun DashScope Wan2.7 Suite** *(China-Friendly Native API)*: `wan2.7-image-pro` (async 2K Plan B 2-Ref strict role-isolation anti-bleed + 5600K 3:1 studio lighting) + `wan2.7-i2v` (`4s / 1080P` pure-Chinese positive closed-lip prompt, automatic `[3:-1]` edge trim; [`examples/project.aliyun_dashscope.yaml`](skills/avatar-pack/examples/project.aliyun_dashscope.yaml)).
- **🎬 Built-in Official Sample Packs (Royalty-Free, 9 States)**: This repo ships **two** official photorealistic 9-state packs out of the box — the default female anchor [`assets/demo-avatar/`](assets/demo-avatar/manifest.json) and the male anchor [`assets/demo-avatar-male/`](assets/demo-avatar-male/manifest.json) (both with 24 MuseTalk 1.5 lip-synced demo clips and 3-action randomized `explain` variants) — plus a zero-GPU synthesis script [`scripts/build_stylized_3d_showcase.py`](scripts/build_stylized_3d_showcase.py) that turns any `stylized_3d` 9-state pack into normalized native-FPS web clips and 24 Edge-TTS spoken showcase clips under `assets/demo-avatar-3d/` (see [`examples/project.aliyun_stylized_3d.yaml`](skills/avatar-pack/examples/project.aliyun_stylized_3d.yaml)).
- **🧩 Open Model-Agnostic Foundation**: Plug in and benchmark any commercial or open-source video generation model via `local_import`, `http_template`, or a custom `VideoGenProvider` while reusing the same 9-state prompts, anti-ghosting `seamlock`, closed-lip/background QA gates, and visual-Agent review loop.

<details>
<summary>📐 Quick Python Usage: Zero-Photo Casting Prompt &amp; Custom Framing Alignment (click to expand)</summary>

```python
from avatar_pack.anchor import normalize_fullbody_framing
from avatar_pack.prompts import demo_casting_prompt, load_prompts

# 4-layer decoupled casting prompt (default 4% headroom / 92% height / 4% footroom)
prompt = demo_casting_prompt(
    load_prompts(),
    background_preset="showroom_bright",       # or studio_light / livestream_warm / hologram_pure_black
    pose_preset="full_body_natural",           # or full_body_folded / half_body_desk / half_body_relaxed
    subject_description="28-year-old male presenter in a navy suit",
    framing_ratios=(0.04, 0.92, 0.04),         # customizable triplet summing to 1.0, e.g. (0.06, 0.88, 0.06)
)

# Deterministic aspect-preserving crop & padding (works on any background)
report = normalize_fullbody_framing(
    "candidate_A.jpg",
    "candidate_A_aligned.png",
    headroom_ratio=0.04,
    target_fill_ratio=0.92,
    footroom_ratio=0.04,
)
```

</details>

👉 **Step-by-Step Guide (Agent Prompt Template + CLI + FAQ)**: **[English Guide](docs/avatar-pack-guide_en.md)** · **[简体中文指南](docs/avatar-pack-guide.md)** · **[`avatar-pack` README & Stability Guide](skills/avatar-pack/README.md)** · **[Full Skill Spec & Model Matrix](skills/avatar-pack/SKILL.md)**

---

## 🎯 Use Cases

| Use Case | Recommended Stack | Why It Fits |
| :--- | :--- | :--- |
| **AI Customer Support & Concierge** | `MuseTalk 1.5` + `local_docs` + `http_webhook` | Grounded in company docs with real-time barge-in and tool callbacks |
| **Interactive Kiosks & Expo Screens** | `MuseTalk 1.5` + 4-variant `explain` rotation | Natural gesturing across long explanations without robotic repetition |
| **24/7 Live Streaming & Virtual Hosts** | `MuseTalk 1.5` + `Edge-TTS` / Cloud TTS | Low-latency WebRTC output with lively emotion reactions |
| **Bilingual AI Tutors** | `MuseTalk 1.5` + Chinese/English TTS voices | Seamless zh/EN UI and voice switching over the same 9-state avatar pack |
| **Embodied Frontend for Custom Agents** | `mock` (dev) → `MuseTalk 1.5` (prod) | Develop on a laptop without a GPU, deploy to CUDA with one config switch |

---

## 📊 Hardware & Lip-Sync Backend Comparison

**Zero model weights are bundled in this repo.** Download weights via `scripts/download_weights.py` after reviewing upstream terms (see [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) and [NOTICE](NOTICE)).

| Backend | GPU Required | VRAM (Min / Rec.) | RAM | Disk (Weights + 9-State Cache) | Performance & Best Fit | License Boundary |
| :--- | :---: | :--- | :--- | :--- | :--- | :--- |
| **`mock`** | No (CPU) | 0 GB | ≥ 1 GB | 0 GB + < 50 MB demo pack | 25fps loop preview; 60s quickstart & UI/FSM dev | **Apache-2.0**, commercial-friendly |
| **`musetalk-1.5`** | NVIDIA CUDA | 6 GB / 8–12 GB+ (~3.4 GB steady) | ≥ 8 GB | ~4.2 GB + ~2.0 GB | **≥ 25fps live streaming**, best quality/speed balance (**GPU default**) | MIT code; verify HDTF & `face-parsing` terms |
| **`wav2lip-256`** | NVIDIA CUDA | 4 GB / 6 GB+ | ≥ 8 GB | ~0.5 GB + ~1.0 GB | Very fast (~6–10ms/frame) for low-VRAM research | **Non-commercial research only** (LRS2) |
| **`wav2lip-384`** | NVIDIA CUDA | 6 GB / 8 GB+ | ≥ 8 GB | ~0.6 GB + ~1.5 GB | ~12–18ms/frame, sharper mouth detail than 256 | **Non-commercial research only** (LRS2) |
| **`quicktalk`** | NVIDIA CUDA | 8 GB / 12 GB+ | ≥ 12 GB | ~3.0 GB + ~1.8 GB | 25fps live lip-sync; opt-in via `ENABLE_QUICKTALK=1` | **Research only** (non-commercial InsightFace) |

<details>
<summary>🔌 6 Pluggable Module Slots & Bilingual Voice Settings (click to expand)</summary>

### 6 Pluggable Module Slots

| Slot | Lifecycle | Built-in Providers | Disable / Fallback |
| :--- | :--- | :--- | :--- |
| **1. ASR** | Per-turn `create()` | `openai_whisper`, `sensevoice_local` | `asr.enabled=false` (`off`) |
| **2. LLM** | App singleton | `openai_compat` (OpenAI / DeepSeek / Qwen / Ollama / vLLM) | Required (local or cloud) |
| **3. TTS** | Per-turn `create()` | `edge_tts` (zero-key default), `openai_tts`, `f5_tts` (zero-weight HTTP clone), `qwen3_tts` (zero-weight HTTP clone) | `tts.enabled=false` (`off`) |
| **4. LipSync** | Session-scoped | `mock` (CPU default), `livetalking` (GPU worker client) | Auto-fallback to `mock` |
| **5. Knowledge** | App singleton | `local_docs` (zero-DB Markdown/JSON BM25) | `knowledge.enabled=false` (`off`) |
| **6. Tools** | App singleton | `get_current_time`, `http_webhook` | `tools.enabled=false` (`off`) |

### Bilingual Voice Configuration

- **Default primary voice**: Chinese (`zh-CN-XiaoxiaoNeural`, Whisper `zh`); responds in English whenever prompted in English.
- **Switch to English voice**:
  ```bash
  EDGE_TTS_VOICE=en-US-AriaNeural ./scripts/quickstart.sh
  # or male voice: EDGE_TTS_VOICE=en-US-GuyNeural ./scripts/quickstart.sh
  ```

</details>

---

## 📚 Deployment & Usage Guides

- **TalkAlive Studio (Admin Console)**: Mounted at `/admin` (zero-build ES Module UI + single-file SQLite + `scrypt` Auth/CSRF). Default `TALKALIVE_ADMIN_AUTH=on` redirects first launch to `/setup`. Use `./scripts/quickstart.sh --no-auth` strictly for local `127.0.0.1` testing.
- **AutoDL Public Image Guide**: [docs/autodl.md](docs/autodl.md) — hygiene checklist (no pre-baked DB, accounts, keys, or non-commercial weights), mandatory `TALKALIVE_ADMIN_AUTH=on` on public proxies, and GPU auto-detection.

- **Step-by-Step 1-Photo Custom Avatar Guide (`avatar-pack` Skill — Agent Auto-Build + 5-Step CLI + FAQ)**: [English](docs/avatar-pack-guide_en.md) · [简体中文](docs/avatar-pack-guide.md)
- **Full Deployment Guide (Zero-GPU CPU / NVIDIA GPU Docker & Bare-Metal / Weights / Baking / Public WebRTC)**: [English](docs/deployment_en.md) · [简体中文](docs/deployment.md)
- **Full Usage Guide (6 Slots / Scheme A `[emo:*]` Tuning / Custom Avatars / Troubleshooting)**: [English](docs/usage_en.md) · [简体中文](docs/usage.md)
- **`avatar-pack` Model-Agnostic 9-State Foundation Pack & Skill**: Turn **1 compliant half-body/chest-up vertical photo** into a seamless 9-state real-time avatar pack. **Verified & recommended route**: **`Google Omni 1.2 Flash`** (Google Flow Frames / Vertex AI — **official female 9-state Demo model**, supporting 3–10s start/end same-image hard lock, official sample `4s / 9:16`, packaged via `local_import` / `http_template`). Plus open `VideoGenProvider` / `http_template` / `local_import` interfaces to benchmark experimental/community open-source & commercial video models — see the full matrix in [skills/avatar-pack/README.md](skills/avatar-pack/README.md) · [skills/avatar-pack/SKILL.md](skills/avatar-pack/SKILL.md).
  Download the Wan 14B, LightX2V, and DWPose weights on demand with `scripts/download_weights.py`. See the [weight licenses](THIRD_PARTY_LICENSES.md).
- **AI Coding Agent & Contributor Guide**: [AGENTS.md](AGENTS.md)

<details>
<summary>🧪 Development & Automated Tests (click to expand)</summary>

```bash
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e ".[dev]" -e "./skills/avatar-pack"

# Full Python test suite
pytest -v

# Frontend emotion state machine & text filter tests
node --test tests/test_emotion_controller.mjs
```

</details>

---

## 🚀 Next-Gen Choreography Evolution: Multi-View Keyframes + Action-Driven Motion

> **Why we retired the pure "3D White-Model" direction for photorealistic humans**: Hands-on benchmarking showed that per-avatar 3D rigging/skinning brings heavy modeling overhead and uncanny-valley texture loss for realistic presenters, while downstream open-source V2V motion transfer takes 15–25 minutes per 4s clip on A100 GPUs and cannot guarantee seamless state-machine endpoint switching. Pure 3D/Live2D belongs to stylized/VTuber avatars; for **photorealistic interactive digital humans**, TalkAlive evolves along a pragmatic **3-Tier 2D-Native Choreography Stack** that keeps online inference locked to a single low-latency 25fps GPU.

```mermaid
flowchart LR
  subgraph Offline["Offline Asset Production (3-Tier Choreography, Zero Live-GPU Contention)"]
    direction LR
    T1["Tier 1 · Shipped\n1 Frontal Photo → 2K Sculpted Anchor\n9-State Start/End-Locked Clips\n(Google Flow / Aliyun Wan2.7)"] --> Q["Deterministic QA & Seamlock\n3-Frame Anti-Ghosting · Pure #000000 Lock\nDark-Cavity + Bright-Teeth Closed-Lip Gate"]
    T2["Tier 2 · Next\nMulti-View Character Sheet (Front/Side/Back)\nKeyframes A / B / C → Chained Frame-Lock\nA → B → C → A (Turns, Pointing, Stage Acts)"] --> Q
    T3["Tier 3 · High-Dynamic Acts\nReference Video → 2D Skeleton (DWPose)\n+ Optional Depth (Heavy Occlusion Only)\n+ Endpoint Zero-Pose Lock (Dance / Wide Arcs)"] --> Q
  end

  Q --> Pack["Standardized State Asset Pack\nIdle / Listening / Speaking / Happy\nCustom Multi-Angle & Performance States"]
  Pack --> RT["TalkAlive Live Engine (Single Online GPU)\nASR · LLM Emotions & Function Call · Streaming TTS\n25fps HD Lip-Sync · Async Tool Scheduling"]
  RT --> Out["Multi-Form Outputs\nWebRTC Portrait · Expo Screens · Holographic Pods"]
```

### Three-Tier Choreography Roadmap (Choosing the Right Tool per Action)

| Tier & Scenario | Control Mechanism | Strengths & Engineering Trade-Off |
| :--- | :--- | :--- |
| **Tier 1 · Standard 9-State Presenter** *(Shipped)* | 1 frontal photo → 2K dark/light anchor + native start/end-locked closed-lip I2V (`Google Flow` / `Aliyun Wan2.7`) | **Fastest & highest photorealism**; 1 photo out of the box, 3-frame `seamlock` + closed-lip QA gate, zero rigging cost |
| **Tier 2 · Large-Angle Stage & Showroom Acts** *(Next)* | **Multi-view character sheet (front / side / back)** generates consistent multi-angle keyframes (`B`, `C`), then **chained start/end-locked clips (`A → B → C → A`)** | **Zero profile/wardrobe drift** during 45°–90° turns, exhibit pointing, or greetings; avoids video API multi-ref conflicts by splitting image synthesis from frame-locked video |
| **Tier 3 · Continuous Dance / Wide Cross-Body Acts** *(Research)* | Real reference video → **2D skeleton sequence (DWPose) + endpoint anchor lock** (adding Depth only for heavy front/back arm occlusion) | Eliminates mid-clip limb drift on complex choreography **without per-avatar 3D rigging**; offline-baked into reusable base clip packs for live 25fps lip-sync |

---

## 🗺️ Roadmap

> **Versioning Policy**: TalkAlive follows `0.x` semantic versioning during active iteration (`v0.2.x → v0.3.x → ...`) until core runtime interfaces and avatar-pack specs stabilize for a formal `v1.0.0`.

- [x] **v0.1.x (Early Preview · archived as `v1.0.0` / `v1.1.0` pre-releases)**: 60s zero-GPU quickstart (Windows / macOS / Linux), Scheme A 9-state choreography, 6 pluggable slots, 5 lip-sync adapters, minimalist 1080p `avatar-pack` CLI/Skill + visual-Agent review loop, RTX 4090 D seamless audiovisual verification
- [x] **v0.2.0 (Zero-Install Live Demo, Pinokio & GHCR Release)**: Browser-based zero-backend Live Demo with zero-flash double-buffered playback and 16 RTX 4090 D MuseTalk 1.5 lip-synced audiovisual clips, Pinokio 1-click installer, multi-arch GHCR Docker image (`linux/amd64`, `linux/arm64`), and unified `0.x` release alignment
- [x] **v0.2.1 (VACE-14B / MiniMax H3, CI, Web Mic Loop & BYOK Live Demo)**: Experimental `Wan2.1-VACE-14B` 720p/73f reference workflow + `MiniMax H3 V2` provider (#18), GitHub Actions CI (`pytest` on Python 3.12 + `node --test` on Node.js 22), local Web UI `MediaRecorder` voice loop, and pure-frontend BYOK free chat with `AbortController` instant barge-in
- [x] **v0.2.2+ (Dual Avatars, Pluggable Scene Presets & Aliyun Wan2.7 Suite)**: Official male/female dual-avatar Live Demo with 3-action randomized `explain` variants (#20, #22), Step 0.0 intake gate & Step 0 anchor workflow (#21), pluggable `showroom_presenter` scene presets with 6 Dark3D/Light templates & `#000000` background lock (#23), and Aliyun **Wan2.7 Suite** (`wan2.7-image-pro` Plan B 2-Ref anti-bleed + `wan2.7-i2v` closed-lip Chinese prompt) + 3-frame anti-ghosting `seamlock` & dark-cavity/bright-teeth QA gate (#24)
- [x] **v0.2.x Showcase & Platform Upgrades (#28–#33)**: `livestream_host` 8-state scene preset (#28), `muse2api` provider & `scene-pack/v1` custom scene schema (#29), DashScope 4-state fixes & `stylized_3d` scene preset (#30), CPU bilingual voice config (`sensevoice_local` / `edge_tts`) & fixed fallback chat API (#32), and ElevenLabs-style editorial A+B showcase (`index.html` + `studio.html` + `compare.js`) with 1-A/2-A policy & public copy guard CI (#33)
- [x] **v0.3.0 (Browser Full-Duplex VAD + AEC, Voice-Cloning Plugins & Lifecycle Sync)**: Default `edge_tts` kept with explicit Studio voice-source badge (`edge-tts` vs browser preview voice); playback-lifecycle-bound motion switching (`onStart`/`onEnd`/`onError`/`bargeIn`) with double-buffered smooth transitions & `EmotionController` speaking guard; pure-frontend Web Audio VAD (`vad.js`: RMS + ZCR + voice-band ratio + dual-threshold hysteresis + playback threshold boost + `echoCooldownMs` + optional external `vadEngine` hook) & browser AEC (`echoCancellation`/`noiseSuppression`/`autoGainControl` + real `track.getSettings()` reporting); zero-weight HTTP voice-cloning TTS plugins (`f5_tts` / `qwen3_tts`) with SSRF protection, path traversal/size guards, and secret redaction
- [ ] **v0.3.x / v0.4.x (HD Lip-Sync Acceleration, More Presets & Multi-View Choreography)**:
  - [ ] **HD Lip-Sync & Inference Acceleration** *(deferred to upcoming multi-GPU benchmarking)*: Sharper localized mouth rendering, TensorRT / CUDA Graph acceleration, and additional royalty-free scene presets (customer service / lecturer)
  - [ ] **Tier-2 Multi-View Keyframe Choreography**: Front/side/back sheet generation + `A → B → C → A` chained start/end-locked state graphs for showroom turns, exhibit pointing, and stage interactions
  - [ ] **Tier-3 Action-Driven Performance Packs**: DWPose 2D skeleton (+ optional Depth for occlusion) offline baking workflows aligned back to zero-pose idle anchors
  - [ ] **Holographic Display Pod & Multi-Form Adaptation**: Pure-black `#000000` background transparency tuning, 5600K 3:1 rim-light separation, and safe-bounds motion packs
  - [ ] **Single-GPU Async Multimodal Scheduling**: Priority-isolated queues allowing Function Call async tools (e.g., `Z-Image-Turbo` image generation) without degrading live 25fps conversation or barge-in
- [ ] **v1.0.0 (GA & Ecosystem)**: Stabilized runtime API & avatar-pack v1 specification, additional royalty-free official avatar packs, and PyPI release

---

## 🤝 Community & Contributing

**TalkAlive is actively evolving — contributions, ideas, and technical discussions are warmly welcome!**

Whether you want to optimize real-time lip-sync quality, build multi-view choreography & action-driven motion packs, test holographic displays, or contribute new ASR/TTS/LLM plugins, feel free to open an **Issue / Pull Request** or connect directly on WeChat:

<div align="center">

<img src="assets/community/wechat-qr.jpg" alt="Author WeChat QR Code (Note: TalkAlive)" width="220" />

<br/>
<sub><strong>Scan to add the author on WeChat &amp; join technical discussions</strong> (please note <code>TalkAlive</code>)</sub>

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

## 📄 License & Upstream Attribution

- TalkAlive core is released under the **Apache License, Version 2.0** (see [LICENSE](LICENSE)).
- The GPU worker under `backends/livetalking/` is derived from [lipku/LiveTalking](https://github.com/lipku/LiveTalking) (Apache-2.0). Please credit `LiveTalking` in public demonstrations.
- Thanks to [TMElyralab/MuseTalk](https://github.com/TMElyralab/MuseTalk) and the open-source digital human community.

If TalkAlive helps you build better real-time avatars, please consider giving it a ⭐ **Star**!
