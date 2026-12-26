[简体中文](avatar-pack-guide.md) | English

# 🎨 Build Your Own 9-State Digital Human from 1 Photo (`avatar-pack` Skill Guide)

> **TL;DR**: Do **not** hand-craft loose single-clip videos and drop them into TalkAlive. Always build custom avatars through the built-in **`skills/avatar-pack`** (AI Agent Skill + standard CLI). With **just 1 compliant vertical half-body/chest-up photo**, you can reliably produce a **flicker-free, real-breathing, QA-verified 9-state avatar pack**.

---

## 1. Why You Must Use `skills/avatar-pack` (Instead of Hand-Crafting Loose Clips)

Developers trying to drop arbitrary I2V clips straight into a real-time avatar engine almost always hit three production failures:

| Common Failure | What Happens with Loose Manual Clips | How `skills/avatar-pack` Prevents It |
| :--- | :--- | :--- |
| **1. Flashing Cuts, Stutters & Color Jumps** | Different start/end poses, lighting drift, or mixed BT.601/BT.709 color matrices cause a visible snap on every state switch | Enforces **9-state start/end same-image locking**, a frozen `common_anchor.png`, **explicit BT.709 (`CRF=8`)**, **10-frame cosine `seamlock`**, and dual endpoint keyframes (`[0, N-1]`) for zero-flash lossless transitions |
| **2. "Paper-Cutout" Frozen Idle** | Skipping `idle` and faking it with a 2D zoom/pan on a static image makes the avatar freeze unnaturally the instant speech stops | **Real dynamic `idle` by default** (natural blinking and subtle breathing). Both cloud generation and `local_import` expect a real `idle` clip; falling back to `synth_idle_fallback` raises loud warnings in CLI stderr, `build_report`, and `qa_report.json` |
| **3. Blurry Lips, Open-Mouth Teeth & Hallucinated Watches** | Distant full-body tiny-face photos force heavy MuseTalk upsampling (blurry mouth); unconstrained prompts produce teeth during closed-lip clips or random watches on wrists | **`avatar-pack precheck`** blocks bad framing before you spend GPU/API credits; built-in closed-lip & bare-wrist prompt rules; `qa/splice_verify.mp4` drives a **multimodal visual-Agent review + single-state re-roll loop** |

---

## 2. Option A (Recommended): Feed the Skill to Your AI Agent to Automate Everything

If you use **Claude Code, Cursor, Codex, Antigravity, OpenClaw**, or any Skill-capable AI coding agent, you do **not** need to run every CLI step by hand — just load [`skills/avatar-pack/SKILL.md`](../skills/avatar-pack/SKILL.md) and let your agent execute the full workflow end to end.

### 2.1 Loading the Skill in Popular AI Tools

- **Claude Code / Codex / OpenClaw**: Start a session in the TalkAlive repo root and reference `@skills/avatar-pack/SKILL.md` (or register `skills/avatar-pack/` as a local skill directory).
- **Cursor**: Attach `@skills/avatar-pack/SKILL.md` in Chat / Composer, then paste the prompt template below.
- **Antigravity**: Ask the agent in your TalkAlive workspace to follow `skills/avatar-pack/SKILL.md`; it will run `precheck`, generation/import, `build`, visual review, and adapter verification automatically.

### 2.2 Ready-to-Use One-Shot Prompt Template (Copy & Paste)

Replace `<photo path>`, `<character_id>`, and `<chosen route>`, then send to your agent:

```text
Please follow skills/avatar-pack/SKILL.md strictly to turn ./my_photo.png into a TalkAlive-ready 9-state avatar pack (character_id: my_avatar).

Requirements:
1. Run `avatar-pack doctor`, then execute the Agent Visual Hard Intake Gate (optionally aided by `avatar-pack precheck ./my_photo.png --mode source`) and give an explicit `PASS_DIRECT` / `PASS_FOR_STEP0` / `REJECT` verdict; stop immediately with retake advice if any hard defect is present.
   - Once cleared, confirm my 3 Step 0 choices (source `upload`/`generate`/`cast`, framing `full_body` 4%/92%/4% / `three_quarter` / `half_body`, background preset `hologram_pure_black` / `hologram_dark` / `studio_light` / `studio_white` / `green_screen` chroma-key or custom `background_image`), run `avatar-pack anchor-prompt`, pass `precheck` (plus green-screen corner uniformity check when applicable), and show me the anchor for facial likeness confirmation before generating multi-state videos.
2. Use [Recommended Route 1: Google Flow / Gemini (`google_gflow` / `google_gemini`), or Recommended Route 2: Aliyun DashScope Wan2.7 suite (`aliyun_dashscope`), or the Open Model-Agnostic Route via `local_import` / `http_template`] to generate or import all states, including a real dynamic breathing `idle` clip (never fall back to static idle synthesis).
3. Run `avatar-pack build` for BT.709 normalization, seamlock, deterministic ffprobe/splice verification, and 25fps adapter export.
4. Visually review `anchors/common_anchor.png`, `qa/splice_verify.mp4`, and per-state clips (check identity sharpness, closed lips with zero teeth, bare wrists with zero watches/jewelry, and clean transitions). Re-roll any flagged state and run `avatar-pack rebuild --only-states <state>`.
5. Once all states pass, run `avatar-pack verify-adapter` and `avatar-pack bake --dry-run`, then summarize the output directory and the exact commands to mount it in TalkAlive.
```

---

## 3. Option B (CLI Step-by-Step): 1 Photo to a 9-State Avatar Pack (Step 0 → Step 5)

> Run all commands below from the **TalkAlive repository root**.

### Step 0.0: Agent Visual Hard Intake Gate (Mandatory Before Any Generation)

Before calling any image or video generation model, **the Agent must visually inspect the uploaded photo** against a 6-point checklist (single clear subject & sharpness, frontal/near-frontal gaze & angle, unobstructed eyes/mouth, readable balanced lighting, framing-goal match — e.g. warn or recommend `half_body` if `full_body` is requested from a headshot-only photo — and direct-upload compliance) and issue one of three verdicts:

- **`PASS_DIRECT` (Already a compliant anchor)**: 9:16 high-res, frontal direct gaze, closed lips with zero teeth, bare wrists, clean lighting/background → may proceed straight to `upload` (or optionally enter Step 0 for polish/re-framing/custom background);
- **`PASS_FOR_STEP0` (Ready for Step 0 studio polish)**: Clear single frontal/near-frontal face with recognizable features, but cluttered background, non-9:16 aspect, flat/dim lighting, visible teeth, or wristwatch → explain what Step 0 will fix, confirm the 3 choices below, and generate the anchor;
- **`REJECT` (Hard stop — zero generation cost)**: Multi-person ambiguity, severe blur/low resolution, extreme profile/tilt, sunglasses/mask/bangs/hand blocking eyes or mouth, severe backlight/blown highlights/crushed shadows, or heavy distortion/cartoonization → **stop immediately, list every defect, and give concrete photo-retake advice**.

You can run `avatar-pack precheck ./raw_photo.jpg --mode source` as an objective mechanical pre-filter (resolution, sharpness, exposure, optional CV single-face/angle check emitting `verdict: pass_for_step0 | reject`; **mechanical precheck assists but never replaces Agent visual inspection**).

---

### Step 0: Anchor Image Preparation (Standard Pre-Step · 3 User-Selectable Choices)

Before generating 9-state videos, lock one compliant **9:16 vertical portrait anchor (`1080×1920` recommended)**. Choose freely across 3 Step 0 options:

1. **Anchor Source (`anchor_mode: auto | upload | generate`)**:
   - **Direct upload (`upload`)**: Supply an already-compliant 9:16 portrait via `provider.anchor_image` and run `avatar-pack precheck ./anchor.png --mode anchor`.
   - **Generate polished anchor from raw photo (`generate`)**: Fixed templates strictly enforce **Priority 1: Authentic Identity & Bone-Structure Fidelity** (zero face-swap, zero generic influencer face, zero plastic beauty-filter smoothing or age change) + **Priority 2: Commercial Studio On-Camera Polish** (softbox key light, subtle eye catchlights, gentle hair rim light, healthy natural radiance preserving real skin texture and pores, tamed flyaways, crisp collar/fabric, upright relaxed posture, warm closed-lip slight smile).
   - Default `auto`: routes to `upload` when `provider.anchor_image` is set, otherwise `generate`.
2. **Framing Ratio (`framing: full_body | three_quarter | half_body`)**:
   - **Full-Body (`full_body` · Default `4% / 92% / 4%` Ratio)**: 9:16 `1080×1920`, standing figure defaults to **`4% / 92% / 4%`** (top headroom `4%` / head-to-sole fill `92%` / bottom footroom `4%`; compact range `92%–94%` fill with `3%–5%` top/bottom margins; customizable via `framing_ratios` and aligned deterministically by `normalize_fullbody_framing()`), both shoes completely planted, native face height **`~190–210 px`** (`>= 95 px` when scaled to `540×960`).
   - **Three-Quarter (`three_quarter` · Mid-Thigh / Above-Knee Up)**: 9:16 `1080×1920`, centered eye-level framing with **`~7%–9%`** top headroom, both shoulders, arms, and both hands fully inside the frame without cropping fingers at the bottom edge, and native face width **`>= 384 px`** (ideal `>= 512 px`) — balancing expressive hand gestures with crisp mouth pixels.
   - **Half-Body (`half_body` · Waist / Mid-Chest Up)**: 9:16 `1080×1920`, centered upper-body framing with **`~7%–10%`** top headroom (~`10%` for DashScope chest-to-waist framing), full shoulders and gesture zone inside the frame, native face width **`>= 384 px`** (ideal `>= 512 px`).
3. **Background Choice (`background_preset` or custom `background_image`)**:
   - **Chroma-Key Green Screen (`green_screen`)**: Evenly lit uniform matte chroma-key green screen `#00FF00` backdrop (zero wrinkles, zero vignette, zero horizon line, zero glare or hard floor shadows), paired with restrained warm-neutral rim separation to prevent green spill (strictly avoid green/cyan garments and reflective accessories). Built-in non-blocking corner uniformity QC (`check_green_screen_corners`) checks all 4 corners (`G - max(R, B) >= 80`, spread `<= 25`, emitting `WARN` if uneven). Once imported into TalkAlive Studio, use the **WebGL2 Real-Time Chroma-Key Workbench** to swap backgrounds live.
   - **Built-in Studio & Hologram Presets**: `hologram_pure_black` (`#000000` transparent hologram screens), `hologram_dark` (dark-studio radial backdrop), `studio_light` (soft blue-gray to neutral-gray gradient studio), and `studio_white` (clean pure-white commercial studio).
   - **Custom background (`background_image`, backward-compatible with `stage_background`)**: Reference order `[source_photo, background_image]` with `custom_background_prompt` — strictly preserves authentic facial identity and outfit with studio on-camera polish while naturally integrating into your background with locked camera perspective and cohesive ambient lighting (no harsh cutout or sticker look).

```bash
# 1. Emit deterministic Step 0 routing, framing_spec, reference order, and fixed prompts
avatar-pack anchor-prompt --source-photo ./raw_photo.jpg --framing full_body
avatar-pack anchor-prompt --source-photo ./raw_photo.jpg --framing three_quarter --background-preset green_screen --json
avatar-pack anchor-prompt --source-photo ./raw_photo.jpg --framing half_body --background-image ./my_bg.png --json

# 2. Precheck the generated (or uploaded) anchor and confirm facial likeness before video generation
avatar-pack precheck ./anchor.png --mode anchor
```

> **Facial Review Gate**: After Step 0 passes `precheck`, visually confirm facial identity, closed lips (zero teeth), bare wrists (zero watches/jewelry), and natural lighting before generating 9-state videos. When `review: true` is set in YAML, `stage_images` pauses at `AWAITING_ANCHOR_REVIEW` until you confirm (`--confirm-anchor`).

---

### Step 1: Install the CLI & Run Environment Check

The `avatar-pack` code layer only requires `ffmpeg` and `ffprobe` (zero third-party face-ID or face-swap weights):

```bash
pip install -e ./skills/avatar-pack
avatar-pack doctor
```

Proceed once `status` is `"PASS"` and both `ffmpeg` and `ffprobe` are detected.

---

### Step 2: Prepare 1 Compliant Photo & Run `precheck`

Validate your source portrait locally before generating any video:

```bash
avatar-pack precheck ./my_photo.png --mode photo
```

#### What Passes vs. What Fails

| Criterion | ✅ Compliant Source Photo (Recommended) | ❌ Guaranteed Failure (Avoid) |
| :--- | :--- | :--- |
| **Aspect & Resolution** | **9:16 vertical**, `>= 720×1280`, **`1080×1920` recommended** | Landscape 16:9, square 1:1, or blurry sub-720p images |
| **Framing & Face Width** | **Half-body / chest-up medium close-up** (aim for face width **`>= 384px`** at `1080×1920`) | Distant full-body tiny-face shots (causes heavy MuseTalk upsampling and blurry lips) |
| **Gaze & Lips** | **Direct eye contact**, **gently closed lips (no teeth)**, relaxed expression | Side profile, looking away, open-mouth smile showing teeth (causes double-mouth artifacts during live lip-sync) |
| **Wrists & Accessories** | **Bare wrists**, clean outfit, even lighting, static background | Watches, smartwatches, bracelets, bulky rings, heavy backlight, or busy moving backgrounds |

---

### Step 3: Generate Multi-State Clips (Dual Recommended Routes + Open Extension, Real Dynamic `idle` Required)

Both standard 9-state (showroom) and 8-state (livestream) packs center on a real animated breathing idle:
- **Core idle**: `idle` (**must be a real animated breathing/blinking video**, do not omit)
- **Action states**: `welcome`, `thinking`, `explain_base`, `explain_left`, `explain_right`, `explain`, `happy`, `nod` (supports both `avatar_style: realistic` with `closed_lips` and `stylized_3d` with zero-GPU-bake `animated_talk`)

Prompt constraints live in `skills/avatar-pack/avatar_pack/resources/prompts_9states.json` and `prompts.py` — including **deduplicated negatives**, **unified screen-coordinate single-arm gestures (`explain_left`/`explain_right`, never `hflip`)**, **DashScope awake-eyes lock**, **subjectless prompt skeletons** (to avoid prominent-people filter blocks), and **`welcome` head-lock + subtle 1 cm level `nod`**. Choose your generation route:

#### Recommended Route 1 (Verified End-to-End): `Google Flow / Gemini` (`google_gflow` / `google_gemini`)

Used to produce TalkAlive's built-in showroom female/male hosts (`demo-avatar`, `demo-avatar-male`), desk livestream host (`demo-avatar-gflow-livestream`), and 3D sample (`demo-avatar-3d`):

1. Use `google_gflow` (`nano3` + `omni-1.2-flash`, personal subscription CLI adapter) or `google_gemini` (`gemini-nano-banana-3` + `gemini-omni-1.2-flash`, `GEMINI_API_KEY`), locking the **same compliant `anchor.png` as both Start Frame and End Frame** to generate `4s / 9:16` silent clips (including real dynamic `idle`);
2. If exporting manually from Google Flow, save clips as `demo_<state>.mp4` (or `<state>.mp4`) alongside `anchor.png` in `./input_videos/` and pack via [`skills/avatar-pack/examples/project.local_import.yaml`](../skills/avatar-pack/examples/project.local_import.yaml) (`1080×1920 / 96f @ 24fps`, `use_imported_idle: true`):

```bash
cp skills/avatar-pack/examples/project.local_import.yaml ./my_avatar.yaml
# Or start from CLI presets: examples/project.google_gflow.yaml / examples/project.google_gemini.yaml
```

#### Recommended Route 2 (Verified End-to-End): `Aliyun DashScope Wan2.7 Suite` (`aliyun_dashscope`)

Direct API workflow (`DASHSCOPE_API_KEY`) behind TalkAlive's built-in white-suit showroom 9-state pack (`demo-avatar-qwen-showroom`) and beauty livestream 8-state pack (`demo-avatar-qwen-livestream`):

1. **Step 0 Anchor**: Defaults to `wan2.7-image-pro` 2K async Plan B 2-Ref strict role isolation (switchable to `qwen-image-3.0-pro`), backed by `state/jobs.json` crash-safe resumption without double-billing;
2. **Step 1 Start/End-Locked Video**: Defaults to `wan2.7-i2v` (`4s / 1080P`) with built-in **awake-eyes lock**, positive Chinese closed-lip templates, and automatic **`[3:-1]` start/end brightness-jump edge trimming** during `build` / `rebuild`;
3. Copy [`skills/avatar-pack/examples/project.aliyun_dashscope.yaml`](../skills/avatar-pack/examples/project.aliyun_dashscope.yaml) (supports `full_body` / `three_quarter` / `half_body` and all background presets including `green_screen`) for dry-run and generation.

#### Open Model-Agnostic Extension: Plug In Any Open-Source or Commercial Video Model

`skills/avatar-pack` has zero model lock-in. Beyond the two verified routes above, you can freely benchmark any open-source or commercial video model while reusing the same prompts, seam locking, deterministic QA gates, and visual-Agent review loop:
- **Zero-code `local_import`**: Generate start/end-locked silent portrait clips on any platform, local GPU workflow, or ComfyUI and pack them with [`examples/project.local_import.yaml`](../skills/avatar-pack/examples/project.local_import.yaml);
- **Generic `http_template` gateway**: Point [`examples/project.http_template.yaml`](../skills/avatar-pack/examples/project.http_template.yaml) at any external HTTP JSON endpoint (`endpoint_url`, `api_key_env`, request payload);
- **Custom Python Provider (`VideoGenProvider`)**: Implement the standard Protocol to reuse the entire build, verification, adapter, and bake pipeline (including experimental `Wan2.1-VACE-14B` and `MiniMax-H3` references).

> See the full model matrix, preset options, and license boundaries in [`skills/avatar-pack/SKILL.md`](../skills/avatar-pack/SKILL.md) and [`skills/avatar-pack/README.md`](../skills/avatar-pack/README.md) (for non-commercial `QuickTalk` baking, prefer SCRFD `det_10g` 5-point landmarks to keep mouth alignment stable on nodding frames).

---

### Step 4: Build Master Pack, Check Dual QA Gates & Run Visual Review

Run `build` with your spec file (replace `./my_avatar.yaml` with your custom YAML path if named differently):

```bash
avatar-pack build --spec ./my_avatar.yaml --engine musetalk
```

Verify four things before moving on:

1. **Confirm real dynamic `idle` (not static fallback)**:
   Check `./dist/<character_id>_v1/manifest.json` and `qa/qa_report.json` to ensure **`idle_source` is `"raw_dynamic"`** with **no `synth_idle_fallback` warning**;
2. **Confirm both deterministic QA reports pass**:
   `qa/qa_report.json` (24fps BT.709 master, dual I-frames, 12-segment lossless splice) and `qa/adapter_report.json` (25fps adapter & routing) must both report **`PASS`**;
3. **Run visual review (human or multimodal Visual Agent)**:
   Inspect `./dist/<character_id>_v1/qa/splice_verify.mp4` and `qa/seam_contact_sheet.png` across 4 dimensions: identity & sharpness stability, consistent wardrobe with bare wrists (no hallucinated watch/jewelry), direct gaze with closed lips (no teeth), and smooth transitions with zero flicker;
4. **Re-roll flagged states & verify adapter**:
   If only 1–2 states need a fix (e.g., teeth in `happy` or hand glitch in `explain_right`), replace only those raw clips and rebuild them while keeping `anchors/common_anchor.png` frozen:

```bash
# Rebuild only flagged states without drifting the rest of the pack
avatar-pack rebuild --spec ./my_avatar.yaml --only-states happy,explain_right --engine musetalk

# Verify the 25fps adapter gate once all states pass visual review
avatar-pack verify-adapter --pack-dir ./dist/my_avatar_v1 --avatar-id my_avatar --engine musetalk
```

---

### Step 5: Mount & Run Your Custom Avatar in TalkAlive

Pick the mounting path that matches your hardware:

#### Option 5A: Zero-GPU Web Mock Preview & Direct Studio Import (Instant Laptop Evaluation)

> **6 Built-in Royalty-Free Official Sample Packs**: This repository ships **6 complete sample packs** (each with `manifest.json`, `SHA256SUMS`, and `5` narrated `showcase/*.mp4` clips):
> 1. [`assets/demo-avatar/`](../assets/demo-avatar/manifest.json) (Showroom Hostess · `realistic` / `closed_lips` / 25fps / **9 states**)
> 2. [`assets/demo-avatar-male/`](../assets/demo-avatar-male/manifest.json) (Showroom Host · `realistic` / `closed_lips` / 25fps / **9 states**)
> 3. [`assets/demo-avatar-3d/`](../assets/demo-avatar-3d/manifest.json) (Stylized 3D Host · `stylized_3d` / `animated_talk` / 25fps / **9 states**, zero-GPU-bake)
> 4. [`assets/demo-avatar-gflow-livestream/`](../assets/demo-avatar-gflow-livestream/manifest.json) (Warm Studio Livestream Host · `realistic` / `closed_lips` / 25fps / **8 states**)
> 5. [`assets/demo-avatar-qwen-showroom/`](../assets/demo-avatar-qwen-showroom/manifest.json) (White-Suit Presenter · `realistic` / `closed_lips` / 25fps / **9 states**)
> 6. [`assets/demo-avatar-qwen-livestream/`](../assets/demo-avatar-qwen-livestream/manifest.json) (Beauty Livestream Host · `realistic` / `closed_lips` / 25fps / **8 states**)

To preview your custom avatar immediately with `LIPSYNC_BACKEND=mock`:

1. **Recommended**: Launch `./scripts/quickstart.sh` (Windows: `.\scripts\quickstart.bat`), open `http://127.0.0.1:8000/admin#avatars`, and click **Import Pack** to upload your `.zip` pack directly (if generated with `green_screen`, open the **WebGL2 Real-Time Chroma-Key Workbench** to swap backgrounds live);
2. **Or drop-in local swap**: Back up `assets/demo-avatar/` (optional), copy the `25fps` MP4 clips from `./dist/my_avatar_v1/adapters/livetalking/clips_25fps/` into `assets/demo-avatar/` (aligning `manifest.json`), and preview at `http://localhost:8000`.

#### Option 5B: NVIDIA GPU Production Baking & Mounting (MuseTalk 1.5 25fps Live Lip-Sync)

```bash
# 1. Dry-run bake gate (verifies dual PASS reports, engine match, and all SHA-256 digests)
avatar-pack bake \
  --pack-dir ./dist/my_avatar_v1 \
  --avatar-id my_avatar \
  --engine musetalk \
  --dry-run

# 2. Bake all 9 states into ./data/avatars (after downloading ./weights per deployment guide)
avatar-pack bake \
  --pack-dir ./dist/my_avatar_v1 \
  --avatar-id my_avatar \
  --engine musetalk \
  --worker-root ./backends/livetalking \
  --models-dir ./weights \
  --output-dir ./data/avatars
```

Merge `./dist/my_avatar_v1/adapters/livetalking/avatar_emotions.fragment.json` into your emotion config (or save it as `./config/my_avatar.emotions.json`) and wire it into `config/talkalive.local.yaml`:

```yaml
emotions:
  profile_path: "config/my_avatar.emotions.json"
  profile_name: "my_avatar"
```

Restart the GPU worker and TalkAlive runtime (see [Deployment Guide](deployment_en.md)) to go live with your 25fps custom avatar.

---

## 4. FAQ & Real-World Troubleshooting

| Symptom | Root Cause | Fix |
| :--- | :--- | :--- |
| **Idle looks like a frozen "paper cutout" with only faint zoom** | No real dynamic `idle` clip was provided (or `use_imported_idle: false`), triggering **`synth_idle_fallback`** (2D static image breathing synthesis) | Check `idle_source` in `manifest.json` and warnings in `qa/qa_report.json`. Generate a real animated breathing/blinking `idle.mp4`, ensure `use_imported_idle: true`, and re-run `avatar-pack build` until `idle_source == "raw_dynamic"` |
| **Mouth looks blurry or blocky during live speech** | Source photo was a **distant full-body shot with a tiny face** (face width far below 384px), forcing MuseTalk/Wav2Lip to heavily upsample missing facial detail | Retake/crop a **9:16 half-body or chest-up portrait** (`>= 384px` face width at `1080×1920`), verify with `avatar-pack precheck <photo.png> --mode photo`, and regenerate — post-hoc upscaling cannot recover missing facial pixels |
| **Visible flash, snap, or color shift between state switches** | ① Clips were generated without **start/end same-image locking**; ② skipped `avatar-pack build` (BT.709 + 10-frame `seamlock`); or ③ swapped `anchor.png` during a partial rebuild | Lock both start and end frames to the same `anchor.png`; always run `avatar-pack build` for BT.709 + `seamlock` + dual I-frames; use `avatar-pack rebuild --only-states <state>` to keep `common_anchor.png` frozen |
| **Teeth appear during closed-lip clips, or a random watch appears on the wrist** | Video model improvised a toothy smile or wrist accessory, or the source portrait already had teeth/jewelry | Start from a **closed-lip, bare-wrist** source photo; keep the closed-lip & accessory blacklist constraints from `prompts_9states.json`; re-roll only the affected state and run `avatar-pack rebuild --only-states <state>` |
| **`avatar-pack bake` exits with code `2` and refuses to bake** | Hard bake gate failed: `qa_report.json` or `adapter_report.json` is not `PASS`, `--engine` mismatches the exported adapter, or a clip was modified manually (SHA-256 mismatch) | Never manually overwrite files inside `clips/` or `clips_25fps/`. Update raw inputs, re-run `avatar-pack build` or `avatar-pack rebuild --only-states ...`, confirm `verify-adapter` passes, then run `bake` |

---

## Related Docs

- **Full Skill Specification & Model Matrix**: [`skills/avatar-pack/SKILL.md`](../skills/avatar-pack/SKILL.md) · [`skills/avatar-pack/README.md`](../skills/avatar-pack/README.md)
- **Full Usage Guide (6 Slots & Scheme A `[emo:*]` Tuning)**: [`docs/usage_en.md`](usage_en.md)
- **Full Deployment Guide (CPU / NVIDIA GPU / Weights / Public WebRTC)**: [`docs/deployment_en.md`](deployment_en.md)
