# TalkAlive M1 Progress Tracker

> Updated: 2026-11-27  
> Current Stage: **M1-Stage 2 Completed** (`backends/livetalking/` 4-Patch Merge + `skills/avatar-pack/` Pluggable Toolchain + Full Automated Verification)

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

## 3. M1-Stage 2 Progress

### 3.1 Block 1: `backends/livetalking/` (Completed & Verified)
- Ported clean minimal LiveTalking GPU worker under `backends/livetalking/` (derived from `lipku/LiveTalking` commit `c726943`, Apache-2.0 headers preserved with modification notices; zero `control-plane/`, admin UI, business assets, or SyncNet code/deps).
- Merged all 4 incremental patches + WebRTC reaper:
  1. PCM v1 WebSocket ingest (`/api/pcm_stream`: 20ms/320 samples, `>I` seq header, 32,000-sample backpressure window, `pcm.ready`/`pcm.begin`/`pcm.end`/`pcm.cancel`/`pcm.progress`/`pcm.drained`, supporting `wav2lip`/`musetalk`/`quicktalk`).
  2. Frame-anchor seamless `/set_avatar` (`immediate: bool`, resting poses frame-0 start, active-to-active N-1 atomic commit).
  3. MuseTalk 1.5 G05 (`PIL` RGB loading, `INTER_LANCZOS4` + USM `sigma=0.8, amount=0.15`, SyncNet completely removed).
  4. QuickTalk experimental opt-in (`ENABLE_QUICKTALK=1`, disabled by default with non-commercial/research compliance notices, `quicktalk_bundle.pt` auto-detection, pure PyTorch GPU affine warp + ROI blend).
  5. WebRTC lifecycle reaper (20s unconnected reaper + 75s offer prep timeout).
- Aligned `runtime/providers/lipsync/livetalking.py` 100% with `backends/livetalking/server/` wire protocol (turn-scoped `pcm.begin`/`pcm.end`/`pcm.cancel`, 0-based per-turn `>I` sequence numbering, string `sessionid`).
- Updated `NOTICE`, `docker-compose.yml` (`gpu` profile wired to `backends/livetalking`), and added `backends/livetalking/Dockerfile` & `requirements.txt`.
- Verified with `tests/test_livetalking_backend.py` + `tests/test_providers.py` (**12/12 PASS**).

### 3.2 Block 2: `skills/avatar-pack/` (Completed & Verified)
- Ported and fully desensitized the 9-state seamless avatar pack toolchain under `skills/avatar-pack/` (zero private tool names, private profiles, IPs, old avatar IDs, or hardcoded `/Users/` & `/opt/` paths).
- Abstracted `VideoGenProvider` Protocol (`generate_image`, `generate_video`, `doctor`) with:
  - Default built-in `local_import` provider (zero external paid dependencies; accepts 9 local videos or 8 action videos + anchor image).
  - Standard community `http_template` provider adapter + YAML example (`examples/project.http_template.yaml`) for integrating external I2I/I2V APIs.
- Implemented all required CLI subcommands (`precheck`, `images`, `videos`, `build`, `rebuild`, `verify`, `export-adapter`, `verify-adapter`, `bake --engine {musetalk|quicktalk|wav2lip}`, `doctor`) and standalone `skills/avatar-pack/pyproject.toml` + `SKILL.md`.
- Enforced strict pre-bake hard gates (`validate_bake_gates`): unconditionally requires `qa/qa_report.json == PASS`, `qa/adapter_report.json == PASS`, engine/fragment routing consistency, live SHA-256 integrity across all master clips, 25fps clips, and `avatar_emotions.fragment.json`, plus `ENABLE_QUICKTALK=1` opt-in for QuickTalk.
- Verified with `tests/test_avatar_pack.py` (real ffmpeg 1080x1920 `local_import` -> `build` -> `verify-adapter` -> `rebuild` -> `bake` pass & tamper/missing-report rejection gates, temporary `/tmp` assets cleaned up immediately after run).

### 3.3 M1-Stage 2 Verification Summary

| Check | Command | Result |
| :--- | :--- | :--- |
| Full Python test suite (Stage 1 + Stage 2) | `.venv/bin/pytest -v` | **36 passed**, exit code `0` |
| Browser EmotionController unit tests | `node --test tests/test_emotion_controller.mjs` | **2 passed**, exit code `0` |
| Whole-repo desensitization regex scan | Scan all tracked/working text files (brands, private tools, IPs, emails, keys, old avatars, `/Users/` & `/opt/` paths) | **0 hits** |
| Git & Reference Repo Hygiene | `git remote -v` (empty), reference repos `git status` (clean), `/tmp` temp files (0 leftovers) | **PASS** |

---

## 4. Next Step: M2 Integration & Independent QA
1. Receive approved copyright-free 9-state demo avatar assets and integrate mock preview metadata under `assets/demo-avatar/`.
2. Independent QA & GPU 4-engine hardware verification (`musetalk-1.5`, `quicktalk`, `wav2lip-256`, `wav2lip-384`) on CUDA GPU environment.
3. Release gate approval before creating/pushing any remote repository.
