[简体中文](usage.md) | English

# TalkAlive Usage Guide

This guide covers **configuring all 6 pluggable module slots (including Chinese primary voice and English voice switching)**, **Scheme A `[emo:*]` emotion choreography & policy tuning**, **building and replacing your own digital human avatar pack with `skills/avatar-pack`**, and **troubleshooting**.

---

## 1. Configuring the 6 Pluggable Module Slots

Copy the example YAML to a local file before editing (override via `TALKALIVE_CONFIG`):

```bash
cp config/talkalive.example.yaml config/talkalive.local.yaml
TALKALIVE_CONFIG=config/talkalive.local.yaml ./scripts/quickstart.sh
```

### 1.1 ASR (Speech-to-Text, disabled by default)

- `off`: Text-only chat (default).
- `openai_whisper`: OpenAI-compatible `/audio/transcriptions` endpoint. Default `language: "zh"` (set `"en"` for English speech).
- `sensevoice_local`: Local SenseVoice HTTP service (default `http://127.0.0.1:50000/api/v1/asr`).
- Zero-weight native streaming WS protocols (configurable under `/admin#models/asr`, multi-field secrets stay in RAM only):
  - `doubao_stream_asr`: Volcengine Doubao streaming ASR (1.0 / `seed-asr` 2.0, WSS binary frame + gzip JSON).
  - `dashscope_paraformer_ws`: Aliyun DashScope Paraformer real-time ASR (WSS duplex JSON).
  - `funasr_server`: Self-hosted FunASR WebSocket server (`verify_ssl=True` by default).

```yaml
asr:
  enabled: true
  provider: "openai_whisper"   # off | openai_whisper | sensevoice_local
  openai_whisper:
    base_url: "${OPENAI_BASE_URL:-https://api.openai.com/v1}"
    api_key: "${OPENAI_API_KEY:-}"
    model: "whisper-1"
    language: "en"             # default is "zh"
```

### 1.2 LLM (OpenAI-Compatible Singleton Pool / Native Protocols)

Works with any OpenAI Chat Completions endpoint (OpenAI, DeepSeek, Qwen, Ollama, vLLM), plus built-in native `anthropic_messages` and `dify` (`chat-messages` / `workflows/run` / `completion-messages`), all supporting true mid-stream barge-in (`interrupt`). Preset chips in `/admin#models/llm` fill `base_url`, `model`, `api_key_env`, and `thinking_dialect` automatically:

```yaml
llm:
  provider: "openai_compat"           # openai_compat | anthropic_messages | dify
  openai_compat:
    base_url: "${OPENAI_BASE_URL:-https://api.openai.com/v1}"
    api_key: "${OPENAI_API_KEY:-}"
    model: "${OPENAI_MODEL:-gpt-4o-mini}"
    temperature: 0.7
    timeout_s: 30.0
    max_tokens: 1024                  # 0 omits max_tokens from request body
    thinking_mode: "off"              # off | on | auto (use auto for forced-thinking models returning 400)
    thinking_dialect: "auto"          # auto | passthrough | enable_thinking | thinking_object | chat_template_kwargs | openai_effort | openrouter_reasoning
    thinking_effort: "default"        # default | low | medium | high (used when thinking_mode=on)
    system_prompt: >
      你是 TalkAlive 实时数字人助手，回答简洁自然、富有口语感。
      默认使用中文回复；当用户使用英文提问时，请自然地用英文回复。
      遇到时间或日期查询时，必须先调用 get_current_time 工具，禁止凭空猜测日期。
```

- Defaults to `thinking_mode: "off"` for responsive live turns; streaming `<think>...</think>` and `reasoning_content` are stripped before TTS.
- Set `thinking_mode: "auto"` for forced-thinking models that reject explicit disable flags with HTTP 400.

### 1.3 TTS (Chinese Primary Default + English Voice Examples)

- **Default Chinese Primary Voice**: Zero-key `edge_tts` defaults to **`zh-CN-XiaoxiaoNeural`** (alternative Chinese male voice: `zh-CN-YunxiNeural`). When calling `POST /api/v1/tts/preview` without an explicit `voice` override, `select_edge_voice()` automatically matches the text script: pure English text with a `zh-*` default voice switches to `en-US-AriaNeural`, and Chinese text with an `en-*` default switches back to `zh-CN-XiaoxiaoNeural`.
- **Switch to English Voices**:
  - One-line environment override (recommended):
    ```bash
    # English female voice (Aria)
    EDGE_TTS_VOICE=en-US-AriaNeural ./scripts/quickstart.sh
    # English male voice (Guy)
    EDGE_TTS_VOICE=en-US-GuyNeural ./scripts/quickstart.sh
    ```
  - Or edit `tts.edge_tts.voice` in `config/talkalive.local.yaml`.
- **Offline CPU-Only TTS (`kokoro_local`)**: Backed by the optional `sherpa-onnx` extra (not installed by default; install via `pip install -e ".[kokoro]"` or `pip install sherpa-onnx`). Download and extract `kokoro-int8-multi-lang-v1_1.tar.bz2` from [`k2-fsa/sherpa-onnx` (`tts-models`)](https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models) to the default directory `weights/kokoro-onnx/kokoro-int8-multi-lang-v1_1` (verify via `python scripts/download_weights.py --engine kokoro-local --check`) for 0-VRAM offline Chinese/English synthesis.
- **Commercial / Bilingual Single-Voice Option**: Switch `tts.provider` to `openai_tts` (`alloy`, `nova`, `shimmer` speak both Chinese and English fluently, with SiliconFlow and Volcengine Edge Gateway presets), use zero-weight cloning plugins `f5_tts` / `qwen3_tts` (`allow_private_hosts: false` by default), or set `off` for silent subtitles.
- **Zero-weight native streaming TTS protocols** (multi-field secrets stay in RAM only, never written to SQLite):
  - `doubao_stream_tts`: Volcengine Doubao bidirectional streaming TTS (1.0 / `seed-tts-2.0`, WSS binary frame + JSON).
  - `dashscope_cosyvoice_ws`: Aliyun DashScope CosyVoice duplex WS TTS.
  - `minimax_http_tts`: MiniMax streaming TTS v2 (`t2a_v2`, HTTP SSE + hex PCM).

### 1.4 LipSync (Real-Time Rendering)

- `mock`: Zero-GPU 25fps live visualizer (automatically plays local 9-state MP4 loops if referenced in `assets/demo-avatar/manifest.json`).
- `musetalk-1.5` / `wav2lip-256` / `wav2lip-384` / `quicktalk`: Negotiates WebRTC SDP with the GPU LiveTalking worker via `runtime/providers/lipsync/livetalking.py` and streams 16 kHz PCM v1 audio.

### 1.5 Knowledge (Local Retrieval / RAGFlow, Mutually Exclusive)

- `local_docs` (default): No external vector DB required. Drop `.md`, `.txt`, or `.json` files under `examples/knowledge/` (or set `knowledge.local_docs.docs_dir`), and the runtime injects top-K BM25 snippets as transient user reference context (keeping `messages[0]` prefix cache intact and never persisting RAG snippets in history).
- `ragflow`: Connects to an external RAGFlow server (mutually exclusive with `local_docs`), bounded per turn by `knowledge.timeout_s` (default `2.0s`, ENV: `KNOWLEDGE_TIMEOUT_S`).

### 1.6 Tools (Function Calling & Hot Reload)

Ships with **5 built-in tools** (`tools:default`): **`get_current_time`** (`Asia/Shanghai`), **`web_search`** (`provider: auto` with keyless Google News / Bing RSS / DuckDuckGo fallback plus optional Tavily / Metaso / Bocha / SearXNG), **`get_weather`** (keyless Open-Meteo default or optional QWeather), and **`get_news`** (SSRF-guarded RSS) are enabled by default; **`http_webhook`** is disabled by default (empty `allowed_hosts` denies all requests to prevent SSRF). Updating tool switches or parameters in `/admin#models/tools` calls `state.registries.invalidate_tools()` and rebuilds `state.tools` **immediately without restarting**.

---

## 2. Scheme A `[emo:*]` Emotion Choreography & Policy Tuning

### 2.1 5 Core Emotions + Optional `thinking` + 9-State Variants

Configured in `config/emotions.default.json` and strictly validated by `runtime/emotions.py`:

| Tag `[emo:*]` | Mapped 9-State Variants | Role & Motion Behavior |
| :--- | :--- | :--- |
| `neutral` | `demo_idle` | Natural breathing idle or calm response (`loop_idle`) |
| `welcome` | `demo_welcome` | Greeting / farewell (`is_heavy: true`) |
| `explain` | `demo_explain_base` (w=6), `demo_explain_left` (w=3), `demo_explain_right` (w=3), `demo_explain` (w=1, heavy) | Primary speaking posture; rotates across 4 variants + `nod` during long utterances |
| `nod` | `demo_nod` | Short acknowledgment (≤ 12 chars falls back to `nod` automatically) |
| `happy` | `demo_happy` | Warm smile, gratitude, encouragement (`is_heavy: true`) |
| `thinking` | `demo_thinking` | **Optional slot**: `thinking_trigger_ms=0` by default; activates only on explicit semantic cue or when you opt into a slow-tool threshold |

### 2.2 Tuning `policy` Parameters

| Parameter | Default | Guidance |
| :--- | :--- | :--- |
| `thinking_trigger_ms` | `0` | `0` disables automatic tool-latency `thinking` cue; set e.g. `450` to trigger `thinking` on slow tools |
| `tail_lead_ms` | `600` | Lead time before end of speech to schedule return to `idle` (ms) |
| `tail_return_delay_ms` | `350` | Grace delay after speech completes before snapping back to `idle` (ms) |
| `long_speech_beat_ms` | `1400` | Beat interval for rotating speaking variants during long explanations |
| `short_text_max_chars` | `12` | Short responses at or below this length degrade to `short_text_emo` (`nod`) |
| `min_hold_ms` / `min_switch_interval_ms` | `1000` / `1000` | Debounce intervals preventing erratic state flapping |
| `same_emo_cooldown_ms` | `8000` | Cooldown before repeating the same emotion cue |
| `forbid_consecutive_heavy` | `true` | Prevents back-to-back heavy gestures (`welcome`, `happy`, emphatic `demo_explain`) |

All `[emo:*]` tags and emojis are stripped by `EmotionPrefixParser` and `EmotionTextFilter` (with a 128-character pending-buffer cap) so they **never leak into subtitles or TTS speech**.

---

## 3. Building & Replacing Your Own Avatar Pack with `skills/avatar-pack`

> **For the complete step-by-step guide (AI Agent one-shot prompt template, source photo checklist, zero-GPU Web Mock preview swap, and FAQ)**, see [**`docs/avatar-pack-guide_en.md`**](avatar-pack-guide_en.md) ([简体中文](avatar-pack-guide.md)).

TalkAlive bundles the model-agnostic 9-state toolchain and AI Skill under `skills/avatar-pack`, featuring **`precheck` framing validation**, **real dynamic `idle` by default** (falling back to `synth_idle_fallback` only with explicit warnings), **explicit BT.709 color-matrix encoding (`CRF=8`)**, **10-frame cosine `seamlock`**, and **12-segment lossless splice + visual-Agent review**.

### Step 1: Install CLI & Precheck Your Source Photo

```bash
pip install -e ./skills/avatar-pack
avatar-pack doctor
avatar-pack precheck ./my_photo.png --mode photo
```

Use a **9:16 vertical half-body/chest-up photo** (`>= 720×1280`, `1080×1920` with face width `>= 384px` recommended, direct gaze, closed lips with no teeth, bare wrists — never distant full-body tiny-face shots).

### Step 2: Generate Multi-State Clips (Must Include Real Dynamic `idle`)

- **Recommended Route A: `Google Flow / Gemini` (`google_gflow` / `google_gemini`)** — Used for the built-in showroom hosts, livestream host, and stylized 3D sample packs. Generate a 9:16 anchor (`nano3` / `gemini-nano-banana-3`), then generate start/end same-image locked `4s / 9:16` silent clips (including real dynamic `idle`) with `omni-1.2-flash` via the `google_gflow` / `google_gemini` presets or `local_import`.
- **Recommended Route B: `Aliyun DashScope Wan2.7 Suite` (`aliyun_dashscope`)** — Direct API integration (`DASHSCOPE_API_KEY`) pairing `wan2.7-image-pro` (2K async Plan B 2-Ref role isolation) with `wan2.7-i2v` (`4s / 1080P` start/end-locked async API, built-in `[3:-1]` edge brightness trim, awake-eyes lock, and closed-lip prompt templates); verified on built-in showroom and livestream sample packs.
- **Open Model-Agnostic Extension: Plug In Any Open-Source or Commercial Model** — Connect any open-source or commercial video model for benchmarking via `local_import`, `examples/project.http_template.yaml`, or a custom `VideoGenProvider` (full model matrix in [`skills/avatar-pack/SKILL.md`](../skills/avatar-pack/SKILL.md)).

### Step 3: Build Master Pack, Check Dual QA Gates & Visual Review

```bash
avatar-pack build --spec ./my_avatar.yaml --engine musetalk
```

Verify outputs under `./dist/<character_id>_v1/`:
- `manifest.json`: confirm **`idle_source == "raw_dynamic"`** with no `synth_idle_fallback` warning, plus SHA-256 digests.
- `qa/qa_report.json` and `qa/adapter_report.json`: both must report **`PASS`**.
- `qa/splice_verify.mp4`: inspect visually or with a multimodal Visual Agent; to fix only flagged states while keeping `common_anchor.png` frozen:
  ```bash
  avatar-pack rebuild --spec ./my_avatar.yaml --only-states happy,nod --engine musetalk
  avatar-pack verify-adapter --pack-dir ./dist/my_avatar_v1 --avatar-id my_avatar --engine musetalk
  ```

### Step 4: Preview in Mock Mode or Bake for NVIDIA GPU

- **Zero-GPU Web Mock preview**: Copy the 9 `25fps` clips from `adapters/livetalking/clips_25fps/` into `assets/demo-avatar/` (and align `manifest.json` if needed) to preview immediately via `quickstart`.
- **NVIDIA GPU production bake**:
  ```bash
  avatar-pack bake \
    --pack-dir ./dist/my_avatar_v1 \
    --avatar-id my_avatar \
    --engine musetalk \
    --worker-root ./backends/livetalking \
    --models-dir ./weights \
    --output-dir ./data/avatars
  ```
  Merge `adapters/livetalking/avatar_emotions.fragment.json` into `config/emotions.default.json` (or point `emotions.profile_path` and `emotions.profile_name` in `config/talkalive.local.yaml` to it) and restart. See [docs/avatar-pack-guide_en.md](avatar-pack-guide_en.md) for the full walkthrough and FAQ.

---

## 4. Troubleshooting

| Symptom | Likely Cause | Resolution |
| :--- | :--- | :--- |
| **Subtitles work, no audio** | Offline environment cannot reach Edge-TTS, or `ffmpeg` is missing for PCM decode | Runtime gracefully degrades to text-only subtitles; verify internet access, install `ffmpeg`, or switch `TTS_PROVIDER` to `openai_tts` / `off` |
| **GPU backend falls back to `mock`** | LiveTalking worker is not running, port `8010` unreachable, or `/offer` failed | Check `LIVETALKING_URL` reachability and worker logs; frontend falls back to `mock` cleanly without crashing |
| **`NO_LLM_KEY` error when chatting** | `OPENAI_API_KEY` not configured (and not pointing to local Ollama) | Open **LLM Settings** in the top-right bar to enter credentials, or click **Local Rehearsal** |
| **Slow stop after pressing `⏹ Interrupt`** | Reverse proxy buffering WebSocket frames | Disable proxy buffering on `/ws/`; TalkAlive cancels the live LLM HTTP stream immediately and sends `immediate=true` to snap back to `idle` |
| **`quicktalk` refused at bake/start** | Non-commercial research opt-in gate not set | Only for non-commercial research: set `ENABLE_QUICKTALK=1` and run `python scripts/download_weights.py --engine quicktalk --target-dir ./weights --check` |
| **Want English rehearsal demo** | UI defaults to Chinese (`zh`) | Click **`EN`** in the top-right switcher and press **Rehearsal**, or call `POST /api/v1/demo/rehearsal?lang=en` |
