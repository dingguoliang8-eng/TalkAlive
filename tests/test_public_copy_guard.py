"""Positive and negative tests for the public showcase copy guard and CLI allowlist."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from scripts.validate_live_demo_catalog import scan_public_copy, validate_catalog

REPO_ROOT = Path(__file__).resolve().parent.parent
LIVE_DEMO_DIR = REPO_ROOT / "docs" / "live-demo"


def test_real_live_demo_passes_catalog_and_public_copy_guard() -> None:
    assert validate_catalog() == []
    assert scan_public_copy() == []


@pytest.mark.parametrize(
    "bad_token",
    ["0 现金", "免烘焙", "单段探测", "Mock", "zero GPU"],
)
def test_scan_public_copy_blocks_forbidden_tokens_in_html(tmp_path: Path, bad_token: str) -> None:
    site = tmp_path / "live-demo"
    site.mkdir()
    (site / "index.html").write_text(f"<html><body><p>Welcome {bad_token} demo</p></body></html>", encoding="utf-8")
    errors = scan_public_copy(site)
    assert errors, f"Expected forbidden token {bad_token!r} to be blocked in HTML"


@pytest.mark.parametrize(
    "bad_token",
    ["0 现金", "免烘焙", "单段探测", "Mock", "zero GPU"],
)
def test_scan_public_copy_blocks_forbidden_tokens_in_json_and_js(tmp_path: Path, bad_token: str) -> None:
    site = tmp_path / "live-demo"
    site.mkdir()
    (site / "catalog.json").write_text(
        json.dumps({"models": [{"id": "gflow", "tagline_zh": bad_token}]}, ensure_ascii=False),
        encoding="utf-8",
    )
    (site / "demo.js").write_text(f"const I18N = {{ title: '{bad_token} mode' }};\n", encoding="utf-8")
    errors = scan_public_copy(site)
    assert any("catalog.json" in e for e in errors), f"JSON should reject {bad_token!r}: {errors}"
    assert any("demo.js" in e for e in errors), f"JS should reject {bad_token!r}: {errors}"


def test_cli_allowlist_only_permits_scoped_code_blocks(tmp_path: Path) -> None:
    site = tmp_path / "live-demo"
    site.mkdir()
    (site / "ok.html").write_text(
        '<html><body><pre><code data-cli-allowlist>docker compose --profile mock up\nLIPSYNC_BACKEND=mock</code></pre></body></html>',
        encoding="utf-8",
    )
    assert scan_public_copy(site) == []

    # Same token outside data-cli-allowlist MUST fail
    (site / "bad.html").write_text(
        "<html><body><p>Run --profile mock today</p></body></html>",
        encoding="utf-8",
    )
    errors = scan_public_copy(site)
    assert any("bad.html" in e for e in errors)


def test_validate_catalog_rejects_cost_qc_and_muse2api(tmp_path: Path) -> None:
    site = tmp_path / "live-demo"
    shutil.copytree(LIVE_DEMO_DIR, site)
    cat_path = site / "catalog.json"
    data = json.loads(cat_path.read_text(encoding="utf-8"))
    data["models"][0]["cost"] = {"tier": "free", "label_zh": "0 现金"}
    data["combos"][-1]["states"]["idle"]["qc"] = "pass"
    cat_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    errors = validate_catalog(cat_path, live_demo_dir=site, repo_root=REPO_ROOT)
    assert any("'cost'" in e for e in errors)
    assert any("'qc'" in e for e in errors)


def test_validate_catalog_github_release_demo_assets_url_rules(tmp_path: Path) -> None:
    site = tmp_path / "live-demo"
    shutil.copytree(LIVE_DEMO_DIR, site)
    cat_path = site / "catalog.json"
    data = json.loads(cat_path.read_text(encoding="utf-8"))
    target_full = next(c for c in data["combos"] if c["id"] == "gflow.livestream.livestream_host")["states"]["welcome"]["full"]

    target_full[0]["host"] = "github_release"
    target_full[0]["url"] = "https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_livestream_livestream_host_welcome_1080p.mp4"
    cat_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert validate_catalog(cat_path, live_demo_dir=site, repo_root=REPO_ROOT) == []
    assert scan_public_copy(site) == []

    # Reject wrong host / foreign release URL
    target_full[0]["url"] = "https://evil.example.com/demo-assets-v1/foo.mp4"
    cat_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    errs = validate_catalog(cat_path, live_demo_dir=site, repo_root=REPO_ROOT)
    assert any("github_release URL must match" in e for e in errs)

    # Prose still cannot mention demo-assets-v1
    (site / "index.html").write_text("<html><body><p>demo-assets-v1</p></body></html>", encoding="utf-8")
    assert scan_public_copy(site)
