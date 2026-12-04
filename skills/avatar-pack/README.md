# TalkAlive `avatar-pack` CLI

Pluggable 9-state seamless digital human avatar pack builder and QA gate tool for TalkAlive.

- Full specification, 9-state motion rules, QA thresholds, and walkthrough: see [SKILL.md](./SKILL.md).
- Default provider: `local_import` (zero external paid dependencies).
- Real dynamic `idle` clips (`raw/<character_id>_idle.mp4` or `raw/idle.mp4`) are automatically preferred for lifelike presence; `synth_idle` is used only as a zero-cost fallback when no raw idle clip is supplied.
- Explicit BT.709 matrix conversion (`CRF=8`), in-domain canonical anchor (`canonical_ref`), geometric affine alignment, **per-frame Face-ID lock (`--face-lock`)**, **temporally smoothed per-frame skin/exposure alignment**, **per-frame static background lock (`--lock-bg`)**, cosine seam-locking (`blend_frames=10`), and **real ArcFace Face-ID + 1:1 face audit sheet (`qa/face_audit_sheet.png`)** eliminate mid-clip identity drift, overexposure, and background gradients.
- Neutral external restyle hook: `avatar-pack restyle --cmd "my-v2v-cli --in {input} --out {output} --ref {anchor}"` (provider-agnostic, supports `--dry-run` and caching).
- Community external API template: `http_template` (see `examples/project.http_template.yaml`).

## External Models & License Notice (Not Committed to Git)

Large third-party weights are **never** stored in this repository. Load them via CLI options, environment variables, or local cache directories:

| Capability | Model | Default Local Path | Env Override | Upstream License |
| :--- | :--- | :--- | :--- | :--- |
| Real Face-ID QA (`verify` / `audit-video`) | InsightFace `buffalo_l` (`det_10g.onnx`, `w600k_r50.onnx`) | `~/.insightface/models/buffalo_l/` | `TALKALIVE_INSIGHTFACE_ROOT` | InsightFace (non-commercial research only) |
| Per-frame Face-ID Lock (`--face-lock` / `face-lock`) | `inswapper_128.onnx` | `~/.insightface/models/inswapper_128.onnx` | `TALKALIVE_INSWAPPER_MODEL` | InsightFace (non-commercial research only) |
| Per-frame Static BG Lock (`--lock-bg`) | MediaPipe `selfie_segmenter.tflite` | `~/.cache/talkalive/models/selfie_segmenter.tflite` | `TALKALIVE_MATTING_MODEL` | Apache-2.0 |

> `verify` and `audit-video` strictly fail with an actionable error when `buffalo_l` weights are absent rather than silently degrading. Pass `--allow-heuristic-face` only for offline synthetic tests.

## Quick Start

```bash
pip install -e ./skills/avatar-pack
avatar-pack doctor
avatar-pack build --spec ./skills/avatar-pack/examples/project.local_import.yaml --face-lock --lock-bg
avatar-pack audit-video --video ./dist/demo_v1/qa/splice_verify.mp4 --output-sheet ./face_audit.png
avatar-pack verify-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk --dry-run
```
