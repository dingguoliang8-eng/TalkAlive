from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .media import sha256_file, video_info
from .scenes import DEFAULT_SCENE_EMOTION_ROUTING, DEFAULT_SCENE_PRESET
from .seamlock import DEFAULT_BLEND_FRAMES
from .spec import STATE_ORDER


def build_manifest(
    pack_dir: str | Path,
    *,
    character_id: str,
    qa_report: dict[str, Any],
    adapter_report: dict[str, Any] | None = None,
    adapter_verify: dict[str, Any] | None = None,
    provider_kind: str = "local_import",
    idle_source: str = "procedural_idle",
    seam_lock_frames: int = DEFAULT_BLEND_FRAMES,
    anchor_method: str = "median_composite",
    avatar_style: str = "realistic",
    lip_mode: str | None = None,
    lip_sync_required: bool | None = None,
    scene_preset: str = DEFAULT_SCENE_PRESET,
    states_order: list[str] | None = None,
    emotion_routing: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    pack_dir = Path(pack_dir).expanduser().resolve()
    anchor = pack_dir / "anchors" / "common_anchor.png"
    ordered_states = list(states_order) if states_order else list(STATE_ORDER)
    states = []
    for state in ordered_states:
        clip = pack_dir / "clips" / f"{character_id}_{state}.mp4"
        if not clip.is_file():
            clip = pack_dir / "clips" / f"{state}.mp4"
        info = video_info(clip)
        metrics = qa_report.get("states", {}).get(state, {})
        states.append(
            {
                "state_id": state,
                "source_kind": idle_source if state == "idle" else provider_kind,
                "path": str(clip.relative_to(pack_dir)),
                "sha256": sha256_file(clip),
                "bytes": clip.stat().st_size,
                "frame_count": info.nb_frames,
                "nb_frames": info.nb_frames,
                "fps": f"{info.fps_num}/{info.fps_den}",
                "duration": round(info.duration, 4),
                "width": info.width,
                "height": info.height,
                "first_frame_type": "I",
                "last_frame_type": "I",
                "seam_lock_frames": seam_lock_frames,
            }
        )

    summary = qa_report.get("summary", {})
    resolved_lip_mode = lip_mode if lip_mode and lip_mode != "auto" else (
        "animated_talk" if avatar_style == "stylized_3d" else "closed_lips"
    )
    resolved_lip_sync = (
        lip_sync_required
        if lip_sync_required is not None
        else (avatar_style == "realistic" or resolved_lip_mode == "closed_lips")
    )
    resolved_routing = (
        {k: list(v) for k, v in emotion_routing.items()}
        if emotion_routing
        else (
            {k: list(v) for k, v in DEFAULT_SCENE_EMOTION_ROUTING.items()}
            if ordered_states == list(STATE_ORDER)
            else {("neutral" if s == "idle" else s): [s] for s in ordered_states}
        )
    )
    manifest = {
        "schema_version": "1.0",
        "pack_id": f"{character_id}_v1",
        "character_id": character_id,
        "version": "v1",
        "scene_preset": scene_preset,
        "avatar_style": avatar_style,
        "lip_mode": resolved_lip_mode,
        "lip_sync_required": resolved_lip_sync,
        "provider": provider_kind,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "media_spec": qa_report.get("media_spec"),
        "anchor": {
            "path": "anchors/common_anchor.png",
            "sha256": sha256_file(anchor),
            "derivation_method": anchor_method,
            "source_clip_ids": [s for s in ordered_states if s != "idle"],
        },
        "states": states,
        "emotion_routing": resolved_routing,
        "qa_summary": {
            "status": qa_report.get("status"),
            "spec_ok": summary.get("spec_ok"),
            "boundary_keyframes_ok": summary.get("boundary_keyframes_ok"),
            "lossless_concat_ok": summary.get("lossless_concat_ok"),
            "splice_preview": qa_report.get("splice_preview"),
            "checked_at": datetime.now(timezone.utc).isoformat(),
        },
        "adapter": adapter_report,
        "adapter_verify": adapter_verify,
    }
    (pack_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest
