"""Tests for TalkAlive v0.2.1 static Live Demo bundle (incl. BYOK), Pinokio scripts, Dockerfile, and CI workflows."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import yaml

from scripts.build_live_demo import build_live_demo

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_build_live_demo_packages_all_nine_states(tmp_path: Path) -> None:
    out_dir = tmp_path / "_site"
    summary = build_live_demo(out_dir, repo_root=REPO_ROOT)

    assert summary["state_count"] == 9
    assert (out_dir / "index.html").is_file()
    assert (out_dir / "live-demo.js").is_file()
    assert (out_dir / "web" / "emotion-controller.js").is_file()
    assert (out_dir / "web" / "webrtc-client.js").is_file()
    assert (out_dir / "config" / "emotions.default.json").is_file()
    assert (out_dir / "assets" / "demo-avatar" / "manifest.json").is_file()
    assert (out_dir / ".nojekyll").is_file()

    manifest = json.loads((out_dir / "assets" / "demo-avatar" / "manifest.json").read_text(encoding="utf-8"))
    for state_key, entry in manifest["states"].items():
        clip_path = out_dir / "assets" / "demo-avatar" / entry["video"]
        assert clip_path.is_file(), f"Missing clip for {state_key}: {clip_path}"

    showcase_clips = summary.get("showcase_clips", [])
    assert len(showcase_clips) == 24
    for clip_name in showcase_clips:
        assert (out_dir / "assets" / "demo-avatar" / "showcase" / clip_name).is_file()

    # Male V2 9-state pack + 24 spoken showcase clips (incl. 3x explain variants) must also be bundled alongside default female pack
    assert "female" in summary["avatars"] and "male" in summary["avatars"]
    male_manifest_path = out_dir / "assets" / "demo-avatar-male" / "manifest.json"
    assert male_manifest_path.is_file()
    male_manifest = json.loads(male_manifest_path.read_text(encoding="utf-8"))
    assert len(male_manifest["states"]) == 9
    for state_key, entry in male_manifest["states"].items():
        clip_path = out_dir / "assets" / "demo-avatar-male" / entry["video"]
        assert clip_path.is_file(), f"Missing male clip for {state_key}: {clip_path}"

    male_showcase_src_clips = sorted(
        p.name for p in (REPO_ROOT / "assets" / "demo-avatar-male" / "showcase").glob("*.mp4")
    )
    assert len(male_showcase_src_clips) == 24
    male_showcase_clips = summary["avatars"]["male"].get("showcase_clips", [])
    assert len(male_showcase_clips) == 24
    assert male_showcase_clips == male_showcase_src_clips
    for clip_name in male_showcase_clips:
        assert (out_dir / "assets" / "demo-avatar-male" / "showcase" / clip_name).is_file()


def test_pinokio_manifest_and_scripts_are_valid() -> None:
    meta = json.loads((REPO_ROOT / "pinokio.json").read_text(encoding="utf-8"))
    assert meta["title"] == "TalkAlive"
    assert (REPO_ROOT / meta["icon"]).is_file()

    # Validate CommonJS syntax and Pinokio 3.7 menu state transitions using Node.js
    node_check = r"""
const pinokio = require('./pinokio.js');
const install = require('./install.js');
const start = require('./start.js');
const update = require('./update.js');
const reset = require('./reset.js');

if (!pinokio.version || typeof pinokio.menu !== 'function') {
  throw new Error('Invalid pinokio.js export');
}
if (!Array.isArray(install.run) || !install.run.length) throw new Error('Invalid install.js');
if (start.daemon !== true || !Array.isArray(start.run)) throw new Error('Invalid start.js');
if (!Array.isArray(update.run) || !update.run.length) throw new Error('Invalid update.js');
if (!Array.isArray(reset.run) || !reset.run.length) throw new Error('Invalid reset.js');

(async () => {
  const notInstalledMenu = await pinokio.menu({}, {
    exists: () => false,
    running: () => false,
    local: () => ({}),
  });
  if (notInstalledMenu[0].href !== 'install.js') throw new Error('Expected install.js when uninstalled');

  const readyMenu = await pinokio.menu({}, {
    exists: (p) => p === 'env',
    running: () => false,
    local: () => ({}),
  });
  if (readyMenu[0].href !== 'start.js') throw new Error('Expected start.js when installed');

  const runningMenu = await pinokio.menu({}, {
    exists: (p) => p === 'env',
    running: (s) => s === 'start.js',
    local: () => ({ url: 'http://127.0.0.1:42001' }),
  });
  if (runningMenu[0].href !== 'http://127.0.0.1:42001') throw new Error('Expected Open Web UI link');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    res = subprocess.run(
        ["node", "-e", node_check],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Pinokio node validation failed: {res.stderr}"


def test_dockerfile_and_github_workflows_valid() -> None:
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in dockerfile
    assert "uvicorn" in dockerfile
    assert "LIPSYNC_BACKEND=mock" in dockerfile
    assert "weights" not in dockerfile.lower().split("zero model weights")[-1] or "COPY weights" not in dockerfile

    pages_wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8"))
    assert "jobs" in pages_wf and "build" in pages_wf["jobs"] and "deploy" in pages_wf["jobs"]

    docker_wf = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "docker-publish.yml").read_text(encoding="utf-8")
    )
    assert "jobs" in docker_wf and "build-and-push" in docker_wf["jobs"]
    assert docker_wf["env"]["REGISTRY"] == "ghcr.io"

    ci_wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    on_block = ci_wf.get("on") or ci_wf.get(True)
    assert "main" in on_block["push"]["branches"]
    assert "main" in on_block["pull_request"]["branches"]
    assert "test-python" in ci_wf["jobs"] and "test-node" in ci_wf["jobs"]
    py_steps = "\n".join(str(s.get("run", "")) for s in ci_wf["jobs"]["test-python"]["steps"])
    node_steps = "\n".join(str(s.get("run", "")) for s in ci_wf["jobs"]["test-node"]["steps"])
    assert "ffmpeg" in py_steps
    assert "skills/avatar-pack" in py_steps
    assert "pytest" in py_steps
    assert "node --test tests/test_emotion_controller.mjs" in node_steps


def test_live_demo_byok_mode_and_memory_only_key_guard(tmp_path: Path) -> None:
    out_dir = tmp_path / "_site"
    build_live_demo(out_dir, repo_root=REPO_ROOT)

    # Dual-page A+B outputs must all exist with theme.css & exact ?v= cache-busting
    for rel in (
        "index.html",
        "home.js",
        "studio.html",
        "studio/index.html",
        "theme.css",
        "catalog.json",
        "catalog.schema.json",
        "catalog.js",
        "voice-session.js",
        "live-demo.js",
    ):
        assert (out_dir / rel).is_file(), f"Missing bundled file: {rel}"
    assert not (out_dir / "compare.js").exists()

    index_html = (out_dir / "index.html").read_text(encoding="utf-8")
    assert "./theme.css?v=" in index_html
    assert "./home.js?v=" in index_html
    assert "studio.html" in index_html
    assert "data-cli-allowlist" in index_html
    assert "view=compare" not in index_html
    assert "同态" not in index_html

    html = (out_dir / "studio.html").read_text(encoding="utf-8")
    assert "./theme.css?v=" in html
    assert "./live-demo.js?v=" in html
    assert "viewCompareBtn" not in html
    assert "compareView" not in html
    assert "同态" not in html
    js = (out_dir / "live-demo.js").read_text(encoding="utf-8")
    assert "compare.js" not in js

    # Guard against cache-buster regex corrupting './catalog.json' into './catalog.js?v=...on'
    assert "'./catalog.json'" in js
    assert "./catalog.js?v=" in js
    assert "catalog.js?v=" in js and "on'" not in js.split("catalog.js?v=")[1][:16]

    # Console modal collapsed by default (BYOK + Dev tabs), 4 quick presets, password input for key
    assert 'id="consoleModal" class="modal-backdrop hidden"' in html
    assert 'id="byokPanel"' in html
    assert 'id="devPanel"' in html
    assert 'id="tabByokBtn"' in html and 'id="tabDevBtn"' in html
    assert 'emotion-dock' not in html
    assert 'deploy-bar' not in html
    for preset in ("openai", "deepseek", "openrouter", "ollama"):
        assert f'data-preset="{preset}"' in html
    assert 'id="byokApiKey" type="password"' in html

    # URL scheme guard in enableByokMode (only http: / https:)
    assert "parsedUrl.protocol !== 'http:' && parsedUrl.protocol !== 'https:'" in js

    # Streaming SSE, AbortController barge-in, [emo:*] system prompt, CORS & auth fallback
    assert "new AbortController()" in js
    assert "byokAbortController.abort()" in js
    assert "BYOK_SYSTEM_PROMPTS" in js
    assert "[emo:welcome]" in js
    assert "byokCorsError" in js and "byokAuthError" in js
    assert "disableByokMode" in js
    assert "byokState.apiKey = ''" in js
    assert "els.byokApiKey.value = ''" in js

    # Security guard: API key must never touch localStorage / sessionStorage / cookies
    assert "sessionStorage." not in js
    assert "document.cookie" not in js
    for line in js.splitlines():
        if "localStorage." in line:
            assert (
                "LANG_STORAGE_KEY" in line or "AVATAR_STORAGE_KEY" in line
            ), f"Unexpected localStorage call in live-demo.js: {line}"

    # Syntax check live-demo.js with Node.js
    res = subprocess.run(
        ["node", "--check", str(REPO_ROOT / "docs" / "live-demo" / "live-demo.js")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"live-demo.js syntax check failed: {res.stderr}"


def test_live_demo_dual_avatar_switcher_and_male_showcase_packaging(tmp_path: Path) -> None:
    out_dir = tmp_path / "_site"
    build_live_demo(out_dir, repo_root=REPO_ROOT)

    html = (out_dir / "studio.html").read_text(encoding="utf-8")
    js = (out_dir / "live-demo.js").read_text(encoding="utf-8")

    # Three-avatar UI controls in header (female | male | 3d)
    assert 'id="avatarFemaleBtn"' in html
    assert 'id="avatarMaleBtn"' in html
    assert 'id="avatar3dBtn"' in html
    assert 'data-avatar="female"' in html
    assert 'data-avatar="male"' in html
    assert 'data-avatar="3d"' in html

    # Dynamic avatar presets, URL param & storage key, zero hardcoded ASSET_BASE_URL, graceful fallback
    assert "AVATAR_STORAGE_KEY" in js
    assert "AVATAR_PRESETS" in js
    assert "./assets/demo-avatar" in js
    assert "./assets/demo-avatar-male" in js
    assert "./assets/demo-avatar-3d" in js
    assert "stylized3d" in js
    assert "formatManifestFps" in js
    assert "getStageTrackLabel" in js
    assert "zh-CN-XiaoxiaoNeural" in js and "en-US-AriaNeural" in js
    assert "zh-CN-YunxiNeural" in js and "en-US-GuyNeural" in js
    assert "get('avatar')" in js
    assert "const ASSET_BASE_URL" not in js
    assert "const SHOWCASE_BASE_URL" not in js
    assert "const MANIFEST_URL" not in js
    assert "buildProfileForManifest" in js
    assert "switchAvatar" in js
    assert "fallbackToBaseClip" in js

    # Relative asset paths only (GitHub Pages subpath safe)
    assert '"/assets/demo-avatar' not in js and "'/assets/demo-avatar" not in js

    # .gitignore whitelist for male showcase clips
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "!assets/demo-avatar-male/showcase/*.mp4" in gitignore
    assert "!assets/demo-avatar-3d/*.mp4" in gitignore
    assert "!assets/demo-avatar-3d/showcase/*.mp4" in gitignore

    # Verify both female and male (24 clips each with 3x explain variants) are packaged cleanly
    female_sc = sorted(p.name for p in (out_dir / "assets" / "demo-avatar" / "showcase").glob("*.mp4"))
    male_sc = sorted(p.name for p in (out_dir / "assets" / "demo-avatar-male" / "showcase").glob("*.mp4"))
    assert len(female_sc) == 24
    assert len(male_sc) == 24


def test_live_demo_dual_avatar_explain_variants_and_zero_404_references(tmp_path: Path) -> None:
    out_dir = tmp_path / "_site"
    summary = build_live_demo(out_dir, repo_root=REPO_ROOT)

    female_dir = out_dir / "assets" / "demo-avatar" / "showcase"
    male_dir = out_dir / "assets" / "demo-avatar-male" / "showcase"
    female_files = sorted(p.name for p in female_dir.glob("*.mp4"))
    male_files = sorted(p.name for p in male_dir.glob("*.mp4"))

    expected_shared_non_explain = [
        f"{lang}_{stem}.mp4"
        for lang in ("en", "zh")
        for stem in (
            "quick_happy",
            "quick_nod",
            "rehearsal_1_welcome",
            "rehearsal_3_thinking",
            "rehearsal_4_nod",
            "rehearsal_5_happy",
        )
    ]
    expected_explain_variants = [
        f"{lang}_{scenario}_{variant}.mp4"
        for lang in ("en", "zh")
        for scenario in ("quick_explain", "rehearsal_2_explain")
        for variant in ("v1", "v2", "v3")
    ]
    removed_legacy_clips = [
        "zh_rehearsal_2_explain.mp4",
        "en_rehearsal_2_explain.mp4",
        "zh_quick_explain.mp4",
        "en_quick_explain.mp4",
    ]

    expected_all_24 = sorted(expected_shared_non_explain + expected_explain_variants)

    assert female_files == expected_all_24
    assert summary["avatars"]["female"]["showcase_clips"] == expected_all_24
    assert male_files == expected_all_24
    assert summary["avatars"]["male"]["showcase_clips"] == expected_all_24
    for avatar_label, showcase_dir in (("female", female_dir), ("male", male_dir)):
        for legacy_clip in removed_legacy_clips:
            assert not (showcase_dir / legacy_clip).exists(), (
                f"Legacy single-action clip should be removed for {avatar_label}: {legacy_clip}"
            )

    js = (out_dir / "live-demo.js").read_text(encoding="utf-8")
    assert js.count("explainVariants: true") == 3
    assert "explainVariants: false" not in js
    assert "EXPLAIN_VARIANT_SEQUENCES" in js
    assert "['explain_base', 'explain_left', 'explain']" in js
    assert "['explain_left', 'explain_right', 'explain_base']" in js
    assert "['explain_right', 'explain', 'explain_left']" in js
    assert "EXPLAIN_SEGMENT_MS = 4000" in js
    assert "clearExplainStageTimers" in js
    assert "lastExplainVariant" in js

    # Execute extracted variant picker & preload logic in Node to verify zero 404 references & non-repeating rotation
    node_verify = r"""
const fs = require('fs');
const path = require('path');

const outDir = process.argv[1];
const jsText = fs.readFileSync(path.join(outDir, 'live-demo.js'), 'utf8');

const extractBlock = (startMarker, endMarker) => {
  const s = jsText.indexOf(startMarker);
  if (s < 0) throw new Error(`Missing marker: ${startMarker}`);
  const e = jsText.indexOf(endMarker, s);
  if (e < 0) throw new Error(`Missing end marker: ${endMarker}`);
  return jsText.slice(s, e);
};

const presetsAndConst = extractBlock('const AVATAR_PRESETS =', 'const EMO_LABELS =');
const pickerAndPreload = extractBlock('function pickExplainVariant(', 'function preloadLanguageShowcaseClips(');

const harness = `
${presetsAndConst}
let currentAvatarKey = 'female';
let currentLang = 'zh';
const lastExplainVariantByScope = new Map();
let lastExplainVariant = '';
function getCurrentAvatarPreset(avatarKey = currentAvatarKey) {
  return AVATAR_PRESETS[avatarKey] || AVATAR_PRESETS.female;
}
${pickerAndPreload}
return {
  AVATAR_PRESETS,
  EXPLAIN_VARIANT_SEQUENCES,
  pickExplainVariant,
  resolveTurnSteps,
  getShowcaseClipsForLanguage,
  getLastVariant: () => lastExplainVariant,
};
`;

const api = new Function(harness)();

if (api.AVATAR_PRESETS.female.explainVariants !== true) throw new Error('female.explainVariants must be true');
if (api.AVATAR_PRESETS.male.explainVariants !== true) throw new Error('male.explainVariants must be true');

// Verify preload clip lists exist on disk with zero 404s for both avatars and both languages
for (const [avatarKey, folder] of [['female', 'demo-avatar'], ['male', 'demo-avatar-male']]) {
  const diskSet = new Set(fs.readdirSync(path.join(outDir, 'assets', folder, 'showcase')).filter((f) => f.endsWith('.mp4')));
  if (diskSet.size !== 24) throw new Error(`Expected 24 clips on disk for ${avatarKey}, got ${diskSet.size}`);
  const requested = new Set();
  for (const lang of ['zh', 'en']) {
    for (const f of api.getShowcaseClipsForLanguage(lang, avatarKey)) {
      if (!diskSet.has(f)) {
        throw new Error(`404 preload reference for ${avatarKey}/${lang}: ${f}`);
      }
      requested.add(f);
    }
  }
  if (requested.size !== diskSet.size) {
    throw new Error(`Preload mismatch for ${avatarKey}: requested=${requested.size} disk=${diskSet.size}`);
  }
}

// Verify non-repeating random rotation for both female and male across both scenarios
for (const avatarKey of ['female', 'male']) {
  for (const scenario of ['rehearsal_2_explain', 'quick_explain']) {
    let prev = '';
    const seen = new Set();
    for (let i = 0; i < 60; i += 1) {
      const v = api.pickExplainVariant(scenario, avatarKey);
      if (!['v1', 'v2', 'v3'].includes(v)) throw new Error(`Invalid variant for ${avatarKey}: ${v}`);
      if (v === prev) throw new Error(`Consecutive duplicate variant ${v} for ${avatarKey}/${scenario} at step ${i}`);
      if (api.getLastVariant() !== v) throw new Error('lastExplainVariant not updated');
      prev = v;
      seen.add(v);
    }
    if (seen.size < 3) throw new Error(`Expected all 3 variants covered for ${avatarKey}/${scenario}, got ${[...seen].join(',')}`);
  }
}

// Verify resolveTurnSteps resolves both female and male to variant clip + 3-state sequence
for (const [avatarKey, folder] of [['female', 'demo-avatar'], ['male', 'demo-avatar-male']]) {
  for (const lang of ['zh', 'en']) {
    for (const scenario of ['rehearsal_2_explain', 'quick_explain']) {
      const steps = api.resolveTurnSteps([{ emo: 'explain', stateKey: 'explain_base', explainScenario: scenario, clip: `${lang}_${scenario}.mp4` }], lang, avatarKey);
      const clip = steps[0].clip;
      const re = new RegExp(`^${lang}_${scenario}_v[123]\\.mp4$`);
      if (!re.test(clip)) throw new Error(`Unexpected ${avatarKey} clip: ${clip}`);
      if (!Array.isArray(steps[0].explainStates) || steps[0].explainStates.length !== 3) {
        throw new Error(`Missing 3-state explainStates for ${avatarKey}`);
      }
      if (!fs.existsSync(path.join(outDir, 'assets', folder, 'showcase', clip))) {
        throw new Error(`Missing ${avatarKey} clip on disk: ${clip}`);
      }
    }
  }
}
"""
    res = subprocess.run(
        ["node", "-e", node_verify, str(out_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Node variant verification failed: {res.stderr}"
