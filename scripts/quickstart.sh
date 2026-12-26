#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

CLI_MODE=""
for arg in "$@"; do
  case "${arg}" in
    --cpu|--demo|--mock)
      CLI_MODE="cpu"
      ;;
    --gpu)
      CLI_MODE="gpu"
      ;;
    --help|-h)
      cat <<'EOF'
Usage: ./scripts/quickstart.sh [--cpu|--demo|--mock|--gpu]

Start modes:
  (default) / --cpu / --demo / --mock
      Zero-GPU rehearsal mode (uses config/talkalive.example.yaml):
      mock 9-state avatar + edge_tts + asr=off + local_docs + built-in tools.
      No GPU or API key required; switch models anytime in /admin#models.

  --gpu
      All open-source, zero-Key local GPU mode (uses config/talkalive.gpu.yaml):
      sensevoice_local (:50000) + Ollama qwen3.5:4b (:11434) + edge_tts +
      musetalk-1.5 (:8010) + local_docs + built-in tools.
      Supports NVIDIA CUDA and Apple Silicon MPS workers.

Priority (high -> low):
  1. Explicit shell env vars (ASR_PROVIDER / TTS_PROVIDER / LIPSYNC_BACKEND / OPENAI_*)
  2. Persisted SQLite defaults saved in /admin#models (is_default=1)
  3. Startup mode baseline selected via TALKALIVE_START_MODE=cpu|gpu

Security:
  Defaults to 127.0.0.1 (zero-login local Studio).
  For non-loopback hosts (e.g. TALKALIVE_HOST=0.0.0.0), set TALKALIVE_ADMIN_TOKEN.
EOF
      exit 0
      ;;
    *)
      echo "[quickstart] Unknown argument: ${arg} (run with --help for usage)" >&2
      exit 2
      ;;
  esac
done

RAW_MODE="${CLI_MODE:-${TALKALIVE_START_MODE:-cpu}}"
RAW_MODE="$(printf '%s' "${RAW_MODE}" | tr '[:upper:]' '[:lower:]')"
case "${RAW_MODE}" in
  cpu|demo|mock|"")
    START_MODE="cpu"
    BASELINE_FILE="config/talkalive.example.yaml"
    ;;
  gpu)
    START_MODE="gpu"
    BASELINE_FILE="config/talkalive.gpu.yaml"
    ;;
  *)
    echo "[quickstart] ERROR: Invalid TALKALIVE_START_MODE='${RAW_MODE}'. Expected 'cpu' or 'gpu'." >&2
    exit 2
    ;;
esac

PORT="${TALKALIVE_PORT:-8000}"
HOST="${TALKALIVE_HOST:-127.0.0.1}"
ADMIN_TOKEN="${TALKALIVE_ADMIN_TOKEN:-}"
ALLOW_PUBLIC="$(printf '%s' "${TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC:-}" | tr '[:upper:]' '[:lower:]')"

AUTH_MODE="none"
if [ -n "${ADMIN_TOKEN}" ]; then
  AUTH_MODE="token"
fi

case "${HOST}" in
  127.0.0.1|localhost|::1|"[::1]")
    ;;
  *)
    if [ -z "${ADMIN_TOKEN}" ] && [ "${ALLOW_PUBLIC}" != "1" ] && [ "${ALLOW_PUBLIC}" != "true" ] && [ "${ALLOW_PUBLIC}" != "yes" ]; then
      echo "[quickstart] ERROR: Refusing to bind non-loopback host '${HOST}' without TALKALIVE_ADMIN_TOKEN. Use TALKALIVE_HOST=127.0.0.1 with an SSH tunnel, or set TALKALIVE_ADMIN_TOKEN." >&2
      exit 1
    fi
    ;;
esac

# Lightweight accelerator detection (NVIDIA CUDA or Apple Silicon MPS, timeout <= 2s, never fails startup)
ACCEL_STATUS="not detected (CPU / Mock fallback)"
if command -v nvidia-smi >/dev/null 2>&1; then
  if command -v timeout >/dev/null 2>&1; then
    GPU_NAME="$(timeout 2s nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -n1 || true)"
  else
    GPU_NAME="$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -n1 || true)"
  fi
  if [ -n "${GPU_NAME}" ]; then
    ACCEL_STATUS="CUDA: ${GPU_NAME}"
  fi
elif [ "$(uname -s 2>/dev/null || true)" = "Darwin" ] && [ "$(uname -m 2>/dev/null || true)" = "arm64" ]; then
  CHIP_NAME="$(sysctl -n machdep.cpu.brand_string 2>/dev/null || echo 'Apple Silicon')"
  ACCEL_STATUS="MPS: ${CHIP_NAME}"
fi

# Pass ONLY TALKALIVE_START_MODE / host / port — NEVER fabricate ASR_PROVIDER, TTS_PROVIDER, or LIPSYNC_BACKEND
# so persisted SQLite defaults in /admin#models remain higher priority than the startup mode baseline.
export TALKALIVE_START_MODE="${START_MODE}"
export TALKALIVE_HOST="${HOST}"
export TALKALIVE_PORT="${PORT}"

probe_http_endpoint() {
  local label="$1"
  local url="$2"
  local hint="$3"
  if ! command -v curl >/dev/null 2>&1; then
    return 0
  fi
  local code
  code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 1.5 "${url}" 2>/dev/null || true)"
  if [ -z "${code}" ] || [ "${code}" = "000" ]; then
    echo "   [check] ${label} : offline (${url}) — ${hint}"
  else
    echo "   [check] ${label} : reachable (HTTP ${code}, ${url})"
  fi
}

echo "============================================================"
echo " TalkAlive Quickstart + Studio Admin"
echo "   START_MODE      : ${START_MODE} (${BASELINE_FILE})"
echo "   ACCELERATOR     : ${ACCEL_STATUS}"
echo "   SLOT_OVERRIDES  : ASR=${ASR_PROVIDER:-<auto>} TTS=${TTS_PROVIDER:-<auto>} LIPSYNC=${LIPSYNC_BACKEND:-<auto>}"
echo "   BIND_HOST       : ${HOST}"
echo "   AUTH_MODE       : ${AUTH_MODE}"
echo "   Test Page       : http://localhost:${PORT}/"
echo "   Studio Admin    : http://localhost:${PORT}/admin"
echo "============================================================"

if [ "${START_MODE}" = "gpu" ]; then
  OLLAMA_URL="${OLLAMA_BASE_URL:-http://127.0.0.1:11434/v1}"
  OLLAMA_PROBE="${OLLAMA_URL%/v1}/api/tags"
  SENSEVOICE_PROBE="${SENSEVOICE_URL:-http://127.0.0.1:50000/api/v1/asr}"
  WORKER_PROBE="${LIVETALKING_URL:-http://127.0.0.1:8010}/health"
  probe_http_endpoint "Ollama" "${OLLAMA_PROBE}" "start Ollama & pull qwen3.5:4b (or switch LLM in /admin#models)"
  probe_http_endpoint "SenseVoice" "${SENSEVOICE_PROBE}" "start SenseVoice on :50000 (or switch ASR in /admin#models)"
  probe_http_endpoint "LipSync Worker" "${WORKER_PROBE}" "start MuseTalk 1.5 worker on :8010 (auto-falls back to Mock until ready)"
fi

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
