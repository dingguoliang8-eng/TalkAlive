[简体中文](deployment.md) | English

# TalkAlive Deployment Guide

This guide covers all TalkAlive deployment modes: **local CPU zero-GPU demo**, **NVIDIA GPU production deployment (Docker Compose & bare-metal)**, **weight download & license gates**, **offline 9-state avatar baking**, and **public WebRTC / HTTPS hardening**.

---

## 1. Hardware & Resource Requirements Comparison

**Zero model weights are bundled in Git.** All GPU checkpoints are downloaded separately into `./weights` (mounted as `/app/models` inside Docker).

| Backend | GPU Required? | VRAM (Min / Rec.) | System RAM | Disk Space (Weights + 1 Avatar 9-State Cache) | Performance & Best Use Case | License & Commercial Boundary |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`mock`** | No (CPU only) | 0 GB | ≥ 1 GB (2 GB rec.) | 0 GB weights + < 50 MB demo assets | 25fps canvas/loop preview; 60s quickstart, UI & FSM development | **Apache-2.0**, zero weights, commercial-friendly |
| **`musetalk-1.5`** | Yes (NVIDIA CUDA) | 6 GB / 8–12 GB+ (~3.3–5 GB steady) | ≥ 8 GB (16 GB rec.) | ~4.0–4.5 GB weights + ~1.8–2.5 GB baked 9-state | ≥ 25fps real-time streaming (40–50fps on RTX 4090/3090); best quality/speed balance, **GPU default** | MIT code; verify HDTF & `face-parsing` (CelebAMask-HQ) dataset terms before commercial deployment |
| **`wav2lip-256`** | Yes (NVIDIA CUDA) | 4 GB / 6 GB+ | ≥ 8 GB | ~0.5 GB weights + ~0.8–1.2 GB baked 9-state | Very fast (~6–10ms/frame) for low-VRAM research tests; softer mouth details at 256px | **Non-commercial research only** (LRS2 dataset restriction) |
| **`wav2lip-384`** | Yes (NVIDIA CUDA) | 6 GB / 8 GB+ | ≥ 8 GB | ~0.6 GB weights + ~1.2–1.8 GB baked 9-state | ~12–18ms/frame; sharper mouth details than 256, non-commercial research experiments | **Non-commercial research only** (LRS2 dataset restriction) |
| **`quicktalk`** | Yes (NVIDIA CUDA) | 8 GB / 12 GB+ | ≥ 12 GB (16 GB rec.) | ~2.5–3.5 GB weights (incl. `chinese-hubert-large`) + ~1.5–2.2 GB baked 9-state | 25fps real-time lip-sync; disabled by default, requires explicit `ENABLE_QUICKTALK=1` | **Research & learning only** (no explicit commercial weight license + non-commercial InsightFace) |

**Optional Component Overhead**:
- **Local `sensevoice_local` ASR**: +1–2 GB RAM (CPU) or ~1.5 GB VRAM (GPU), ~1 GB disk.
- **Local Ollama LLM (7B/8B 4-bit quantized)**: +6–8 GB VRAM (or ≥ 8 GB system/unified RAM), ~4–5 GB disk.
- **Cloud LLM / `edge_tts` / `openai_tts` / `openai_whisper`**: `0 GB` local VRAM, `< 100 MB` RAM, outbound network only.

---

## 2. Local CPU Zero-GPU Demo Deployment

### Option A: One-Line Local Quickstart (Recommended)

```bash
git clone <your-talkalive-repo-url>
cd TalkAlive
./scripts/quickstart.sh
```

Listens on `http://127.0.0.1:8000` by default. Customize with environment variables:

```bash
TALKALIVE_PORT=8080 \
EDGE_TTS_VOICE=en-US-AriaNeural \
OPENAI_BASE_URL="https://api.openai.com/v1" \
OPENAI_API_KEY="sk-your-key" \
OPENAI_MODEL="gpt-4o-mini" \
./scripts/quickstart.sh
```

### Option B: Docker Compose (`mock` Profile)

```bash
docker compose --profile mock up -d
docker compose --profile mock logs -f talkalive-mock
```

Stop and clean up:

```bash
docker compose --profile mock down
```

---

## 3. NVIDIA GPU Production Deployment

### Prerequisites (GPU Host)

- NVIDIA driver + CUDA 12.1 compatible runtime (`nvidia-smi`)
- For Docker: `nvidia-container-toolkit` (`docker run --rm --gpus all nvidia/cuda:12.1.1-base-ubuntu22.04 nvidia-smi`)
- Host `ffmpeg` installed (required for PCM decoding and `avatar-pack` video processing)

### Step 1: Download & Verify Model Weights (License Gate)

List all supported GPU engines and license summaries:

```bash
python scripts/download_weights.py --list
```

Download the recommended **MuseTalk 1.5** weights into `./weights` (type `YES` interactively to accept license terms, or pass `--accept-license` in automated pipelines):

```bash
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights --check
```

> **Non-Commercial Research Engines**:
> - `wav2lip-256` / `wav2lip-384`: Non-commercial research only. Use `--engine wav2lip-256` or `--engine wav2lip-384` and acknowledge the red license warning.
> - `quicktalk`: Not auto-downloaded. Follow the manual placement instructions printed by `python scripts/download_weights.py --engine quicktalk --target-dir ./weights --check` under `weights/quicktalk/checkpoints/`, and set `ENABLE_QUICKTALK=1` for both baking and runtime.

### Step 2: Offline Avatar Baking into `./data/avatars`

#### Option A: Batch-Bake a 9-State `avatar-pack` Bundle (Recommended)

Install `avatar-pack` (`pip install -e ./skills/avatar-pack`), run the CPU gate dry-run, then bake on GPU:

```bash
# 1. CPU dry-run (verifies QA report, 25fps adapter, SHA-256 checksums, and engine routing)
avatar-pack bake \
  --pack-dir ./dist/demo_v1 \
  --avatar-id demo \
  --engine musetalk \
  --dry-run

# 2. GPU bake all 9 states into ./data/avatars (demo_idle, demo_welcome, etc.)
avatar-pack bake \
  --pack-dir ./dist/demo_v1 \
  --avatar-id demo \
  --engine musetalk \
  --worker-root ./backends/livetalking \
  --models-dir ./weights \
  --output-dir ./data/avatars
```

#### Option B: Bake a Single 25fps Clip Directly via `bake_avatar.py`

```bash
# 1. CPU preflight check (zero GPU required)
python backends/livetalking/tools/bake_avatar.py \
  --engine musetalk \
  --video ./path/to/demo_idle_25fps.mp4 \
  --avatar-id demo_idle \
  --models-dir ./weights \
  --output-dir ./data/avatars \
  --check-only

# 2. Run GPU bake (MuseTalk loads VAE + FaceParsing only—no UNet—to avoid VRAM OOM)
python backends/livetalking/tools/bake_avatar.py \
  --engine musetalk \
  --video ./path/to/demo_idle_25fps.mp4 \
  --avatar-id demo_idle \
  --models-dir ./weights \
  --output-dir ./data/avatars
```

For non-commercial QuickTalk evaluation, pass `ENABLE_QUICKTALK=1`:

```bash
ENABLE_QUICKTALK=1 python backends/livetalking/tools/bake_avatar.py \
  --engine quicktalk \
  --video ./path/to/demo_idle_25fps.mp4 \
  --avatar-id demo_idle \
  --models-dir ./weights \
  --output-dir ./data/avatars
```

### Step 3: Start Services (Docker Compose or Bare-Metal)

#### Option 1: Docker Compose (`gpu` Profile, Recommended)

`docker-compose.yml` mounts `./weights` -> `/app/models:ro` and `./data/avatars` -> `/app/data/avatars`.

> **Persistence Note (`data/`)**: The repository `docker-compose.yml` bind-mounts `.:/app`, storing `data/talkalive.db`, uploaded knowledge docs, and imported avatars under host `./data/`. If running from a built image without `.:/app`, explicitly mount `- ./data:/app/data` (or a named volume) so state survives container rebuilds. Never bake `./data/` into public images.

```bash
export OPENAI_BASE_URL="https://api.openai.com/v1"
export OPENAI_API_KEY="sk-your-key"
export OPENAI_MODEL="gpt-4o-mini"
export LIPSYNC_BACKEND="musetalk-1.5"
export WORKER_MODEL="musetalk"
export DEFAULT_AVATAR_ID="demo_idle"

# Build & start livetalking-worker (:8010) + talkalive-gpu (:8000)
docker compose --profile gpu up -d --build

# Check service status & logs
docker compose --profile gpu ps
docker compose --profile gpu logs -f livetalking-worker talkalive-gpu

# Stop services
docker compose --profile gpu down
```

#### Option 2: Bare-Metal Two-Process Setup

1. **Start the GPU LiveTalking Worker (default port `8010`)**:
   ```bash
   cd backends/livetalking
   pip install -r requirements.txt
   ln -sfn ../../weights ./models
   ln -sfn ../../data/avatars ./data/avatars

   ENABLE_MUSETALK=1 \
   PCM_ALLOWED_MODELS="wav2lip,musetalk,quicktalk" \
   python app.py \
     --model musetalk \
     --avatar_id demo_idle \
     --listenport 8010
   ```

2. **Start the TalkAlive Runtime (default port `8000`, `/admin` enabled by default)**:
   ```bash
   source .venv/bin/activate

   # Recommended A: loopback only (zero login, pair with SSH tunnel or reverse proxy)
   LIPSYNC_BACKEND=musetalk-1.5 \
   LIVETALKING_URL="http://127.0.0.1:8010" \
   TTS_PROVIDER=edge_tts \
   EDGE_TTS_VOICE="zh-CN-XiaoxiaoNeural" \
   OPENAI_API_KEY="sk-your-key" \
   python -m runtime.server --host 127.0.0.1 --port 8000

   # Option B: non-loopback (0.0.0.0) — TALKALIVE_ADMIN_TOKEN is mandatory
   export TALKALIVE_ADMIN_TOKEN="$(openssl rand -hex 24)"
   LIPSYNC_BACKEND=musetalk-1.5 \
   LIVETALKING_URL="http://127.0.0.1:8010" \
   python -m runtime.server --host 0.0.0.0 --port 8000

   # If invoking uvicorn directly, pass TALKALIVE_HOST and TALKALIVE_ADMIN_TOKEN explicitly:
   # TALKALIVE_HOST=0.0.0.0 TALKALIVE_ADMIN_TOKEN="$TALKALIVE_ADMIN_TOKEN" \
   #   uvicorn runtime.server:app --host 0.0.0.0 --port 8000
   ```

---

## 4. Health Checks & Key Environment Variables

### Health Checks

```bash
# Runtime liveness probe
curl -fsS http://127.0.0.1:8000/api/v1/health

# Inspect all 6 module slots, active TTS voice, and emotion profile
curl -fsS http://127.0.0.1:8000/api/v1/status | python3 -m json.tool

# Verify zero-key bilingual local rehearsal
curl -fsS -X POST "http://127.0.0.1:8000/api/v1/demo/rehearsal?lang=zh"
curl -fsS -X POST "http://127.0.0.1:8000/api/v1/demo/rehearsal?lang=en"
```

### Key Environment Variables & Ports

| Variable / Port | Default | Purpose |
| :--- | :--- | :--- |
| `TALKALIVE_PORT` / `8000` | `8000` | TalkAlive Runtime HTTP, WebSocket, and web UI port |
| `LIVETALKING_PORT` / `8010` | `8010` | GPU LiveTalking Worker SDP `/offer` and PCM v1 WS port (keep internal) |
| `TALKALIVE_CONFIG` | `config/talkalive.example.yaml` | Path to custom YAML config (copy to `config/talkalive.local.yaml`) |
| `LIPSYNC_BACKEND` | `mock` | `mock`, `musetalk-1.5`, `wav2lip-256`, `wav2lip-384`, or `quicktalk` |
| `LIVETALKING_URL` | `http://127.0.0.1:8010` | Worker base URL (`http://livetalking-worker:8010` in Docker Compose) |
| `ASR_PROVIDER` / `ASR_ENABLED` | `off` / `false` | `off`, `openai_whisper`, or `sensevoice_local` |
| `TTS_PROVIDER` / `TTS_ENABLED` | `edge_tts` / `true` | `edge_tts`, `openai_tts`, or `off` |
| `EDGE_TTS_VOICE` | `zh-CN-XiaoxiaoNeural` | Primary Chinese voice; set `en-US-AriaNeural` or `en-US-GuyNeural` for English |
| `OPENAI_BASE_URL` / `OPENAI_API_KEY` / `OPENAI_MODEL` | `https://api.openai.com/v1` / empty / `gpt-4o-mini` | Shared credentials for OpenAI-compatible LLM, Whisper ASR, and OpenAI TTS (`docker-compose.yml` no longer forwards `OPENAI_BASE_URL` globally to avoid overriding all three slots) |
| `ENABLE_MUSETALK` / `ENABLE_QUICKTALK` | `1` / `0` | GPU worker engine gates (`quicktalk` disabled by default) |
| `PCM_ALLOWED_MODELS` | `wav2lip,musetalk,quicktalk` | Allowlist of worker models permitted to accept PCM v1 streams |
| `TALKALIVE_HOST` / `TALKALIVE_PORT` | `127.0.0.1` / `8000` | Bind host/port; non-loopback requires `TALKALIVE_ADMIN_TOKEN` |
| `TALKALIVE_ADMIN_TOKEN` | empty | Single-token guard for non-loopback `/admin` and hot-config APIs |
| `TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC` | `false` | Not recommended; allows unauthenticated non-loopback only for isolated LAN tests |
| `TALKALIVE_DB_PATH` / `DATABASE_URL` | `data/talkalive.db` | SQLite path (`DATABASE_URL` currently supports `sqlite:///` only) |
| `TALKALIVE_COOKIE_SECURE` | `false` | Recommended `true` behind HTTPS reverse proxies |
| `TALKALIVE_DEVICE_OFFLINE_S` | `90` | Device heartbeat offline threshold in seconds (min `15`) |
| `TALKALIVE_MAX_SESSIONS` | `16` | Max concurrent sessions per process (`429` / WS `1013` beyond limit) |
| `TALKALIVE_SESSION_IDLE_TTL_S` | `600` | Idle session reap TTL in seconds (min `30`) |
| `KNOWLEDGE_TIMEOUT_S` | `2.0` | Per-turn knowledge retrieval timeout budget (seconds) |
| `F5_TTS_ALLOW_PRIVATE_HOSTS` / `QWEN3_TTS_ALLOW_PRIVATE_HOSTS` | `false` | Local/LAN cloning endpoints require `true` or explicit `allowed_hosts` |

---

## 5. Public WebRTC & HTTPS Deployment Notes

1. **HTTPS & WSS Required**: Browsers require HTTPS for microphone capture and secure WebRTC outside `localhost`. Configure your reverse proxy (Nginx/Caddy) for TLS and WebSocket upgrades on `/ws/chat/{session_id}`:
   ```nginx
   location /ws/ {
     proxy_pass http://127.0.0.1:8000;
     proxy_http_version 1.1;
     proxy_set_header Upgrade $http_upgrade;
     proxy_set_header Connection "upgrade";
     proxy_read_timeout 3600s;
   }
   ```
2. **STUN / TURN & UDP Firewalls**:
   - WebRTC media traverses UDP via ICE. Behind NAT or cloud security groups, open the required UDP port range and configure reliable STUN/TURN servers (e.g., self-hosted `coturn`) under `lipsync.livetalking.ice_servers` in `config/talkalive.local.yaml`.
   - Pass `--stun` to `backends/livetalking/app.py` (defaults to `stun:stun.freeswitch.org:3478`).
3. **Keep Port `8010` Private**: Expose only the TLS-terminated Runtime (`443 -> 8000`) publicly; keep `livetalking-worker:8010` on a private/Docker network.
4. **Tighten CORS**: Replace `server.cors_origins: ["*"]` with your production origin allowlist in `config/talkalive.local.yaml`.
