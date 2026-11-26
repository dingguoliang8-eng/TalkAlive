# TalkAlive M1 Progress Tracker

> Updated: 2026-11-26  
> Current Stage: **M1-Stage 1 Completed** (Clean Repo + Core Modular Runtime + 60s Zero-GPU Web Demo + Automated Tests)

---

## 1. Completed in M1-Stage 1

### 1.1 Clean Repository & Compliance Foundation
- Initialized fresh Git repository on branch `main` (local only; no remote created, no push).
- Added standard compliance and project root files:
  - `LICENSE` (Apache-2.0 full text)
  - `NOTICE` (upstream `lipku/LiveTalking` Apache-2.0 attribution & planned 4-patch list)
  - `THIRD_PARTY_LICENSES.md` (MuseTalk 1.5 / QuickTalk / Wav2Lip-256 / Wav2Lip-384 licensing & non-commercial redlines)
  - `.gitignore` (explicitly blocks `.venv`, `.env`, caches, weights `*.pth/*.pt/*.onnx/*.safetensors`, and media binaries)
  - `pyproject.toml`, `docker-compose.yml` (`mock` and `gpu` profiles), `README.md`
  - `config/talkalive.example.yaml`, `config/emotions.default.json` (standard 9-state `EmotionProfile`)
  - `examples/knowledge/talkalive_faq.md`, `assets/demo-avatar/manifest.json`

### 1.2 Core Modular Runtime (`runtime/`)
- `runtime/contracts.py`: `PCMFormat(16000, 1, 2)`, whole-sample validated `AudioChunk`, `Transcript`, `KnowledgeHit`, `ToolSchema`, `ToolCall`, `ToolResult`, `LLMEvent`, `AgentRequest`, `AgentEvent`.
- `runtime/registry.py`: Explicit allowlist `Registry[T]` and `RuntimeRegistries` enforcing per-turn `create()` for ASR/TTS and singleton caching for LLM/Knowledge/Tools.
- `runtime/emotions.py` & `runtime/prompts/emotion.tmpl`: Strict Pydantic `EmotionProfile` loader, `EmotionTextFilter` (128-char malformed-tag buffer cap, `[emo:*]`/`(emo:*)` and Unicode Emoji stripping), and `EmotionPrefixParser`.
- `runtime/providers/` (all 6 pluggable slots):
  1. **ASR**: `openai_whisper`, `sensevoice_local`, `off`
  2. **LLM**: `openai_compat` (SSE streaming + streamed tool_call assembly for OpenAI/DeepSeek/Qwen/Ollama/vLLM)
  3. **TTS**: `edge_tts` (zero-key default), `openai_tts`, `off`, plus `f5_tts` & `qwen3_tts` registered with `implemented=False`
  4. **LipSync**: `mock` (CPU 9-state session) + `livetalking` (unified WebRTC `/offer` + PCM v1 WS `>I` packet + `/set_avatar` + `/interrupt_talk` client adapter)
  5. **Knowledge**: `local_docs` (BM25 + CJK bigram retriever over local Markdown/JSON) + `off`
  6. **Tools**: `get_current_time` + `http_webhook` (with host allowlist) + `off`
- `runtime/pipeline.py`: Turn state machine with knowledge injection, `[emo:*]` streaming, tool-call latency watchdog (`thinking_trigger_ms=450` emitting `avatar.emotion(emo="thinking", source="tool")`), keyword/default fallback, and immediate barge-in (`cancel` + `set_avatar(idle, immediate=True)`).
- `runtime/server.py`: FastAPI HTTP + WebSocket (`/ws/chat/{session_id}`) gateway hosting `web/` and `assets/`.

### 1.3 Zero-Build Web Frontend & Scripts
- `web/index.html`, `web/emotion-controller.js`, `web/webrtc-client.js`: Native ES Module + Tailwind single-page UI featuring 9-state live visualizer canvas, no-LLM-key banner + zero-key local rehearsal button, direct 9-state debug chips, N-1 frame anchor scheduling, consecutive heavy-action guard, remaining-speech tail guard, and instant `[⏹ 打断]` return to `idle`.
- `scripts/quickstart.sh`: One-command 60-second GPU-free launcher.
- `scripts/download_weights.py`: On-demand downloader for 4 GPU engines with mandatory upstream license disclosures & confirmation gates.

---

## 2. Verification & Test Results

| Check | Command | Result |
| :--- | :--- | :--- |
| Python unit & HTTP/WS smoke tests | `.venv/bin/pytest -v` | **29 passed**, exit code `0` |
| Browser EmotionController unit tests | `node --test tests/test_emotion_controller.mjs` | **2 passed**, exit code `0` |
| Live uvicorn cold-start smoke check | `uvicorn runtime.server:app` + `curl` (`/health`, `/status`, `/`, `/emotion-controller.js`, `/webrtc-client.js`, `/demo/rehearsal`) | **All HTTP 200**, 9 states & rehearsal verified |
| Desensitization regex scan | Scan all tracked files for private brands, IPs, emails, keys, old avatar IDs, and local absolute paths | **0 hits** |

---

## 3. Next Step: M1-Stage 2 Checklist

1. **`backends/livetalking/`**: Port clean minimal LiveTalking worker (Apache-2.0 headers preserved, zero admin panel or business traces) and merge all 4 incremental patches:
   - PCM v1 WebSocket ingest (`/api/pcm_stream`)
   - Frame-anchor seamless `/set_avatar` (`immediate` flag + N-1 transition)
   - MuseTalk 1.5 G05 patch (PIL RGB + LANCZOS4/USM + PCM v1, SyncNet removed)
   - QuickTalk opt-in patch (`ENABLE_QUICKTALK=1`)
2. **`skills/avatar-pack/`**: Port desensitized 9-state seamless avatar pack toolchain with pluggable `VideoGenProvider` (default `local_import` + generic HTTP/CLI template) and strict `qa_report` + `adapter_report` + `sha256` gates.
3. **End-to-End Integration**: Verify `runtime` <-> `backends/livetalking` WebRTC + PCM v1 live alignment and `skills/avatar-pack` `local_import` `build` -> `verify-adapter` full PASS.
