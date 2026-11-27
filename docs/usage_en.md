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

### 1.2 LLM (OpenAI-Compatible Singleton Pool)

Works with any OpenAI Chat Completions endpoint (OpenAI, DeepSeek, Qwen, Ollama, vLLM) and supports true mid-stream barge-in (`interrupt`):

```yaml
llm:
  provider: "openai_compat"
  openai_compat:
    base_url: "${OPENAI_BASE_URL:-https://api.openai.com/v1}"
    api_key: "${OPENAI_API_KEY:-}"
    model: "${OPENAI_MODEL:-gpt-4o-mini}"
    temperature: 0.7
    timeout_s: 30.0
    system_prompt: >
      你是 TalkAlive 实时数字人助手，回答简洁自然、富有口语感。
      默认使用中文回复；当用户使用英文提问时，请自然地用英文回复。
```

### 1.3 TTS (Chinese Primary Default + English Voice Examples)

- **Default Chinese Primary Voice**: Zero-key `edge_tts` defaults to **`zh-CN-XiaoxiaoNeural`** (alternative Chinese male voice: `zh-CN-YunxiNeural`).
- **Switch to English Voices**:
  - One-line environment override (recommended):
    ```bash
    # English female voice (Aria)
    EDGE_TTS_VOICE=en-US-AriaNeural ./scripts/quickstart.sh
    # English male voice (Guy)
    EDGE_TTS_VOICE=en-US-GuyNeural ./scripts/quickstart.sh
    ```
  - Or edit `tts.edge_tts.voice` in `config/talkalive.local.yaml`.
- **Commercial / Bilingual Single-Voice Option**: Switch `tts.provider` to `openai_tts` (`alloy`, `nova`, `shimmer` speak both Chinese and English fluently), or set `off` for silent subtitles.

### 1.4 LipSync (Real-Time Rendering)

- `mock`: Zero-GPU 25fps live visualizer (automatically plays local 9-state MP4 loops if referenced in `assets/demo-avatar/manifest.json`).
- `musetalk-1.5` / `wav2lip-256` / `wav2lip-384` / `quicktalk`: Negotiates WebRTC SDP with the GPU LiveTalking worker via `runtime/providers/lipsync/livetalking.py` and streams 16 kHz PCM v1 audio.

### 1.5 Knowledge (Lightweight Local Retrieval)

No external vector database required. Drop `.md`, `.txt`, or `.json` files under `examples/knowledge/` (or set `knowledge.local_docs.docs_dir`), and the runtime injects top-K BM25 snippets into the system prompt automatically.

### 1.6 Tools (Function Calling)

Ships with `get_current_time` (enabled by default) and `http_webhook` (disabled by default; requires an explicit `allowed_hosts` allowlist to prevent SSRF).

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

TalkAlive bundles the pluggable 9-state toolchain under `skills/avatar-pack` featuring **explicit BT.709 color-matrix encoding (`CRF=8`)**, **10-frame cosine `seamlock` with gentle endpoint color alignment**, and **real dynamic `idle` preference** (falling back to `synth_idle` only when omitted).

### Step 1: Install & Run Doctor

```bash
pip install -e ./skills/avatar-pack
avatar-pack doctor
```

### Step 2: Prepare Source Clips & Spec YAML

Place your 9 vertical 1080×1920 clips (recommended native face width ≥ 384px for sharp lip-sync) in a local directory (e.g. `./my_raw_clips/`):
- Required 8 action clips: `welcome.mp4`, `thinking.mp4`, `explain_base.mp4`, `explain_left.mp4`, `explain_right.mp4`, `explain.mp4`, `happy.mp4`, `nod.mp4`
- Strongly recommended 9th dynamic idle clip: `idle.mp4` (recorded in `manifest.json` as `source_kind: "raw_dynamic_idle"`)

Copy the template spec and set `character_id` and `import_dir`:

```bash
cp skills/avatar-pack/examples/project.local_import.yaml ./my_avatar.yaml
```

### Step 3: Build 24fps Master Pack, Run QA & Export 25fps Adapter

```bash
avatar-pack build --spec ./my_avatar.yaml --engine musetalk
```

Verify outputs under `./dist/my_avatar_v1/`:
- `manifest.json`: records `seam_lock_frames: 10`, `anchor.derivation_method`, `source_kind`, and SHA-256 digests.
- `qa/qa_report.json` and `qa/adapter_report.json`: both must report `PASS`.
- `adapters/livetalking/avatar_emotions.fragment.json`: ready-to-use Scheme A emotion profile fragment.

> To regenerate only selected states while strictly reusing the frozen `common_anchor.png`:
> ```bash
> avatar-pack rebuild --spec ./my_avatar.yaml --only-states happy,nod --engine musetalk
> ```

### Step 4: Bake for GPU Worker & Wire into Runtime

```bash
avatar-pack bake \
  --pack-dir ./dist/my_avatar_v1 \
  --avatar-id my_avatar \
  --engine musetalk \
  --worker-root ./backends/livetalking \
  --models-dir ./weights \
  --output-dir ./data/avatars
```

Merge `adapters/livetalking/avatar_emotions.fragment.json` into `config/emotions.default.json` (or point `emotions.profile_path` and `emotions.profile_name` in `config/talkalive.local.yaml` to it) and restart. See [skills/avatar-pack/SKILL.md](../skills/avatar-pack/SKILL.md) for framing rules and QA thresholds.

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
