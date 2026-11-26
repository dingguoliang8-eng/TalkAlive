#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

PORT="${TALKALIVE_PORT:-8000}"
HOST="${TALKALIVE_HOST:-0.0.0.0}"

export LIPSYNC_BACKEND="${LIPSYNC_BACKEND:-mock}"
export ASR_PROVIDER="${ASR_PROVIDER:-off}"
export TTS_PROVIDER="${TTS_PROVIDER:-edge_tts}"

echo "============================================================"
echo " TalkAlive 60-Second GPU-Free Quickstart"
echo "   LIPSYNC_BACKEND : ${LIPSYNC_BACKEND}"
echo "   ASR_PROVIDER    : ${ASR_PROVIDER}"
echo "   TTS_PROVIDER    : ${TTS_PROVIDER}"
echo "   URL             : http://localhost:${PORT}"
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

echo "[quickstart] Starting TalkAlive server on http://localhost:${PORT} ..."
exec .venv/bin/uvicorn runtime.server:app --host "${HOST}" --port "${PORT}"
