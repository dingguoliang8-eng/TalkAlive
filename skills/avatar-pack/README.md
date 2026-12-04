# TalkAlive `avatar-pack` CLI

9-state seamless digital human avatar pack builder and **4-hard-gate** QA tool for TalkAlive, designed around **native 1080×1920 start-end-locked I2V** (recommended: Vertex `gemini-omni-1.2-flash` native 1080p) with zero-cost `local_import` and pluggable `http_template` providers.

- Full specification, appearance whitelist / accessory blacklist, 4 hard quality gates, and walkthrough: see [SKILL.md](./SKILL.md).
- Recommended video generation route: **native 1080×1920 start-frame = end-frame locked I2V** (e.g., Vertex `gemini-omni-1.2-flash`) using `avatar_pack/resources/prompts_9states.json`.
- Default provider: `local_import` (zero external paid dependencies). Real dynamic `idle` clips (`raw/<character_id>_idle.mp4` or `raw/idle.mp4`) are preferred when provided; `synth_idle` is used only as a deterministic fallback.
- **4 Hard Quality Gates (`verify`)** — any single failure marks the pack `FAIL` for targeted re-roll:
  1. **Mid-clip Sharpness**: every frame's face Laplacian variance must stay `>= 85%` of the endpoint anchor sharpness.
  2. **Transition Ghosting (`±12f`)**: inspects `±12` frames around every splice cut for double-edge ghosting and pixel residuals (beyond single-frame cut SSIM/MAD).
  3. **Cross-Clip Full-Body Appearance**: compares full-body silhouette IoU, garment color/texture, wrist accessory regions (bare wrists, no added watches/jewelry), and read-only ArcFace Face-ID across all clips.
  4. **Endpoint Pose Return**: verifies head position, shoulder line, and hand position naturally return to the idle anchor near clip endpoints rather than relying on long cross-fades.

## External Models & License Notice (Not Committed to Git)

Large third-party weights are **never** stored in this repository:

| Capability | Model | Default Local Path | Env Override | Upstream License |
| :--- | :--- | :--- | :--- | :--- |
| Read-only Face-ID QA (`face_id.py` / `verify`) | InsightFace `buffalo_l` (`det_10g.onnx`, `w600k_r50.onnx`) | `~/.insightface/models/buffalo_l/` | `TALKALIVE_INSIGHTFACE_ROOT` | InsightFace (non-commercial research only) |

> `verify` strictly fails with an actionable error when `buffalo_l` weights are absent rather than silently degrading. Pass `--allow-heuristic-face` only for offline synthetic tests.

## Quick Start

```bash
pip install -e ./skills/avatar-pack
avatar-pack doctor
avatar-pack build --spec ./skills/avatar-pack/examples/project.local_import.yaml
avatar-pack verify --pack-dir ./dist/demo_v1 --prefix demo
avatar-pack verify-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk --dry-run
```
