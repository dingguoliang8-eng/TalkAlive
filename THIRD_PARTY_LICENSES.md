# Third-Party Licenses & Model Compliance Disclosures

TalkAlive's own source code (`runtime/`, `web/`, `scripts/`, `config/`, and
`skills/avatar-pack/`) is licensed under the **Apache License, Version 2.0**.

**Zero model weights are bundled in this Git repository or Docker images.**
Optional lip-sync and avatar generation weights are downloaded separately by the user via
`scripts/download_weights.py` (or manually from upstream sources) and remain
governed by their respective upstream licenses and dataset terms.

---

## 1. Backend & Model Weight License Matrix

| Component / Model | Upstream Source | License / Restrictions | Mandatory Compliance Redlines |
| :--- | :--- | :--- | :--- |
| **LiveTalking (Backend Code)** | `lipku/LiveTalking` | **Apache-2.0** | Retain upstream Apache-2.0 copyright headers in all derived files under `backends/livetalking/`; record upstream base commit and modification list in `NOTICE`; include upstream attribution in public demos. |
| **MuseTalk 1.5 (Weights)** | `TMElyralab/MuseTalk` | **MIT (code)** + Third-party sub-model & dataset notices | **No weights bundled.** Review upstream notices regarding **HDTF** training data, **face-parsing (CelebAMask-HQ)** non-commercial restrictions, **`sd-vae-ft-mse`** (CreativeML Open RAIL-M), and **`s3fd.pth`** (WIDER FACE non-commercial) before any commercial deployment. Inference-unused SyncNet code and dependencies are stripped. |
| **S3FD Face Detector (`s3fd.pth`, used by MuseTalk & Wav2Lip)** | `1adrianb/face-alignment` / S3FD (trained on **WIDER FACE**) | **Non-commercial research restriction** (WIDER FACE dataset terms) | **No weights bundled.** Downloaded separately into `./weights/s3fd/s3fd.pth`. WIDER FACE dataset terms restrict pretrained detector weights to non-commercial research unless independently cleared or replaced with a commercially licensed detector. |
| **Stable Diffusion VAE (`sd-vae-ft-mse`, used by MuseTalk 1.5)** | [`stabilityai/sd-vae-ft-mse`](https://huggingface.co/stabilityai/sd-vae-ft-mse) | **CreativeML Open RAIL-M** | **No weights bundled.** Downloaded separately into `./weights/sd-vae/`. Downstream deployments must comply with CreativeML Open RAIL-M Attachment A use restrictions. |
| **QuickTalk (Weights)** | Upstream QuickTalk release (compiled TorchScript bundle) | **RED WARNING: No explicit commercial license** + **InsightFace (non-commercial)** | **Learning and research evaluation ONLY.** No explicit commercial grant is provided for the compiled weights, and its preprocessing/dependency chain relies on non-commercial InsightFace. Disabled by default; requires explicit opt-in via `ENABLE_QUICKTALK=1`. |
| **Wav2Lip 256 / 384 (Weights)** | `Rudrabha/Wav2Lip` & community 384 checkpoints | **RED WARNING: LRS2 dataset non-commercial restriction** | **Non-commercial research ONLY.** Model weights trained on the LRS2 dataset are restricted to non-commercial academic/research use. Downloaded directly by the user. |
| **Wan2.1-VACE-14B (Diffusers weights)** | [Wan-AI pinned snapshot](https://huggingface.co/Wan-AI/Wan2.1-VACE-14B-diffusers/tree/db79b90c60bbb45ceec9e41b9d5a4df934538ac4) and [Wan2.1 license](https://github.com/Wan-Video/Wan2.1/blob/main/LICENSE.txt) | **Apache-2.0** | The snapshot includes the Wan VAE and [UMT5-XXL text encoder](https://huggingface.co/google/umt5-xxl) (Apache-2.0). Review the upstream notices. |
| **LightX2V 4-step rank-64 LoRA** | [LightX2V pinned license and model card](https://huggingface.co/lightx2v/Wan2.1-T2V-14B-StepDistill-CfgDistill-Lightx2v/tree/f683105866bf9afe574cb2dea6069c7f3d003e54) | **Apache-2.0** | Uses [Wan2.1-T2V-14B](https://huggingface.co/Wan-AI/Wan2.1-T2V-14B) (Apache-2.0) as the training base. See the LoRA model card's usage notices. |
| **DWPose and YOLOX ONNX weights** | [DWPose pinned weights](https://huggingface.co/yzd-v/DWPose/tree/1a7144101628d69ee7a3768d1ee3a094070dc388) | **Apache-2.0** | Source licenses are published for [DWPose ONNX](https://github.com/IDEA-Research/DWPose/blob/onnx/LICENSE) and [YOLOX](https://github.com/Megvii-BaseDetection/YOLOX/blob/main/LICENSE). |
| **Kokoro-82M (`kokoro_local` Weights)** | [`hexgrad/Kokoro-82M`](https://huggingface.co/hexgrad/Kokoro-82M) packaged as `kokoro-int8-multi-lang-v1_1.tar.bz2` by [`k2-fsa/sherpa-onnx` (`tts-models`)](https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models) | **Apache-2.0** (weights) + **`espeak-ng-data` (GPL-3.0-or-later)** | **No weights bundled.** Extracted separately by the user to `./weights/kokoro-onnx/kokoro-int8-multi-lang-v1_1/` (verify via `python scripts/download_weights.py --engine kokoro-local --check`). The upstream archive bundles `espeak-ng-data` under **GPL-3.0-or-later**; keep weights user-downloaded and audit GPL-3.0 obligations before redistributing packaged binaries. |
| **F5-TTS (Optional External HTTP Voice-Cloning Plugin)** | [`SWivid/F5-TTS`](https://github.com/SWivid/F5-TTS) | **MIT (code)** + **CC-BY-NC-4.0 (Emilia pretrained weights)** | **No code or weights bundled.** Connected strictly over user-configured HTTP (`runtime/providers/tts/f5_tts.py`). Official F5-TTS pretrained checkpoints trained on the Emilia dataset are **CC-BY-NC-4.0 (non-commercial)**; verify checkpoint licensing before commercial use. |
| **SenseVoice & FunASR (Optional External ASR Services)** | [`FunAudioLLM/SenseVoice`](https://github.com/FunAudioLLM/SenseVoice) & [`modelscope/FunASR`](https://github.com/modelscope/FunASR) (Alibaba DAMO Academy / FunAudioLLM) | **Apache-2.0 / MIT** (upstream code & model cards) | **No code or weights bundled.** Connected strictly over user-configured HTTP/WS (`runtime/providers/asr/sensevoice_local.py`, `runtime/providers/asr/funasr_server.py`). Retain upstream Alibaba DAMO Academy / FunAudioLLM attribution and verify model-card terms for your chosen checkpoints. |

Use `python scripts/download_weights.py --engine wan-vace-14b` to obtain the base and LoRA under `./weights/wan-vace-14b` and `./weights/lightx2v/loras`. Use `--engine dwpose` to obtain both ONNX files under `./weights/dwpose`. Both weight sets are locked to the revisions above and verified locally by exact size and SHA-256. For optional offline CPU TTS (`kokoro_local`), install the optional Python extra (`pip install -e ".[kokoro]"`) and follow `python scripts/download_weights.py --engine kokoro-local --check`.

---

## 2. Runtime & Frontend Dependencies

| Package / Service | License | Usage in TalkAlive |
| :--- | :--- | :--- |
| **FastAPI / Starlette / Uvicorn** | MIT / BSD-3-Clause | HTTP & WebSocket runtime gateway (`runtime/server.py`) |
| **Pydantic** | MIT | Strict schema validation for contracts and `EmotionProfile` |
| **HTTPX / Websockets** | BSD-3-Clause | OpenAI-compatible LLM/ASR/TTS HTTP clients and PCM v1 WS client |
| **aiohttp / aiodns / RTMLib / ONNX Runtime** | Apache-2.0 / MIT / Apache-2.0 / MIT | MiniMax V2 HTTP transport and optional DWPose inference |
| **PyYAML** | MIT | YAML configuration loader (`config/talkalive.example.yaml`) |
| **Pillow** | MIT-CMU (HPND) | Core image decoding, validation, and dimension checks for Studio background uploads (`runtime/admin/backgrounds.py`) |
| **edge-tts** | LGPL-3.0 + **Unofficial Microsoft Edge online endpoint (no commercial SLA)** | Optional default zero-key TTS provider (invoked over network; relies on an unofficial Microsoft Edge Read Aloud endpoint with no commercial SLA or stability guarantee — swap to `openai_tts`, `kokoro_local`, or a licensed cloud TTS for commercial production) |
| **`sherpa-onnx` (`k2-fsa/sherpa-onnx`)** | Apache-2.0 | Optional Python extra (`pip install -e ".[kokoro]"`) backing the offline CPU `kokoro_local` TTS provider (`runtime/providers/tts/kokoro_local.py`); not installed in default CPU installs |
| **RAGFlow (`infiniflow/ragflow`)** | Apache-2.0 | Optional external self-hosted RAG service connected strictly over HTTP REST API (`runtime/providers/knowledge/ragflow.py`); no RAGFlow source code, container images, or model weights are bundled in TalkAlive |
| **`xinnan-tech/xiaozhi-esp32-server` (Protocol Reference)** | MIT | Provider parameter presets, thinking dialect mappings, and WS/HTTP framing reference (no server framework, API keys, or model weights bundled) |

---

## 3. Compliance Checklist Before Commercial Use

1. Do **not** enable `quicktalk`, `wav2lip-256`, or `wav2lip-384` in commercial products without independently obtaining compliant weights and licenses.
2. When using `musetalk-1.5`, audit **all** sub-models — including `face-parsing` (CelebAMask-HQ), `s3fd.pth` (WIDER FACE non-commercial), and `sd-vae-ft-mse` (CreativeML Open RAIL-M) — against your commercial jurisdiction and compliance requirements.
3. Replace or disable `edge_tts` in commercial production: besides its **LGPL-3.0** license, it relies on an unofficial Microsoft Edge endpoint with **no commercial SLA** or uptime guarantee (switch `tts.provider` to `openai_tts`, a licensed vendor TTS, or `off`).
4. Ensure any custom avatar videos/portraits processed through `skills/avatar-pack/` have full portrait rights and copyright authorization, and verify checkpoint licenses when connecting optional external `f5_tts` (Emilia CC-BY-NC-4.0) or `sensevoice_local` / `funasr_server` services.
5. If enabling optional `kokoro_local` (`sherpa-onnx`), note that the upstream `kokoro-int8-multi-lang-v1_1` archive bundles `espeak-ng-data` (**GPL-3.0-or-later**); keep weights user-downloaded outside proprietary redistributions unless you comply with GPL-3.0 terms. External `ragflow` deployments remain governed by their upstream Apache-2.0 license and your own deployment policies.
