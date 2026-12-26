# Hardware Benchmarks & Model Selection Guide

Real-world measurements collected on **Apple M5 (32 GB unified memory, macOS, PyTorch 2.16 MPS / MLX)** and **NVIDIA GeForce RTX 4090 (48 GB VRAM, Intel i9-14900K, Ubuntu, PyTorch 2.9.1 CUDA 12.8)** comparing lip-sync engines, TTS/ASR/LLM components, and single-GPU concurrency behavior.

> **TL;DR**:
> - On **Apple Silicon** (and 8–12 GB entry GPUs), keep **only `MuseTalk 1.5` on the GPU**. Pair it with a **cloud LLM** (e.g., DeepSeek `deepseek-flash`), **Edge-TTS** (default, zero-key, 0 GPU) or CPU **`kokoro_local`** (offline, 0 GPU), and CPU **`SenseVoice int8`** ASR.
> - On **RTX 4090 (24–48 GB)**, **all 4 models can run locally in parallel**: `MuseTalk 1.5` (`sd-vae fp16, bs=8`) still holds **`29.6 FPS`** (above the 25 FPS real-time line) even under **100% continuous 3-way GPU saturation** with a 27B LLM + 1.7B TTS.

---

## 1. Single-GPU Concurrency Matrix (Apple M5 · 32 GB)

| Stack | Models on M5 GPU | `MuseTalk` Infer / Final FPS | Audio Dropouts | Perceived Latency |
| --- | :---: | :---: | :---: | --- |
| `Ollama qwen3.5:4b` + `Fun-CosyVoice3-0.5B` + `MuseTalk 1.5` | **3** | `16.2–20.8` / `14.4–20.7` | 17 timeouts (at 30s) | Slow + stutter |
| `Ollama qwen3.5:4b` + `kokoro_local` (CPU) + `MuseTalk 1.5` | **2** (LLM + MT) | `18.0–26.6` / `18.5–23.8` | 0 | Stutters during LLM output |
| Cloud `deepseek-flash` + `Fun-CosyVoice3-0.5B` + `MuseTalk 1.5` | **2** (TTS + MT) | `18.9–20.9` / `17.3–20.5` | 0 (with `timeout_s=120s`) | ~2.1s first audio, video stutters |
| **Cloud `deepseek-flash` + `kokoro_local` (CPU) + `MuseTalk 1.5`** | **1** (MT only) | **`29.5–31.7` / `25.00`** | **0** | Smooth video; ~3.9s / 24-char sentence |
| **Cloud `deepseek-flash` + `Edge-TTS` + `MuseTalk 1.5` (Default)** | **1** (MT only) | **`29.5–34.0` / `25.00`** | **0** (with Markdown sanitizer) | **Smooth 25 FPS**, zero-key |

**Key takeaway**: Even after unloading the 4B LLM from the GPU, running a second GPU model (`Fun-CosyVoice3-0.5B` MLX) alongside `MuseTalk 1.5` (MPS) drops inference below the 25 FPS real-time threshold on Apple M5. Both share a single unified GPU command queue and memory bandwidth.

---

## 2. TTS Engine Comparison (Apple M5)

Test sentence (24 Chinese chars): `今天上海晴天，气温零点九度，体感有些冷，记得多穿点哦。` / `从前有一只特别可爱的小猫咪，它每天都喜欢晒太阳。`

| Engine | Compute | Disk Weights | Real Memory (Activity Monitor) | 24-char Latency / RTF | Voice Cloning | Default Role |
| --- | :---: | ---: | ---: | --- | :---: | --- |
| **`Edge-TTS`** (`zh-CN-XiaoxiaoNeural`) | Cloud (free, no key) | `0 MB` | `~0 MB` | `~3.55s` (for 4.79s audio) | No | **Default** (0 GPU, zero setup) |
| **`kokoro_local`** (`kokoro-int8-multi-lang-v1_1`, `sherpa-onnx`) | **CPU** (`num_threads=4`) | **`140 MB`** | **`0.60 GB`** (0 GPU) | `3.90–4.23s` / **`RTF 0.58–0.75`** | No | Offline zero-GPU fallback |
| **`Fun-CosyVoice3-0.5B`** (MLX 4-bit) | Apple GPU (MLX) | `2.17 GB` (`1.2 GB` + `968 MB` S3-Tokenizer) | **`2.53–2.90 GB`**\* | **`1.82–2.15s` / `RTF 0.36–0.45`** | Yes (3–5s ref) | Optional enhancement (24 GB+ / separate GPU) |

*\*Note on MLX memory caching*: Without setting `mx.set_cache_limit(256 MB)` and calling `mx.clear_cache()` per request, `Fun-CosyVoice3-0.5B` grew to **`7.35 GB`** in Activity Monitor after just a few requests. With the cache limit enabled, it stays pinned at **`2.53–2.90 GB`** with zero speed regression.

Additional TTS notes:
- **`kokoro_local`**: `num_threads=4` outperforms `num_threads=8` on Apple M5 (`RTF 0.70` vs `1.07` due to P/E core scheduling). Skips rare OOV English acronyms/curly quotes without crashing. Requires the optional `sherpa-onnx` extra (`pip install -e ".[kokoro]"` or `pip install sherpa-onnx`) plus `kokoro-int8-multi-lang-v1_1.tar.bz2` extracted to `weights/kokoro-onnx/kokoro-int8-multi-lang-v1_1/` (verify via `python scripts/download_weights.py --engine kokoro-local --check`).
- **`Fun-CosyVoice3-0.5B`**: Requires `stt_model=None` + explicit `ref_text` to avoid auto-downloading an extra `whisper-large-v3-turbo-4bit` model on first run. Under concurrent long-story synthesis, set `timeout_s >= 120s` when queued behind a single model lock.

---

## 3. Lip-Sync Engine Comparison (Apple M5 · MPS)

| Engine | Standalone Infer FPS | Concurrent w/ `qwen3.5:4b` | Load + Warmup | Footprint | License |
| --- | :---: | :---: | :---: | --- | --- |
| **`MuseTalk 1.5`** (`TAESD fp16`, `batch_size=4`) | **`32.6–34.0 FPS`** | `18.0–26.6 FPS` | ~15–20s | ~`6.9–7.1 GB` (Activity Monitor) | Code MIT; verify upstream weights in `THIRD_PARTY_LICENSES.md` |
| **`QuickTalk`** (`fp32`, `batch_size=1` LSTM) | `24.9–25.2 FPS` | `10.3–23.0 FPS` | **`3.52s`** | **`1.34 GB` MPS** (`0.84 GB` RSS) | Non-commercial eval only (`ENABLE_QUICKTALK=1`) |

- **`QuickTalk`** uses recurrent LSTM hidden states (`hn, cn`), forcing frame-by-frame (`bs=1`) serial execution, and runs in `fp32` on non-CUDA backends. It saves memory and bakes fast (`18.69s` for 100 frames), but is slower than `MuseTalk 1.5` (`TAESD fp16, bs=4`) on Apple Silicon and lacks a commercial license.

---

## 4. Other Local Components (Apple M5)

| Component | Configuration | Measured Footprint | Notes |
| --- | --- | ---: | --- |
| **ASR** | `SenseVoice ONNX int8` (`sherpa-onnx`, CPU 4 threads) | `233 MB` disk / `0.58 GB` memory | **0 GPU**, low-latency zh/en auto recognition |
| **LLM (local offline)** | Ollama `qwen3.5:4b` (MLX) | `4.0 GB` disk / `4.1–5.6 GB` GPU | Works offline; competes with MuseTalk on M5 |
| **LLM (cloud default pick)** | DeepSeek `deepseek-flash` (`thinking_mode: "off"`) | **`0 GB`** local | Measured `TTFT 252–634 ms`, `total 362–927 ms` |
| **Studio control plane** | FastAPI / uvicorn | `~0.08 GB` | Pure CPU |

---

## 5. NVIDIA RTX 4090 (48 GB) Benchmarks & Concurrency Matrix

Measured on **NVIDIA GeForce RTX 4090 (48 GB VRAM)**, Intel Core i9-14900K (32 threads), 62 GiB RAM, Ubuntu 24.04 (CUDA driver 580, PyTorch `2.9.1+cu128`). Co-located local services on the same GPU:
- **LLM**: local 27B OpenAI-compatible server (`qwen3.8-27b` on internal `ninfer-serve`, ~19.8 GiB VRAM; any 27B vLLM/SGLang server has comparable saturation behavior)
- **TTS**: `Qwen3-TTS-12Hz-1.7B-Base` (`vLLM-Omni`, ~6.7 GiB VRAM)
- **ASR**: `Qwen3-ASR-0.6B` (`vLLM`, ~5.6 GiB VRAM)

### 5.1 Lip-Sync Engines: Standalone vs. 2-Way / 3-Way GPU Saturation

> Note: On RTX 4090, `MuseTalk 1.5` was benchmarked with the heavier **full `sd-vae` (`fp16`)** (not `TAESD`). `QuickTalk` used TorchScript freeze + `optimize_for_inference` (`fp32`, `bs=1`) including full GPU warp and ROI blend + D2H copy.

| Engine | Standalone Infer FPS | + 27B LLM (Continuous Stream) | + 27B LLM + 1.7B TTS (100% Saturated) | Load + Warmup | Peak VRAM (Alloc / Resv) | License |
| --- | :---: | :---: | :---: | :---: | :---: | --- |
| **`MuseTalk 1.5`** (`sd-vae fp16, bs=4`) | `84.82 FPS` | `41.82 FPS` | `27.15 FPS` (`min 24.78`) | `4.17s + 0.50s` | `2.28 / 5.26 GiB`\* | Code MIT; check `THIRD_PARTY_LICENSES.md` |
| **`MuseTalk 1.5`** (`sd-vae fp16, bs=8`) | **`92.18 FPS`** | **`44.93 FPS`** | **`29.63 FPS` (`min 28.87`)** ✅ | `4.17s + 0.50s` | `2.78 / 5.26 GiB`\* | Code MIT; check `THIRD_PARTY_LICENSES.md` |
| **`MuseTalk 1.5`** (`sd-vae fp16, bs=16`) | **`95.17 FPS`** | — | — | `4.17s + 0.50s` | `3.78 / 5.26 GiB` | Code MIT; check `THIRD_PARTY_LICENSES.md` |
| **`QuickTalk`** (`fp32, bs=1` + ROI warp) | **`307.53 FPS`** | `43.63 FPS` | `22.03 FPS` ❌ | **`0.65s + 2.30s`** | **`0.80 / 0.91 GiB`** | Non-commercial eval only |

*\*First warmup allocation spiked to `7.36–8.68 GiB` cached before stabilizing at `5.26 GiB` reserved.*

**Key findings on RTX 4090**:
- **Why `QuickTalk` drops 14× under full saturation (`307.5 → 43.6 → 22.0 FPS`)**: When idle, its lightweight ops fly at `307+ FPS` (3.2× faster than `MuseTalk` with full `sd-vae`). However, its frame-by-frame (`bs=1`) recurrent LSTM + small kernel launches suffer severe scheduler queueing behind `ninfer-serve` and `vLLM-Omni`. Under 3-way 100% synthetic saturation, **`MuseTalk 1.5` (`bs=8`) overtakes `QuickTalk` and stays cleanly above 25 FPS (`29.6 FPS`)**.
- **In real-world interactive chat** (where LLM and TTS run in short bursts rather than continuous saturation), live `QuickTalk` service logs on the same 4090 still show `78.9–162.8` burst infer FPS (`25.00` final FPS).

### 5.2 Local Service Latencies (RTX 4090)

| Component | Model / Stack | Standalone Latency | Under 3-Way Saturation | Notes |
| --- | --- | --- | --- | --- |
| **LLM** | `qwen3.8-27b` (`ninfer-serve`) | **TTFT `113.5–123.0 ms`**; short `0.38s` / 166-char story `1.29s` (`~44–46 chunks/s`) | TTFT `119.4–506.0 ms` (0 errors) | 27B model local in ~20 GiB VRAM |
| **TTS (local)** | `Qwen3-TTS-12Hz-1.7B-Base` (`vLLM-Omni`, ICL clone) | **`0.66–0.76s`** for 24 chars (`5.28–5.60s` audio, **`RTF 0.125–0.143`**); stream TTFB **`67 ms`** | `1.32–2.10s` (0 errors, `RTF ~0.35`) | Cloned voice, zero dropouts |
| **TTS (cloud)** | `Edge-TTS` (`zh-CN-XiaoxiaoNeural`) | `2.10s` for 24 chars (`5.02s` audio, `RTF 0.418`) | — | First probe hit transient `NoAudioReceived`; retry succeeded |
| **ASR (local)** | `Qwen3-ASR-0.6B` (`vLLM`) | **`0.149–0.166s`** for `5.28s` audio (**`RTF 0.028–0.032`**) | — | 35× real-time, exact transcript |
| **Audio Feat** | `chinese-hubert-large` (`fp16`, QuickTalk) | **`0.004s`** warm (`0.063s` first run) for 5s audio | — | Negligible overhead |

### 5.3 Apple M5 vs. NVIDIA RTX 4090 Summary

| Metric | Apple M5 (32 GB Unified) | NVIDIA RTX 4090 (48 GB VRAM) | Speedup |
| --- | :---: | :---: | :---: |
| `MuseTalk 1.5` standalone (`bs=4`) | `32.6–34.0 FPS` (`TAESD fp16`) | `84.82 FPS` (full `sd-vae fp16`) | **~2.5×** *(higher-quality VAE)* |
| `QuickTalk` standalone (`bs=1`) | `24.9–25.2 FPS` | **`307.53 FPS`** | **~12.2×** |
| Local LLM + Lip-Sync (`MuseTalk`) | `18.0–26.6 FPS` (`4B` LLM) ❌ | **`44.93 FPS`** (`27B` LLM, `bs=8`) ✅ | **~2× FPS w/ 7× larger LLM** |
| Full 3-Way Local (LLM + TTS + `MuseTalk`) | `16.2–20.8 FPS` ❌ | **`29.63 FPS`** (`bs=8`) ✅ | **Crosses 25 FPS real-time line** |
| Local GPU TTS (24 chars) | `1.82–2.15s` (`CosyVoice3-0.5B`) | **`0.66–0.76s`** (`Qwen3-TTS-1.7B`) | **~2.8×** |

---

## 6. Recommended Open-Source Deployment Tiers

| Tier | Target Hardware | LLM | TTS | ASR | Lip-Sync |
| --- | --- | --- | --- | --- | --- |
| **1. Zero-GPU Quickstart** | Any laptop / CPU server | Rehearsal / Cloud API | `edge_tts` (default) or `kokoro_local` (CPU) | `sensevoice_local` (CPU) | `mock` (9-state video) |
| **2. Sweet Spot (Recommended)** | **Apple Silicon / 8–12 GB GPU** | **Cloud OpenAI-compatible API** | **`edge_tts`** (or `kokoro_local` offline) | `sensevoice_local` (CPU) | **`MuseTalk 1.5` (TAESD)** — GPU dedicated |
| **3. Full Offline Local** | **RTX 4090 / 24 GB+ VRAM** | Ollama `qwen3.5:4b` (or larger) | `Fun-CosyVoice3-0.5B` (or `edge_tts`) | `sensevoice_local` (CPU) | `MuseTalk 1.5` (TAESD) |

> **Tip**: On macOS Activity Monitor vs `ps` RSS — `ps` hides Metal/MPS/MLX unified-memory allocations. Always check Activity Monitor's **Memory** column (or `top -l 1 -stats pid,mem,cmprs`) when profiling Apple Silicon GPU workloads.
