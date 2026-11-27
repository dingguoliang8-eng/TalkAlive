# TalkAlive `avatar-pack` CLI

Pluggable 9-state seamless digital human avatar pack builder and QA gate tool for TalkAlive.

- Full specification, 9-state motion rules, QA thresholds, and walkthrough: see [SKILL.md](./SKILL.md).
- Default provider: `local_import` (zero external paid dependencies).
- Real dynamic `idle` clips (`raw/<character_id>_idle.mp4` or `raw/idle.mp4`) are automatically preferred for lifelike presence; `synth_idle` is used only as a zero-cost fallback when no raw idle clip is supplied.
- Explicit BT.709 matrix conversion (`CRF=8`), gentle endpoint color alignment (`blend_frames=10`), and 25fps adapter endpoint blending (`endpoint_blend=6`) eliminate multi-generation color drift and seam flicker.
- Community external API template: `http_template` (see `examples/project.http_template.yaml`).

## Quick Start

```bash
pip install -e ./skills/avatar-pack
avatar-pack doctor
avatar-pack build --spec ./skills/avatar-pack/examples/project.local_import.yaml
avatar-pack verify-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk --dry-run
```
