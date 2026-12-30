# TalkAlive `avatar-pack` CLI — Model-Agnostic 9-State Foundation Pack

> **Quick Links**: [Concise English Quick Start (`README_EN.md`)](./README_EN.md) · [Agent Skill Spec (`SKILL.md`)](./SKILL.md)

`skills/avatar-pack` is TalkAlive's **model-agnostic 9-state digital human foundation pack**:

- **Verified & Recommended Route (1-Photo Reproducible)**: Currently the **only visually verified recommended generation route** is **`Google Omni 1.2 Flash`** (Google Flow Frames / Vertex AI, start/end same-image hard lock, `4s / 9:16`, used to build TalkAlive's official female 9-state Demo), packaged directly via `examples/project.local_import.yaml`.
- **Experimental / Community Extensible Ecosystem**: Standard `VideoGenProvider` Protocol, `http_template` gateway adapter, and zero-cost `local_import` let you plug in and benchmark any open-source or commercial video generation model while reusing the same 9-state prompt spec, real-dynamic-`idle`-first pipeline, deterministic `ffprobe` / lossless-splice QA gates, and multimodal visual-Agent review loop. Experimental reference specs (`examples/project.wan_vace.yaml`, `examples/project.minimax_h3.yaml`) are kept for benchmarking and are **pending final visual verification**.

- Full Chinese/bilingual specification, appearance whitelist / accessory blacklist, and visual-Agent review workflow: see [SKILL.md](./SKILL.md).

> 🔜 **Coming Next Release**: Visually verified **stable open-source + commercial multi-model `avatar-pack` Skill presets** (covering both local open-source models and mainstream commercial cloud APIs for reliable 1-photo out-of-the-box generation; individual models will ship as verified presets only after final on-device visual sign-off).

## Dual-Mode Support: `realistic` vs. `stylized_3d` (3D Cartoon / IP)

Set `avatar_style` in your project YAML to switch cleanly between photorealistic human avatars and 3D cartoon / blind-box IP characters (see `examples/project.aliyun_stylized_3d.yaml`):

| Dimension | `realistic` *(default)* | `stylized_3d` *(3D Cartoon / IP)* |
| :--- | :--- | :--- |
| **Step 0 anchor refs** | 2-Ref / 3-Ref with built-in 7.5-head `standard_template.jpg` | **Never injects `standard_template.jpg`**; 1-Ref `[source_photo]` (2-Ref with custom `background_image`) |
| **Accessories & look** | Bare wrists, no watches/jewelry, real skin fidelity | Preserves 100% original head-to-body ratio, 3D PBR shading & **all** character accessories/prints (goggles, wristbands, gloves, logos) |
| **Safe-box framing** | `full_body`: 92% H, 4% top/bottom | **Tier A dual-axis safe box**: `full_body` `H ≤ 76%`, `W ≤ 68%`, bottom `8%`, sides `≥ 16%`, top `≥ 16%`; `half_body` `W ≤ 72%`, top `≥ 12%` |
| **Master FPS / frames** | **No frame-count or FPS cap** (default `24fps` / `96f` for backward compatibility, `120f` for `wan2.2-kf2v-flash`); accepts any positive FPS (`25/30/60`, etc.) or `fps: null` (native), and `frames: null` (per-clip variable length, lower bound `>= 2`) | **No frame-count or FPS cap** (default `30fps` to avoid 30→24fps stutter); accepts any positive FPS (`24/25/30/48/50/60`, etc.) or `fps: null` (native), and `frames: null` (per-clip variable length, e.g. 60fps / 8s = 480f, lower bound `>= 2`) |
| **Lip mode (`lip_mode`)** | `auto` → `closed_lips` (all 9 states closed; `lip_sync_required: true`) | `auto` → `animated_talk` (`idle`/`thinking` closed-lip smile; other 7 states talk `0.40s–3.00s` & close lips `3.20s–3.40s`; `lip_sync_required: false`; overridable to `closed_lips`) |
| **QA gates & adapter** | CV face check + Haar `mouth_closure` active; converts to `25fps` **only in the LiveTalking adapter export** (MuseTalk / QuickTalk / Wav2Lip align 1 video frame per 2 frames of 50Hz audio features — a clock constraint, not a GPU compute limit), with **no total-frame cap and per-state variable length** | Skips human CV face rejection & Haar `mouth_closure` (`SKIPPED`); keeps `background_check`, `tail_convergence`, 3-frame `seamlock`, 12-segment lossless splice (arbitrary consistent FPS & variable-length cumulative boundary offsets); no GPU lip-sync so no `25fps` conversion needed (`build` skips adapter by default; `--with-adapter` or `export-adapter` still supported) |

## Pluggable Scene Presets & `/grill-me` Guided Intake (Zero Blind Retries)

Before uploading any photo or calling a paid model, the Agent runs a **`/grill-me`-style one-question-at-a-time interview** (auto-skipping anything already answered or irrelevant, marking recommended defaults, and letting the user reply *"default"* / `其余默认` at any point to fill the rest). Nothing is uploaded or billed until explicitly approved:

1. **Q1 Scene preset (`scene_preset`)**: `① showroom_presenter` (Showroom / Presenter, **default**, bundles a 100% royalty-free official `standard_template.jpg` under `resources/scenes/showroom_presenter/`; future scenes drop into `resources/scenes/<id>/` with zero core code changes; inspect with `avatar-pack scenes`).
2. **Q2 Display & background (`background_preset` / `background_image`)**: `① showroom_bright` / `studio_light` (**recommended default** for general web & video demos) / `② hologram_pure_black` (`#000000`, transparent hologram screens only; pair with light/mid-tone outfits) / `③ hologram_dark` / `④ studio_white` / `⑤ custom background_image`.
3. **Q3 Framing, pose & fill ratio**: `① full_body_natural` (**default**, 0° straight-on, feet flat, arms slightly clear of torso) / `② full_body_folded` (concierge folded hands) / `③ half_body_desk` (livestream seated desk pose, both hands visible) / `④ half_body_relaxed` (7/10 standing/seated half-body) / `⑤ custom pose_description` (1 sentence). Full-body framing defaults to **`4% / 92% / 4%`** (top headroom / head-to-sole fill / bottom footroom) and accepts any custom triplet summing to `100%` (e.g. `6% / 88% / 6%` or `8% / 84% / 8%`).
4. **Q4 Source photo & anchor mode (`anchor_mode`)**: `① generate` (upload 1 clear frontal photo; automatically routes `dark_templates` for hologram backgrounds and `templates` for bright/white/custom backgrounds) / `② upload` (reuse an existing compliant 9:16 anchor; skips Q2 & Q5) / `③ cast` (**zero-source-photo virtual character casting** — describe style/outfit in 1 sentence or pick a preset, automatically skips Q5, previews the compiled summary first, and outputs a **4-up candidate grid** for selection before any 9-state or video run).
5. **Q5 Commercial finish (`portrait_finish`, skipped in `upload` / `cast`)**: `① showroom` (**recommended default**: refined luminous skin texture, reduced fatigue, strict facial bone-structure fidelity) / `② natural` (relight & background only).
6. **Q6 Provider channel & budget gate**: `① Google Flow nano3` ($0 cash, 2K 3-Ref `[user_photo, standard_template.jpg, relight_backdrop]`) / `② Aliyun DashScope Wan2.7 suite (wan2.7-image-pro + wan2.7-i2v)` (2K async Plan B 2-Ref strict role-isolation `[user_photo, standard_template.jpg]`, switchable to `qwen-image-3.0-pro` / `wan3.0-video-prime`) / `③ Google Gemini API` — explicitly confirming that **Step 0 stops at `AWAITING_ANCHOR_REVIEW`** before any video generation.

### Zero-Photo Virtual Character Casting (`cast`) & Deterministic Framing Alignment

Pure text-to-image models naturally drift **±5%–10%** in vertical character height even when percentages are written in the prompt. Use the 4-layer decoupled compiler `demo_casting_prompt()` together with `normalize_fullbody_framing()` to lock framing across any provider and any background (including `showroom_bright`):

| Layer | Config / Parameter | Available Values |
| :--- | :--- | :--- |
| **1. Persona** | `archetype` or `subject_description` | Built-in presets: `showroom_female`, `showroom_male`, `livestream_female`, `stylized_3d_adult` — or any 1-sentence description |
| **2. Pose & Framing** | `pose_preset` / `pose_description` + `framing_ratios` | `full_body_natural` (default), `full_body_folded`, `half_body_desk`, `half_body_relaxed`; default `framing_ratios=(0.04, 0.92, 0.04)` (customizable, must sum to `1.0`) |
| **3. Background** | `background_preset` | `showroom_bright` (default), `studio_light`, `livestream_warm`, `hologram_pure_black`, `hologram_dark` |
| **4. Immutable Hard Base** | `demo_casting_hard_base` | `9:16` vertical, 85mm 3:1 sculpted light, rested refined skin, direct eye contact, closed lips (zero teeth), **zero watch / bracelet / ring / necklace / brooch**, no text or watermarks |

```python
from avatar_pack.anchor import normalize_fullbody_framing
from avatar_pack.prompts import demo_casting_prompt, load_prompts

prompts = load_prompts()

# 1. Compile 4-layer casting prompt (default 4% / 92% / 4% full-body ratio)
prompt = demo_casting_prompt(
    prompts,
    background_preset="showroom_bright",
    pose_preset="full_body_natural",
    subject_description="28-year-old East Asian male presenter in a navy tailored suit",
    framing_ratios=(0.04, 0.92, 0.04),  # optional; e.g. (0.06, 0.88, 0.06) for looser margin
)

# 2. After generating 4 candidate images, align every candidate deterministically
#    (aspect-preserving crop + edge-replicate padding, works on any background)
report = normalize_fullbody_framing(
    "candidate_A.jpg",
    "candidate_A_aligned.png",
    headroom_ratio=0.04,
    target_fill_ratio=0.92,
    footroom_ratio=0.04,
)
print(report["aligned"], report["target_pct"])  # True [4.0, 92.0, 4.0]
```

> Always stop after aligning the 4 candidates for human visual review (`AWAITING_ANCHOR_REVIEW`). Never derive 9-state keyframes or start video generation until the user selects a final anchor.

### Production Stability Hardening (P0 + P1)

- **Natural `idle→idle` round-trips & lossless silent clips**: Always lock start and end frames to `idle.png` and strip audio losslessly (`ffmpeg -c:v copy -an`) — never use `idle→pose` + ping-pong reverse looping.
- **Per-pixel motion-gated `seamlock`**: Prevents double-arm ghosting on non-black backgrounds while keeping pure-black protection and `DEFAULT_BLEND_FRAMES = 3` (use `seam_lock_frames=10` only on clips that naturally return to `idle`).
- **Auto `[3:-1]` edge trim for `wan2.7-i2v`**: Automatically removes the provider's `+3.1` start/end brightness jump when `video_model == "wan2.7-i2v"` and `nb_frames >= 24` (disable via `auto_edge_trim=False` or explicit `trim_start`/`trim_end`).
- **4 new structured QA checks** (downsampled `max_side=270` for low-memory speed): `check_video_black_frames`, `check_video_boundary_speed`, `check_video_loop_and_freeze`, and `check_animated_talk_mouth_window` (advisory findings reported in `qa_warnings` / `warned_states`).
- **Mandatory `manifest.json` in `SHA256SUMS`**: Use `avatar_pack.manifest.write_sha256sums` / `verify_sha256sums` for packaging and release checks.
- **Prompt & provider guardrails**: Built-in anti-wrist-spin constraints on `explain` / `explain_base` / `showroom_presenter` / `livestream_host`; restrained mouth-shape rules for `stylized_3d`; `google_gflow` capped at `720p` native with 25–28 adult proportions recommended for 3D avatars.

Check the photo visually for one clear, unobstructed face. Stop on ambiguous identity, severe blur, occlusion or an input failure. Preserve recognizable features, build, clothing and markings. Run these checks with your own paths:

```bash
avatar-pack scenes --json
avatar-pack precheck ./source_photo.jpg --mode source
avatar-pack anchor-prompt --spec ./project.aliyun_anchor.yaml --json
avatar-pack images --spec ./project.aliyun_anchor.yaml --dry-run
```

Only after explicit approval, run `avatar-pack images --spec ./project.aliyun_anchor.yaml --confirm-brief` once.
- **Aliyun DashScope (`project.aliyun_anchor.yaml`)**: defaults to `wan2.7-image-pro` via async `/api/v1/services/aigc/image-generation/generation` (`X-DashScope-Async: enable`, `size="2K"`, `n=1`, `prompt_extend=false`, `watermark=false`; switching to `qwen-image-3.0-pro` preserves its `1530*2720`, `seed=42`, `enable_thinking=true` parameters) with `state/jobs.json` `task_id` resumption so timeouts never double-bill. Supports 1–3 reference images; defaults to **Plan B 2-Ref strict role-isolation `[source_photo, standard_template.jpg]`** (Image 1 locks identity + full outfit/pants/shoes; Image 2 supplies only 5600K 3:1 sculpted lighting & 9:16 pose/framing), keeping `anchors/anchor_master.png` (~`1535×2730`) untouched and framing `anchors/anchor.png` to ~92% pure `#000000` (or clean `#FFFFFF`).
- **Google Flow (`project.google_gflow.yaml`) / Gemini (`project.google_gemini.yaml`)**: supports `nano3` (`--thinking-level high`) and `gflow 0.119.0` `.jpg/.jpeg/.webp` output auto-conversion to `.png`; automatically assembles **3-Ref `[source_photo, standard_template.jpg, relight_backdrop]`** (T2 `natural_hands` / T3 `folded_hands`) + `postprocess_hologram_anchor` for hologram dark/black backgrounds, and 2-Ref for white/light studio backgrounds.
- Stop at `AWAITING_ANCHOR_REVIEW`. Only for a previously selected `sample` or `pack`, get separate approval before `videos --only-states welcome --confirm-anchor`, then `videos --confirm-sample`. Estimates are per stage. Check [DashScope parameters](https://help.aliyun.com/zh/model-studio/qwen-image-generation-and-editing-api-reference) and [regional pricing](https://help.aliyun.com/zh/model-studio/qwen-image-3-0-pro) before submitting.

## Video Generation Model Matrix (Verified vs. Experimental / Community Extensible)

### Verified & Recommended

| Model / Gateway | Status | Start/End Lock | Access / API Requirement | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **`Google Omni 1.2 Flash` (Google Flow Frames / Vertex AI)** | **Verified & Recommended · Official Female 9-State Demo Model** (one-click pack via `local_import` / `http_template`, see `examples/project.local_import.yaml`) | Native start/end same-image hard lock (Google Flow Frames mode 3–10s; official sample `4s / 9:16`) | Google Flow / Vertex AI | Proven reference route behind `assets/demo-avatar/` |

### Experimental / Community Extensible — Open-Source Local GPU *(Pending Final Visual Verification)*

| Model | Status | Start/End Lock | Pose Control | VRAM / Hardware | License Boundary |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`Wan2.1-VACE-14B` (+ LightX2V 4-step)** | **Experimental** (`examples/project.wan_vace.yaml`, pending final visual verification) | Yes (`src_mask` hard lock) | Yes (DWPose + zero-pose mannequin) | 48–80 GB VRAM (or offload) | **Apache-2.0** |
| **`Wan2.2-VACE-Fun-A14B`** | Experimental / active validation | Yes (VACE conditioning) | Yes (pose / depth / control video) | 48–80 GB VRAM (MoE) | **Apache-2.0** |
| **`LTX-2 / LTX-2.5 (22B)`** | Experimental / active validation | Yes (keyframe conditioning) | Optional Control / LoRA | 24–48 GB+ VRAM | Community license (free `< $10M` annual revenue) |
| **`MiniMax-H3 Open Weights (FL2VA / Ref2VA)`** | Experimental / active validation | Yes (FL2VA) | Prompt + reference conditioning | 48–80 GB+ VRAM | Community license (regional restrictions apply) |
| **`HunyuanVideo 1.5`** | Community extensible (`http_template` / custom Provider / `local_import`) | Workflow-dependent | Plugin-dependent | 24–48 GB+ VRAM | Community license (regional restrictions apply) |

### Experimental / Community Extensible — Commercial Cloud / Hosted & Subscription Adapters *(Pending Final Visual Verification)*

Run `avatar-pack presets [--json]` to inspect all built-in presets and their `verified | experimental` status. All cloud/subscription presets default to `review: true` (anchor facial sign-off before 9-state video), `stage_images` anchor-only mode (1 Step 0 image by default), `state/jobs.json` async anti-duplicate-billing ledger (`POST retries=0`, crash resume polls `GET` only), and `--max-cost-usd` budget hard gate.

| Preset / Model | Status | Step 0 Image Default | Step 1 Video Default | Access / Auth & Key Notes |
| :--- | :--- | :--- | :--- | :--- |
| **`aliyun_dashscope`** (`examples/project.aliyun_dashscope.yaml`) | **Experimental** | `wan2.7-image-pro` *(live-verified default, async 2K Plan B 2-Ref anti-bleed; switchable: `qwen-image-3.0-pro`, `qwen-image-2.0-pro`, `wan2.6-image`)* | `wan2.7-i2v` (`4s / 1080P` unified async API with pure-Chinese positive closed-lip prompt; switchable: `wan3.0-video-prime`, `wan3.0-video`, or legacy 5s `wan2.2-kf2v-flash` auto `frames=120`) | `DASHSCOPE_API_KEY`; strict `region: cn \| intl` separation + optional `workspace_id` / `base_url`; RGB in-memory data URI (auto JPEG q95 > 7 MB); deterministic dark-cavity + bright-teeth `mouth_closure` gate |
| **`google_gemini`** (`examples/project.google_gemini.yaml`) | **Experimental** | `gemini-nano-banana-3` (`2K 9:16` -> local `LANCZOS4` `1080×1920`; switchable: `gemini-3-pro-image`, `gemini-3.1-flash-image`) | `gemini-omni-1.2-flash` (`4s / 1080P` Interactions API) | `GEMINI_API_KEY` (AI Studio Paid Tier, single key for image + video) or `backend: vertex_adc`. **`VERTEX_API_KEY` (Vertex Express Mode) is image-only and blocked in `doctor` & `videos --dry-run`.** |
| **`google_gflow`** (`examples/project.google_gflow.yaml`) | **Experimental** | `nano3` *(recommended, auto `--thinking-level high`; aliases: `nano2`, `nano-2.1`, `nano-pro`, `nano2-lite`, `imagen4`; auto-converts `gflow 0.119.0` `.jpg` outputs to `.png`)* | `omni-1.2-flash` (`4s / 9:16`) | **Google AI Pro/Ultra personal subscription local cost-saving adapter** via local `gflow` CLI (`shell=False`); inject `GFLOW_PROFILE` / `GFLOW_PROJECT` / `GFLOW_CLI_MAX_CREDITS` via YAML or env |
| **`MiniMax H3 API`** | **Experimental** (`examples/project.minimax_h3.yaml`, pending final visual verification) | Reuse local anchor/photo | `MiniMax-H3` (`first_frame` + `last_frame`) | `MINIMAX_API_KEY` (`intl` `api.minimax.io` & `cn` `api.minimax.cn`) |
| **`Kling 2.6 / 3.0`** | Community extensible (`http_template` / custom Provider / `local_import`) | Custom | Native `image` + `image_tail` | Kling API Key |
| **`Seedance 2.0 / 2.5`** | Community extensible (`http_template` / custom Provider / `local_import`) | Custom | Start/end frame (Volcengine Ark / BytePlus) | Ark / BytePlus API Key |
| **`Runway Gen-4.5 / Act-Two`** | Community extensible (`http_template` / custom Provider / `local_import`) | Custom | Keyframe / Act-Two performance transfer | Runway API Key |
| **`fal.ai` / `Replicate`** | Community extensible (`http_template` / custom Provider / `local_import`) | Custom | Upstream model dependent | Gateway API Key |

- **Step 0.0 — Agent Visual Hard Intake Gate (Zero Wasted Generation)**:
  - Before invoking any image or video generation model, the Agent **must visually inspect** the user's photo against the 6-point checklist (single clear subject & sharpness, frontal/near-frontal angle, unobstructed eyes/mouth, balanced exposure & authentic likeness, framing-goal compatibility such as flagging headshot-only input when `full_body` is requested, and direct-upload readiness) and issue one of three verdicts:
    - `PASS_DIRECT`: already a compliant 9:16 anchor (may go straight to `upload`, or optionally run Step 0 polish/re-frame/custom background);
    - `PASS_FOR_STEP0`: clear single face suitable for Step 0 studio polish (list issues to fix, confirm the 3 choices below, then generate);
    - `REJECT`: hard stop with zero generation cost (multi-person ambiguity, severe blur/low-res, extreme profile/tilt, sunglasses/mask/hand occluding eyes/mouth, extreme backlight/blown highlights/crushed shadows, or heavy distortion/cartoonization) — explain exact defects and how to retake.
  - Run `avatar-pack precheck <raw_photo> --mode source` as an objective mechanical aid (minimum resolution, sharpness, exposure, optional CV single-face/angle check returning `verdict: pass_for_step0 | reject`; never replaces Agent visual inspection).
- **Step 0 — Anchor Image Preparation (3 User-Selectable Choices)**:
  1. **Anchor Source (`anchor_mode: auto | upload | generate`)**:
     - `upload`: supply an already-compliant 9:16 portrait via `provider.anchor_image` and pass `avatar-pack precheck <anchor.png> --mode anchor`.
     - `generate`: start from any raw `source_photo`; fixed prompts enforce **Priority 1 strict facial bone-structure & likeness fidelity** (zero face-swap, zero generic influencer face, zero plastic beauty-filter smoothing) + **Priority 2 commercial studio on-camera polish** (softbox key light, subtle eye catchlights, hair rim light, natural skin texture & radiance, tamed flyaways, neat collar/posture, warm closed-lip slight smile).
  2. **Framing Ratio (`framing: full_body | half_body`)**:
     - `full_body` (**Compact High-Impact 92%–94% Framing**): 9:16 `1080×1920`, standing figure fills **`92%–94%`** of vertical frame height, tight top headroom strictly **`3%–5%`**, complete shoes visible with **`3%–5%`** bottom margin, native face height **`~190–210 px`** (`>= 95 px` at `540×960`). Under `hologram_pure_black` / `hologram_dark`, omits floor-horizon and ground shadows to keep transparent hologram backgrounds pure.
     - `half_body` (**Waist / Mid-Chest Up**): 9:16 `1080×1920`, centered upper-body framing with **`~10%–12%`** headroom, full shoulder/gesture zone, native face width **`>= 384 px`** (ideal `>= 512 px`).
  3. **Background (`background_preset` or custom `background_image`)**:
     - `hologram_pure_black` (**default**, transparent LCD/OLED hologram displays): solid pure pitch-black `#000000` seamless void (zero glow/gradient/haze/floor/horizon/shadow) + subtle crisp cool-white rim/edge separation light along hair, shoulders, outer sleeves, dark trousers, and shoes.
     - `hologram_dark` (dark-studio hologram): deep dark void smoothly fading to `#000000`–`#050B14` with zero horizon split, subtle deep-navy backlight glow behind subject + dual rim light.
     - `studio_light`: upscale static light blue-gray to neutral-gray gradient studio backdrop with soft bokeh falloff.
     - Custom `background_image` (backward-compatible with `stage_background`): reference order `[source_photo, background_image]` with seamless perspective/lighting integration (`custom_background_prompt`).
  - Run `avatar-pack anchor-prompt --source-photo <raw.jpg> --framing <full_body|half_body> [--background-preset <hologram_pure_black|hologram_dark|studio_light>] [--background-image <bg.png>] --json` to emit deterministic routing, `framing_spec`, `background_preset`, reference order, sculpted 85mm 3-point lighting positive prompt, and anti-plastic/anti-face-drift negative constraints. Always pass `precheck` and confirm facial likeness (`review: true` / `--confirm-anchor`) before generating 9-state videos.
- **Real dynamic `idle` by default**: Both cloud generation (`avatar-pack videos`) and `local_import` (`use_imported_idle: true` by default) prioritize a real animated `idle` clip with natural blinking and breathing. Falling back to 2D static `synth_idle` is explicitly flagged as `idle_source: "synth_idle_fallback"` with loud warnings in CLI stderr, `build_report`, and `qa/qa_report.json`.
- **Source-photo `precheck` framing guidance**: Run `avatar-pack precheck <photo.png>` before generating to verify 9:16 portrait orientation, minimum resolution (`>= 720×1280`, recommended `1080×1920`), and half-body/chest-up framing (avoid distant full-body tiny-face shots that cause MuseTalk lip-sync blur).
- **Code-layer verification (`verify`) — zero fragile pixel heuristics, zero third-party face-ID weights**:
  1. `ffprobe` stream & container hard specs: configurable resolution (default `1080×1920`, or `720×1280` for Wan VACE), any consistent positive FPS (default `24fps` for `realistic`, `30fps` for `stylized_3d`, or native via `fps: null`), unlimited fixed or variable-length frame counts (`>= 2`, including `4n+1` such as `73` frames or `>5s` clips), H.264 High, `yuv420p`, `bt709`, `-bf 0`, no audio, `faststart` (`moov` before `mdat`), and dual endpoint keyframes `[0, N-1]`.
  2. 12-segment lossless concat (`ffmpeg -c copy`) with exact total-frame count and cumulative boundary keyframe integrity for both fixed-length and variable-length packs (including `ffprobe 4.4.2` SEI compatibility).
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

# Step 0: Prepare compliant 9:16 anchor (Path A: upload existing anchor; Path B: generate from raw photo + optional background_image)
avatar-pack anchor-prompt --source-photo ./raw_photo.jpg --json
avatar-pack anchor-prompt --source-photo ./raw_photo.jpg --background-image ./my_bg.png --json
avatar-pack precheck ./anchor.png --mode anchor

# Verified Recommended Route: Google Omni 1.2 Flash (or any start/end-locked 1080p/96f clips via local_import)
avatar-pack build --spec ./skills/avatar-pack/examples/project.local_import.yaml
avatar-pack verify --pack-dir ./dist/demo_v1 --prefix demo
avatar-pack verify-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk --dry-run

# Experimental (pending final visual verification): Local Wan2.1-VACE-14B (720x1280, 73f @ 24fps -> 76f @ 25fps)
python -m pip install -r skills/avatar-pack/scripts/wan_vace/requirements.txt
python scripts/download_weights.py --engine wan-vace-14b
python scripts/download_weights.py --engine dwpose
python skills/avatar-pack/scripts/wan_vace/run_vace_9states.py --character-id demo --anchor ./anchor.png --mannequin-dir ./raw_mannequins --output-dir ./vace_outputs
avatar-pack doctor --spec ./skills/avatar-pack/examples/project.wan_vace.yaml
avatar-pack build --spec ./skills/avatar-pack/examples/project.wan_vace.yaml

# List built-in presets (verified | experimental)
avatar-pack presets --json

# Experimental: Aliyun DashScope (Domestic Flagship: wan2.7-image-pro + wan2.7-i2v)
export DASHSCOPE_API_KEY="your-dashscope-key"
avatar-pack doctor --spec ./skills/avatar-pack/examples/project.aliyun_dashscope.yaml
avatar-pack images --spec ./skills/avatar-pack/examples/project.aliyun_dashscope.yaml --dry-run
avatar-pack videos --spec ./skills/avatar-pack/examples/project.aliyun_dashscope.yaml --dry-run --max-cost-usd 8.0

# Experimental: Google Gemini API (Overseas Flagship: gemini-nano-banana-3 + gemini-omni-1.2-flash)
export GEMINI_API_KEY="your-ai-studio-paid-key"
avatar-pack doctor --spec ./skills/avatar-pack/examples/project.google_gemini.yaml
avatar-pack images --spec ./skills/avatar-pack/examples/project.google_gemini.yaml --dry-run
avatar-pack videos --spec ./skills/avatar-pack/examples/project.google_gemini.yaml --dry-run --max-cost-usd 10.0

# Experimental: Google Flow CLI (Google AI Pro/Ultra Personal Subscription Local Cost-Saving Adapter)
export GFLOW_PROFILE="your-profile"
export GFLOW_PROJECT="your-flow-project-id"
export GFLOW_CLI_MAX_CREDITS="50"
avatar-pack doctor --spec ./skills/avatar-pack/examples/project.google_gflow.yaml
avatar-pack images --spec ./skills/avatar-pack/examples/project.google_gflow.yaml --dry-run
avatar-pack videos --spec ./skills/avatar-pack/examples/project.google_gflow.yaml --dry-run

# Experimental (pending final visual verification): Cloud MiniMax H3 API
export MINIMAX_API_KEY="your-minimax-api-key"
avatar-pack doctor --spec ./skills/avatar-pack/examples/project.minimax_h3.yaml
avatar-pack images --spec ./skills/avatar-pack/examples/project.minimax_h3.yaml
avatar-pack videos --spec ./skills/avatar-pack/examples/project.minimax_h3.yaml
avatar-pack build  --spec ./skills/avatar-pack/examples/project.minimax_h3.yaml
```
