#!/usr/bin/env python3
"""Build TalkAlive's zero-backend static Live Demo bundle (GitHub Pages ready).

Copies docs/live-demo/, reusable web/ ES modules, config/emotions.default.json,
and assets/demo-avatar/ into a single self-contained static directory.
Replacing assets/demo-avatar/ with a v0.2.0 9-state avatar pack works with zero
code changes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _file_version(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:8]


def build_live_demo(out_dir: Path, repo_root: Path = REPO_ROOT) -> dict[str, object]:
    live_demo_src = repo_root / "docs" / "live-demo"
    web_src = repo_root / "web"
    config_src = repo_root / "config" / "emotions.default.json"
    avatar_src = repo_root / "assets" / "demo-avatar"

    manifest_path = avatar_src / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing avatar manifest: {manifest_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    states = manifest.get("states", {})
    if not states:
        raise ValueError("Avatar manifest contains no states")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Static entry HTML + JS
    for name in ("index.html", "live-demo.js"):
        src = live_demo_src / name
        if not src.is_file():
            raise FileNotFoundError(f"Missing live-demo asset: {src}")
        shutil.copy2(src, out_dir / name)

    # 2. Reuse zero-build ES Modules from web/
    web_out = out_dir / "web"
    web_out.mkdir(parents=True, exist_ok=True)
    for name in ("emotion-controller.js", "webrtc-client.js"):
        src = web_src / name
        if not src.is_file():
            raise FileNotFoundError(f"Missing web module: {src}")
        shutil.copy2(src, web_out / name)

    # 2b. Cache-bust ES module imports so GitHub Pages max-age=600 never serves stale JS
    ec_ver = _file_version(web_out / "emotion-controller.js")
    wc_ver = _file_version(web_out / "webrtc-client.js")
    live_js_path = out_dir / "live-demo.js"
    live_js_text = live_js_path.read_text(encoding="utf-8")
    live_js_text = live_js_text.replace(
        "./web/emotion-controller.js", f"./web/emotion-controller.js?v={ec_ver}"
    ).replace(
        "./web/webrtc-client.js", f"./web/webrtc-client.js?v={wc_ver}"
    )
    live_js_path.write_text(live_js_text, encoding="utf-8")

    live_ver = _file_version(live_js_path)
    index_path = out_dir / "index.html"
    index_text = index_path.read_text(encoding="utf-8")
    index_text = index_text.replace("./live-demo.js", f"./live-demo.js?v={live_ver}")
    index_path.write_text(index_text, encoding="utf-8")

    # 3. Emotion schema config
    cfg_out = out_dir / "config"
    cfg_out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(config_src, cfg_out / "emotions.default.json")

    # 4. 9-state demo avatar pack (manifest + clips)
    avatar_out = out_dir / "assets" / "demo-avatar"
    avatar_out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(manifest_path, avatar_out / "manifest.json")
    copied_clips: list[str] = []
    for state_key, entry in states.items():
        video_name = entry.get("video")
        if not video_name:
            raise ValueError(f"State '{state_key}' missing 'video' field in manifest.json")
        clip_src = avatar_src / video_name
        if not clip_src.is_file():
            raise FileNotFoundError(f"Missing video clip for state '{state_key}': {clip_src}")
        shutil.copy2(clip_src, avatar_out / video_name)
        copied_clips.append(video_name)

    # 4b. Optional pre-baked model-inferred lip-synced showcase clips (with audio)
    showcase_src = avatar_src / "showcase"
    showcase_clips: list[str] = []
    if showcase_src.is_dir():
        showcase_out = avatar_out / "showcase"
        showcase_out.mkdir(parents=True, exist_ok=True)
        for clip_file in sorted(showcase_src.glob("*.mp4")):
            shutil.copy2(clip_file, showcase_out / clip_file.name)
            showcase_clips.append(clip_file.name)

    # 5. Disable Jekyll processing on GitHub Pages
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    return {
        "out_dir": str(out_dir),
        "avatar_pack": manifest.get("avatar_pack", "unknown"),
        "state_count": len(states),
        "clips": copied_clips,
        "showcase_clips": showcase_clips,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build TalkAlive static GitHub Pages Live Demo.")
    parser.add_argument(
        "--out-dir",
        default="_site",
        help="Output directory for the static site bundle (default: _site)",
    )
    args = parser.parse_args(argv)
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = REPO_ROOT / out_dir

    summary = build_live_demo(out_dir)
    print(
        f"[build_live_demo] Built {summary['out_dir']} "
        f"(pack={summary['avatar_pack']}, states={summary['state_count']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
