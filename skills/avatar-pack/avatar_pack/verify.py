from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

from .errors import InputError
from .media import (
    check_video_mouth_closure,
    check_video_tail_convergence,
    concat_copy,
    keyframe_indices,
    read_frames,
    sha256_file,
    video_info,
)
from .spec import SPLICE_SEQUENCE, STATE_ORDER, SYNTH_IDLE_FALLBACK_WARNING
from .vision import contact_sheet


def _has_faststart(path: Path) -> bool:
    """Return True when the MP4 top-level `moov` atom appears before `mdat` (faststart)."""
    try:
        file_size = path.stat().st_size
        offset = 0
        moov_pos: int | None = None
        mdat_pos: int | None = None
        with path.open("rb") as fh:
            while offset + 8 <= file_size:
                fh.seek(offset)
                header = fh.read(8)
                if len(header) < 8:
                    break
                size, atom_type = struct.unpack(">I4s", header)
                if size == 1:
                    ext = fh.read(8)
                    if len(ext) < 8:
                        break
                    size = struct.unpack(">Q", ext)[0]
                elif size == 0:
                    size = file_size - offset
                if size < 8:
                    break
                if atom_type == b"moov" and moov_pos is None:
                    moov_pos = offset
                elif atom_type == b"mdat" and mdat_pos is None:
                    mdat_pos = offset
                if moov_pos is not None and mdat_pos is not None:
                    break
                offset += size
        return moov_pos is not None and (mdat_pos is None or moov_pos < mdat_pos)
    except OSError:
        return False


def splice_boundaries_are_keyframes(
    keyframes: list[int], frames: int, segment_count: int
) -> bool:
    """True when every concatenated segment starts on a keyframe.

    ffmpeg versions differ on whether an already-keyframed final source frame is
    re-marked after `-c copy` concat. The lossless-concat invariant is that each
    segment boundary is seekable, not a fixed number of keyframes per segment.
    """
    if frames <= 0 or segment_count <= 0:
        return False
    boundaries = {index * frames for index in range(segment_count)}
    return boundaries.issubset(set(keyframes))


def _find_clip(pack_dir: Path, state: str, prefix: str | None) -> Path:
    candidates = []
    if prefix:
        candidates.append(pack_dir / "clips" / f"{prefix}_{state}.mp4")
    candidates.extend([pack_dir / "clips" / f"{state}.mp4", pack_dir / "clips" / f"{state}.MP4"])
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise InputError(f"missing clip for state {state} under {pack_dir / 'clips'}")


def _codec_checks(
    info,
    clip: Path,
    frames: int,
    *,
    width: int = 1080,
    height: int = 1920,
    fps: int = 24,
) -> dict[str, bool]:
    expected_duration = frames / float(fps)
    return {
        "resolution": [info.width, info.height] == [width, height],
        "fps": (info.fps_num, info.fps_den) == (fps, 1),
        "frame_count": info.nb_frames == frames,
        "duration": abs(info.duration - expected_duration) <= 0.15,
        "audio_absent": info.audio_streams == 0,
        "codec_h264": info.codec == "h264",
        "profile_high": info.profile.lower().startswith("high"),
        "pix_fmt_yuv420p": info.pix_fmt == "yuv420p",
        "color_bt709": info.color_space == "bt709",
        "no_b_frames": info.has_b_frames == 0,
        "faststart": _has_faststart(clip),
    }


def verify_pack(
    pack_dir: str | Path,
    *,
    anchor_path: str | Path | None = None,
    prefix: str | None = None,
    frames: int | None = None,
    width: int | None = None,
    height: int | None = None,
    fps: int | None = None,
    make_demo: bool = True,
    idle_source: str | None = None,
    warnings: list[str] | None = None,
    check_mouth_closure: bool = True,
    avatar_style: str | None = None,
    lip_mode: str | None = None,
) -> dict[str, Any]:
    """Run deterministic ffprobe spec checks and 12-segment lossless concat keyframe verification.

    Visual quality, identity, wardrobe/wrist consistency, and transition smoothness are
    reviewed directly by a multimodal visual Agent on the exported anchor + splice preview.
    """
    pack_dir = Path(pack_dir).expanduser().resolve()
    qa_dir = pack_dir / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)
    anchor_path = Path(anchor_path) if anchor_path else pack_dir / "anchors" / "common_anchor.png"
    if not anchor_path.is_file():
        raise InputError(f"missing common anchor: {anchor_path}")

    manifest_media: dict[str, Any] = {}
    manifest_data: dict[str, Any] = {}
    manifest_path = pack_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            parsed_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(parsed_manifest, dict):
                manifest_data = parsed_manifest
            if isinstance(manifest_data.get("media_spec"), dict):
                manifest_media = manifest_data["media_spec"]
        except Exception:
            manifest_media = {}

    if idle_source is None and isinstance(manifest_data.get("states"), list):
        for item in manifest_data["states"]:
            if isinstance(item, dict) and item.get("state_id") == "idle":
                sk = item.get("source_kind")
                if sk == "procedural_idle":
                    idle_source = "synth_idle_fallback"
                elif sk == "raw_dynamic_idle":
                    idle_source = "raw_dynamic"
                break

    report_warnings: list[str] = list(warnings or [])
    if idle_source == "synth_idle_fallback" and SYNTH_IDLE_FALLBACK_WARNING not in report_warnings:
        report_warnings.append(SYNTH_IDLE_FALLBACK_WARNING)

    if fps is None:
        raw_fps = manifest_media.get("fps")
        parsed_fps: int | None = None
        if isinstance(raw_fps, (int, float)) and raw_fps > 0:
            parsed_fps = int(round(raw_fps))
        elif isinstance(raw_fps, str) and raw_fps.strip():
            num_s, _, den_s = raw_fps.strip().partition("/")
            try:
                num, den = int(num_s), int(den_s or 1)
                if num > 0 and den > 0:
                    parsed_fps = int(round(num / den))
            except ValueError:
                parsed_fps = None
        fps = parsed_fps or 24
    if frames is None:
        frames = int(manifest_media.get("frame_count") or (fps * 4))
    if avatar_style is None:
        avatar_style = str(manifest_data.get("avatar_style") or "realistic")
    if lip_mode is None:
        lip_mode = str(manifest_data.get("lip_mode") or "auto")
    if width is None or height is None:
        mw = manifest_media.get("width")
        mh = manifest_media.get("height")
        if width is None:
            width = int(mw) if mw else 1080
        if height is None:
            height = int(mh) if mh else 1920

    clips: dict[str, Path] = {}
    per_state: dict[str, dict[str, Any]] = {}
    failed_states: list[str] = []
    mouth_failed_states: list[str] = []
    items = []

    for state in STATE_ORDER:
        clip = _find_clip(pack_dir, state, prefix)
        clips[state] = clip
        info = video_info(clip)
        kf = keyframe_indices(clip)
        codec = _codec_checks(info, clip, frames, width=width, height=height, fps=fps)
        codec["first_and_last_keyframe"] = kf == [0, frames - 1]
        decoded = read_frames(clip)
        if decoded:
            items.append((state, decoded[min(len(decoded) - 1, frames // 2)]))
        mouth_check = (
            check_video_mouth_closure(
                clip,
                frames=decoded,
                avatar_style=avatar_style,
                lip_mode=lip_mode,
            )
            if check_mouth_closure
            else {"status": "SKIPPED", "reason": "disabled"}
        )
        tail_check = check_video_tail_convergence(clip, frames=decoded)
        mouth_ok = mouth_check.get("status") != "FAIL"
        if not mouth_ok:
            mouth_failed_states.append(state)
        passed = all(codec.values()) and mouth_ok
        if not passed:
            failed_states.append(state)
        per_state[state] = {
            "path": str(clip),
            "sha256": sha256_file(clip),
            "frame_count": info.nb_frames,
            "duration": round(info.duration, 4),
            "keyframes": kf,
            "codec": codec,
            "mouth_closure": mouth_check,
            "tail_convergence": tail_check,
            "status": "PASS" if passed else "FAIL",
        }

    splice_path = qa_dir / "splice_verify.mp4"
    sequence = [clips[s] for s in SPLICE_SEQUENCE]
    try:
        concat_copy(sequence, splice_path)
        splice_info = video_info(splice_path)
        splice_keyframes = keyframe_indices(splice_path)
        boundary_keyframes_ok = splice_boundaries_are_keyframes(
            splice_keyframes, frames, len(SPLICE_SEQUENCE)
        )
        lossless_concat_ok = (
            splice_info.nb_frames == len(SPLICE_SEQUENCE) * frames and boundary_keyframes_ok
        )
        splice_report: dict[str, Any] = {
            "path": str(splice_path),
            "frame_count": splice_info.nb_frames,
            "expected_frames": len(SPLICE_SEQUENCE) * frames,
            "duration": round(splice_info.duration, 4),
            "keyframes": len(splice_keyframes),
            "keyframe_indices": splice_keyframes,
            "boundary_keyframes_ok": boundary_keyframes_ok,
            "lossless_concat_ok": lossless_concat_ok,
        }
    except Exception as exc:
        splice_report = {
            "status": "FAIL",
            "error": str(exc),
            "boundary_keyframes_ok": False,
            "lossless_concat_ok": False,
        }

    sheet_path = contact_sheet(items, qa_dir / "seam_contact_sheet.png") if items else None

    all_ok = not failed_states and bool(splice_report.get("lossless_concat_ok"))
    report: dict[str, Any] = {
        "schema_version": "3.0",
        "status": "PASS" if all_ok else "FAIL",
        "pack_dir": str(pack_dir),
        "idle_source": idle_source or "unknown",
        "warnings": report_warnings,
        "anchor": {"path": str(anchor_path), "sha256": sha256_file(anchor_path)},
        "media_spec": {
            "width": width,
            "height": height,
            "fps": f"{fps}/1",
            "frame_count": frames,
            "codec": "h264",
            "profile": "high",
            "pix_fmt": "yuv420p",
            "color_space": "bt709",
            "has_audio": False,
            "b_frames": 0,
            "faststart": True,
        },
        "states": per_state,
        "failed_states": failed_states,
        "mouth_failed_states": mouth_failed_states,
        "splice": splice_report,
        "contact_sheet": str(sheet_path) if sheet_path else None,
        "splice_preview": str(splice_path) if splice_path.is_file() else None,
        "transition_demo": str(splice_path) if make_demo and splice_path.is_file() else None,
        "visual_review_targets": {
            "anchor": str(anchor_path),
            "splice_preview": str(splice_path) if splice_path.is_file() else None,
            "contact_sheet": str(sheet_path) if sheet_path else None,
            "clips": {state: str(path) for state, path in clips.items()},
        },
        "summary": {
            "spec_ok": not failed_states,
            "mouth_closure_ok": not mouth_failed_states,
            "boundary_keyframes_ok": bool(splice_report.get("boundary_keyframes_ok")),
            "lossless_concat_ok": bool(splice_report.get("lossless_concat_ok")),
        },
    }
    (qa_dir / "qa_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return report
