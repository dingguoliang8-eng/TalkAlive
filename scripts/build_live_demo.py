#!/usr/bin/env python3
"""Build TalkAlive's zero-backend static Live Demo bundle (GitHub Pages ready).

Copies docs/live-demo/ (Route A index.html + Route B studio.html + studio/index.html
+ theme.css + ES modules + catalog + lightweight previews), reusable web/ ES modules,
config/emotions.default.json, and assets/demo-avatar* packs into a single
self-contained static directory.
All asset references remain relative so GitHub Pages subpath hosting works.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _file_version(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:8]


def _copy_avatar_pack(avatar_src: Path, avatar_out: Path) -> dict[str, object]:
    manifest_path = avatar_src / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing avatar manifest: {manifest_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    states = manifest.get("states", {})
    if not states:
        raise ValueError(f"Avatar manifest contains no states: {manifest_path}")

    avatar_out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(manifest_path, avatar_out / "manifest.json")
    copied_clips: list[str] = []
    for state_key, entry in states.items():
        video_name = entry.get("video")
        if not video_name:
            raise ValueError(f"State '{state_key}' missing 'video' field in {manifest_path}")
        clip_src = avatar_src / video_name
        if not clip_src.is_file():
            raise FileNotFoundError(f"Missing video clip for state '{state_key}': {clip_src}")
        shutil.copy2(clip_src, avatar_out / video_name)
        copied_clips.append(video_name)

    showcase_src = avatar_src / "showcase"
    showcase_clips: list[str] = []
    if showcase_src.is_dir():
        showcase_out = avatar_out / "showcase"
        showcase_out.mkdir(parents=True, exist_ok=True)
        for clip_file in sorted(showcase_src.glob("*.mp4")):
            shutil.copy2(clip_file, showcase_out / clip_file.name)
            showcase_clips.append(clip_file.name)

    return {
        "avatar_pack": manifest.get("avatar_pack", "unknown"),
        "state_count": len(states),
        "clips": copied_clips,
        "showcase_clips": showcase_clips,
    }


def build_live_demo(out_dir: Path, repo_root: Path = REPO_ROOT) -> dict[str, object]:
    live_demo_src = repo_root / "docs" / "live-demo"
    web_src = repo_root / "web"
    config_src = repo_root / "config" / "emotions.default.json"
    avatar_src = repo_root / "assets" / "demo-avatar"
    male_avatar_src = repo_root / "assets" / "demo-avatar-male"
    avatar_3d_src = repo_root / "assets" / "demo-avatar-3d"

    if not (avatar_src / "manifest.json").is_file():
        raise FileNotFoundError(f"Missing avatar manifest: {avatar_src / 'manifest.json'}")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Static dual-page HTML + CSS + JS + catalog + lightweight previews
    for name in (
        "index.html",
        "home.js",
        "github-stars.js",
        "studio.html",
        "theme.css",
        "live-demo.js",
        "catalog.js",
        "vad.js",
        "voice-session.js",
        "catalog.json",
        "catalog.schema.json",
        "robots.txt",
        "sitemap.xml",
        "llms.txt",
    ):
        src = live_demo_src / name
        if not src.is_file():
            raise FileNotFoundError(f"Missing live-demo asset: {src}")
        shutil.copy2(src, out_dir / name)

    # Optional /studio/ fallback redirect page
    studio_dir_src = live_demo_src / "studio" / "index.html"
    if studio_dir_src.is_file():
        studio_dir_out = out_dir / "studio"
        studio_dir_out.mkdir(parents=True, exist_ok=True)
        shutil.copy2(studio_dir_src, studio_dir_out / "index.html")

    previews_src = live_demo_src / "previews"
    if previews_src.is_dir():
        shutil.copytree(previews_src, out_dir / "previews", dirs_exist_ok=True)

    # 2. Reuse zero-build ES Modules from web/
    web_out = out_dir / "web"
    web_out.mkdir(parents=True, exist_ok=True)
    for name in ("emotion-controller.js", "webrtc-client.js", "ice-diagnostics.js", "chroma-key.js", "bg-carousel.js"):
        src = web_src / name
        if not src.is_file():
            raise FileNotFoundError(f"Missing web module: {src}")
        shutil.copy2(src, web_out / name)

    # 2b. Cache-bust CSS & ES module imports (exact delimiters prevent corrupting './catalog.json')
    css_ver = _file_version(out_dir / "theme.css")
    home_ver = _file_version(out_dir / "home.js")
    gh_stars_ver = _file_version(out_dir / "github-stars.js")
    ec_ver = _file_version(web_out / "emotion-controller.js")
    id_ver = _file_version(web_out / "ice-diagnostics.js")
    wc_path = web_out / "webrtc-client.js"
    wc_text = wc_path.read_text(encoding="utf-8")
    wc_text = re.sub(r"\./ice-diagnostics\.js(?=['\"])", f"./ice-diagnostics.js?v={id_ver}", wc_text)
    wc_path.write_text(wc_text, encoding="utf-8")
    wc_ver = _file_version(wc_path)
    ck_ver = _file_version(web_out / "chroma-key.js")
    bgc_ver = _file_version(web_out / "bg-carousel.js")
    cat_ver = _file_version(out_dir / "catalog.js")
    vad_ver = _file_version(out_dir / "vad.js")

    voice_js_path = out_dir / "voice-session.js"
    voice_js_text = voice_js_path.read_text(encoding="utf-8")
    voice_js_text = re.sub(r"\./vad\.js(?=['\"])", f"./vad.js?v={vad_ver}", voice_js_text)
    voice_js_path.write_text(voice_js_text, encoding="utf-8")
    voice_ver = _file_version(voice_js_path)

    live_js_path = out_dir / "live-demo.js"
    live_js_text = live_js_path.read_text(encoding="utf-8")
    live_js_text = re.sub(r"\./web/emotion-controller\.js(?=['\"])", f"./web/emotion-controller.js?v={ec_ver}", live_js_text)
    live_js_text = re.sub(r"\./web/webrtc-client\.js(?=['\"])", f"./web/webrtc-client.js?v={wc_ver}", live_js_text)
    live_js_text = re.sub(r"\./web/chroma-key\.js(?=['\"])", f"./web/chroma-key.js?v={ck_ver}", live_js_text)
    live_js_text = re.sub(r"\./web/bg-carousel\.js(?=['\"])", f"./web/bg-carousel.js?v={bgc_ver}", live_js_text)
    live_js_text = re.sub(r"\./catalog\.js(?=['\"])", f"./catalog.js?v={cat_ver}", live_js_text)
    live_js_text = re.sub(r"\./voice-session\.js(?=['\"])", f"./voice-session.js?v={voice_ver}", live_js_text)
    live_js_path.write_text(live_js_text, encoding="utf-8")
    live_ver = _file_version(live_js_path)

    index_path = out_dir / "index.html"
    index_text = index_path.read_text(encoding="utf-8")
    index_text = re.sub(r"\./theme\.css(?=['\"])", f"./theme.css?v={css_ver}", index_text)
    index_text = re.sub(r"\./home\.js(?=['\"])", f"./home.js?v={home_ver}", index_text)
    index_text = re.sub(r"\./github-stars\.js(?=['\"])", f"./github-stars.js?v={gh_stars_ver}", index_text)
    index_path.write_text(index_text, encoding="utf-8")

    studio_path = out_dir / "studio.html"
    studio_text = studio_path.read_text(encoding="utf-8")
    studio_text = re.sub(r"\./theme\.css(?=['\"])", f"./theme.css?v={css_ver}", studio_text)
    studio_text = re.sub(r"\./live-demo\.js(?=['\"])", f"./live-demo.js?v={live_ver}", studio_text)
    studio_text = re.sub(r"\./github-stars\.js(?=['\"])", f"./github-stars.js?v={gh_stars_ver}", studio_text)
    studio_path.write_text(studio_text, encoding="utf-8")

    # 3. Emotion schema config
    cfg_out = out_dir / "config"
    cfg_out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(config_src, cfg_out / "emotions.default.json")

    # 4. Copy all 10 interactive demo avatar packs (preserving legacy female/male/3d keys)
    pack_specs = [
        ("female", "assets/demo-avatar"),
        ("male", "assets/demo-avatar-male"),
        ("3d", "assets/demo-avatar-3d"),
        ("gflow_livestream", "assets/demo-avatar-gflow-livestream"),
        ("qwen_showroom", "assets/demo-avatar-qwen-showroom"),
        ("qwen_livestream", "assets/demo-avatar-qwen-livestream"),
        ("showroom_female", "assets/demo-avatar-showroom-female"),
        ("showroom_male", "assets/demo-avatar-showroom-male"),
        ("greenscreen_female", "assets/demo-avatar-greenscreen-female"),
        ("greenscreen_male", "assets/demo-avatar-greenscreen-male"),
    ]
    female_info = _copy_avatar_pack(avatar_src, out_dir / "assets" / "demo-avatar")
    avatars: dict[str, dict[str, object]] = {"female": female_info}
    for key, rel_dir in pack_specs[1:]:
        src_dir = repo_root / rel_dir
        if src_dir.is_dir() and (src_dir / "manifest.json").is_file():
            avatars[key] = _copy_avatar_pack(src_dir, out_dir / rel_dir)

    # Also auto-copy any additional manifest_url pack referenced in catalog.json
    catalog_path = out_dir / "catalog.json"
    if catalog_path.is_file():
        cat = json.loads(catalog_path.read_text(encoding="utf-8"))
        copied_dirs = {rel_dir for _, rel_dir in pack_specs}
        for cb in cat.get("combos", []):
            murl = (cb.get("stage") or {}).get("manifest_url") or ""
            if murl.startswith("./assets/") and murl.endswith("/manifest.json"):
                rel_dir = murl[2 : -len("/manifest.json")]
                if rel_dir not in copied_dirs:
                    src_dir = repo_root / rel_dir
                    if src_dir.is_dir() and (src_dir / "manifest.json").is_file():
                        avatars[cb["id"]] = _copy_avatar_pack(src_dir, out_dir / rel_dir)
                        copied_dirs.add(rel_dir)

    # 5. Disable Jekyll processing on GitHub Pages
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    return {
        "out_dir": str(out_dir),
        "avatar_pack": female_info["avatar_pack"],
        "state_count": female_info["state_count"],
        "clips": female_info["clips"],
        "showcase_clips": female_info["showcase_clips"],
        "avatars": avatars,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build TalkAlive static GitHub Pages Live Demo.")
    parser.add_argument(
        "--out-dir",
        "--out",
        dest="out_dir",
        default="_site",
        help="Output directory for the static site bundle (default: _site)",
    )
    args = parser.parse_args(argv)
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = REPO_ROOT / out_dir

    summary = build_live_demo(out_dir)
    avatar_desc = ", ".join(
        f"{k}={v['avatar_pack']}({v['state_count']}s/{len(v['showcase_clips'])}sc)"
        for k, v in summary["avatars"].items()
    )
    print(f"[build_live_demo] Built {summary['out_dir']} ({avatar_desc})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
