# AutoDL Public Image Delivery & Deployment Guide

This guide defines the clean public image baseline for **TalkAlive Studio (Phase 1)** on AutoDL or similar GPU cloud platforms.

## 1. Strict Image Hygiene (Do NOT Bake Into Image)

Before saving or publishing an AutoDL public image, verify that **none** of the following exist inside the container filesystem:

- `data/talkalive.db` (or `data/*.db-wal`, `data/*.db-shm`)
- Any API keys (`OPENAI_API_KEY`, etc.), `TALKALIVE_ADMIN_TOKEN`, or `.env` files
- Non-commercial model weights (`quicktalk`, `wav2lip-256`, `wav2lip-384`) or unauthorized datasets
- Private/internal logs or uploaded user documents under `data/knowledge/` or `data/avatars/`

Only open-source TalkAlive code, Python runtime dependencies, and public Apache-2.0 demo avatar assets may be included in the base image.

## 2. Accessing `/admin` (Enabled by Default · SSH Tunnel First, or Single Admin Token)

TalkAlive Studio has **no user accounts, passwords, or `/setup` flow**. The `/admin` console is **enabled by default** and includes the **Devices & Status** (`#devices` / `#navDevices`) sidebar entry for GPU auto-detection, worker health, and `tad_*` Bearer device token lifecycle management.

1. **Recommended (Zero Login via SSH Tunnel)**:
   - Keep the server bound to `127.0.0.1:8000` (default).
   - Forward the port locally: `ssh -N -L 8000:127.0.0.1:8000 root@<autodl-host> -p <ssh-port>`.
   - Open `http://127.0.0.1:8000/admin` directly with zero login or configuration.
2. **Non-loopback / Public Proxy Exposure (`0.0.0.0`)**:
   - Binding to a non-loopback host without `TALKALIVE_ADMIN_TOKEN` is **refused at startup** (unless `TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1` is explicitly set, which is not recommended).
   - Set a strong random token: `export TALKALIVE_ADMIN_TOKEN="$(openssl rand -hex 24)"`.
   - Open `/admin?token=<token>` once to store an `HttpOnly` cookie, enter the token in the in-page prompt inside `/admin`, or pass `Authorization: Bearer <token>` / `X-Admin-Token: <token>`.
3. API keys entered in Studio Settings are kept **in backend memory only** (never persisted to SQLite or disk). Inject keys via environment variables when deploying repeatable containers.

## 3. Startup & GPU Auto-Detection

```bash
# Recommended local/tunnel startup (127.0.0.1, zero login)
./scripts/quickstart.sh

# Public/non-loopback startup with single-token guard
TALKALIVE_HOST=0.0.0.0 TALKALIVE_ADMIN_TOKEN="<random-token>" ./scripts/quickstart.sh

# Equivalent explicit Python entrypoint (recommended for non-loopback daemons)
export TALKALIVE_ADMIN_TOKEN="$(openssl rand -hex 24)"
export TALKALIVE_MAX_SESSIONS=16
python -m runtime.server --host 0.0.0.0 --port 8000

# Connect a running GPU Worker
export LIVETALKING_URL="http://127.0.0.1:8010"
export LIPSYNC_BACKEND="auto"
./scripts/quickstart.sh
```

- When an NVIDIA GPU **and** reachable GPU Worker `/health` are detected, the UI badge shows **`GPU Lip-Sync (<backend>)`**.
- When no GPU or Worker is reachable, the server falls back honestly to **`Mock Rehearsal`** mode and surfaces the exact reason in the badge and `/admin#devices`.

## 4. On-Demand GPU Weights (Explicit License Acceptance)

Model weights are never bundled in the repository or base image. Download only after reading and accepting the upstream license terms:

```bash
python scripts/download_weights.py --list
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights
```

> **Compliance Notice**: `wav2lip-256` / `wav2lip-384` (LRS2) and `quicktalk` (requires `ENABLE_QUICKTALK=1`) are strictly for non-commercial research use only.
