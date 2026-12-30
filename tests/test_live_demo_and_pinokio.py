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
    assert (out_dir / "web" / "ice-diagnostics.js").is_file()
    assert (out_dir / "config" / "emotions.default.json").is_file()
    assert (out_dir / "assets" / "demo-avatar" / "manifest.json").is_file()
    assert (out_dir / ".nojekyll").is_file()

    manifest = json.loads((out_dir / "assets" / "demo-avatar" / "manifest.json").read_text(encoding="utf-8"))
    for state_key, entry in manifest["states"].items():
        clip_path = out_dir / "assets" / "demo-avatar" / entry["video"]
        assert clip_path.is_file(), f"Missing clip for {state_key}: {clip_path}"

    showcase_clips = summary.get("showcase_clips", [])
    assert len(showcase_clips) == 5
    for clip_name in showcase_clips:
        assert (out_dir / "assets" / "demo-avatar" / "showcase" / clip_name).is_file()

    # All 10 open-source interactive avatar packs must be bundled
    expected_packs = {
        "female": ("demo-avatar", 9, 5),
        "male": ("demo-avatar-male", 9, 5),
        "3d": ("demo-avatar-3d", 9, 5),
        "gflow_livestream": ("demo-avatar-gflow-livestream", 8, 5),
        "qwen_showroom": ("demo-avatar-qwen-showroom", 9, 5),
        "qwen_livestream": ("demo-avatar-qwen-livestream", 8, 5),
        "showroom_female": ("demo-avatar-showroom-female", 9, 5),
        "showroom_male": ("demo-avatar-showroom-male", 9, 5),
        "greenscreen_female": ("demo-avatar-greenscreen-female", 9, 5),
        "greenscreen_male": ("demo-avatar-greenscreen-male", 9, 5),
    }
    assert (out_dir / "web" / "chroma-key.js").is_file()
    assert (out_dir / "web" / "bg-carousel.js").is_file()
    assert "qwen_3d" not in summary["avatars"]
    assert not (out_dir / "assets" / "demo-avatar-qwen-3d").exists()
    assert not (out_dir / "previews" / "aliyun" / "3d").exists()
    for key, (folder, exp_states, exp_sc) in expected_packs.items():
        assert key in summary["avatars"], f"Missing avatar pack key: {key}"
        m_path = out_dir / "assets" / folder / "manifest.json"
        assert m_path.is_file(), f"Missing manifest: {m_path}"
        m = json.loads(m_path.read_text(encoding="utf-8"))
        assert len(m["states"]) == exp_states, f"{folder} state count mismatch"
        for state_key, entry in m["states"].items():
            clip_path = out_dir / "assets" / folder / entry["video"]
            assert clip_path.is_file(), f"Missing clip for {folder}/{state_key}: {clip_path}"
        sc_clips = summary["avatars"][key].get("showcase_clips", [])
        assert len(sc_clips) == exp_sc, f"{folder} showcase clip count mismatch: {sc_clips}"
        for clip_name in sc_clips:
            assert (out_dir / "assets" / folder / "showcase" / clip_name).is_file()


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
    assert 'CMD ["python", "-m", "runtime.server", "--host", "0.0.0.0", "--port", "8000"]' in dockerfile
    assert "TALKALIVE_START_MODE=cpu" in dockerfile
    # Never hardcode public unauthenticated bypass inside active Dockerfile instructions
    active_lines = "\n".join(l for l in dockerfile.splitlines() if not l.lstrip().startswith("#"))
    assert "TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1" not in active_lines
    assert "LIPSYNC_BACKEND=" not in dockerfile
    assert "ASR_PROVIDER=" not in dockerfile
    assert "TTS_PROVIDER=" not in dockerfile
    assert "ffmpeg" in dockerfile
    assert 'VOLUME ["/app/data"]' in dockerfile
    assert "COPY examples/knowledge ./examples/knowledge" in dockerfile
    for demo_dir in (
        "assets/demo-avatar",
        "assets/demo-avatar-male",
        "assets/demo-avatar-3d",
        "assets/demo-avatar-gflow-livestream",
        "assets/demo-avatar-qwen-showroom",
        "assets/demo-avatar-qwen-livestream",
        "assets/demo-avatar-showroom-female",
        "assets/demo-avatar-showroom-male",
        "assets/demo-avatar-greenscreen-female",
        "assets/demo-avatar-greenscreen-male",
        "assets/backgrounds",
    ):
        assert f"COPY {demo_dir} ./{demo_dir}" in dockerfile
    assert "weights" not in dockerfile.lower().split("zero model weights")[-1] or "COPY weights" not in dockerfile

    # README & README_ZH standalone docker run snippets must match Dockerfile fail-closed auth guard
    for readme_name in ("README.md", "README_ZH.md"):
        readme_text = (REPO_ROOT / readme_name).read_text(encoding="utf-8")
        assert "-p 127.0.0.1:8000:8000 -e TALKALIVE_ALLOW_UNAUTHENTICATED_PUBLIC=1 ghcr.io/dingguoliang8-eng/talkalive:latest" in readme_text
        assert "-p 8000:8000 -e TALKALIVE_ADMIN_TOKEN=<your-strong-secret> ghcr.io/dingguoliang8-eng/talkalive:latest" in readme_text
        assert "docker run --rm -p 127.0.0.1:8000:8000 ghcr.io/dingguoliang8-eng/talkalive:latest" not in readme_text
        assert "docker run --rm -p 8000:8000 ghcr.io/dingguoliang8-eng/talkalive:latest" not in readme_text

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
    assert "runtime.providers.check --all" in py_steps
    assert "pytest" in py_steps
    assert "node --test tests/test_emotion_controller.mjs" in node_steps
    assert "tests/test_admin_ui.mjs" in node_steps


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

    # .gitignore whitelist for all 10 avatar packs
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    for folder in (
        "demo-avatar",
        "demo-avatar-male",
        "demo-avatar-3d",
        "demo-avatar-gflow-livestream",
        "demo-avatar-qwen-showroom",
        "demo-avatar-qwen-livestream",
        "demo-avatar-showroom-female",
        "demo-avatar-showroom-male",
        "demo-avatar-greenscreen-female",
        "demo-avatar-greenscreen-male",
    ):
        assert f"!assets/{folder}/*.mp4" in gitignore
        assert f"!assets/{folder}/showcase/*.mp4" in gitignore
    assert "demo-avatar-qwen-3d" not in gitignore

    # Verify female & male v2 packs have 5 real voiced showcase clips each
    female_sc = sorted(p.name for p in (out_dir / "assets" / "demo-avatar" / "showcase").glob("*.mp4"))
    male_sc = sorted(p.name for p in (out_dir / "assets" / "demo-avatar-male" / "showcase").glob("*.mp4"))
    assert len(female_sc) == 5
    assert len(male_sc) == 5


def test_live_demo_all_10_packs_manifest_and_showcase_integrity(tmp_path: Path) -> None:
    out_dir = tmp_path / "_site"
    build_live_demo(out_dir, repo_root=REPO_ROOT)

    cat = json.loads((out_dir / "catalog.json").read_text(encoding="utf-8"))
    assert len(cat["combos"]) == 10
    assert len(cat.get("greenscreen_backgrounds", [])) == 5
    for bg in cat["greenscreen_backgrounds"]:
        rel = str(bg["url"]).lstrip("./")
        assert (out_dir / rel).is_file(), f"Missing bundled background: {rel}"
    assert all(cb["id"] != "aliyun.3d.demo_3d" for cb in cat["combos"])

    for cb in cat["combos"]:
        assert cb["status"] == "interactive"
        assert cb["stage"]["mode"] == "interactive"
        murl = cb["stage"]["manifest_url"]
        assert murl.startswith("./assets/")
        manifest_path = out_dir / murl[2:]
        assert manifest_path.is_file(), f"Missing manifest for {cb['id']}: {manifest_path}"
        m = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert m["resolution"] == [540, 960]
        assert m["fps"] == 25
        if cb["scene"] == "3d":
            assert m["avatar_style"] == "stylized_3d"
            assert m["lip_mode"] == "animated_talk"
            assert m["lip_sync_required"] is False
        showcase_dir = manifest_path.parent / "showcase"
        clips = m.get("showcase_clips", [])
        assert len(clips) == 5, f"Unexpected showcase count for {cb['id']}: {len(clips)}"
        for sc in clips:
            assert (showcase_dir / sc["file"]).is_file(), f"Missing showcase clip: {cb['id']}/{sc['file']}"
            assert sc.get("text_zh"), f"Missing transcript for {cb['id']}/{sc['file']}"


def test_conversion_funnel_lang_autodetect_mobile_github_and_readme_top80() -> None:
    """Guard lang auto-detection, honest welcome audio, mobile GitHub CTA, and README top-80 layout."""
    home_js = (REPO_ROOT / "docs" / "live-demo" / "home.js").read_text(encoding="utf-8")
    live_js = (REPO_ROOT / "docs" / "live-demo" / "live-demo.js").read_text(encoding="utf-8")
    index_html = (REPO_ROOT / "docs" / "live-demo" / "index.html").read_text(encoding="utf-8")
    studio_html = (REPO_ROOT / "docs" / "live-demo" / "studio.html").read_text(encoding="utf-8")

    # 1. Both entry scripts detect navigator.language when ?lang and localStorage are absent
    for name, src in (("home.js", home_js), ("live-demo.js", live_js)):
        assert "function detectInitialLang()" in src, f"{name} missing detectInitialLang()"
        assert "navigator.language || navigator.userLanguage" in src, f"{name} missing navigator.language fallback"
        assert "startsWith('zh') ? 'zh' : 'en'" in src, f"{name} missing zh/en fallback"

    # 2. home.js must not ship misleading welcomeEn keys pointing to Chinese clips
    assert "welcomeEn" not in home_js
    assert "welcomeAudioLang: 'zh'" in home_js
    assert "heroAudioBadge" in home_js and "ZH audio" in home_js

    # 3. Top-nav GitHub link must stay visible on mobile (no hide-mobile class)
    assert 'hide-mobile" href="https://github.com/dingguoliang8-eng/TalkAlive"' not in index_html
    assert 'id="linkRepo" class="btn-pill btn-sm hide-mobile"' not in studio_html
    assert "nav-github-btn" in index_html and "nav-github-btn" in studio_html

    # 4. README & README_ZH first 80 lines contain verified Hero GIF, 4-row comparison, and Quickstart
    hero_gif = REPO_ROOT / "assets" / "readme" / "talkalive-hero-demo.gif"
    assert hero_gif.is_file() and hero_gif.stat().st_size > 0
    for readme_name in ("README.md", "README_ZH.md"):
        lines = (REPO_ROOT / readme_name).read_text(encoding="utf-8").splitlines()
        top80 = "\n".join(lines[:80])
        assert 'src="assets/readme/talkalive-hero-demo.gif"' in top80, readme_name
        assert "HERO_GIF_PLACEHOLDER" not in top80, readme_name
        for proj in ("LiveTalking", "Open-LLM-VTuber", "Duix-Avatar"):
            assert proj in top80, f"{readme_name} top 80 missing {proj}"
        assert "./scripts/quickstart.sh" in top80, f"{readme_name} top 80 missing quickstart.sh"
        assert "ghcr.io/dingguoliang8-eng/talkalive:latest" in top80, f"{readme_name} top 80 missing ghcr docker run"


def test_seo_geo_metadata_and_crawler_files_bundled(tmp_path: Path) -> None:
    """Guard SEO meta tags, JSON-LD SoftwareApplication, robots.txt, sitemap.xml, llms.txt, and README FAQs."""
    import re
    import xml.etree.ElementTree as ET

    out_dir = tmp_path / "_site"
    build_live_demo(out_dir, repo_root=REPO_ROOT)

    for rel in ("robots.txt", "sitemap.xml", "llms.txt"):
        assert (out_dir / rel).is_file(), f"Missing bundled GEO/SEO file: {rel}"

    robots = (out_dir / "robots.txt").read_text(encoding="utf-8")
    assert "Allow: /" in robots
    assert "Sitemap: https://dingguoliang8-eng.github.io/TalkAlive/sitemap.xml" in robots

    sitemap_root = ET.fromstring((out_dir / "sitemap.xml").read_text(encoding="utf-8"))
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = {el.text for el in sitemap_root.findall("sm:url/sm:loc", ns)}
    assert "https://dingguoliang8-eng.github.io/TalkAlive/" in locs
    assert "https://dingguoliang8-eng.github.io/TalkAlive/studio.html" in locs

    llms_text = (out_dir / "llms.txt").read_text(encoding="utf-8")
    assert "Apache-2.0" in llms_text
    assert "<50 ms" in llms_text and "target" in llms_text.lower()
    assert "mock" in llms_text and "60s" in llms_text
    for proj in ("LiveTalking", "Open-LLM-VTuber", "Duix-Avatar", "docs/benchmarks.md"):
        assert proj in llms_text

    og_image_rel = "assets/readme/talkalive-social-preview-v2.png"
    assert (REPO_ROOT / og_image_rel).is_file(), f"Missing og:image asset: {og_image_rel}"
    og_image_url = f"https://raw.githubusercontent.com/dingguoliang8-eng/TalkAlive/main/{og_image_rel}"

    for page_name, expected_url in (
        ("index.html", "https://dingguoliang8-eng.github.io/TalkAlive/"),
        ("studio.html", "https://dingguoliang8-eng.github.io/TalkAlive/studio.html"),
    ):
        html = (out_dir / page_name).read_text(encoding="utf-8")
        assert '<meta name="description"' in html, f"{page_name} missing meta description"
        assert f'<link rel="canonical" href="{expected_url}" />' in html, f"{page_name} missing canonical"
        assert f'<meta property="og:image" content="{og_image_url}" />' in html, f"{page_name} bad og:image"
        assert f'<meta property="og:url" content="{expected_url}" />' in html, f"{page_name} bad og:url"
        assert '<meta name="twitter:card" content="summary_large_image" />' in html
        assert f'<meta name="twitter:image" content="{og_image_url}" />' in html

        ld_match = re.search(
            r'<script\s+type="application/ld\+json">\s*(\{.*?\})\s*</script>',
            html,
            re.DOTALL,
        )
        assert ld_match, f"{page_name} missing JSON-LD block"
        ld = json.loads(ld_match.group(1))
        assert ld["@context"] == "https://schema.org"
        assert ld["@type"] == "SoftwareApplication"
        assert ld["url"] == expected_url
        assert ld["programmingLanguage"] == "Python"
        assert "apache.org/licenses/LICENSE-2.0" in ld["license"]
        assert ld["codeRepository"] == "https://github.com/dingguoliang8-eng/TalkAlive"
        for forbidden in ("aggregateRating", "ratingValue", "offers", "price", "downloadCount"):
            assert forbidden not in ld, f"{page_name} JSON-LD must not fabricate {forbidden}"

    for readme_name, heading in (("README.md", "## FAQ"), ("README_ZH.md", "## 常见问题（FAQ）")):
        text = (REPO_ROOT / readme_name).read_text(encoding="utf-8")
        assert '<a id="faq"></a>' in text and heading in text, f"{readme_name} missing FAQ section"
        assert "6 ms" in text and "50 ms" in text, f"{readme_name} FAQ missing interrupt latency distinction"


def test_star_cta_and_skill_en_entrypoints(tmp_path: Path) -> None:
    """Guard Star on GitHub CTA with live/fallback counter, skill EN entry, and README highlights."""
    out_dir = tmp_path / "_site"
    build_live_demo(out_dir, repo_root=REPO_ROOT)

    assert (out_dir / "github-stars.js").is_file(), "github-stars.js must be bundled into _site"
    for page_name in ("index.html", "studio.html"):
        html = (out_dir / page_name).read_text(encoding="utf-8")
        assert "Star on GitHub" in html, f"{page_name} missing Star on GitHub CTA"
        assert "data-github-stars" in html, f"{page_name} missing data-github-stars slot"
        assert "./github-stars.js?v=" in html, f"{page_name} missing cache-busted github-stars.js import"

    # studio live-demo.js preserves memory-only rule and never clobbers star badge span
    live_js = (REPO_ROOT / "docs" / "live-demo" / "live-demo.js").read_text(encoding="utf-8")
    assert "sessionStorage." not in live_js
    assert "Star on GitHub" in live_js
    assert "nav-github-label-full" in live_js

    # skills/avatar-pack bilingual/English entry & hygiene
    skill_dir = REPO_ROOT / "skills" / "avatar-pack"
    skill_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    assert "## English Overview" in skill_md
    assert "Claude Code" in skill_md and "OpenClaw" in skill_md
    assert "AWAITING_ANCHOR_REVIEW" in skill_md
    assert "README_EN.md" in skill_md

    readme_en = (skill_dir / "README_EN.md").read_text(encoding="utf-8")
    assert "README.md" in readme_en and "SKILL.md" in readme_en
    assert "pip install -e ./skills/avatar-pack" in readme_en
    assert "AWAITING_ANCHOR_REVIEW" in readme_en
    assert "curl" not in readme_en.lower()

    readme_full = (skill_dir / "README.md").read_text(encoding="utf-8")
    assert "README_EN.md" in readme_full

    for yaml_name in ("project.google_gemini.yaml", "project.aliyun_dashscope.yaml", "project.aliyun_stylized_3d.yaml"):
        ytext = (skill_dir / "examples" / yaml_name).read_text(encoding="utf-8")
        assert '"AIza..."' not in ytext, f"{yaml_name} should use generic placeholder instead of AIza..."
        assert '"sk-..."' not in ytext, f"{yaml_name} should use generic placeholder instead of sk-..."

    # Main READMEs highlight skills/avatar-pack entry for Agents
    for readme_name in ("README.md", "README_ZH.md"):
        rtext = (REPO_ROOT / readme_name).read_text(encoding="utf-8")
        assert "skills/avatar-pack/README_EN.md" in rtext, f"{readme_name} missing README_EN.md link"
        assert "skills/avatar-pack/SKILL.md" in rtext, f"{readme_name} missing SKILL.md link"
        assert "Claude Code" in rtext and "Codex" in rtext and "OpenClaw" in rtext


