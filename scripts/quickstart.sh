#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

NO_AUTH=0
for arg in "$@"; do
  case "${arg}" in
    --no-auth)
      NO_AUTH=1
      ;;
    --help|-h)
      echo "Usage: ./scripts/quickstart.sh [--no-auth]"
      echo "  --no-auth   Disable Studio login (restricted strictly to 127.0.0.1 / localhost)"
      exit 0
      ;;
    *)
      echo "[quickstart] Unknown argument: ${arg}" >&2
      exit 2
      ;;
  esac
done

PORT="${TALKALIVE_PORT:-8000}"

if [ "${NO_AUTH}" -eq 1 ]; then
  export TALKALIVE_ADMIN_AUTH="off"
  HOST="${TALKALIVE_HOST:-127.0.0.1}"
else
  export TALKALIVE_ADMIN_AUTH="${TALKALIVE_ADMIN_AUTH:-on}"
  HOST="${TALKALIVE_HOST:-0.0.0.0}"
fi

AUTH_LOWER="$(printf '%s' "${TALKALIVE_ADMIN_AUTH}" | tr '[:upper:]' '[:lower:]')"
if [ "${AUTH_LOWER}" = "off" ] || [ "${AUTH_LOWER}" = "0" ] || [ "${AUTH_LOWER}" = "false" ] || [ "${AUTH_LOWER}" = "no" ]; then
  export TALKALIVE_ADMIN_AUTH="off"
  case "${HOST}" in
    127.0.0.1|localhost|::1|"[::1]")
      ;;
    *)
      echo "[quickstart] ERROR: Refusing to run with TALKALIVE_ADMIN_AUTH=off (--no-auth) on non-loopback host '${HOST}'." >&2
      echo "[quickstart] Use TALKALIVE_HOST=127.0.0.1 or set TALKALIVE_ADMIN_AUTH=on." >&2
      exit 1
      ;;
  esac
fi

# Lightweight NVIDIA GPU auto-detection (timeout <= 2s, never fails startup)
GPU_STATUS="not detected (Mock rehearsal fallback)"
DETECTED_GPU=0
if command -v nvidia-smi >/dev/null 2>&1; then
  if command -v timeout >/dev/null 2>&1; then
    GPU_NAME="$(timeout 2s nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -n1 || true)"
  else
    GPU_NAME="$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -n1 || true)"
  fi
  if [ -n "${GPU_NAME}" ]; then
    DETECTED_GPU=1
    GPU_STATUS="${GPU_NAME}"
  fi
fi

if [ -z "${LIPSYNC_BACKEND+x}" ] || [ -z "${LIPSYNC_BACKEND}" ]; then
  if [ "${DETECTED_GPU}" -eq 1 ] && [ -n "${LIVETALKING_URL:-}" ]; then
    export LIPSYNC_BACKEND="auto"
  else
    export LIPSYNC_BACKEND="mock"
  fi
fi

export ASR_PROVIDER="${ASR_PROVIDER:-off}"
export TTS_PROVIDER="${TTS_PROVIDER:-edge_tts}"
export TALKALIVE_HOST="${HOST}"
export TALKALIVE_PORT="${PORT}"

echo "============================================================"
echo " TalkAlive Quickstart + Studio Admin"
echo "   NVIDIA GPU      : ${GPU_STATUS}"
echo "   LIPSYNC_BACKEND : ${LIPSYNC_BACKEND}"
echo "   ASR_PROVIDER    : ${ASR_PROVIDER}"
echo "   TTS_PROVIDER    : ${TTS_PROVIDER}"
echo "   ADMIN_AUTH      : ${TALKALIVE_ADMIN_AUTH}"
echo "   Test Page       : http://localhost:${PORT}/"
echo "   Studio Admin    : http://localhost:${PORT}/admin"
echo "============================================================"

if [ ! -d ".venv" ]; then
  if command -v uv >/dev/null 2>&1; then
    echo "[quickstart] Creating .venv with uv..."
    uv venv --python 3.12 .venv
  else
    echo "[quickstart] Creating .venv with python3..."
    python3 -m venv .venv
  fi
fi

if ! .venv/bin/python -c "import fastapi, uvicorn, pydantic, yaml, httpx, websockets, edge_tts" >/dev/null 2>&1; then
  echo "[quickstart] Installing runtime dependencies..."
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python .venv/bin/python -e .
  else
    .venv/bin/pip install -e .
  fi
fi

echo "[quickstart] Starting TalkAlive server on http://${HOST}:${PORT} ..."
exec .venv/bin/uvicorn runtime.server:app --host "${HOST}" --port "${PORT}"
