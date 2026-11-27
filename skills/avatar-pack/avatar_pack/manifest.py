from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .media import sha256_file, video_info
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
    seam_lock_frames: int = 10,
    anchor_method: str = "median_composite",
) -> dict[str, Any]:
    pack_dir = Path(pack_dir).expanduser().resolve()
    anchor = pack_dir / "anchors" / "common_anchor.png"
    states = []
    for state in STATE_ORDER:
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
                "width": info.width,
                "height": info.height,
                "first_frame_type": "I",
                "last_frame_type": "I",
                "seam_lock_frames": seam_lock_frames,
                "metrics": {
                    "first_ssim": metrics.get("anchor_ssim_first"),
                    "last_ssim": metrics.get("anchor_ssim_last"),
                    "first_mad": metrics.get("anchor_mad_first"),
                    "last_mad": metrics.get("anchor_mad_last"),
                },
            }
        )

    summary = qa_report.get("summary", {})
    manifest = {
        "schema_version": "1.0",
        "pack_id": f"{character_id}_v1",
        "character_id": character_id,
        "version": "v1",
        "provider": provider_kind,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "media_spec": qa_report.get("media_spec"),
        "anchor": {
            "path": "anchors/common_anchor.png",
            "sha256": sha256_file(anchor),
            "derivation_method": anchor_method,
            "source_clip_ids": [s for s in STATE_ORDER if s != "idle"],
        },
        "states": states,
        "emotion_routing": {
            "neutral": ["idle"],
            "welcome": ["welcome"],
            "thinking": ["thinking"],
            "explain": ["explain_base", "explain_left", "explain_right", "explain"],
            "happy": ["happy"],
            "nod": ["nod"],
        },
        "qa_summary": {
            "status": qa_report.get("status"),
            "min_anchor_ssim": summary.get("min_anchor_ssim"),
            "min_cut_ssim": summary.get("min_cut_ssim"),
            "max_cut_mad": summary.get("max_cut_mad"),
            "lossless_concat_ok": summary.get("lossless_concat_ok"),
            "lipsync_ready": summary.get("lipsync_ready"),
            "checked_at": datetime.now(timezone.utc).isoformat(),
        },
        "adapter": adapter_report,
        "adapter_verify": adapter_verify,
    }
    (pack_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest
