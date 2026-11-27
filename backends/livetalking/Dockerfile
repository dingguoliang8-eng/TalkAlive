# TalkAlive LiveTalking GPU Worker (zero model weights bundled)
# Build from repository root or backends/livetalking/
ARG BASE_IMAGE=pytorch/pytorch:2.4.1-cuda12.1-cudnn9-runtime
FROM ${BASE_IMAGE}

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ENABLE_MUSETALK=1 \
    ENABLE_QUICKTALK=0

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY . /app

# Mount model weights to /app/models and baked avatars to /app/data/avatars at runtime.
VOLUME ["/app/models", "/app/data/avatars"]
EXPOSE 8010

CMD ["python", "app.py", "--model", "musetalk", "--avatar_id", "demo_idle", "--listenport", "8010"]
