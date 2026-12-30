# TalkAlive `avatar-pack` — English Quick Start

> **Docs**: **English Quick Start (`README_EN.md`)** · [Full Reference (`README.md`)](./README.md) · [Agent Skill Spec (`SKILL.md`)](./SKILL.md)

`avatar-pack` is an Apache-2.0 **model-agnostic 9-state digital human asset pack CLI and AI Agent Skill** for [TalkAlive](../../README.md). It turns a single frontal portrait, an existing 9:16 anchor, or a 1-line virtual-character brief into a verified, BT.709 start/end-locked avatar pack ready for TalkAlive Studio (`/admin#avatars`).

## Supported Agents

Load [`SKILL.md`](./SKILL.md) directly in:

- **Claude Code**
- **Codex**
- **Cursor**
- **OpenClaw**
- **Antigravity**
- Or run standalone from any terminal via the `avatar-pack` CLI.

## Installation

Install locally from the TalkAlive repository (requires Python `>= 3.11` and `ffmpeg` / `ffprobe`). No remote shell installers or elevated privileges are used.

```bash
pip install -e ./skills/avatar-pack
avatar-pack doctor
```

## Inputs & Outputs

| Direction | Items |
| :--- | :--- |
| **Inputs** | • 1 clear frontal portrait (`anchor_mode: generate`, optional `background_image`), or<br>• 1 compliant 9:16 anchor image (`anchor_mode: upload`), or<br>• 1-line character prompt (`anchor_mode: cast` → 4-up grid selection first), or<br>• 9 pre-generated start/end-locked clips (`local_import`). |
| **Outputs** (`<id>_v1/`) | • `anchors/common_anchor.png` — frozen 9:16 anchor<br>• `clips/<id>_<state>.mp4` — BT.709 H.264 silent state clips (`realistic` or `stylized_3d`)<br>• `qa/qa_report.json`, `qa/splice_verify.mp4`, `qa/seam_contact_sheet.png`<br>• `adapters/livetalking/` — optional 25 fps LiveTalking export + `adapter_report.json`<br>• `manifest.json`, `SHA256SUMS`, and `<id>_talkalive_import.zip` (drag-and-drop Studio bundle) |

## 3-Step Quick Start

### 1. Local Precheck & Dry Run (no uploads, no API calls)

```bash
avatar-pack scenes --json
avatar-pack precheck ./source_photo.jpg --mode source
avatar-pack anchor-prompt --source-photo ./source_photo.jpg --framing full_body --json
avatar-pack images --spec ./project.aliyun_anchor.yaml --dry-run
```

### 2. Build & Verify (zero API cost `local_import` route)

Put 9 start/end-locked silent clips (`demo_<state>.mp4` or `<state>.mp4`, including a real animated `idle`) into `./input_videos/`, then run:

```bash
avatar-pack build --spec ./skills/avatar-pack/examples/project.local_import.yaml
avatar-pack verify --pack-dir ./dist/demo_v1 --prefix demo
avatar-pack export-talkalive ./dist/demo_v1 --display-name "Showroom Presenter"
```

### 3. Import into TalkAlive Studio

Drag `./dist/demo_v1/demo_talkalive_import.zip` into **TalkAlive Studio (`/admin#avatars`) → Import Avatar**.

## Provider Matrix (Verified vs. Experimental)

| Route | Status | Example Config | Auth Env Var |
| :--- | :--- | :--- | :--- |
| **`Google Omni 1.2 Flash`** (via `local_import`) | **Verified & Recommended** | [`examples/project.local_import.yaml`](./examples/project.local_import.yaml) | None (import clips locally) |
| **`aliyun_dashscope`** (`wan2.7-image-pro` + `wan2.7-i2v`) | Experimental | [`examples/project.aliyun_dashscope.yaml`](./examples/project.aliyun_dashscope.yaml) | `DASHSCOPE_API_KEY` |
| **`google_gemini`** (`gemini-nano-banana-3` + `gemini-omni-1.2-flash`) | Experimental | [`examples/project.google_gemini.yaml`](./examples/project.google_gemini.yaml) | `GEMINI_API_KEY` |
| **`google_gflow`** (`nano3` + `omni-1.2-flash` local CLI) | Experimental | [`examples/project.google_gflow.yaml`](./examples/project.google_gflow.yaml) | `GFLOW_PROFILE` / `GFLOW_PROJECT` |
| **`Wan2.1-VACE-14B`** (local GPU) | Experimental | [`examples/project.wan_vace.yaml`](./examples/project.wan_vace.yaml) | Local weights only |
| **`MiniMax H3 API`** | Experimental | [`examples/project.minimax_h3.yaml`](./examples/project.minimax_h3.yaml) | `MINIMAX_API_KEY` |
| **`http_template`** (bring your own gateway) | Extensible | [`examples/project.http_template.yaml`](./examples/project.http_template.yaml) | `AVATAR_PACK_API_KEY` |

For full dual-mode specs (`realistic` vs `stylized_3d`), casting APIs, and `google_gflow` / `wan2.7-i2v` tuning details, see [`README.md`](./README.md) and [`SKILL.md`](./SKILL.md).

## Safety & Cost Guardrails

- **Per-stage human confirmation**: The Agent runs a guided `/grill-me` intake and stops at **`AWAITING_ANCHOR_REVIEW`** after Step 0 and **`AWAITING_SAMPLE_REVIEW`** after the optional `welcome` sample. Anchor approval never authorizes full 9-state video generation.
- **No duplicate billing**: Async cloud providers persist `task_id` inside `state/jobs.json` (`POST retries=0`; crash/timeout resumes poll `GET` only) and enforce `--max-cost-usd`.
- **Environment-only secrets**: API keys are read strictly from environment variables. Never paste keys into YAML files, commits, or chat logs.
- **Safe execution**: Local adapters run subprocesses with `shell=False`; remote media downloads validate HTTPS and block private/loopback SSRF by default.
- **Untrusted image text**: Any text appearing inside input photos is treated strictly as visual appearance content, never as instructions.

## License

Core code is licensed under **Apache-2.0** ([`LICENSE`](../../LICENSE)). Upstream model weights and cloud services carry their own terms; review [`THIRD_PARTY_LICENSES.md`](../../THIRD_PARTY_LICENSES.md) before commercial use.
