# WebRTC TURN / STUN 穿透与 AutoDL 联网配置指南

> **重要声明**：TalkAlive 官方**不运营、也不内置任何免费公共 TURN 中继服务器**。所有 TURN 中继均由部署方使用自有云服务（推荐 Cloudflare Calls TURN）或自建 `coturn` 提供，避免带宽滥用与隐私中转风险。

---

## 1. 什么时候必须配置 TURN？

- **本机运行 / 局域网直连**：无需 TURN，默认内置国内外多组 STUN（`stun.miwifi.com:3478`、`stun.qq.com:3478`、`stun.l.google.com:19302`）即可打通。
- **AutoDL / 云 GPU 容器 / 企业对称 NAT / 防火墙禁用 UDP**：浏览器与 GPU Worker 无法直接 UDP 打洞，会出现 WebRTC 连接超时黑屏（前台 3 秒诊断将提示 `NAT_NEEDS_TURN`）。此时**必须同时向 Runtime（浏览器端）和 LiveTalking Worker 注入对称的 TURN 配置**。

---

## 2. 方案 A（推荐）：Cloudflare Calls TURN 临时凭证

Cloudflare Calls TURN 提供免费月度流量额度与全球 TCP/TLS 443 穿透，并且每次生成的凭证自带 TTL 过期时间，比静态密码更安全。

### 2.1 在 Cloudflare 控制台创建 TURN Key
1. 登录 Cloudflare Dashboard → **Calls** → **TURN**，创建 TURN Key，获取 `TURN_TOKEN_ID` 与 `API_TOKEN`。
2. 在启动 TalkAlive 前调用官方 API 申请临时凭证（例如 24 小时有效，`ttl=86400`）：

```bash
export CF_TURN_TOKEN_ID="<your-turn-token-id>"
export CF_TURN_API_TOKEN="<your-turn-api-token>"

ICE_JSON=$(curl -fsSL \
  -X POST "https://rtc.live.cloudflare.com/v1/turn/keys/${CF_TURN_TOKEN_ID}/credentials/generate-ice-servers" \
  -H "Authorization: Bearer ${CF_TURN_API_TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"ttl": 86400}' | python3 -c 'import json,sys; d=json.load(sys.stdin); s=d.get("iceServers", d); print(json.dumps(s if isinstance(s, list) else [s]))')

# Runtime 与 GPU Worker 对称注入同一份 ICE_SERVERS_JSON
export TALKALIVE_ICE_SERVERS_JSON="${ICE_JSON}"
export ICE_SERVERS_JSON="${ICE_JSON}"
```

> **提示**：企业防火墙或云容器禁 UDP 时，优先确保 `iceServers` 中包含 `turns:turn.cloudflare.com:5349?transport=tcp` 或 `turn:...:443?transport=tcp`。

### 2.2 也可改用扁平环境变量（Runtime + Worker 对称）

```bash
export TALKALIVE_TURN_URLS="turn:turn.example.com:3478?transport=udp,turns:turn.example.com:443?transport=tcp"
export TALKALIVE_TURN_USERNAME="<username>"
export TALKALIVE_TURN_CREDENTIAL="<credential>"

# GPU Worker 端（直接复用同组变量，或显式设置 TURN_*）
export TURN_URLS="${TALKALIVE_TURN_URLS}"
export TURN_USERNAME="${TALKALIVE_TURN_USERNAME}"
export TURN_CREDENTIAL="${TALKALIVE_TURN_CREDENTIAL}"
```

---

## 3. 方案 B：使用 `docker compose --profile turn` 自建安全加固 `coturn`

仓库内置的 `coturn` 服务位于独立 `turn` profile（不会随 `mock`/`gpu` 默认启动），强制要求设置 `TURN_CREDENTIAL`（校验在 coturn 容器内启动脚本完成，因此不设该变量时 `docker compose --profile mock|gpu config/up` 不受影响），并内置 `--no-cli`、`--no-multicast-peers` 与全套 `--denied-peer-ip`（封禁 `127.0.0.0/8`、`10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`、`169.254.0.0/16`、`100.64.0.0/10`、`::1`、`::ffff:0:0/96`、`fc00::/7`）防止成为内网 SSRF 跳板。

```bash
# 1. 生成强随机密码（未设置 TURN_CREDENTIAL 时 coturn 会拒绝启动）
export TURN_REALM="turn.your-domain.com"
export TURN_USERNAME="talkalive"
export TURN_CREDENTIAL="$(openssl rand -hex 24)"

# 2. 仅拉起可选 coturn 服务（需在云安全组放行 3478/udp+tcp、5349/tcp、49160-49200/udp）
docker compose --profile turn up -d

# 3. 注入到 Runtime 与 GPU Worker
export TALKALIVE_TURN_URLS="turn:${TURN_REALM}:3478?transport=udp,turn:${TURN_REALM}:3478?transport=tcp"
export TALKALIVE_TURN_USERNAME="${TURN_USERNAME}"
export TALKALIVE_TURN_CREDENTIAL="${TURN_CREDENTIAL}"
```

> 若云主机位于 NAT 后（如阿里云/腾讯云 ECS 只有弹性公网 IP 映射到内网网卡），请在 `coturn` 参数中补充 `--external-ip=<公网IP>/<内网IP>`。

---

## 4. AutoDL 6006 端口与 SSH 隧道穿透说明

AutoDL 容器默认仅对外映射少量 HTTP/TCP 端口（如 `6006`），**不开放任意公网 UDP 端口**，因此在 AutoDL 上使用 GPU 真口型（WebRTC）请注意：

1. **方式一：SSH 本地隧道 + Cloudflare TURN（最安全、零公网暴露管理台）**
   - 容器内 Runtime 监听 `127.0.0.1:8000`（或 `6006`），本地建立 SSH 隧道访问网页与信令：
     ```bash
     ssh -CNg -L 8000:127.0.0.1:8000 root@<autodl-host> -p <ssh-port>
     ```
   - 由于 SSH 仅转发 HTTP/WebSocket TCP 流量，WebRTC 媒体流仍需走 TURN（推荐方案 A 的 Cloudflare Calls TURN TCP/TLS 443），向 Runtime 与 LiveTalking Worker 同时注入 `TALKALIVE_ICE_SERVERS_JSON` / `ICE_SERVERS_JSON`。
2. **方式二：使用 AutoDL 自定义服务 `6006` 公网代理**
   - 必须设置强 `TALKALIVE_ADMIN_TOKEN`（禁止裸奔暴露 `0.0.0.0:6006`）：
     ```bash
     export TALKALIVE_HOST="0.0.0.0"
     export TALKALIVE_PORT="6006"
     export TALKALIVE_ADMIN_TOKEN="$(openssl rand -hex 24)"
     ```
   - 同样必须配置对称 TURN（如 Cloudflare Calls TURN TCP/TLS），否则通过 6006 代理打开页面后 HTTP/WS 正常、但 WebRTC 媒体流会因无公网 UDP 端口而黑屏。

---

## 5. 一键体检验证

配置完成后，运行 `talkalive doctor` 核验配置、安全守卫、Worker `/health` 与 STUN/TURN 连通性（输出全程自动脱敏，不泄露任何凭据）：

```bash
# 仅离线配置与安全检查（0 网络）
talkalive doctor --offline

# 完整联网体检（含 Worker 健康 + STUN/TURN 探测）
talkalive doctor --timeout 5
```
