# TalkAlive

> **Talk with Real Motion** — Modular real-time digital human runtime with 9-state `[emo:*]` seamless motion choreography.

TalkAlive is an Apache-2.0 open-source framework for real-time interactive digital humans. It pairs low-latency lip-sync streaming with LLM-driven `[emo:*]` emotion choreography and a clean 6-module pluggable runtime—allowing you to run a full interactive demo on a regular Mac/Linux laptop in **60 seconds with zero GPU**, or switch to GPU-accelerated lip-sync engines in production.

---

## 60-Second GPU-Free Quickstart

```bash
git clone <your-talkalive-repo-url>
cd TalkAlive
./scripts/quickstart.sh
```

Open `http://localhost:8000` in your browser:

1. **Zero GPU / Zero Weights**: Launches in `mock` LipSync mode (`ASR=off`, `TTS=edge_tts`).
2. **Instant Local Rehearsal (No API Key Needed)**: Click **「本地演练」** in the top banner to watch 9-state emotion switching (`welcome` → `thinking` via tool latency > 450ms → `explain_left` → `happy` → `idle`), subtitle filtering, and instant `[⏹ 打断]` barge-in.
3. **Connect Any OpenAI-Compatible LLM**: Click the top-right settings button (or set `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `OPENAI_MODEL` in `.env`) to chat with OpenAI, DeepSeek, Qwen, Ollama, or vLLM.

---

## Architecture Overview

```text
Browser (web/ ES Module + EmotionController + WebRTC/Mock)
   │  HTTP / WebSocket (/ws/chat/{session_id})
   ▼
TalkAlive Runtime (runtime/ FastAPI)
   ├── TurnPipeline (state machine, barge-in cancel -> idle, 450ms tool thinking trigger)
   ├── EmotionPrefixParser & EmotionTextFilter (128-char cap, strips [emo:*] & Emoji)
   └── Explicit Allowlist Registry[T] (6 pluggable slots)
         ├── 1. ASR       : openai_whisper | sensevoice_local | off   (per-turn)
         ├── 2. LLM       : openai_compat (OpenAI/DeepSeek/Qwen/Ollama/vLLM) (singleton)
         ├── 3. TTS       : edge_tts | openai_tts | off (reserved: f5_tts, qwen3_tts) (per-turn)
         ├── 4. LipSync   : mock | livetalking (musetalk-1.5 / quicktalk / wav2lip-256 / wav2lip-384)
         ├── 5. Knowledge : local_docs (Markdown/JSON BM25) | off     (singleton)
         └── 6. Tools     : get_current_time | http_webhook | off     (singleton)
```

---

## 6 Pluggable Module Slots

| Slot | Lifecycle | Built-in Providers | Toggle Off |
| :--- | :--- | :--- | :--- |
| **ASR** | Per-turn `create()` | `openai_whisper`, `sensevoice_local` | `asr.enabled=false` (`off`) |
| **LLM** | App singleton | `openai_compat` | Required (local or cloud) |
| **TTS** | Per-turn `create()` | `edge_tts` (zero-key), `openai_tts` (`f5_tts`, `qwen3_tts` reserved) | `tts.enabled=false` (`off`) |
| **LipSync** | Session-scoped | `mock` (CPU default), `livetalking` (GPU client adapter) | Auto-fallback to `mock` |
| **Knowledge** | App singleton | `local_docs` (zero external DB) | `knowledge.enabled=false` (`off`) |
| **Tools** | App singleton | `get_current_time`, `http_webhook` | `tools.enabled=false` (`off`) |

---

## LipSync Backends & Weight Licensing

No model weights are bundled in this repository. Use `python scripts/download_weights.py --engine <name>` to inspect licensing terms and download weights for GPU backends:

| Backend | Hardware | Status / Notes | License & Compliance Notice |
| :--- | :--- | :--- | :--- |
| `mock` | CPU only | Default 60s quickstart | Apache-2.0, zero weights |
| `musetalk-1.5` | NVIDIA GPU (>=6GB) | GPU default recommendation | MIT code; check HDTF & CelebAMask-HQ (`face-parsing`) terms |
| `quicktalk` | NVIDIA GPU (>=8GB) | Opt-in (`ENABLE_QUICKTALK=1`) | **Research only**: no explicit commercial weight license + non-commercial InsightFace |
| `wav2lip-256` | NVIDIA GPU (>=4GB) | Lightweight fallback | **Non-commercial research only** (LRS2 dataset restriction) |
| `wav2lip-384` | NVIDIA GPU (>=6GB) | High-res mouth fallback | **Non-commercial research only** (LRS2 dataset restriction) |

See [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) and [NOTICE](NOTICE) for full details.

---

## Development & Testing

```bash
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e ".[dev]" -e "./skills/avatar-pack"
pytest -v
node --test tests/test_emotion_controller.mjs
```

### Offline GPU Avatar Baking & Weight Verification

Weights downloaded into `./weights` align 1:1 with Docker's `/app/models` mount:

```bash
# 1. Download MuseTalk 1.5 weights (unet, sd-vae, whisper, face-parse-bisent, s3fd)
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights

# 2. Verify local weight completeness (also supports quicktalk manual-acquisition check)
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights --check

# 3. Bake 9-state avatar pack via avatar-pack (CPU --dry-run or CUDA GPU)
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk --dry-run
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk \
  --worker-root ./backends/livetalking --models-dir ./weights --output-dir ./data/avatars
```

---

## License & Upstream Attribution

- TalkAlive is licensed under the **Apache License, Version 2.0** (see [LICENSE](LICENSE)).
- The GPU worker under `backends/livetalking/` is derived from [lipku/LiveTalking](https://github.com/lipku/LiveTalking) (Apache-2.0). Public demonstrations using LiveTalking should credit the upstream project.
