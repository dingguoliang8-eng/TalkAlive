#!/usr/bin/env python3
"""Strict machine validator for docs/live-demo/ (catalog/1 + public copy guard).

Enforces:
1. Schema conformance & referential integrity for docs/live-demo/catalog.json.
2. Public admission policy (1-A): no internal `cost`/`qc` keys, no `muse2api`
   or `missing` combos; `github_release` URLs must match the official
   `demo-assets-v1` Release download path.
3. Public copy iron rule (2-A): 7-group bilingual regex scan across visible HTML,
   catalog.json display fields, and JS string literals; CLI tokens `--profile mock`
   and `LIPSYNC_BACKEND=mock` are allowed ONLY inside `<code data-cli-allowlist>`.
4. Secret hygiene & preview size budgets (< 6 MiB total).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LIVE_DEMO_DIR = REPO_ROOT / "docs" / "live-demo"

VALID_STATUSES = {"interactive", "clips"}
VALID_STYLES = {"realistic", "stylized_3d"}
VALID_RES_TAGS = {"720p 原片", "1080p 升频", "1080p 原生", "HD"}
VALID_HOSTS = {"github_release", "object_storage", "repo"}
VALID_LIPSYNC = {"musetalk-1.5", "stylized_3d", "none"}
VALID_STAGE_MODES = {"interactive", "preview"}
VALID_STATES_FILL = {"full", "from_manifest"}
VALID_VIEWS = {"stage"}

MAX_TOTAL_PREVIEW_BYTES = 6 * 1024 * 1024
MAX_PREVIEW_MP4_BYTES = 300 * 1024
MAX_POSTER_WEBP_BYTES = 60 * 1024

SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
]

FORBIDDEN_PUBLIC_COPY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("cost_zh", re.compile(
        r"(?:0\s*现金|0\s*金|零现金|零成本|免费\s*API|低成本|商用\s*API|按量付费|按量计费|计费档|付费档|成本标签)"
    )),
    ("cost_en", re.compile(
        r"\b(?:zero[- ]?cash|zero[- ]?cost|cash[- ]?cost|paid[_\s-]?api|pay[- ]?as[- ]?you[- ]?go|commercial\s+api|api\s+cost)\b",
        re.IGNORECASE,
    )),
    ("compute_zh", re.compile(
        r"(?:0\s*GPU|零\s*GPU|零卡|免显卡|无需显卡|免烘焙|未烘焙|待烘焙|烘焙口型)"
    )),
    ("compute_en", re.compile(
        r"\b(?:0\s*GPU|zero[- ]?gpu|zero[- ]?bake|no[- ]?gpu|unbaked)\b",
        re.IGNORECASE,
    )),
    ("internal_status_zh", re.compile(
        r"(?:\d+\s*/\s*\d+\s*已合格|已合格|未合格|单段探测|探测态|关键帧探测|待补齐|待上传|待发布|半成品|内部测试|内部口径|裁自.{0,12}总览图|总览图裁切|Release\s*占位|占位标签|占位链接|demo-assets-v[12])"
    )),
    ("internal_status_en", re.compile(
        r"\b(?:single[- ]?clip\s+probe|probe\s+mode|cropped\s+from\s+(?:overview|sheet)|placeholder\s+release|pending\s+upload|tbd\s+assets?)\b",
        re.IGNORECASE,
    )),
    ("mock_copy", re.compile(
        r"(?<![A-Za-z0-9_=-])(?:Mock|mock|MOCK)(?![A-Za-z0-9_])"
    )),
]

CLI_ALLOWLIST_TOKENS = ("--profile mock", "LIPSYNC_BACKEND=mock")

GITHUB_RELEASE_URL_RE = re.compile(
    r"^https://github\.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v[12]/[A-Za-z0-9._-]+\.mp4$"
)

_SKIP_CATALOG_KEYS = {
    "$schema",
    "schema_version",
    "generated_at",
    "id",
    "preset_id",
    "avatar_pack_provider",
    "image_model",
    "video_model",
    "yaml_example",
    "poster",
    "preview",
    "manifest_url",
    "url",
    "sha256",
    "voice_zh",
}

_ALLOWLIST_CODE_RE = re.compile(
    r"<code\b[^>]*\bdata-cli-allowlist\b[^>]*>(.*?)</code>",
    re.IGNORECASE | re.DOTALL,
)
_SCRIPT_STYLE_COMMENT_RE = re.compile(
    r"<!--.*?-->|<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>",
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")
_JS_COMMENT_RE = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)
_JS_STRING_RE = re.compile(r"""(?:'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|`(?:\\.|[^`\\])*`)""")


def _scan_text(errors: list[str], source: str, text: str) -> None:
    for rule_name, pattern in FORBIDDEN_PUBLIC_COPY_PATTERNS:
        m = pattern.search(text)
        if m:
            errors.append(f"{source}: forbidden copy ({rule_name}) matched {m.group(0)!r}")


def _scan_catalog_node(errors: list[str], source: str, node: object) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k in _SKIP_CATALOG_KEYS:
                continue
            _scan_catalog_node(errors, f"{source}.{k}", v)
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _scan_catalog_node(errors, f"{source}[{idx}]", item)
    elif isinstance(node, str):
        _scan_text(errors, source, node)


def _strip_cli_allowlist(html: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        inner = match.group(1)
        scrubbed = inner
        for tok in CLI_ALLOWLIST_TOKENS:
            scrubbed = scrubbed.replace(tok, "")
        # Ensure nothing else forbidden slipped into the allowlisted block
        if any(pat.search(scrubbed) for _, pat in FORBIDDEN_PUBLIC_COPY_PATTERNS):
            return inner
        return " "

    return _ALLOWLIST_CODE_RE.sub(_replace, html)


def scan_public_copy(live_demo_dir: Path = LIVE_DEMO_DIR) -> list[str]:
    """Scan public HTML, catalog.json display fields, and JS string literals."""
    errors: list[str] = []

    # 1. HTML visible text (with <code data-cli-allowlist> exemption for CLI tokens only)
    for html_path in sorted(live_demo_dir.rglob("*.html")):
        rel = html_path.relative_to(live_demo_dir)
        raw = html_path.read_text(encoding="utf-8")
        no_scripts = _SCRIPT_STYLE_COMMENT_RE.sub(" ", raw)
        exempted = _strip_cli_allowlist(no_scripts)
        # Also catch forbidden values in visible attributes like placeholder/title/aria-label
        attr_texts = re.findall(
            r"""(?:title|placeholder|aria-label|alt)\s*=\s*(?:"([^"]*)"|'([^']*)')""",
            no_scripts,
            re.IGNORECASE,
        )
        for a, b in attr_texts:
            _scan_text(errors, f"{rel}[attr]", a or b)
        visible = _TAG_RE.sub(" ", exempted)
        _scan_text(errors, str(rel), visible)

    # 2. catalog.json display fields (all strings except internal technical keys)
    catalog_path = live_demo_dir / "catalog.json"
    if catalog_path.is_file():
        try:
            data = json.loads(catalog_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"catalog.json: invalid JSON: {exc}")
        else:
            _scan_catalog_node(errors, "catalog.json", data)

    # 3. JS string literals (excluding comments and code identifiers like setMockAvatar)
    for js_path in sorted(live_demo_dir.glob("*.js")):
        rel = js_path.name
        raw = js_path.read_text(encoding="utf-8")
        no_comments = _JS_COMMENT_RE.sub("", raw)
        for m in _JS_STRING_RE.finditer(no_comments):
            lit = m.group(0)[1:-1]
            # Exact allowlist for copyDeployCmd fallback string (never rendered as prose)
            if lit.strip() == "docker compose --profile mock up":
                continue
            _scan_text(errors, f"{rel}", lit)

    return errors


def _check_type(errors: list[str], ctx: str, val: object, expected: type | tuple[type, ...]) -> bool:
    if isinstance(val, bool) and (expected is int or (isinstance(expected, tuple) and int in expected and bool not in expected)):
        errors.append(f"{ctx}: expected {expected}, got bool")
        return False
    if not isinstance(val, expected):
        errors.append(f"{ctx}: expected {expected}, got {type(val).__name__}")
        return False
    return True


def _resolve_repo_relative(rel_path: str, live_demo_dir: Path, repo_root: Path) -> Path:
    if rel_path.startswith("./assets/"):
        return repo_root / rel_path[2:]
    return live_demo_dir / rel_path


def validate_catalog(
    catalog_path: Path | None = None,
    *,
    live_demo_dir: Path = LIVE_DEMO_DIR,
    repo_root: Path = REPO_ROOT,
) -> list[str]:
    path = catalog_path or (live_demo_dir / "catalog.json")
    errors: list[str] = []

    if not path.is_file():
        return [f"Missing catalog file: {path}"]

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"Invalid JSON in {path}: {exc}"]

    if not _check_type(errors, "root", data, dict):
        return errors

    for key in ("schema_version", "defaults", "legacy_avatar_map", "models", "scenes", "characters", "combos"):
        if key not in data:
            errors.append(f"root: missing required key '{key}'")

    if data.get("schema_version") != "catalog/1":
        errors.append(f"root.schema_version: expected 'catalog/1', got {data.get('schema_version')!r}")

    defaults = data.get("defaults")
    if isinstance(defaults, dict):
        for k in ("model", "scene", "avatar", "view"):
            if not isinstance(defaults.get(k), str):
                errors.append(f"defaults.{k}: must be string")
        if defaults.get("view") not in VALID_VIEWS:
            errors.append(f"defaults.view: must be one of {sorted(VALID_VIEWS)}")

    if "status_order" in data:
        if _check_type(errors, "status_order", data["status_order"], list):
            for idx, st in enumerate(data["status_order"]):
                if st not in VALID_STATUSES:
                    errors.append(f"status_order[{idx}]: invalid status {st!r}")

    model_ids: set[str] = set()
    for i, m in enumerate(data.get("models", [])):
        ctx = f"models[{i}]"
        if not _check_type(errors, ctx, m, dict):
            continue
        if "cost" in m:
            errors.append(f"{ctx}: forbidden internal key 'cost' must be removed from public catalog.json")
        for k in ("id", "label_zh", "capabilities"):
            if k not in m:
                errors.append(f"{ctx}: missing required key '{k}'")
        mid = m.get("id")
        if isinstance(mid, str):
            if mid == "muse2api":
                errors.append(f"{ctx}: hidden model 'muse2api' must not appear in public catalog.json (1-A)")
            if mid in model_ids:
                errors.append(f"{ctx}.id: duplicate model id {mid!r}")
            model_ids.add(mid)
        caps = m.get("capabilities")
        if isinstance(caps, dict):
            for ck in ("video", "first_last_frame_lock", "native_1080p"):
                if ck in caps and not isinstance(caps[ck], bool):
                    errors.append(f"{ctx}.capabilities.{ck}: must be bool")

    scene_map: dict[str, dict] = {}
    scene_state_ids: dict[str, set[str]] = {}
    for i, s in enumerate(data.get("scenes", [])):
        ctx = f"scenes[{i}]"
        if not _check_type(errors, ctx, s, dict):
            continue
        for k in ("id", "preset_id", "label_zh", "states"):
            if k not in s:
                errors.append(f"{ctx}: missing required key '{k}'")
        sid = s.get("id")
        if isinstance(sid, str):
            if sid in scene_map:
                errors.append(f"{ctx}.id: duplicate scene id {sid!r}")
            scene_map[sid] = s
            st_ids: set[str] = set()
            if _check_type(errors, f"{ctx}.states", s.get("states"), list):
                for j, st in enumerate(s["states"]):
                    if not isinstance(st, dict) or not isinstance(st.get("id"), str) or not isinstance(st.get("label_zh"), str):
                        errors.append(f"{ctx}.states[{j}]: must have string id and label_zh")
                    else:
                        if st["id"] in st_ids:
                            errors.append(f"{ctx}.states[{j}]: duplicate state id {st['id']!r}")
                        st_ids.add(st["id"])
            scene_state_ids[sid] = st_ids

    char_map: dict[str, dict] = {}
    scene_char_keys: set[tuple[str, str]] = set()
    for i, c in enumerate(data.get("characters", [])):
        ctx = f"characters[{i}]"
        if not _check_type(errors, ctx, c, dict):
            continue
        for k in ("id", "key", "scene", "label_zh", "style"):
            if k not in c:
                errors.append(f"{ctx}: missing required key '{k}'")
        cid = c.get("id")
        if isinstance(cid, str):
            if cid in char_map:
                errors.append(f"{ctx}.id: duplicate character id {cid!r}")
            char_map[cid] = c
        if c.get("style") not in VALID_STYLES:
            errors.append(f"{ctx}.style: invalid {c.get('style')!r}")
        if c.get("scene") not in scene_map:
            errors.append(f"{ctx}.scene: unknown scene {c.get('scene')!r}")
        pair = (str(c.get("scene")), str(c.get("key")))
        if pair in scene_char_keys:
            errors.append(f"{ctx}: duplicate (scene, key) {pair}")
        scene_char_keys.add(pair)

    lam = data.get("legacy_avatar_map")
    if isinstance(lam, dict):
        for k, target in lam.items():
            if not isinstance(target, dict):
                errors.append(f"legacy_avatar_map.{k}: must be object")
                continue
            if target.get("model") not in model_ids:
                errors.append(f"legacy_avatar_map.{k}.model: unknown model {target.get('model')!r}")
            if target.get("scene") not in scene_map:
                errors.append(f"legacy_avatar_map.{k}.scene: unknown scene {target.get('scene')!r}")
            elif (target.get("scene"), target.get("avatar")) not in scene_char_keys:
                errors.append(f"legacy_avatar_map.{k}: unknown (scene, avatar) ({target.get('scene')}, {target.get('avatar')})")

    cli_templates = data.get("cli_templates", {})
    if isinstance(cli_templates, dict):
        for tk, tpl in cli_templates.items():
            ctx = f"cli_templates.{tk}"
            if not isinstance(tpl, dict):
                errors.append(f"{ctx}: must be object")
                continue
            for field in ("yaml", "cmd"):
                lines = tpl.get(field)
                if not isinstance(lines, list) or not all(isinstance(x, str) for x in lines):
                    errors.append(f"{ctx}.{field}: must be list of strings")
                    continue
                joined = "\n".join(lines)
                for pat in SECRET_PATTERNS:
                    if pat.search(joined):
                        errors.append(f"{ctx}.{field}: potential hardcoded secret detected")

    combo_ids: set[str] = set()
    for i, cb in enumerate(data.get("combos", [])):
        ctx = f"combos[{i}]"
        if not _check_type(errors, ctx, cb, dict):
            continue
        for k in ("id", "model", "scene", "character", "status"):
            if k not in cb:
                errors.append(f"{ctx}: missing required key '{k}'")
        cid = cb.get("id")
        if isinstance(cid, str):
            if cid in combo_ids:
                errors.append(f"{ctx}.id: duplicate combo id {cid!r}")
            combo_ids.add(cid)
            expected_id = f"{cb.get('model')}.{cb.get('scene')}.{cb.get('character')}"
            if cid != expected_id:
                errors.append(f"{ctx}.id: expected {expected_id!r}, got {cid!r}")

        if cb.get("model") not in model_ids:
            errors.append(f"{ctx}.model: unknown model {cb.get('model')!r}")
        if cb.get("scene") not in scene_map:
            errors.append(f"{ctx}.scene: unknown scene {cb.get('scene')!r}")
        ch = char_map.get(str(cb.get("character")))
        if ch is None:
            errors.append(f"{ctx}.character: unknown character {cb.get('character')!r}")
        elif ch.get("scene") != cb.get("scene"):
            errors.append(f"{ctx}: character {cb.get('character')!r} belongs to scene {ch.get('scene')!r}, not {cb.get('scene')!r}")

        if cb.get("status") not in VALID_STATUSES:
            errors.append(f"{ctx}.status: invalid status {cb.get('status')!r}")

        if "lipsync" in cb:
            ls = cb["lipsync"]
            if not isinstance(ls, dict) or ls.get("backend") not in VALID_LIPSYNC or not isinstance(ls.get("label_zh"), str):
                errors.append(f"{ctx}.lipsync: invalid object")

        if "stage" in cb:
            stg = cb["stage"]
            if not isinstance(stg, dict) or stg.get("mode") not in VALID_STAGE_MODES:
                errors.append(f"{ctx}.stage: invalid object")
            elif stg.get("manifest_url"):
                mp = _resolve_repo_relative(str(stg["manifest_url"]), live_demo_dir, repo_root)
                if not mp.is_file():
                    errors.append(f"{ctx}.stage.manifest_url: missing file {mp}")

        if "states_fill" in cb and cb["states_fill"] not in VALID_STATES_FILL:
            errors.append(f"{ctx}.states_fill: invalid {cb['states_fill']!r}")

        if "cli_template" in cb and cb["cli_template"] not in cli_templates:
            errors.append(f"{ctx}.cli_template: unknown template {cb['cli_template']!r}")

        for asset_key, max_bytes in (("poster", MAX_POSTER_WEBP_BYTES), ("preview", MAX_PREVIEW_MP4_BYTES)):
            rel = cb.get(asset_key)
            if rel is not None:
                if not isinstance(rel, str):
                    errors.append(f"{ctx}.{asset_key}: must be string")
                else:
                    ap = live_demo_dir / rel
                    if not ap.is_file():
                        errors.append(f"{ctx}.{asset_key}: missing file {rel}")
                    elif ap.stat().st_size > max_bytes:
                        errors.append(f"{ctx}.{asset_key}: {ap.stat().st_size} bytes exceeds limit {max_bytes}")

        if "showcase_hd" in cb:
            ref = cb["showcase_hd"]
            fctx = f"{ctx}.showcase_hd"
            if not isinstance(ref, dict):
                errors.append(f"{fctx}: must be object")
            else:
                if ref.get("res_tag") not in VALID_RES_TAGS:
                    errors.append(f"{fctx}.res_tag: invalid {ref.get('res_tag')!r}")
                if not isinstance(ref.get("native"), bool):
                    errors.append(f"{fctx}.native: must be bool")
                if ref.get("host") not in VALID_HOSTS:
                    errors.append(f"{fctx}.host: invalid {ref.get('host')!r}")
                url = ref.get("url")
                if url is not None:
                    if not isinstance(url, str):
                        errors.append(f"{fctx}.url: must be string or null")
                    elif ref.get("host") == "github_release" and not GITHUB_RELEASE_URL_RE.match(url):
                        errors.append(
                            f"{fctx}.url: github_release URL must match "
                            f"https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v[12]/<file>.mp4, got {url!r}"
                        )

        states = cb.get("states")
        if isinstance(states, dict):
            valid_state_names = scene_state_ids.get(str(cb.get("scene")), set())
            for sname, sentry in states.items():
                sctx = f"{ctx}.states.{sname}"
                if sname not in valid_state_names:
                    errors.append(f"{sctx}: state not defined in scene {cb.get('scene')!r}")
                if not isinstance(sentry, dict):
                    errors.append(f"{sctx}: must be object")
                    continue
                if "qc" in sentry:
                    errors.append(f"{sctx}: forbidden internal key 'qc' must be removed from public catalog.json")

                for asset_key, max_bytes in (("poster", MAX_POSTER_WEBP_BYTES), ("preview", MAX_PREVIEW_MP4_BYTES)):
                    rel = sentry.get(asset_key)
                    if rel is None:
                        continue
                    if not isinstance(rel, str):
                        errors.append(f"{sctx}.{asset_key}: must be string")
                        continue
                    ap = live_demo_dir / rel
                    if not ap.is_file():
                        errors.append(f"{sctx}.{asset_key}: missing file {rel}")
                    else:
                        sz = ap.stat().st_size
                        if sz > max_bytes:
                            errors.append(f"{sctx}.{asset_key}: {sz} bytes exceeds limit {max_bytes}")

                full_list = sentry.get("full")
                if isinstance(full_list, list):
                    for fi, ref in enumerate(full_list):
                        fctx = f"{sctx}.full[{fi}]"
                        if not isinstance(ref, dict):
                            errors.append(f"{fctx}: must be object")
                            continue
                        if ref.get("res_tag") not in VALID_RES_TAGS:
                            errors.append(f"{fctx}.res_tag: invalid {ref.get('res_tag')!r}")
                        if not isinstance(ref.get("native"), bool):
                            errors.append(f"{fctx}.native: must be bool")
                        if ref.get("res_tag") == "1080p 升频" and ref.get("native") is not False:
                            errors.append(f"{fctx}: '1080p 升频' must have native=false")
                        if ref.get("host") not in VALID_HOSTS:
                            errors.append(f"{fctx}.host: invalid {ref.get('host')!r}")
                        if "voiced" in ref and not isinstance(ref["voiced"], bool):
                            errors.append(f"{fctx}.voiced: must be bool")
                        url = ref.get("url")
                        if url is not None:
                            if not isinstance(url, str):
                                errors.append(f"{fctx}.url: must be string or null")
                            elif ref.get("host") == "github_release":
                                if not GITHUB_RELEASE_URL_RE.match(url):
                                    errors.append(
                                        f"{fctx}.url: github_release URL must match "
                                        f"https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v[12]/<file>.mp4, got {url!r}"
                                    )
                            elif "demo-assets-v1" in url or "demo-assets-v2" in url:
                                errors.append(
                                    f"{fctx}.url: demo-assets release URL requires host='github_release'"
                                )

    # Optional green-screen official backgrounds check
    gs_bgs = data.get("greenscreen_backgrounds")
    if gs_bgs is not None:
        if _check_type(errors, "greenscreen_backgrounds", gs_bgs, list):
            for bi, bg in enumerate(gs_bgs):
                bctx = f"greenscreen_backgrounds[{bi}]"
                if not isinstance(bg, dict):
                    errors.append(f"{bctx}: must be object")
                    continue
                for k in ("id", "label_zh", "url"):
                    if not isinstance(bg.get(k), str) or not bg.get(k).strip():
                        errors.append(f"{bctx}.{k}: must be non-empty string")
                rel = str(bg.get("url") or "").lstrip("./")
                if rel:
                    ap = live_demo_dir / rel
                    if not ap.is_file():
                        errors.append(f"{bctx}.url: missing background file {rel}")
                    elif ap.stat().st_size > MAX_POSTER_WEBP_BYTES:
                        errors.append(f"{bctx}.url: {ap.stat().st_size} bytes exceeds limit {MAX_POSTER_WEBP_BYTES}")

    # Preview directory checks (1-A: muse2api previews must be absent, total < 6 MiB)
    previews_dir = live_demo_dir / "previews"
    if (previews_dir / "muse2api").exists():
        errors.append("previews/muse2api/: hidden provider preview directory must be removed (1-A)")
    if previews_dir.is_dir():
        total_bytes = sum(p.stat().st_size for p in previews_dir.rglob("*") if p.is_file())
        if total_bytes > MAX_TOTAL_PREVIEW_BYTES:
            errors.append(f"previews/: total {total_bytes} bytes exceeds 6 MiB budget ({MAX_TOTAL_PREVIEW_BYTES})")

    return errors


def main() -> int:
    errors = validate_catalog()
    copy_errors = scan_public_copy()
    all_errors = errors + copy_errors
    if all_errors:
        print(f"[validate_catalog] FAILED ({len(all_errors)} error(s)):", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    previews_dir = LIVE_DEMO_DIR / "previews"
    files = [p for p in previews_dir.rglob("*") if p.is_file()] if previews_dir.is_dir() else []
    total = sum(p.stat().st_size for p in files)
    print(f"[validate_catalog] OK — 0 errors, 0 forbidden copy hits, {len(files)} preview files, {total / 1024 / 1024:.3f} MiB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
