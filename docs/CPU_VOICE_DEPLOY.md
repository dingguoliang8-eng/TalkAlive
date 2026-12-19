# TalkAlive CPU 一键部署与中英文语音闭环指南

> 零显卡即可在 CPU 环境跑通 **中英文 ASR（`sensevoice_local`）+ 中英文 TTS（`edge_tts`）+ 动态 LLM 配置 + 未配置 LLM 固定回答兜底**。

## 1. 纯静态在线体验（GitHub Pages）

打开 `docs/live-demo/index.html`（或部署后的 GitHub Pages）：
- 输入栏显式提供三种模式：**`文字` | `🎙 录音`（半双工） | `📞 连接`（全双工持续通话 + 开口打断）**。
- 识别通路默认走浏览器原生 **Web Speech API（`zh-CN` / `en-US`）**，播报走 **Web Speech Synthesis**（按文本自动选中文/英文音色）。
- 点击页面上方的 **「⚙ 配置 LLM」** 可随时填入 OpenAI / DeepSeek / OpenRouter / 本地 Ollama（API Key 仅存当前页面内存，绝不落盘）；未配置时自动走内置中英文固定剧本兜底。
- *说明：当前已完成前端状态机与打断逻辑 Mock 单测，尚未做真机麦克风实测；推荐 Chrome / Edge 桌面端体验。*

## 2. CPU 服务端一键启动（Docker）

```bash
# 仅启动 TalkAlive CPU Runtime（默认 edge_tts，LLM 未配 Key 时可走 /api/v1/chat/fallback 固定回答）
docker compose --profile mock up

# 启用本地 SenseVoice CPU ASR（需先按下方另起 SenseVoice HTTP 服务）
ASR_PROVIDER=sensevoice_local \
SENSEVOICE_URL=http://host.docker.internal:50000/api/v1/asr \
SENSEVOICE_LANG=auto \
TTS_PROVIDER=edge_tts \
docker compose --profile mock up
```

## 3. CPU 服务端一键启动（Python 本地）

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .

# 默认中文音色，遇到英文文本时 /api/v1/tts/preview 会自动切到 en-US-AriaNeural
export LIPSYNC_BACKEND=mock
export TTS_PROVIDER=edge_tts
export EDGE_TTS_VOICE=zh-CN-XiaoxiaoNeural

# 可选：接入本地 SenseVoice HTTP 服务（中英文 auto）
export ASR_PROVIDER=sensevoice_local
export SENSEVOICE_URL=http://127.0.0.1:50000/api/v1/asr
export SENSEVOICE_LANG=auto

uvicorn runtime.server:app --host 0.0.0.0 --port 8000
```

## 4. 关键 API 与 LLM 动态配置

| 接口 | 用途 |
|---|---|
| `POST /api/v1/asr/transcribe` | 上传音频（WAV/PCM），调用 `sensevoice_local` 返回中英文转写文本 |
| `POST /api/v1/tts/preview` | 调用 `edge_tts` 返回 MP3（未指定 `voice` 时按中英文自动选声） |
| `POST /api/v1/config` | 运行时动态更新 `base_url` / `api_key` / `model` / `tts_provider` |
| `POST /api/v1/chat/fallback` | 未配置 LLM Key 时返回带 `[emo:*]` 标签的中英文固定剧本问答 |

在静态 Demo 页的 `⚙ 设置` 中填入上述服务地址（如 `http://127.0.0.1:8000`），「🎙 录音」与 TTS 即自动切到 `sensevoice_local + edge_tts`。

## 5. 实现口径说明

- **「🎙 录音」（半双工）**：`idle → recording → transcribing → speaking → idle`，播报/转写期间阻断自听回声。
- **「📞 连接」（全双工持续通话）**：纯静态页基于浏览器 `SpeechRecognition(continuous=true)` + 回声冷却窗 + 开口立即触发打断（barge-in）；建议佩戴耳机以减少外放回声。
- **未验证项**：真机麦克风拾音质量、不同浏览器连续识别断流行为及本地 SenseVoice 服务实网容器联调待实测。
