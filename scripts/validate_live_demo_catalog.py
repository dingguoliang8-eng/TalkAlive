#!/usr/bin/env python3
"""Strict machine validator for docs/live-demo/catalog.json (catalog/1).

Validates schema conformance (mirrors catalog.schema.json draft 2020-12 without
requiring third-party jsonschema), referential integrity, asset existence,
secret hygiene in CLI templates, and repo size budgets.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LIVE_DEMO_DIR = REPO_ROOT / "docs" / "live-demo"

VALID_STATUSES = {"interactive", "clips", "partial", "keyframes", "probe", "missing"}
VALID_COST_TIERS = {"free", "paid_api"}
VALID_STYLES = {"realistic", "stylized_3d"}
VALID_RES_TAGS = {"720p 原片", "1080p 升频", "1080p 原生"}
VALID_HOSTS = {"github_release", "object_storage", "repo"}
VALID_QC = {"pass", "fail", "tbd", "probe"}
VALID_LIPSYNC = {"musetalk-1.5", "zero_bake_3d", "none"}
VALID_STAGE_MODES = {"interactive", "preview", "keyframes"}
VALID_STATES_FILL = {"full", "from_manifest", "pending", "none"}
VALID_VIEWS = {"stage", "compare"}

MAX_TOTAL_PREVIEW_BYTES = 6 * 1024 * 1024
MAX_PREVIEW_MP4_BYTES = 300 * 1024
MAX_POSTER_WEBP_BYTES = 60 * 1024

SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
]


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

    # Required top-level keys
    for key in ("schema_version", "defaults", "legacy_avatar_map", "models", "scenes", "characters", "combos"):
        if key not in data:
            errors.append(f"root: missing required key '{key}'")

    if data.get("schema_version") != "catalog/1":
        errors.append(f"root.schema_version: expected 'catalog/1', got {data.get('schema_version')!r}")

    # defaults
    defaults = data.get("defaults")
    if isinstance(defaults, dict):
        for k in ("model", "scene", "avatar", "view"):
            if not isinstance(defaults.get(k), str):
                errors.append(f"defaults.{k}: must be string")
        if defaults.get("view") not in VALID_VIEWS:
            errors.append(f"defaults.view: must be one of {sorted(VALID_VIEWS)}")

    # status_order
    if "status_order" in data:
        if _check_type(errors, "status_order", data["status_order"], list):
            for idx, st in enumerate(data["status_order"]):
                if st not in VALID_STATUSES:
                    errors.append(f"status_order[{idx}]: invalid status {st!r}")

    # models
    model_ids: set[str] = set()
    for i, m in enumerate(data.get("models", [])):
        ctx = f"models[{i}]"
        if not _check_type(errors, ctx, m, dict):
            continue
        for k in ("id", "label_zh", "cost", "capabilities"):
            if k not in m:
                errors.append(f"{ctx}: missing required key '{k}'")
        mid = m.get("id")
        if isinstance(mid, str):
            if mid in model_ids:
                errors.append(f"{ctx}.id: duplicate model id {mid!r}")
            model_ids.add(mid)
        cost = m.get("cost")
        if isinstance(cost, dict):
            if cost.get("tier") not in VALID_COST_TIERS:
                errors.append(f"{ctx}.cost.tier: invalid {cost.get('tier')!r}")
            if not isinstance(cost.get("label_zh"), str):
                errors.append(f"{ctx}.cost.label_zh: must be string")
        caps = m.get("capabilities")
        if isinstance(caps, dict):
            for ck in ("video", "first_last_frame_lock", "native_1080p"):
                if ck in caps and not isinstance(caps[ck], bool):
                    errors.append(f"{ctx}.capabilities.{ck}: must be bool")

    # scenes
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

    # characters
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

    # legacy_avatar_map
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

    # cli_templates (including secret hygiene check)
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

    # combos
    combo_ids: set[str] = set()
    referenced_preview_files: set[Path] = set()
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

        # Validate per-state entries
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
                qc = sentry.get("qc")
                if qc not in VALID_QC:
                    errors.append(f"{sctx}.qc: invalid {qc!r}")
                if qc in {"fail", "tbd"} and sentry.get("preview"):
                    errors.append(f"{sctx}: non-pass/probe state MUST NOT expose preview video")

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
                        referenced_preview_files.add(ap.resolve())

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

    # Total preview directory budget
    previews_dir = live_demo_dir / "previews"
    if previews_dir.is_dir():
        total_bytes = sum(p.stat().st_size for p in previews_dir.rglob("*") if p.is_file())
        if total_bytes > MAX_TOTAL_PREVIEW_BYTES:
            errors.append(f"previews/: total {total_bytes} bytes exceeds 6 MiB budget ({MAX_TOTAL_PREVIEW_BYTES})")

    return errors


def main() -> int:
    errors = validate_catalog()
    if errors:
        print(f"[validate_catalog] FAILED ({len(errors)} error(s)):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    previews_dir = LIVE_DEMO_DIR / "previews"
    files = [p for p in previews_dir.rglob("*") if p.is_file()] if previews_dir.is_dir() else []
    total = sum(p.stat().st_size for p in files)
    print(f"[validate_catalog] OK — 0 errors, {len(files)} preview files, {total / 1024 / 1024:.3f} MiB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
