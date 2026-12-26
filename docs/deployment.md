简体中文 | [English](deployment_en.md)

# TalkAlive 部署指南

本文档覆盖 TalkAlive 的全部部署形态：**本地 CPU 无卡演示部署**、**NVIDIA GPU 生产部署（Docker Compose 与裸机两种方式）**、**模型权重下载与合规门禁**、**离线 9 态资产烘焙**以及**公网 WebRTC / HTTPS 部署要点**。

---

## 1. 各方案硬件与资源需求对照表

本仓库**不包含任何模型权重**，所有 GPU 模型均按需从上游下载到 `./weights`（Docker 内挂载为 `/app/models`）。

| 后端方案 | 是否需要 GPU | 显存 VRAM（最低 / 推荐） | 系统内存 RAM | 磁盘空间（权重 + 单人物 9 态烘焙缓存） | 大致性能与适用场景 | 许可与商用边界 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`mock`** | 否（纯 CPU） | 0 GB | ≥ 1 GB（推荐 2 GB） | 权重 0 GB + 演示素材 < 50 MB | 25fps 画布/循环演示；60 秒冷启动、前后端与状态机联调 | **Apache-2.0**，零权重，可商用 |
| **`musetalk-1.5`** | 是（NVIDIA CUDA） | 6 GB / 8–12 GB+（实测常驻约 3.3–5 GB） | ≥ 8 GB（推荐 16 GB） | 权重约 4.0–4.5 GB + 9 态烘焙约 1.8–2.5 GB | ≥ 25fps 实时推流（RTX 4090/3090 级可达 40–50fps），画质与口型均衡，**GPU 默认推荐** | 代码 MIT；商用前须自行核验 HDTF 与 `face-parsing`（CelebAMask-HQ）条款 |
| **`wav2lip-256`** | 是（NVIDIA CUDA） | 4 GB / 6 GB+ | ≥ 8 GB | 权重约 0.5 GB + 9 态烘焙约 0.8–1.2 GB | 推理极快（~6–10ms/帧），适合低显存研究测试；256 分辨率唇周易有伪影 | **仅限非商用研究**（LRS2 数据集非商用限制） |
| **`wav2lip-384`** | 是（NVIDIA CUDA） | 6 GB / 8 GB+ | ≥ 8 GB | 权重约 0.6 GB + 9 态烘焙约 1.2–1.8 GB | 约 12–18ms/帧，嘴部清晰度明显优于 256，仅适合非商用高清晰度实验 | **仅限非商用研究**（LRS2 数据集非商用限制） |
| **`quicktalk`** | 是（NVIDIA CUDA） | 8 GB / 12 GB+ | ≥ 12 GB（推荐 16 GB） | 权重约 2.5–3.5 GB（含 `chinese-hubert-large`）+ 9 态烘焙约 1.5–2.2 GB | 25fps 实时口型，默认关闭，须显式设置 `ENABLE_QUICKTALK=1` | **仅限学习与非商用研究**（无明确商用权重授权 + 依赖非商用 InsightFace） |

**可选外围组件资源开销**：
- **本地 `sensevoice_local` ASR**：额外约 1–2 GB RAM（CPU）或 ~1.5 GB VRAM（GPU），磁盘约 1 GB。
- **本地 Ollama LLM（7B/8B 4-bit）**：额外约 6–8 GB VRAM（或 ≥ 8 GB 系统/统一内存），磁盘约 4–5 GB。
- **云端 LLM / `edge_tts` / `openai_tts` / `openai_whisper`**：本地额外显存 `0 GB`、内存 `< 100 MB`。

---

## 2. 本地 CPU 无卡演示部署

### 方式 A：一行脚本本地启动（推荐）

```bash
git clone <your-talkalive-repo-url>
cd TalkAlive
./scripts/quickstart.sh
```

默认监听 `http://127.0.0.1:8000`。可通过环境变量定制：

```bash
TALKALIVE_PORT=8080 \
EDGE_TTS_VOICE=zh-CN-XiaoxiaoNeural \
OPENAI_BASE_URL="https://api.openai.com/v1" \
OPENAI_API_KEY="sk-your-key" \
OPENAI_MODEL="gpt-4o-mini" \
./scripts/quickstart.sh
```

### 方式 B：Docker Compose（`mock` Profile）

```bash
docker compose --profile mock up -d
docker compose --profile mock logs -f talkalive-mock
```

停止与清理：

```bash
docker compose --profile mock down
```

---

## 3. NVIDIA GPU 生产部署

### 前置检查（仅 GPU 节点）

- NVIDIA 驱动与 CUDA 12.1 兼容环境（验证：`nvidia-smi`）
- Docker 方式需安装 `nvidia-container-toolkit`（验证：`docker run --rm --gpus all nvidia/cuda:12.1.1-base-ubuntu22.04 nvidia-smi`）
- 宿主机安装 `ffmpeg`（用于音频 PCM 转换及 9 态制包）

### 第 1 步：下载与校验模型权重（含许可门禁）

查看全部支持的引擎及合规摘要：

```bash
python scripts/download_weights.py --list
```

下载默认推荐的 **MuseTalk 1.5** 权重到 `./weights`（交互输入 `YES` 确认许可，自动化部署可加 `--accept-license`）：

```bash
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights
python scripts/download_weights.py --engine musetalk-1.5 --target-dir ./weights --check
```

> **非商用研究引擎说明**：
> - `wav2lip-256` / `wav2lip-384`：仅限非商用学术/研究用途，同样通过 `--engine wav2lip-256` 或 `--engine wav2lip-384` 下载并确认红字许可提示。
> - `quicktalk`：不提供自动下载；按 `python scripts/download_weights.py --engine quicktalk --target-dir ./weights --check` 打印的指引手动放入 `weights/quicktalk/checkpoints/`，且烘焙与运行阶段均必须显式设置 `ENABLE_QUICKTALK=1`。

### 第 2 步：离线烘焙数字人资产到 `./data/avatars`

#### 场景 A：从 `avatar-pack` 9 态底片包一键批量烘焙（推荐）

先安装 `avatar-pack`（如未安装：`pip install -e ./skills/avatar-pack`），先做 CPU 干跑门禁检查，再执行 GPU 烘焙：

```bash
# 1. CPU 干跑检查（核验 QA 报告、25fps 适配器、SHA-256 与引擎路由）
avatar-pack bake \
  --pack-dir ./dist/demo_v1 \
  --avatar-id demo \
  --engine musetalk \
  --dry-run

# 2. 实际 GPU 烘焙 9 态到 ./data/avatars（生成 demo_idle、demo_welcome 等 9 个目录）
avatar-pack bake \
  --pack-dir ./dist/demo_v1 \
  --avatar-id demo \
  --engine musetalk \
  --worker-root ./backends/livetalking \
  --models-dir ./weights \
  --output-dir ./data/avatars
```

#### 场景 B：直接调用 `bake_avatar.py` 烘焙单个 25fps 视频

```bash
# 1. CPU 预检（无需 GPU）
python backends/livetalking/tools/bake_avatar.py \
  --engine musetalk \
  --video ./path/to/demo_idle_25fps.mp4 \
  --avatar-id demo_idle \
  --models-dir ./weights \
  --output-dir ./data/avatars \
  --check-only

# 2. 执行 GPU 烘焙（MuseTalk 仅加载 VAE + FaceParsing，避免 UNet 占显存导致 OOM）
python backends/livetalking/tools/bake_avatar.py \
  --engine musetalk \
  --video ./path/to/demo_idle_25fps.mp4 \
  --avatar-id demo_idle \
  --models-dir ./weights \
  --output-dir ./data/avatars
```

如为非商用研究测试 QuickTalk，必须显式传 `ENABLE_QUICKTALK=1`：

```bash
ENABLE_QUICKTALK=1 python backends/livetalking/tools/bake_avatar.py \
  --engine quicktalk \
  --video ./path/to/demo_idle_25fps.mp4 \
  --avatar-id demo_idle \
  --models-dir ./weights \
  --output-dir ./data/avatars
```

### 第 3 步：启动服务（Docker Compose 或裸机二选一）

#### 方式 1：Docker Compose（`gpu` Profile，推荐）

`docker-compose.yml` 自动将宿主机 `./weights` 挂载为容器 `/app/models:ro`，将 `./data/avatars` 挂载为 `/app/data/avatars`。

> **数据持久化与镜像打包提醒（`data/`）**：
> 当前仓库 `docker-compose.yml` 通过 `.:/app` 整目录挂载覆盖容器工作区（`data/talkalive.db`、上传知识库文档与导入形象均落盘于宿主机 `./data/`）。若改为基于构建镜像部署（不挂载源码目录 `.:/app`），**必须**显式添加独立挂载 `- ./data:/app/data`（或 named volume），避免重建容器丢失角色、设备 Token 哈希与知识库数据；同时严禁把 `./data/` 打入公开镜像。

```bash
# 准备环境变量（也可写入同目录 .env 文件）
export OPENAI_BASE_URL="https://api.openai.com/v1"
export OPENAI_API_KEY="sk-your-key"
export OPENAI_MODEL="gpt-4o-mini"
export LIPSYNC_BACKEND="musetalk-1.5"
export WORKER_MODEL="musetalk"
export DEFAULT_AVATAR_ID="demo_idle"

# 构建并后台启动 livetalking-worker (:8010) + talkalive-gpu (:8000)
docker compose --profile gpu up -d --build

# 查看日志与状态
docker compose --profile gpu ps
docker compose --profile gpu logs -f livetalking-worker talkalive-gpu

# 停止服务
docker compose --profile gpu down
```

#### 方式 2：裸机双进程部署

1. **启动 GPU LiveTalking Worker（默认端口 `8010`）**：
   ```bash
   cd backends/livetalking
   pip install -r requirements.txt
   # 确保权重软链或目录位于 backends/livetalking/models，烘焙资产位于 backends/livetalking/data/avatars
   ln -sfn ../../weights ./models
   ln -sfn ../../data/avatars ./data/avatars

   ENABLE_MUSETALK=1 \
   PCM_ALLOWED_MODELS="wav2lip,musetalk,quicktalk" \
   python app.py \
     --model musetalk \
     --avatar_id demo_idle \
     --listenport 8010
   ```

2. **启动 TalkAlive Runtime（默认端口 `8000`，`/admin` 默认开启）**：
   ```bash
   # 回到仓库根目录
   source .venv/bin/activate

   # 推荐方式 A：仅监听本机回环（免登录，配合 SSH 隧道或反代使用）
   LIPSYNC_BACKEND=musetalk-1.5 \
   LIVETALKING_URL="http://127.0.0.1:8010" \
   TTS_PROVIDER=edge_tts \
   EDGE_TTS_VOICE="zh-CN-XiaoxiaoNeural" \
   OPENAI_API_KEY="sk-your-key" \
   python -m runtime.server --host 127.0.0.1 --port 8000

   # 方式 B：非回环监听（0.0.0.0）—— 必须设置 TALKALIVE_ADMIN_TOKEN
   export TALKALIVE_ADMIN_TOKEN="$(openssl rand -hex 24)"
   LIPSYNC_BACKEND=musetalk-1.5 \
   LIVETALKING_URL="http://127.0.0.1:8010" \
   python -m runtime.server --host 0.0.0.0 --port 8000

   # 若必须使用 uvicorn 命令启动，请显式传入 TALKALIVE_HOST 与 TALKALIVE_ADMIN_TOKEN：
   # TALKALIVE_HOST=0.0.0.0 TALKALIVE_ADMIN_TOKEN="$TALKALIVE_ADMIN_TOKEN" \
   #   uvicorn runtime.server:app --host 0.0.0.0 --port 8000
   ```

---

## 4. 健康检查与关键环境变量

### 健康检查命令

```bash
# Runtime 基础探活
curl -fsS http://127.0.0.1:8000/api/v1/health

# 查看全部 6 大槽位状态、默认 TTS 音色与情绪 Profile
curl -fsS http://127.0.0.1:8000/api/v1/status | python3 -m json.tool

# 校验零 Key 本地演练（中文与英文）
curl -fsS -X POST "http://127.0.0.1:8000/api/v1/demo/rehearsal?lang=zh"
curl -fsS -X POST "http://127.0.0.1:8000/api/v1/demo/rehearsal?lang=en"
```

### 关键环境变量与端口清单

| 变量 / 端口 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `TALKALIVE_PORT` / `8000` | `8000` | TalkAlive Runtime HTTP / WebSocket / 静态前端入口端口 |
| `LIVETALKING_PORT` / `8010` | `8010` | GPU LiveTalking Worker 信令（`/offer`）与 PCM v1 WebSocket 端口（建议仅内网开放） |
| `TALKALIVE_CONFIG` | `config/talkalive.example.yaml` | 指定自定义 YAML 配置文件路径（建议复制为 `config/talkalive.local.yaml`） |
| `LIPSYNC_BACKEND` | `mock` | 可选：`mock`、`musetalk-1.5`、`wav2lip-256`、`wav2lip-384`、`quicktalk` |
| `LIVETALKING_URL` | `http://127.0.0.1:8010` | Runtime 访问 GPU Worker 的地址（Docker 内为 `http://livetalking-worker:8010`） |
| `ASR_PROVIDER` / `ASR_ENABLED` | `off` / `false` | `off`、`openai_whisper`、`sensevoice_local` |
| `TTS_PROVIDER` / `TTS_ENABLED` | `edge_tts` / `true` | `edge_tts`、`openai_tts`、`off` |
| `EDGE_TTS_VOICE` | `zh-CN-XiaoxiaoNeural` | 默认中文主语音；英文可设 `en-US-AriaNeural` 或 `en-US-GuyNeural` |
| `OPENAI_BASE_URL` / `OPENAI_API_KEY` / `OPENAI_MODEL` | `https://api.openai.com/v1` / 空 / `gpt-4o-mini` | 统一注入 OpenAI 兼容 LLM、Whisper ASR 与 OpenAI TTS（`docker-compose.yml` 已不再默认透传 `OPENAI_BASE_URL`，以免同时覆盖三槽位） |
| `ENABLE_MUSETALK` / `ENABLE_QUICKTALK` | `1` / `0` | GPU Worker 引擎门禁；`quicktalk` 默认禁用，仅非商用研究时设 `1` |
| `PCM_ALLOWED_MODELS` | `wav2lip,musetalk,quicktalk` | 允许接入 PCM v1 音频流的 Worker 模型白名单 |
| `TALKALIVE_HOST` / `TALKALIVE_PORT` | `127.0.0.1` / `8000` | 监听地址与端口；非回环地址须配套 `TALKALIVE_ADMIN_TOKEN` |
| `TALKALIVE_ADMIN_TOKEN` | 空 | 非回环暴露 `/admin` 与热改接口时的单 Token 护栏 |
| `TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC` | `false` | 不推荐；仅内网隔离测试时允许无 Token 暴露非回环 |
| `TALKALIVE_DB_PATH` / `DATABASE_URL` | `data/talkalive.db` | SQLite 路径；`DATABASE_URL` 当前仅支持 `sqlite:///` |
| `TALKALIVE_COOKIE_SECURE` | `false` | HTTPS 反代下建议设为 `true` |
| `TALKALIVE_DEVICE_OFFLINE_S` | `90` | 设备心跳离线判定阈值（秒，最低 `15`） |
| `TALKALIVE_MAX_SESSIONS` | `16` | 单进程最大并发会话数（超限返回 `429` / WS `1013`） |
| `TALKALIVE_SESSION_IDLE_TTL_S` | `600` | 会话空闲自动回收秒数（最低 `30`） |
| `KNOWLEDGE_TIMEOUT_S` | `2.0` | 单轮知识库检索超时预算（秒） |
| `F5_TTS_ALLOW_PRIVATE_HOSTS` / `QWEN3_TTS_ALLOW_PRIVATE_HOSTS` | `false` | 本地/内网克隆端点须显式设 `true` 或配置 `allowed_hosts` |

---

## 5. 公网 WebRTC 与 HTTPS 部署注意事项

1. **HTTPS 与 WSS 强制要求**：现代浏览器在非 `localhost` 域名下调用麦克风或安全 WebRTC 必须走 HTTPS，同时反代需正确升级 WebSocket（`wss://`）到 `/ws/chat/{session_id}`。
   - Nginx 关键配置片段示例：
     ```nginx
     location /ws/ {
       proxy_pass http://127.0.0.1:8000;
       proxy_http_version 1.1;
       proxy_set_header Upgrade $http_upgrade;
       proxy_set_header Connection "upgrade";
       proxy_read_timeout 3600s;
     }
     ```
2. **STUN / TURN 与 UDP 防火墙**：
   - WebRTC 媒体流经由 UDP（ICE 候选）直接传输。若服务器位于 NAT / 云防火墙后，需放行所需 UDP 端口范围，并在 `config/talkalive.local.yaml` 的 `lipsync.livetalking.ice_servers` 中配置可靠的 STUN / TURN（如自建 `coturn`）服务器。
   - GPU Worker 侧亦可通过 `--stun` 参数指定 STUN 地址（默认 `stun:stun.freeswitch.org:3478`）。
3. **Worker 端口隔离**：`8010` 端口仅建议对 TalkAlive Runtime 所在内网或 Docker 内部网络可见，对外只暴露经反向代理与 TLS 保护的 `443 -> 8000` 入口。
4. **跨域限制（CORS）**：生产环境请将 `config/talkalive.local.yaml` 中的 `server.cors_origins` 从 `["*"]` 收敛为实际前端域名列表。
