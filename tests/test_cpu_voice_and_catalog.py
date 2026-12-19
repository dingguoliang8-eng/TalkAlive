"""Tests for 3D cascade catalog, static bundle completeness, CPU bilingual TTS/ASR config, and LLM fallback API."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from runtime.config import load_config
from runtime.providers.tts.edge_tts import select_edge_voice
from runtime.server import create_app
from scripts.build_live_demo import build_live_demo
from scripts.validate_live_demo_catalog import validate_catalog

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_catalog_passes_strict_validator() -> None:
    errors = validate_catalog()
    assert errors == [], f"catalog.json validation errors: {errors}"


def test_build_live_demo_bundles_catalog_voice_and_previews_under_6mb(tmp_path: Path) -> None:
    out_dir = tmp_path / "_site"
    build_live_demo(out_dir, repo_root=REPO_ROOT)

    for rel in (
        "catalog.json",
        "catalog.schema.json",
        "catalog.js",
        "compare.js",
        "voice-session.js",
        "index.html",
        "live-demo.js",
    ):
        assert (out_dir / rel).is_file(), f"Missing bundled file: {rel}"

    # Guard against cache-buster regex corrupting './catalog.json' into './catalog.js?v=...on'
    built_js = (out_dir / "live-demo.js").read_text(encoding="utf-8")
    assert "'./catalog.json'" in built_js
    assert "./catalog.js?v=" in built_js
    assert not re.search(r"catalog\.js\?v=[0-9a-f]+on", built_js)

    catalog = json.loads((out_dir / "catalog.json").read_text(encoding="utf-8"))
    for combo in catalog["combos"]:
        for state_name, entry in (combo.get("states") or {}).items():
            for key in ("poster", "preview"):
                rel = entry.get(key)
                if rel:
                    assert (out_dir / rel).is_file(), f"Broken link in built _site: {combo['id']}.{state_name}.{key}={rel}"

    previews_dir = out_dir / "previews"
    total_bytes = sum(p.stat().st_size for p in previews_dir.rglob("*") if p.is_file())
    assert total_bytes <= 6 * 1024 * 1024


def test_edge_tts_voice_auto_select_and_sensevoice_env(monkeypatch) -> None:
    assert select_edge_voice("你好，欢迎来到 TalkAlive", "zh-CN-XiaoxiaoNeural") == "zh-CN-XiaoxiaoNeural"
    assert select_edge_voice("Hello TalkAlive!", "zh-CN-XiaoxiaoNeural") == "en-US-AriaNeural"
    assert select_edge_voice("你好", "en-US-AriaNeural") == "zh-CN-XiaoxiaoNeural"

    monkeypatch.setenv("SENSEVOICE_URL", "http://127.0.0.1:50001/api/v1/asr")
    monkeypatch.setenv("SENSEVOICE_LANG", "zh")
    cfg = load_config()
    assert cfg.asr.sensevoice_local.url == "http://127.0.0.1:50001/api/v1/asr"
    assert cfg.asr.sensevoice_local.lang == "zh"


def test_chat_fallback_endpoint_bilingual_and_tagged() -> None:
    app = create_app(load_config())
    with TestClient(app) as client:
        zh = client.post("/api/v1/chat/fallback", json={"text": "怎么在 CPU 上部署？", "lang": "zh"})
        assert zh.status_code == 200
        body = zh.json()
        assert body["ok"] is True
        assert body["mode"] == "fixed_fallback"
        assert body["emo"] == "explain"
        assert "[emo:explain]" in body["tagged_text"]
        assert "docker compose" in body["text"]

        en = client.post("/api/v1/chat/fallback", json={"text": "Hello!", "lang": "en"})
        assert en.status_code == 200
        eb = en.json()
        assert eb["emo"] == "welcome"
        assert "Welcome to TalkAlive" in eb["text"]
