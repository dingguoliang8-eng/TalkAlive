# TalkAlive `avatar-pack` CLI

Minimalist 9-state seamless digital human avatar pack builder for TalkAlive, combining **native 1080×1920 start-end-locked I2V** (recommended: Vertex `gemini-omni-1.2-flash`), **100% deterministic `ffprobe` / lossless-splice spec checks**, and a **multimodal visual-Agent review loop**.

- Full specification, appearance whitelist / accessory blacklist, and visual-Agent review workflow: see [SKILL.md](./SKILL.md).
- Recommended video generation route: **native 1080×1920 start-frame = end-frame locked I2V** (e.g., Vertex `gemini-omni-1.2-flash`) using `avatar_pack/resources/prompts_9states.json`.
- Default provider: `local_import` (zero external paid dependencies). Real dynamic `idle` clips (`raw/<character_id>_idle.mp4` or `raw/idle.mp4`) are preferred when provided; `synth_idle` is used only as a deterministic fallback.
- **Code-layer verification (`verify`) — zero fragile pixel heuristics, zero third-party face-ID weights**:
  1. `ffprobe` stream & container hard specs: `1080×1920`, `24fps` (`96` frames / `4.00s`), H.264 High, `yuv420p`, `bt709`, `-bf 0`, no audio, `faststart` (`moov` before `mdat`), and dual endpoint keyframes `[0, N-1]`.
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

```bash
pip install -e ./skills/avatar-pack
avatar-pack doctor
avatar-pack build --spec ./skills/avatar-pack/examples/project.local_import.yaml
avatar-pack verify --pack-dir ./dist/demo_v1 --prefix demo
avatar-pack verify-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk --dry-run
```
