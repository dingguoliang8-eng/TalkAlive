# TalkAlive CPU / Runtime Container (Zero-GPU Mock + GPU Gateway)
# Apache-2.0 — Zero model weights are bundled in this image.
#
# Security note:
# - Inside Docker, runtime.server (uvicorn) binds 0.0.0.0:8000 so host port forwarding works.
# - By default, non-loopback binding refuses to start without TALKALIVE_ADMIN_TOKEN
#   so `docker run -p 8000:8000` never silently exposes an unauthenticated `/admin`.
# - Recommended for public/LAN hosts: `-e TALKALIVE_ADMIN_TOKEN=<strong-secret>`.
# - For local loopback-only demos (`-p 127.0.0.1:8000:8000`), you may explicitly opt in
#   with `-e TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1` (as docker-compose.yml does).

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PIP_NO_CACHE_DIR=1 \
    TALKALIVE_START_MODE=cpu \
    TALKALIVE_HOST=0.0.0.0 \
    TALKALIVE_PORT=8000

WORKDIR /app

# ffmpeg is required for audio decoding/transcoding (Edge-TTS, voice upload, clip inspection)
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Install TalkAlive runtime package (minimal dependencies, zero GPU weights)
COPY pyproject.toml LICENSE NOTICE README.md ./
COPY runtime ./runtime
COPY web ./web
COPY config/emotions.default.json config/talkalive.example.yaml config/talkalive.gpu.yaml ./config/
COPY examples/knowledge ./examples/knowledge
COPY assets/demo-avatar ./assets/demo-avatar
COPY assets/demo-avatar-male ./assets/demo-avatar-male
COPY assets/demo-avatar-3d ./assets/demo-avatar-3d
COPY assets/demo-avatar-gflow-livestream ./assets/demo-avatar-gflow-livestream
COPY assets/demo-avatar-qwen-showroom ./assets/demo-avatar-qwen-showroom
COPY assets/demo-avatar-qwen-livestream ./assets/demo-avatar-qwen-livestream
COPY assets/demo-avatar-showroom-female ./assets/demo-avatar-showroom-female
COPY assets/demo-avatar-showroom-male ./assets/demo-avatar-showroom-male
COPY assets/demo-avatar-greenscreen-female ./assets/demo-avatar-greenscreen-female
COPY assets/demo-avatar-greenscreen-male ./assets/demo-avatar-greenscreen-male
COPY assets/backgrounds ./assets/backgrounds

RUN pip install --no-cache-dir .

VOLUME ["/app/data"]

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)"

CMD ["python", "-m", "runtime.server", "--host", "0.0.0.0", "--port", "8000"]
