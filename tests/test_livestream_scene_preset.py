"""Unit tests for scene.json custom states schema, livestream_host 8-state preset, and dynamic runtime EmotionProfile loading."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from avatar_pack.errors import InputError
from avatar_pack.prompts import compile_video_prompt, load_prompts, state_video_prompt
from avatar_pack.scenes import (
    DEFAULT_SCENE_PRESET,
    list_scene_presets,
    load_scene_preset,
    resolve_standard_template,
    scene_emotion_routing,
    scene_silent_states,
    scene_state_order,
    scene_states,
)
from avatar_pack.spec import STATE_ORDER, ProjectSpec
from runtime.emotions import (
    EmotionPrefixParser,
    load_emotion_profile,
    load_emotion_profile_from_manifest,
    load_emotion_profile_from_scene,
    render_emotion_prompt,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
LIVESTREAM_SCENE_JSON = (
    REPO_ROOT
    / "skills"
    / "avatar-pack"
    / "avatar_pack"
    / "resources"
    / "scenes"
    / "livestream_host"
    / "scene.json"
)
LIVESTREAM_STATES = [
    "idle",
    "welcome",
    "pitch_a",
    "pitch_b",
    "point_cart",
    "showcase",
    "heart",
    "happy",
]


def test_livestream_host_scene_preset_discovery_and_8_states():
    presets = list_scene_presets()
    by_id = {p["id"]: p for p in presets}
    assert "showroom_presenter" in by_id
    assert "livestream_host" in by_id
    assert by_id["showroom_presenter"]["state_count"] == 9
    assert by_id["livestream_host"]["state_count"] == 8
    assert by_id["livestream_host"]["states"] == LIVESTREAM_STATES

    preset = load_scene_preset("livestream_host")
    assert preset["default_framing"] == "half_body"
    assert resolve_standard_template("livestream_host").is_file()
    assert scene_state_order("livestream_host") == LIVESTREAM_STATES
    assert scene_silent_states("livestream_host") == frozenset({"idle"})

    # Backward compatibility: showroom_presenter has no custom states and keeps 9-state STATE_ORDER.
    assert scene_states(DEFAULT_SCENE_PRESET) == []
    assert scene_state_order(DEFAULT_SCENE_PRESET) == list(STATE_ORDER)


def test_livestream_host_action_prompt_safety_constraints():
    prompts = load_prompts(scene_preset="livestream_host")
    assert prompts["state_order"] == LIVESTREAM_STATES

    point_cart_en = state_video_prompt(prompts, "point_cart")
    assert "bottom-left" in point_cart_en.lower()
    assert "camera" in point_cart_en.lower()

    showcase_en = state_video_prompt(prompts, "showcase")
    assert "empty" in showcase_en.lower()
    assert "no physical" in showcase_en.lower()

    heart_en = state_video_prompt(prompts, "heart")
    assert "chest" in heart_en.lower()
    assert "never cover" in heart_en.lower() or "lips" in heart_en.lower()

    pos_zh, neg_zh = compile_video_prompt(
        prompts,
        "heart",
        provider_kind="aliyun_dashscope",
        background_preset="studio_light",
    )
    assert "比心" in pos_zh
    assert "嘴唇" in pos_zh or "下巴" in pos_zh
    assert "hand covering mouth" in neg_zh


def test_project_spec_auto_resolves_scene_states():
    default_spec = ProjectSpec()
    assert default_spec.scene_preset == "showroom_presenter"
    assert default_spec.states == list(STATE_ORDER)

    live_spec = ProjectSpec(scene_preset="livestream_host")
    assert live_spec.states == LIVESTREAM_STATES

    with pytest.raises(ValueError, match="states must be exactly"):
        ProjectSpec(scene_preset="livestream_host", states=list(STATE_ORDER))


def test_scene_states_validation_requires_idle(tmp_path: Path):
    bad_dir = tmp_path / "bad_scene"
    bad_dir.mkdir()
    (bad_dir / "standard_template.jpg").write_bytes(b"fake-jpg")
    (bad_dir / "scene.json").write_text(
        json.dumps(
            {
                "id": "bad_scene",
                "standard_template": "standard_template.jpg",
                "poses": {"natural_hands": {"prompt_2ref": "p2", "prompt_3ref": "p3"}},
                "states": [{"id": "welcome"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(InputError, match="must include an 'idle' state"):
        load_scene_preset("bad_scene", scenes_root=tmp_path)


def test_runtime_dynamic_load_from_livestream_scene_and_prompt_injection():
    profile = load_emotion_profile_from_scene(LIVESTREAM_SCENE_JSON, character_id="luna")
    assert profile.scene == "livestream_host"
    assert profile.idle_avatar_id == "luna_idle"
    assert set(profile.avatar_ids) == {f"luna_{s}" for s in LIVESTREAM_STATES}
    assert set(profile.emotions.keys()) == {
        "neutral",
        "welcome",
        "pitch",
        "point_cart",
        "showcase",
        "heart",
        "happy",
    }
    assert profile.normalize_emotion("pitch_a") == "pitch"
    assert profile.normalize_emotion("pitch_b") == "pitch"
    assert profile.normalize_emotion("cart") == "point_cart"
    assert profile.keyword_emotion("点击左下角小黄车拍下") == "point_cart"
    assert profile.keyword_emotion("给家人们比心感谢关注") == "heart"

    rendered = render_emotion_prompt(profile)
    for emo in ("neutral", "welcome", "pitch", "point_cart", "showcase", "heart", "happy"):
        assert f"[emo:{emo}]" in rendered

    parser = EmotionPrefixParser(profile)
    events = list(parser.observe("[emo:point_cart] 点击左下角小黄车！(emo:heart) 感谢支持")) + list(
        parser.observe("", final=True)
    )
    emitted = [(e.kind, e.metadata.get("emo") if e.kind == "avatar.emotion" else e.text) for e in events]
    assert emitted == [
        ("avatar.emotion", "point_cart"),
        ("delta", "点击左下角小黄车！"),
        ("avatar.emotion", "heart"),
        ("delta", " 感谢支持"),
    ]


def test_runtime_dynamic_load_from_manifest_and_default_compat(tmp_path: Path):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "character_id": "mia",
                "scene_preset": "livestream_host",
                "states": [
                    {"state_id": s, "frame_count": 100, "fps": "25/1", "duration": 4.0}
                    for s in LIVESTREAM_STATES
                ],
                "emotion_routing": scene_emotion_routing("livestream_host"),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    profile = load_emotion_profile_from_manifest(manifest_path, scene_or_path=LIVESTREAM_SCENE_JSON)
    assert profile.scene == "livestream_host"
    assert profile.idle_avatar_id == "mia_idle"
    assert set(profile.avatar_ids) == {f"mia_{s}" for s in LIVESTREAM_STATES}

    # Existing 9-state default profile remains 100% intact.
    default_profile = load_emotion_profile()
    assert len(default_profile.avatar_ids) == 9
    assert default_profile.idle_avatar_id == "demo_idle"


def test_livestream_host_end_to_end_build_verify_adapter_bake_and_local_import(tmp_path: Path):
    import cv2
    import numpy as np

    from avatar_pack.adapter import verify_adapter
    from avatar_pack.bake import bake_pack
    from avatar_pack.media import write_frames
    from avatar_pack.pipeline import Pipeline
    from avatar_pack.providers.local_import import LocalImportProvider
    from avatar_pack.verify import verify_pack

    import_dir = tmp_path / "imports"
    import_dir.mkdir()
    width, height, frames_count = 160, 284, 24

    base_frame = np.full((height, width, 3), 120, dtype=np.uint8)
    cv2.rectangle(base_frame, (40, 50), (120, 140), (180, 150, 130), -1)
    anchor_img = import_dir / "anchor.png"
    assert cv2.imwrite(str(anchor_img), base_frame)

    for idx, state in enumerate(LIVESTREAM_STATES):
        clip_frames = []
        for f in range(frames_count):
            img = base_frame.copy()
            # Keep first/last frames anchored; gentle movement in the middle.
            if 2 <= f <= frames_count - 3:
                cx = 60 + ((f + idx * 3) % 40)
                cv2.circle(img, (cx, 200), 12, (60, 160, 220), -1)
            clip_frames.append(img)
        write_frames(clip_frames, import_dir / f"luna_{state}.mp4", fps=24, preset="ultrafast")

    local_provider = LocalImportProvider(
        character_id="luna",
        import_dir=import_dir,
        anchor_image=anchor_img,
        states=LIVESTREAM_STATES,
    )
    doc = local_provider.doctor()
    assert doc["found_videos"] == LIVESTREAM_STATES
    assert doc["missing_action_videos"] == []
    assert doc["has_dynamic_idle"] is True

    spec = ProjectSpec(
        character_id="luna",
        scene_preset="livestream_host",
        framing="half_body",
        width=width,
        height=height,
        fps=24,
        frames=frames_count,
        output_root=tmp_path / "packs",
        provider={
            "kind": "local_import",
            "import_dir": str(import_dir),
            "anchor_image": str(anchor_img),
            "use_imported_idle": True,
        },
    )
    pipe = Pipeline(spec)
    assert pipe.state_order == LIVESTREAM_STATES
    assert pipe.action_states == [s for s in LIVESTREAM_STATES if s != "idle"]

    build_report = pipe.stage_build(make_demo=True, engine="musetalk")
    assert build_report["status"] == "PASS"
    assert build_report["qa_status"] == "PASS"
    assert build_report["adapter_verify"] == "PASS"

    pack_dir = Path(build_report["pack_dir"])
    manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["scene_preset"] == "livestream_host"
    assert [s["state_id"] for s in manifest["states"]] == LIVESTREAM_STATES
    assert manifest["emotion_routing"] == scene_emotion_routing("livestream_host")

    # Standalone verify_pack and verify_adapter auto-detect 8 states from manifest without extra flags.
    standalone_qa = verify_pack(pack_dir, prefix="luna")
    assert standalone_qa["status"] == "PASS"
    assert set(standalone_qa["states"].keys()) == set(LIVESTREAM_STATES)
    assert standalone_qa["splice"]["expected_frames"] == 10 * frames_count

    standalone_adapter = verify_adapter(pack_dir, avatar_id="luna")
    assert standalone_adapter["status"] == "PASS"
    assert set(standalone_adapter["states"].keys()) == set(LIVESTREAM_STATES)
    assert standalone_adapter["fragment_ok"] is True

    # Generated fragment must pass strict EmotionProfile validation.
    frag_profile = load_emotion_profile(pack_dir / "adapters" / "livetalking" / "avatar_emotions.fragment.json")
    assert frag_profile.scene == "livestream_host"
    assert set(frag_profile.avatar_ids) == {f"luna_{s}" for s in LIVESTREAM_STATES}
    assert frag_profile.normalize_emotion("point_cart") == "point_cart"
    assert frag_profile.normalize_emotion("pitch_a") == "pitch"

    # Bake dry-run gate accepts 8-state pack and rejects unknown 9-state IDs.
    bake_plan = bake_pack(pack_dir, avatar_id="luna", engine="musetalk", dry_run=True)
    assert bake_plan["status"] == "DRY_RUN"
    assert [s["state"] for s in bake_plan["states"]] == LIVESTREAM_STATES

    with pytest.raises(InputError, match="unknown bake states"):
        bake_pack(pack_dir, avatar_id="luna", engine="musetalk", states=["explain_left"], dry_run=True)

    # Dynamic runtime loader from built manifest.json.
    runtime_profile = load_emotion_profile_from_manifest(pack_dir / "manifest.json", scene_or_path=LIVESTREAM_SCENE_JSON)
    assert runtime_profile.scene == "livestream_host"
    assert set(runtime_profile.avatar_ids) == {f"luna_{s}" for s in LIVESTREAM_STATES}

