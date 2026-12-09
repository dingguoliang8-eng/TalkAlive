# TalkAlive `avatar-pack` CLI

Minimalist 9-state seamless digital human avatar pack builder for TalkAlive, supporting **local `Wan2.1-VACE-14B` + `LightX2V` 4-step motion transfer (`720×1280`, `73f` 4n+1 → `76f @ 25fps`)**, **native async `MiniMax H3 API` (`minimax_h3`)**, and **1080p start-end-locked I2V (`local_import` / `http_template`)**, paired with **100% deterministic `ffprobe` / lossless-splice spec checks** and a **multimodal visual-Agent review loop**.

- Full specification, appearance whitelist / accessory blacklist, and visual-Agent review workflow: see [SKILL.md](./SKILL.md).
- Supported generation routes:
  1. **Local open-source GPU (`Wan2.1-VACE-14B` + `LightX2V` 4-step)**: auto-lock white-model driving clips (`avatar-pack lock-mannequin`), run `scripts/wan_vace/run_vace_9states.py` (DWPose + `src_mask` first/last anchor lock), and build via `examples/project.wan_vace.yaml` (`720×1280`, `73f @ 24fps` → `76f @ 25fps`).
  2. **Native Async Cloud API (`minimax_h3`)**: supports `MiniMax-H3`, `MiniMax-H3-Highspeed`, and `MiniMax-H3-Lite` across `intl` (`https://api.minimax.io`) and `cn` (`https://api.minimax.cn`) endpoints with `first_frame` / `last_frame` locking and strict `reference_*` mutual-exclusion validation (`examples/project.minimax_h3.yaml`).
  3. **Zero-cost Local Import (`local_import`, default)** & **Generic HTTP Gateway (`http_template`)**: real dynamic `idle` clips (`raw/<character_id>_idle.mp4` or `raw/idle.mp4`) are preferred when provided; `synth_idle` is used only as a deterministic fallback.
- **Code-layer verification (`verify`) — zero fragile pixel heuristics, zero third-party face-ID weights**:
  1. `ffprobe` stream & container hard specs: configurable resolution (default `1080×1920`, or `720×1280` for Wan VACE), `24fps` (`96` frames / `4.00s` or `4n+1` such as `73` frames / `3.04s`), H.264 High, `yuv420p`, `bt709`, `-bf 0`, no audio, `faststart` (`moov` before `mdat`), and dual endpoint keyframes `[0, N-1]`.
  2. 12-segment lossless concat (`ffmpeg -c copy`) with full boundary keyframe integrity (including `ffprobe 4.4.2` SEI compatibility).
  3. Clean `qa/splice_verify.mp4` preview + `visual_review_targets` manifest handed directly to a multimodal visual Agent.
- **Visual-Agent open review & re-roll loop**:
  - Inspect `anchors/common_anchor.png` alongside per-state clips and `qa/splice_verify.mp4` with a video-capable multimodal Agent (e.g., Gemini) across 4 dimensions:
    1. Identity & full-clip sharpness (no face drift, no mid-clip blur or sharpness flicker);
    2. Wardrobe, hairstyle, wrists & accessories (consistent with anchor, bare wrists, no hallucinated watch/jewelry);
    3. Limb/finger naturalness & direct eye contact into the camera;
    4. Action completion & smooth splice transitions (natural return to idle, no ghosting/cross-fade/hard jumps).
  - Re-roll only flagged states (within budget), run `avatar-pack rebuild --only-states <state>`, and proceed to `export-adapter` / `bake` + final human sign-off once all states pass review.

## Quick Start

Run the commands from the TalkAlive root. The Wan example resolves paths in its YAML to the root's `./vace_outputs` and `./dist`.

On a Linux CUDA host with Python 3.12 and a CUDA-enabled PyTorch build, install the Wan requirements below. The default DWPose backend uses RTMLib and CPU ONNX Runtime. It loads local DWPose and YOLOX weights without OpenMMLab components. Wan inference loads the local 14B and LightX2V weights under `./weights`. Use the same directory for the downloader's `--target-dir` and the generator's `--weights-dir` if you override it. See the [weight sources and licenses](../../THIRD_PARTY_LICENSES.md).

The generator locks all nine mannequin clips by default. Pose caches track the driving clip's SHA-256, resolution, fps and backend. Use `--force-pose` to regenerate them explicitly. For a sample run, explicitly select a subset with `--states`. Use `--skip-lock-mannequin --pose-backend passthrough` only for pre-rendered pose controls with the required frame count.

MiniMax V2 uses `768P` in the example. `MiniMax-H3` supports `480P`, `768P`, and `2K` in `intl`, and `768P` and `2K` in `cn`. Highspeed and Lite support `480P` and `768P`. The pack width/height config applies to post-processing. Choose the official API through `region`. The doctor checks the configuration and key presence locally. Downloads require public HTTPS, and one timeout covers submission, polling and download. In reference mode supply references and omit the end frame.

```bash
pip install -e ./skills/avatar-pack
avatar-pack doctor

# Option A: Local Wan2.1-VACE-14B (720x1280, 73f @ 24fps -> 76f @ 25fps)
python -m pip install -r skills/avatar-pack/scripts/wan_vace/requirements.txt
python scripts/download_weights.py --engine wan-vace-14b
python scripts/download_weights.py --engine dwpose
python skills/avatar-pack/scripts/wan_vace/run_vace_9states.py --character-id demo --anchor ./anchor.png --mannequin-dir ./raw_mannequins --output-dir ./vace_outputs
avatar-pack doctor --spec ./skills/avatar-pack/examples/project.wan_vace.yaml
avatar-pack build --spec ./skills/avatar-pack/examples/project.wan_vace.yaml

# Option B: Cloud MiniMax H3 API (async submit -> poll -> download -> build)
export MINIMAX_API_KEY="your-minimax-api-key"
avatar-pack doctor --spec ./skills/avatar-pack/examples/project.minimax_h3.yaml
avatar-pack images --spec ./skills/avatar-pack/examples/project.minimax_h3.yaml
avatar-pack videos --spec ./skills/avatar-pack/examples/project.minimax_h3.yaml
avatar-pack build  --spec ./skills/avatar-pack/examples/project.minimax_h3.yaml

# Option C: Generic local import (1080x1920, 96f @ 24fps -> 100f @ 25fps)
avatar-pack build --spec ./skills/avatar-pack/examples/project.local_import.yaml
avatar-pack verify --pack-dir ./dist/demo_v1 --prefix demo
avatar-pack verify-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk --dry-run
```
