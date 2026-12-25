# AutoDL Public Image Delivery & Deployment Guide

This guide defines the clean public image baseline for **TalkAlive Studio (Phase 1)** on AutoDL or similar GPU cloud platforms.

## 1. Strict Image Hygiene (Do NOT Bake Into Image)

Before saving or publishing an AutoDL public image, verify that **none** of the following exist inside the container filesystem:

- `data/talkalive.db` (or `data/*.db-wal`, `data/*.db-shm`)
- Pre-created administrator accounts or active sessions
- Any API keys (`OPENAI_API_KEY`, etc.) or `.env` files
- Non-commercial model weights (`quicktalk`, `wav2lip-256`, `wav2lip-384`) or unauthorized datasets
- Private/internal logs or uploaded user documents under `data/knowledge/` or `data/avatars/`

Only open-source TalkAlive code, Python runtime dependencies, and public Apache-2.0 demo avatar assets may be included in the base image.

## 2. Public Port Exposure & Mandatory Authentication

When exposing TalkAlive through an AutoDL public proxy URL (or any non-loopback address):

1. **Always keep `TALKALIVE_ADMIN_AUTH=on`** (this is the default).
2. Never pass `--no-auth` with `TALKALIVE_HOST=0.0.0.0`; the server and `scripts/quickstart.sh` will refuse to start.
3. On first startup, open `/admin`:
   - You are automatically redirected to `/setup`.
   - Create your own administrator account (passwords are hashed with Python stdlib `hashlib.scrypt`).
   - Once created, `/setup` is permanently closed (`409 Conflict`).
4. API keys entered in Studio Settings are kept **in backend memory only** (never persisted to SQLite or disk). Inject keys via environment variables when deploying repeatable containers.

## 3. Startup & GPU Auto-Detection

```bash
# Default startup (AUTH=on, auto-detects NVIDIA GPU)
./scripts/quickstart.sh

# Connect a running LiveTalking GPU Worker
export LIVETALKING_URL="http://127.0.0.1:8010"
export LIPSYNC_BACKEND="auto"
./scripts/quickstart.sh
```

- When an NVIDIA GPU **and** reachable LiveTalking Worker `/health` are detected, the UI badge shows **`GPU Lip-Sync (<backend>)`**.
- When no GPU or Worker is reachable, the server falls back honestly to **`Mock Rehearsal`** mode and surfaces the exact reason in the badge and `/admin#devices`.

## 4. On-Demand GPU Weights (Explicit License Acceptance)

Model weights are never bundled in the repository or base image. Download only after reading and accepting the upstream license terms:

```bash
python scripts/download_weights.py --list
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights
```

> **Compliance Notice**: `wav2lip-256` / `wav2lip-384` (LRS2) and `quicktalk` (requires `ENABLE_QUICKTALK=1`) are strictly for non-commercial research use only.
