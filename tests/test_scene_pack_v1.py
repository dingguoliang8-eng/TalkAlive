"""scene-pack/v1: strict pure-data validator, external/user-dir loading, `scene` CLI, livestream default-bg fix."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Callable

import pytest
from click.testing import CliRunner
from PIL import Image

import avatar_pack.scenes as scenes_mod
from avatar_pack.cli import main
from avatar_pack.errors import InputError
from avatar_pack.scene_pack import init_scene_pack, validate_scene_pack
from avatar_pack.scenes import (
    SCENES_ROOT,
    list_scene_presets,
    load_scene_preset,
    render_scene_anchor_prompt,
    resolve_scene_ref,
    scene_emotion_routing,
    scene_splice_sequence,
    scene_state_order,
)
from avatar_pack.spec import ProjectSpec, load_spec

EXAMPLE_TEMPLATE = Path(__file__).resolve().parent.parent / "skills" / "avatar-pack" / "examples" / "custom_scene_template"


@pytest.fixture(autouse=True)
def isolated_scene_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Never touch the real ~/.talkalive and never leak registered scenes between tests."""
    user_dir = tmp_path / "user_scenes"
    user_dir.mkdir()
    monkeypatch.setenv("TALKALIVE_SCENES_DIR", str(user_dir))
    monkeypatch.setattr(scenes_mod, "_EXTERNAL_SCENES", {})
    monkeypatch.setattr(scenes_mod, "_VALIDATED", {})
    return user_dir


def _new_pack(parent: Path, name: str = "my_scene", scene_id: str | None = None) -> Path:
    target = parent / name
    init_scene_pack(target, scene_id)
    return target


def _edit(pack: Path, mutate: Callable[[dict[str, Any]], None]) -> Path:
    path = pack / "scene.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    mutate(data)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return pack


def _errors(pack: Path) -> str:
    report = validate_scene_pack(pack)
    assert report["ok"] is False, "expected validation failure"
    return " | ".join(report["errors"])


# ----------------------------------------------------------------- built-in + examples
@pytest.mark.parametrize("scene_id", ["showroom_presenter", "livestream_host"])
def test_builtin_scenes_validate_as_legacy(scene_id: str):
    report = validate_scene_pack(SCENES_ROOT / scene_id)
    assert report["ok"] is True and report["errors"] == []
    assert report["legacy"] is True and report["scene_id"] == scene_id
    assert any("legacy" in w for w in report["warnings"])


def test_builtin_copy_outside_builtin_tree_needs_schema_and_compliance(tmp_path: Path):
    import shutil

    copied = tmp_path / "livestream_host"
    shutil.copytree(SCENES_ROOT / "livestream_host", copied)
    err = _errors(copied)
    assert "schema: must be 'scene-pack/v1'" in err and "compliance: required object" in err


def test_example_template_validates_and_matches_init_output(tmp_path: Path):
    report = validate_scene_pack(EXAMPLE_TEMPLATE)
    assert report["ok"] is True and report["legacy"] is False and report["states"] == ["idle", "welcome", "explain"]
    fresh = _new_pack(tmp_path, "custom_scene_template")
    assert (fresh / "scene.json").read_text(encoding="utf-8") == (EXAMPLE_TEMPLATE / "scene.json").read_text(encoding="utf-8")
    assert (fresh / "README.md").read_text(encoding="utf-8") == (EXAMPLE_TEMPLATE / "README.md").read_text(encoding="utf-8")
    assert sorted(p.name for p in EXAMPLE_TEMPLATE.iterdir()) == ["README.md", "scene.json", "standard_template.jpg"]
    assert (EXAMPLE_TEMPLATE / "standard_template.jpg").stat().st_size < 10_000  # no big images in the repo


# ------------------------------------------------------------------------------- init
def test_init_creates_valid_pack_and_derives_id(tmp_path: Path):
    created = init_scene_pack(tmp_path / "My-Cool Scene")
    assert created["scene_id"] == "my_cool_scene"
    assert validate_scene_pack(created["path"])["ok"] is True
    explicit = init_scene_pack(tmp_path / "x", "host_v2")
    assert explicit["scene_id"] == "host_v2"


def test_init_refuses_overwrite_bad_id_and_builtin_collision(tmp_path: Path):
    pack = _new_pack(tmp_path)
    with pytest.raises(InputError, match="not empty"):
        init_scene_pack(pack)
    with pytest.raises(InputError, match="valid scene id"):
        init_scene_pack(tmp_path / "ok", "Bad-ID")
    with pytest.raises(InputError, match="built-in"):
        init_scene_pack(tmp_path / "ok2", "livestream_host")


# -------------------------------------------------------------------------- negatives
def _drop(key: str) -> Callable[[dict[str, Any]], None]:
    return lambda d: d.pop(key)


def _dup_state(d: dict[str, Any]) -> None:
    d["states"].append(copy.deepcopy(d["states"][1]))


def _no_idle(d: dict[str, Any]) -> None:
    d["states"] = [s for s in d["states"] if s["id"] != "idle"]
    d["emotion_routing"] = {"welcome": ["welcome"]}
    d["splice_sequence"] = ["welcome"]


def _set(path: str, value: Any) -> Callable[[dict[str, Any]], None]:
    def apply(d: dict[str, Any]) -> None:
        node: Any = d
        keys = [int(k) if k.isdigit() else k for k in path.split(".")]
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = value

    return apply


NEGATIVE_CASES = [
    ("missing_name_en", _drop("name_en"), "name_en: required"),
    ("missing_poses", _drop("poses"), "poses: required"),
    ("missing_standard_template", _drop("standard_template"), "standard_template: must be a non-empty relative path"),
    ("missing_compliance", _drop("compliance"), "compliance: required object"),
    ("wrong_schema", _set("schema", "scene-pack/v2"), "schema: must be 'scene-pack/v1'"),
    ("bad_scene_id", _set("id", "Bad-ID"), "id: must match"),
    ("unknown_top_level_field", _set("on_load", "rm -rf /"), "unknown field 'on_load'"),
    ("duplicate_state_id", _dup_state, "duplicate state id"),
    ("missing_idle", _no_idle, "must include an 'idle' state"),
    ("illegal_state_id", _set("states.0.id", "Idle-State"), "must match"),
    ("state_unknown_field", _set("states.0.script", "x.py"), "unknown field 'script'"),
    ("state_missing_prompt", _set("states.1.image_prompt", ""), "image_prompt: required"),
    ("dangling_emotion_routing", _set("emotion_routing.welcome", ["ghost_state"]), "references unknown state 'ghost_state'"),
    ("empty_emotion_target", _set("emotion_routing.welcome", []), "non-empty list of state ids"),
    ("dangling_splice", _set("splice_sequence", ["idle", "ghost"]), "splice_sequence: references unknown state 'ghost'"),
    ("keyword_rule_unknown_emotion", _set("keyword_rules", [{"pattern": "x", "emo": "nope"}]), "not an emotion_routing key"),
    ("keyword_rule_bad_regex", _set("keyword_rules", [{"pattern": "(", "emo": "welcome"}]), "invalid regex"),
    ("path_traversal_standard_template", _set("standard_template", "../outside.jpg"), "must not contain '..'"),
    ("path_traversal_nested", _set("standard_template", "a/../../outside.jpg"), "must not contain '..'"),
    ("path_traversal_templates", _set("templates.half_body", "../../etc/x.jpg"), "templates.half_body: path must not contain '..'"),
    ("absolute_template_path", _set("standard_template", "/etc/passwd.jpg"), "must be relative"),
    ("backslash_template_path", _set("standard_template", "a\\b.jpg"), "must be relative"),
    ("template_not_image_suffix", _set("standard_template", "run.py"), "must be an image"),
    ("template_missing_file", _set("standard_template", "nope.jpg"), "image file missing or empty"),
    ("bad_default_pose", _set("default_pose", "folded_hands"), "default_pose: 'folded_hands' is not defined"),
    ("pose_missing_prompt", _set("poses.natural_hands.prompt_3ref", " "), "prompt_3ref: required"),
    ("default_bg_not_supported", _set("supported_backgrounds", ["studio_white"]), "must include default_background"),
    ("bad_compliance_source", _set("compliance.template_source", "scraped"), "template_source: must be one of"),
    ("missing_license", _set("compliance.template_license", ""), "template_license: required"),
    ("real_person_without_authorization", _set("compliance.contains_real_person", True), "requires template_source 'owner_authorized'"),
]


@pytest.mark.parametrize("name, mutate, expected", NEGATIVE_CASES, ids=[c[0] for c in NEGATIVE_CASES])
def test_invalid_scene_packs_are_rejected(tmp_path: Path, name: str, mutate, expected: str):
    pack = _edit(_new_pack(tmp_path), mutate)
    assert expected in _errors(pack)


def test_templates_missing_file_is_only_a_warning_but_garbage_image_is_an_error(tmp_path: Path):
    pack = _edit(_new_pack(tmp_path), _set("templates.full_body", "not_there.jpg"))
    report = validate_scene_pack(pack)
    assert report["ok"] is True and any("not_there.jpg" in w for w in report["warnings"])
    (pack / "standard_template.jpg").write_bytes(b"this is not a jpeg")
    assert "not a readable image" in _errors(pack)


def test_scene_pack_rejects_executable_content_and_symlinks(tmp_path: Path):
    marker = tmp_path / "executed.txt"
    pack = _new_pack(tmp_path)
    (pack / "evil.py").write_text(f"open({str(marker)!r}, 'w').write('x')\n", encoding="utf-8")
    (pack / "hook.sh").write_text("#!/bin/sh\ntouch /tmp/x\n", encoding="utf-8")
    err = _errors(pack)
    assert "evil.py" in err and "hook.sh" in err and "not allowed" in err
    with pytest.raises(InputError, match="evil.py"):
        resolve_scene_ref(str(pack))
    assert not marker.exists()  # nothing from a scene pack is ever imported or executed

    (pack / "evil.py").unlink()
    (pack / "hook.sh").unlink()
    os.symlink("/etc/hosts", pack / "link.txt")
    assert "symlinks are not allowed" in _errors(pack)


def test_symlinked_scene_directory_and_missing_inputs(tmp_path: Path):
    real = _new_pack(tmp_path, "real_scene")
    link = tmp_path / "linked"
    os.symlink(real, link)
    assert "must not be a symlink" in _errors(link)
    with pytest.raises(InputError, match="must not be a symlink"):
        resolve_scene_ref(str(link))
    assert "scene directory not found" in _errors(tmp_path / "missing")
    (tmp_path / "empty").mkdir()
    assert "missing scene.json" in _errors(tmp_path / "empty")


def test_invalid_and_duplicate_key_json_rejected(tmp_path: Path):
    pack = _new_pack(tmp_path)
    (pack / "scene.json").write_text("{not json", encoding="utf-8")
    assert "cannot parse JSON" in _errors(pack)
    good = (EXAMPLE_TEMPLATE / "scene.json").read_text(encoding="utf-8")
    (pack / "scene.json").write_text(good.replace('"schema": "scene-pack/v1",', '"schema": "scene-pack/v1", "schema": "scene-pack/v1",'), encoding="utf-8")
    assert "duplicate key" in _errors(pack)
    (pack / "scene.json").write_text("[]", encoding="utf-8")
    assert "must be a JSON object" in _errors(pack)


# ------------------------------------------------------------------ external loading
def test_external_directory_loads_through_the_whole_scene_api(tmp_path: Path):
    pack = _new_pack(tmp_path, "my_scene", "ext_demo")
    sid = resolve_scene_ref(str(pack) + "/")  # trailing slash like ./my_scene/
    assert sid == "ext_demo"
    preset = load_scene_preset(sid)
    assert Path(preset["scene_dir"]) == pack.resolve()
    assert scene_state_order(sid) == ["idle", "welcome", "explain"]
    assert scene_emotion_routing(sid) == {"neutral": ["idle"], "welcome": ["welcome"], "explain": ["explain"]}
    assert scene_splice_sequence(sid) == ["idle", "welcome", "explain", "idle"]
    rendered = render_scene_anchor_prompt(sid, framing="half_body", background="studio_white")
    assert rendered["standard_template_path"] == str(pack.resolve() / "standard_template.jpg")
    assert "纯白" in rendered["positive_prompt"]  # background directive from the external scene.json
    assert [p["source"] for p in list_scene_presets() if p["id"] == "ext_demo"] == ["external"]


def test_relative_path_and_bare_directory_name_resolve_against_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _new_pack(tmp_path, "my_scene")
    monkeypatch.chdir(tmp_path)
    assert resolve_scene_ref("./my_scene/") == "my_scene"
    monkeypatch.setattr(scenes_mod, "_EXTERNAL_SCENES", {})
    assert resolve_scene_ref("my_scene") == "my_scene"  # plain name that only exists as a local directory


def test_user_directory_scene_is_found_by_name(isolated_scene_dirs: Path):
    init_scene_pack(isolated_scene_dirs / "host_a")
    assert resolve_scene_ref("host_a") == "host_a"
    assert scene_state_order("host_a") == ["idle", "welcome", "explain"]
    assert [p["source"] for p in list_scene_presets() if p["id"] == "host_a"] == ["user"]
    ids = {p["id"] for p in list_scene_presets()}
    assert {"showroom_presenter", "livestream_host", "host_a"} <= ids


def test_builtin_names_always_win_and_external_cannot_shadow_them(isolated_scene_dirs: Path, tmp_path: Path):
    shadow = isolated_scene_dirs / "livestream_host"
    init_scene_pack(tmp_path / "tmp_copy", "livestream_host_x")
    import shutil

    shutil.copytree(tmp_path / "tmp_copy", shadow)
    _edit(shadow, _set("id", "livestream_host"))
    assert Path(load_scene_preset("livestream_host")["scene_dir"]) == (SCENES_ROOT / "livestream_host").resolve()
    assert [p["source"] for p in list_scene_presets() if p["id"] == "livestream_host"] == ["builtin"]

    pack = _edit(_new_pack(tmp_path, "evil"), _set("id", "showroom_presenter"))
    with pytest.raises(InputError, match="collides with a built-in"):
        resolve_scene_ref(str(pack))


def test_invalid_external_or_user_scene_fails_loudly(isolated_scene_dirs: Path, tmp_path: Path):
    bad = _edit(_new_pack(tmp_path, "bad"), _set("emotion_routing.welcome", ["ghost"]))
    with pytest.raises(InputError, match="references unknown state 'ghost'"):
        resolve_scene_ref(str(bad))
    user_bad = _edit(_new_pack(isolated_scene_dirs, "user_bad"), _set("standard_template", "../x.jpg"))
    assert user_bad.is_dir()
    with pytest.raises(InputError, match="must not contain '..'"):
        load_scene_preset("user_bad")
    with pytest.raises(InputError, match="unknown scene_preset 'no_such_scene'"):
        resolve_scene_ref("no_such_scene")
    with pytest.raises(InputError, match="not found"):
        resolve_scene_ref("./does/not/exist")


def test_two_directories_cannot_claim_the_same_id(tmp_path: Path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first = _new_pack(tmp_path / "a", "one", "same_id")
    second = _new_pack(tmp_path / "b", "two", "same_id")
    resolve_scene_ref(str(first))
    with pytest.raises(InputError, match="already bound to another directory"):
        resolve_scene_ref(str(second))


def test_project_spec_accepts_scene_directory_and_yaml_resolves_relative_to_spec(tmp_path: Path):
    pack = _new_pack(tmp_path, "my_scene", "spec_scene")
    spec = ProjectSpec(scene_preset=str(pack))
    assert spec.scene_preset == "spec_scene" and spec.states == ["idle", "welcome", "explain"]

    spec_dir = tmp_path / "proj"
    spec_dir.mkdir()
    (spec_dir / "project.yaml").write_text("scene_preset: ../my_scene\n", encoding="utf-8")
    scenes_mod._EXTERNAL_SCENES.clear()
    loaded = load_spec(spec_dir / "project.yaml")
    assert loaded.scene_preset == "spec_scene"
    # Legacy tolerance: an unknown plain id still loads (falls back to the default state set).
    assert ProjectSpec(scene_preset="never_defined").states == ProjectSpec().states


# ------------------------------------------------------------------------------ CLI
def _run(*args: str):
    return CliRunner().invoke(main, list(args))


def test_cli_scene_init_then_validate_roundtrip(tmp_path: Path):
    target = tmp_path / "cli_scene"
    init = _run("scene", "init", str(target), "--json")
    assert init.exit_code == 0, init.output
    payload = json.loads(init.stdout)
    assert payload["status"] == "PASS" and payload["scene_id"] == "cli_scene" and payload["errors"] == []

    ok = _run("scene", "validate", str(target), "--json")
    assert ok.exit_code == 0
    report = json.loads(ok.stdout)
    assert report["status"] == "PASS" and report["states"] == ["idle", "welcome", "explain"]
    human = _run("scene", "validate", str(target))
    assert human.exit_code == 0 and human.stdout.startswith("PASS scene-pack/v1: cli_scene")

    again = _run("scene", "init", str(target))
    assert again.exit_code == 2 and "not empty" in again.output


def test_cli_scene_validate_reports_errors_with_exit_code_2(tmp_path: Path):
    pack = _edit(_new_pack(tmp_path), _set("standard_template", "../evil.jpg"))
    (pack / "x.sh").write_text("echo hi", encoding="utf-8")
    as_json = _run("scene", "validate", str(pack), "--json")
    assert as_json.exit_code == 2
    report = json.loads(as_json.stdout)
    assert report["status"] == "FAIL" and report["ok"] is False
    assert any("'..'" in e for e in report["errors"]) and any("x.sh" in e for e in report["errors"])
    human = _run("scene", "validate", str(pack))
    assert human.exit_code == 2 and human.stdout.startswith("FAIL") and "  ERROR:" in human.stdout
    missing = _run("scene", "validate", str(tmp_path / "nope"), "--json")
    assert missing.exit_code == 2 and "scene directory not found" in json.loads(missing.stdout)["errors"][0]


def test_cli_validates_builtin_and_shipped_example():
    for target in (SCENES_ROOT / "showroom_presenter", SCENES_ROOT / "livestream_host", EXAMPLE_TEMPLATE):
        result = _run("scene", "validate", str(target), "--json")
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["ok"] is True


def test_cli_anchor_prompt_with_external_dir_and_scenes_listing(isolated_scene_dirs: Path, tmp_path: Path):
    pack = _new_pack(tmp_path, "ext_scene")
    result = _run("anchor-prompt", "--scene-preset", str(pack) + "/", "--json")
    assert result.exit_code == 0, result.output
    plan = json.loads(result.stdout)
    assert plan["background_preset"] == "studio_light" and plan["framing"] == "half_body"
    assert plan["use_standard_template"] is True
    assert plan["reference_images"][1]["path"] == str(pack.resolve() / "standard_template.jpg")

    init_scene_pack(isolated_scene_dirs / "user_scene")
    by_name = _run("anchor-prompt", "--scene-preset", "user_scene", "--json")
    assert by_name.exit_code == 0, by_name.output
    assert json.loads(by_name.stdout)["reference_images"][1]["path"].startswith(str(isolated_scene_dirs.resolve()))

    listing = _run("scenes", "--json")
    sources = {s["id"]: s["source"] for s in json.loads(listing.stdout)["scenes"]}
    assert sources["showroom_presenter"] == "builtin" and sources["user_scene"] == "user"


def test_cli_anchor_prompt_unknown_or_invalid_scene_fails_with_json_and_exit_2(tmp_path: Path):
    unknown = _run("anchor-prompt", "--scene-preset", "ghost_scene", "--json")
    assert unknown.exit_code == 2 and json.loads(unknown.stdout)["status"] == "FAIL"
    bad = _edit(_new_pack(tmp_path), _set("emotion_routing.welcome", ["ghost"]))
    result = _run("anchor-prompt", "--scene-preset", str(bad), "--json")
    assert result.exit_code == 2 and "references unknown state" in json.loads(result.stdout)["error"]


# --------------------------------------------- PR #28 follow-up: default background metadata
def _plan(*args: str) -> dict[str, Any]:
    result = _run("anchor-prompt", "--json", *args)
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_livestream_host_default_background_metadata_follows_scene_default():
    plan = _plan("--scene-preset", "livestream_host")
    assert plan["background_preset"] == "studio_light"  # was hard-coded hologram_pure_black
    assert plan["scene_preset"] == "livestream_host"
    # Prompts/refs now follow the same studio_light default as an explicit flag would.
    assert plan == _plan("--scene-preset", "livestream_host", "--background-preset", "studio_light")
    assert plan != _plan("--scene-preset", "livestream_host", "--background-preset", "hologram_pure_black")


def test_explicit_background_preset_still_wins_for_livestream_host():
    assert _plan("--scene-preset", "livestream_host", "--background-preset", "hologram_pure_black")["background_preset"] == "hologram_pure_black"
    assert _plan("--scene-preset", "livestream_host", "--background-preset", "studio_white")["background_preset"] == "studio_white"


def test_showroom_presenter_defaults_stay_backward_compatible():
    assert _plan()["background_preset"] == "hologram_pure_black"
    assert _plan("--scene-preset", "showroom_presenter")["background_preset"] == "hologram_pure_black"
    assert _plan("--scene-preset", "showroom_presenter", "--background-preset", "studio_light")["background_preset"] == "studio_light"


def test_spec_background_preset_is_not_overridden_by_scene_default(tmp_path: Path):
    spec = tmp_path / "p.yaml"
    spec.write_text("scene_preset: livestream_host\nbackground_preset: hologram_dark\n", encoding="utf-8")
    assert _plan("--spec", str(spec))["background_preset"] == "hologram_dark"
