# TalkAlive `avatar-pack` CLI

Pluggable 9-state seamless digital human avatar pack builder and QA gate tool for TalkAlive.

- Full specification, 9-state motion rules, QA thresholds, and walkthrough: see [SKILL.md](./SKILL.md).
- Default provider: `local_import` (zero external paid dependencies).
- Real dynamic `idle` clips (`raw/<character_id>_idle.mp4` or `raw/idle.mp4`) are automatically preferred for lifelike presence; `synth_idle` is used only as a zero-cost fallback when no raw idle clip is supplied.
- Explicit BT.709 matrix conversion (`CRF=8`), in-domain canonical anchor (`canonical_ref`), clip-wide geometric affine alignment + CIELAB color/background normalization, cosine seam-locking (`blend_frames=10`), and anti-cheat character consistency QA gates eliminate multi-generation color drift, domain-mismatch breathing, and ghosting.
- Neutral external restyle hook: `avatar-pack restyle --cmd "my-v2v-cli --in {input} --out {output} --ref {anchor}"` (provider-agnostic, supports `--dry-run` and caching).
- Community external API template: `http_template` (see `examples/project.http_template.yaml`).

## Quick Start

```bash
pip install -e ./skills/avatar-pack
avatar-pack doctor
avatar-pack build --spec ./skills/avatar-pack/examples/project.local_import.yaml
avatar-pack verify-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk --dry-run
```
