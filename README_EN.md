[简体中文](README.md) | English

# TalkAlive

> **Talk with Real Motion** — An Apache-2.0 modular real-time digital human runtime featuring Scheme A (5 core emotions + 9-state variant rotation) `[emo:*]` choreography and a 60-second GPU-free quickstart.

TalkAlive decouples low-latency lip-sync streaming, an LLM-driven `[emo:*]` emotion state machine, and 6 explicit-allowlist pluggable module slots. Launch a full interactive web demo on a regular Mac/Linux laptop in **60 seconds with zero GPU**, or switch seamlessly to NVIDIA GPU production streaming when ready.

---

## Demo

**Quick showcase — 5 core emotions, 4 explain variants, interrupt back to idle (11.5 s, silent):**

<video src="https://raw.githubusercontent.com/dingguoliang8-eng/TalkAlive/main/assets/demo/demo-showcase.mp4" width="300" autoplay muted loop playsinline controls></video>

**All 9 states — idle / welcome / thinking / explain ×4 / nod / happy (7.9 s, silent):**

<video src="https://raw.githubusercontent.com/dingguoliang8-eng/TalkAlive/main/assets/demo/demo-9states.mp4" width="300" autoplay muted loop playsinline controls></video>

If the videos do not autoplay, open the originals: [quick showcase](assets/demo/demo-showcase.mp4) · [all 9 states](assets/demo/demo-9states.mp4). Both clips are edited from the real Web Mock avatar packs shipped in this repo — silent, royalty-free, with no model weights in the repository.

---

## Table of Contents

- [Demo](#demo)

- [60-Second GPU-Free Quickstart](#60-second-gpu-free-quickstart)
- [Core Highlights & Scheme A Architecture](#core-highlights--scheme-a-architecture)
- [Hardware & Resource Requirements Comparison](#hardware--resource-requirements-comparison)
- [6 Pluggable Module Slots](#6-pluggable-module-slots)
- [Bilingual Support & Default Voice Settings](#bilingual-support--default-voice-settings)
- [Deployment & Usage Guides](#deployment--usage-guides)
- [Development & Testing](#development--testing)
- [License & Upstream Attribution](#license--upstream-attribution)

---

## 60-Second GPU-Free Quickstart

### 1. Prerequisites

- **OS**: macOS / Linux (WSL2 recommended on Windows)
- **Python**: `>= 3.11` (`3.12` recommended; uses `uv` automatically if installed, else falls back to `python3 -m venv`)
- **Optional**: `ffmpeg` (only required for Edge-TTS PCM decoding to GPU worker or `avatar-pack` video processing; not required for the browser Mock demo)

### 2. One-Line Zero-GPU Launch

```bash
git clone <your-talkalive-repo-url>
cd TalkAlive
./scripts/quickstart.sh
```

The script boots with `LIPSYNC_BACKEND=mock`, `ASR_PROVIDER=off`, and `TTS_PROVIDER=edge_tts` on `http://localhost:8000` (override port via `TALKALIVE_PORT=8080 ./scripts/quickstart.sh`).

### 3. Try Local Rehearsal (No API Key Needed)

Open `http://localhost:8000` in your browser:

1. Use the top-right **`中文 / EN`** toggle to switch the entire UI between Chinese (default) and English (persisted in `localStorage`).
2. Click **Local Rehearsal (No Key)** in the top banner (or **Rehearsal** in the chat panel):
   - Watch Scheme A emotion choreography (`welcome` → `explain` 4-variant rotation → tool call `thinking` → `nod` → `happy` → `idle`).
   - Observe real-time stripping of `[emo:*]` control tags and emojis before TTS and subtitles.
   - Click **`⏹ Interrupt`** anytime to cancel playback and snap back to `idle`.

### 4. Connect Any OpenAI-Compatible LLM

**Option A (UI, memory-only — never written to disk)**: Click **LLM Settings** in the top-right corner and enter `Base URL`, `Model`, and `API Key` (leave blank for local Ollama).

**Option B (Environment variables)**:

```bash
# OpenAI
export OPENAI_BASE_URL="https://api.openai.com/v1"
export OPENAI_API_KEY="sk-your-key"
export OPENAI_MODEL="gpt-4o-mini"

# DeepSeek
# export OPENAI_BASE_URL="https://api.deepseek.com/v1"
# export OPENAI_MODEL="deepseek-chat"

# Qwen (DashScope OpenAI-compatible endpoint)
# export OPENAI_BASE_URL="https://dashscope.aliyuncs.com/compatible-mode/v1"
# export OPENAI_MODEL="qwen-plus"

# Local Ollama (no key required)
# export OPENAI_BASE_URL="http://127.0.0.1:11434/v1"
# export OPENAI_MODEL="qwen2.5:7b"

./scripts/quickstart.sh
```

---

## Core Highlights & Scheme A Architecture

```text
Browser (web/ zero-build ES Module · zh/EN switcher · EmotionController · WebRTC / Mock Canvas)
   │  HTTP + WebSocket (/ws/chat/{session_id})
   ▼
TalkAlive Runtime (runtime/ FastAPI)
   ├── TurnPipeline (streaming turn FSM · true LLM stream barge-in interrupt · tool callbacks)
   ├── EmotionPrefixParser & EmotionTextFilter (128-char cap · strips [emo:*] & emojis)
   ├── Scheme A Emotions (5 core emotions + explain 4-variant rotation + optional thinking, thinking_trigger_ms=0)
   └── Explicit Allowlist Registry[T] (6 pluggable module slots)
         ├── 1. ASR       : openai_whisper | sensevoice_local | off          (per-turn)
         ├── 2. LLM       : openai_compat (OpenAI/DeepSeek/Qwen/Ollama/vLLM) (singleton)
         ├── 3. TTS       : edge_tts | openai_tts | off (f5_tts/qwen3_tts reserved) (per-turn)
         ├── 4. LipSync   : mock | livetalking (musetalk-1.5 / wav2lip / quicktalk) (session)
         ├── 5. Knowledge : local_docs (zero-DB Markdown/JSON BM25) | off    (singleton)
         └── 6. Tools     : get_current_time | http_webhook | off            (singleton)
```

**Scheme A Engineering Highlights**:
- **5 Core Emotions + 9-State Variant Rotation**: Centers on `neutral`, `welcome`, `explain`, `nod`, and `happy`, where `explain` rotates across 4 variants (`explain_base / explain_left / explain_right / explain`, weighted `6:3:3:1`) with consecutive-heavy-motion guards. `thinking` is an optional slot with `thinking_trigger_ms=0` by default so normal latencies never cause awkward head-tilts unless explicitly prompted or configured.
- **Real Dynamic `idle` Preferred**: `skills/avatar-pack` automatically prefers genuine dynamic idle footage (`raw/<char>_idle.mp4` or `raw/idle.mp4`, recorded as `source_kind: raw_dynamic_idle`), falling back to `synth_idle` (`procedural_idle`) only when no raw idle video is provided.
- **10-Frame BT.709 `seamlock` Anti-Flicker Pipeline**: Explicit BT.709 matrix encoding (`CRF=8`), 10-frame cosine endpoint blending (`seam_lock_frames=10`) with gentle endpoint color alignment, and 6-frame 25fps adapter endpoint blending eliminate multi-generation color drift and loop seams.
- **End-to-End Streaming Barge-In**: Sending `interrupt` cancels the live LLM HTTP stream (`llm.interrupt(turn_id)`), flushes TTS/PCM queues, and immediately returns the avatar to `idle`.

---

## Hardware & Resource Requirements Comparison

**Zero model weights are bundled in this repository.** All optional GPU weights are downloaded separately via `scripts/download_weights.py` with explicit upstream license confirmation.

| Backend | GPU Required? | VRAM (Min / Rec.) | System RAM | Disk Space (Weights + 1 Avatar 9-State Cache) | Performance & Best Use Case | License & Commercial Boundary |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`mock`** | No (CPU only) | 0 GB | ≥ 1 GB (2 GB rec.) | 0 GB weights + < 50 MB demo assets | 25fps procedural/loop preview; 60s quickstart, UI & conversation FSM dev | **Apache-2.0**, zero weights, commercial-friendly |
| **`musetalk-1.5`** | Yes (NVIDIA CUDA) | 6 GB / 8–12 GB+ (~3.3–5 GB steady) | ≥ 8 GB (16 GB rec.) | ~4.0–4.5 GB weights + ~1.8–2.5 GB baked 9-state | ≥ 25fps real-time streaming (40–50fps on high-end GPUs); best quality/speed balance, **GPU default** | MIT code; verify HDTF & `face-parsing` (CelebAMask-HQ) dataset terms before commercial use |
| **`wav2lip-256`** | Yes (NVIDIA CUDA) | 4 GB / 6 GB+ | ≥ 8 GB | ~0.5 GB weights + ~0.8–1.2 GB baked 9-state | Very fast (~6–10ms/frame) for low-VRAM research tests; softer mouth detail at 256px | **Non-commercial research only** (LRS2 dataset restriction) |
| **`wav2lip-384`** | Yes (NVIDIA CUDA) | 6 GB / 8 GB+ | ≥ 8 GB | ~0.6 GB weights + ~1.2–1.8 GB baked 9-state | ~12–18ms/frame; sharper mouth details than 256, non-commercial research experiments | **Non-commercial research only** (LRS2 dataset restriction) |
| **`quicktalk`** | Yes (NVIDIA CUDA) | 8 GB / 12 GB+ | ≥ 12 GB (16 GB rec.) | ~2.5–3.5 GB weights (incl. HuBERT) + ~1.5–2.2 GB baked 9-state | 25fps real-time lip-sync; disabled by default, requires explicit `ENABLE_QUICKTALK=1` | **Research & learning only** (no explicit commercial weight license + non-commercial InsightFace) |

**Optional Component Overhead**:
- **Local `sensevoice_local` ASR**: +1–2 GB RAM (CPU) or ~1.5 GB VRAM (GPU), ~1 GB disk.
- **Local Ollama LLM (7B/8B 4-bit quantized)**: +6–8 GB VRAM (or ≥ 8 GB RAM/unified memory), ~4–5 GB disk.
- **Cloud LLM / `edge_tts` / `openai_tts` / `openai_whisper`**: `0 GB` local VRAM, `< 100 MB` RAM, outbound network only.

See [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) and [NOTICE](NOTICE) for full licensing details.

---

## 6 Pluggable Module Slots

| Slot | Lifecycle | Built-in Providers | Disable / Fallback |
| :--- | :--- | :--- | :--- |
| **ASR** | Per-turn `create()` | `openai_whisper`, `sensevoice_local` | `asr.enabled=false` (`off`) |
| **LLM** | App singleton | `openai_compat` (OpenAI / DeepSeek / Qwen / Ollama / vLLM) | Required (local or cloud) |
| **TTS** | Per-turn `create()` | `edge_tts` (zero-key default), `openai_tts` (`f5_tts`, `qwen3_tts` reserved) | `tts.enabled=false` (`off`) |
| **LipSync** | Session-scoped | `mock` (CPU default), `livetalking` (GPU worker client) | Auto-fallback to `mock` |
| **Knowledge** | App singleton | `local_docs` (zero-DB Markdown/JSON BM25) | `knowledge.enabled=false` (`off`) |
| **Tools** | App singleton | `get_current_time`, `http_webhook` | `tools.enabled=false` (`off`) |

---

## Bilingual Support & Default Voice Settings

- **Chinese Primary Voice by Default**: Default config (`config/talkalive.example.yaml`, `runtime/config.py`, `runtime/prompts/emotion.tmpl`) targets Chinese conversational speech with `zh-CN-XiaoxiaoNeural` and Whisper `language: "zh"`, while naturally responding in English whenever a user writes in English.
- **Switch to English Voice Anytime**:
  - Toggle **`中文 / EN`** in the web header to switch UI copy and local rehearsal (`lang=zh|en`) immediately.
  - Set `EDGE_TTS_VOICE` (or edit `tts.edge_tts.voice` in YAML) for native English voices:
    ```bash
    EDGE_TTS_VOICE=en-US-AriaNeural ./scripts/quickstart.sh
    # or EDGE_TTS_VOICE=en-US-GuyNeural ./scripts/quickstart.sh
    ```
  - When using `openai_tts`, the default `alloy` voice (plus `nova`, `shimmer`, etc.) natively speaks both Chinese and English.

---

## Deployment & Usage Guides

- **Full Deployment Guide (Zero-GPU CPU + NVIDIA GPU Docker Compose & Bare-Metal + Weights + Baking + Public WebRTC/HTTPS)**:
  - English: [docs/deployment_en.md](docs/deployment_en.md)
  - 简体中文: [docs/deployment.md](docs/deployment.md)
- **Full Usage Guide (6 Pluggable Slots + Scheme A `[emo:*]` Tuning + Custom Avatar Packs via `skills/avatar-pack` + Troubleshooting)**:
  - English: [docs/usage_en.md](docs/usage_en.md)
  - 简体中文: [docs/usage.md](docs/usage.md)
- **AI Coding Agent & Contributor Guide**: [AGENTS.md](AGENTS.md)
- **`avatar-pack` Toolchain Docs**: [skills/avatar-pack/README.md](skills/avatar-pack/README.md) · [skills/avatar-pack/SKILL.md](skills/avatar-pack/SKILL.md)

### GPU Production Quick Preview (Docker Compose)

```bash
# 1. Download & verify MuseTalk 1.5 weights (stored under ./weights -> container /app/models)
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights --check

# 2. Bake a 9-state avatar pack into ./data/avatars
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk \
  --worker-root ./backends/livetalking --models-dir ./weights --output-dir ./data/avatars

# 3. Launch GPU Worker + TalkAlive Runtime
docker compose --profile gpu up -d --build
curl http://127.0.0.1:8000/api/v1/health
```

---

## Development & Testing

```bash
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e ".[dev]" -e "./skills/avatar-pack"

# Full Python test suite (runtime, bilingual rehearsal, LiveTalking patches, avatar-pack gates)
pytest -v

# Frontend emotion state machine & streaming text filter tests
node --test tests/test_emotion_controller.mjs
```

---

## License & Upstream Attribution

- TalkAlive is licensed under the **Apache License, Version 2.0** (see [LICENSE](LICENSE)).
- The GPU worker under `backends/livetalking/` is derived from [lipku/LiveTalking](https://github.com/lipku/LiveTalking) (Apache-2.0). Public demonstrations using LiveTalking should credit the upstream project.
