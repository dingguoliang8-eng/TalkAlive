# TalkAlive CPU / Runtime Container (Zero-GPU Mock + GPU Gateway)
# Apache-2.0 — Zero model weights are bundled in this image.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PIP_NO_CACHE_DIR=1 \
    LIPSYNC_BACKEND=mock \
    ASR_PROVIDER=off \
    TTS_PROVIDER=edge_tts \
    TALKALIVE_HOST=0.0.0.0 \
    TALKALIVE_PORT=8000

WORKDIR /app

# Install TalkAlive runtime package (minimal dependencies, no GPU/weights)
COPY pyproject.toml LICENSE NOTICE README.md ./
COPY runtime ./runtime
COPY web ./web
COPY config ./config
COPY assets/demo-avatar ./assets/demo-avatar

RUN pip install --no-cache-dir .

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)"

CMD ["uvicorn", "runtime.server:app", "--host", "0.0.0.0", "--port", "8000"]
