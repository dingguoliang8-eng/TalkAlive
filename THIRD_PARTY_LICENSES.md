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
| **MuseTalk 1.5 (Weights)** | `TMElyralab/MuseTalk` | **MIT (code)** + Third-party dataset notices | **No weights bundled.** Review upstream notices regarding **HDTF** training data and **face-parsing (CelebAMask-HQ)** non-commercial restrictions before any commercial deployment. Inference-unused SyncNet code and dependencies are stripped. |
| **QuickTalk (Weights)** | Upstream QuickTalk release (compiled TorchScript bundle) | **RED WARNING: No explicit commercial license** + **InsightFace (non-commercial)** | **Learning and research evaluation ONLY.** No explicit commercial grant is provided for the compiled weights, and its preprocessing/dependency chain relies on non-commercial InsightFace. Disabled by default; requires explicit opt-in via `ENABLE_QUICKTALK=1`. |
| **Wav2Lip 256 / 384 (Weights)** | `Rudrabha/Wav2Lip` & community 384 checkpoints | **RED WARNING: LRS2 dataset non-commercial restriction** | **Non-commercial research ONLY.** Model weights trained on the LRS2 dataset are restricted to non-commercial academic/research use. Downloaded directly by the user. |
| **Wan2.1-VACE-14B (Diffusers weights)** | [Wan-AI pinned snapshot](https://huggingface.co/Wan-AI/Wan2.1-VACE-14B-diffusers/tree/db79b90c60bbb45ceec9e41b9d5a4df934538ac4) and [Wan2.1 license](https://github.com/Wan-Video/Wan2.1/blob/main/LICENSE.txt) | **Apache-2.0** | The snapshot includes the Wan VAE and [UMT5-XXL text encoder](https://huggingface.co/google/umt5-xxl) (Apache-2.0). Review the upstream notices. |
| **LightX2V 4-step rank-64 LoRA** | [LightX2V pinned license and model card](https://huggingface.co/lightx2v/Wan2.1-T2V-14B-StepDistill-CfgDistill-Lightx2v/tree/f683105866bf9afe574cb2dea6069c7f3d003e54) | **Apache-2.0** | Uses [Wan2.1-T2V-14B](https://huggingface.co/Wan-AI/Wan2.1-T2V-14B) (Apache-2.0) as the training base. See the LoRA model card's usage notices. |
| **DWPose and YOLOX ONNX weights** | [DWPose pinned weights](https://huggingface.co/yzd-v/DWPose/tree/1a7144101628d69ee7a3768d1ee3a094070dc388) | **Apache-2.0** | Source licenses are published for [DWPose ONNX](https://github.com/IDEA-Research/DWPose/blob/onnx/LICENSE) and [YOLOX](https://github.com/Megvii-BaseDetection/YOLOX/blob/main/LICENSE). |

Use `python scripts/download_weights.py --engine wan-vace-14b` to obtain the base and LoRA under `./weights/wan-vace-14b` and `./weights/lightx2v/loras`. Use `--engine dwpose` to obtain both ONNX files under `./weights/dwpose`. Both weight sets are locked to the revisions above and verified locally by exact size and SHA-256.

---

## 2. Runtime & Frontend Dependencies

| Package / Service | License | Usage in TalkAlive |
| :--- | :--- | :--- |
| **FastAPI / Starlette / Uvicorn** | MIT / BSD-3-Clause | HTTP & WebSocket runtime gateway (`runtime/server.py`) |
| **Pydantic** | MIT | Strict schema validation for contracts and `EmotionProfile` |
| **HTTPX / Websockets** | BSD-3-Clause | OpenAI-compatible LLM/ASR/TTS HTTP clients and PCM v1 WS client |
| **aiohttp / aiodns / RTMLib / ONNX Runtime** | Apache-2.0 / MIT / Apache-2.0 / MIT | MiniMax V2 HTTP transport and optional DWPose inference |
| **PyYAML** | MIT | YAML configuration loader (`config/talkalive.example.yaml`) |
| **edge-tts** | LGPL-3.0 | Optional default zero-key TTS provider (invoked over network; can be swapped to `openai_tts` or `off`) |
| **Tailwind CSS (Browser CDN)** | MIT | Lightweight zero-build styling in `web/index.html` |

---

## 3. Compliance Checklist Before Commercial Use

1. Do **not** enable `quicktalk`, `wav2lip-256`, or `wav2lip-384` in commercial products without independently obtaining compliant weights and licenses.
2. When using `musetalk-1.5`, audit all sub-models (including `face-parsing` / CelebAMask-HQ) against your commercial jurisdiction and requirements.
3. Replace or disable `edge_tts` if you require a commercial SLA or permissive-only TTS dependency (e.g., switch `tts.provider` to `openai_tts` or a custom TTS provider).
4. Ensure any custom avatar videos/portraits processed through `skills/avatar-pack/` have full portrait rights and copyright authorization.
