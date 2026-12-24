from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

from .errors import InputError
from .media import (
    check_animated_talk_mouth_window,
    check_video_black_frames,
    check_video_boundary_speed,
    check_video_loop_and_freeze,
    check_video_mouth_closure,
    check_video_tail_convergence,
    concat_copy,
    format_fps_ratio,
    fps_matches,
    keyframe_indices,
    normalize_fps_value,
    parse_fps_value,
    read_frames,
    sha256_file,
    video_info,
)
from .scenes import DEFAULT_SCENE_PRESET, scene_splice_sequence, scene_state_order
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


def compute_splice_boundaries(segment_frames: list[int]) -> list[int]:
    """Return cumulative frame offsets for the start of each concatenated segment."""
    boundaries: list[int] = []
    acc = 0
    for count in segment_frames:
        boundaries.append(acc)
        acc += count
    return boundaries


def splice_boundaries_are_keyframes(
    keyframes: list[int],
    frames: int | None = None,
    segment_count: int | None = None,
    *,
    segment_frames: list[int] | None = None,
) -> bool:
    """True when every concatenated segment starts on a keyframe.

    Supports both fixed-length segments ``(frames, segment_count)`` and explicit
    variable-length per-segment frame counts ``segment_frames``.

    ffmpeg versions differ on whether an already-keyframed final source frame is
    re-marked after `-c copy` concat. The lossless-concat invariant is that each
    segment boundary is seekable, not a fixed number of keyframes per segment.
    """
    if segment_frames is not None:
        if not segment_frames or any(n <= 0 for n in segment_frames):
            return False
        boundaries = set(compute_splice_boundaries(segment_frames))
        return boundaries.issubset(set(keyframes))
    if frames is None or segment_count is None or frames <= 0 or segment_count <= 0:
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
    fps: int | float = 24,
) -> dict[str, bool]:
    expected_duration = frames / float(fps)
    duration_tol = max(0.15, 2.0 / float(fps))
    return {
        "resolution": [info.width, info.height] == [width, height],
        "fps": fps_matches(info.fps_num, info.fps_den, fps),
        "frame_count": info.nb_frames == frames and info.nb_frames >= 2,
        "duration": abs(info.duration - expected_duration) <= duration_tol,
        "audio_absent": info.audio_streams == 0,
        "codec_h264": info.codec == "h264",
        "profile_high": info.profile.lower().startswith("high"),
        "pix_fmt_yuv420p": info.pix_fmt == "yuv420p",
        "color_bt709": info.color_space == "bt709",
        "no_b_frames": info.has_b_frames == 0,
        "faststart": _has_faststart(clip),
    }


def _resolve_verify_states(
    manifest_data: dict[str, Any],
    *,
    scene_preset: str | None = None,
    states_order: list[str] | None = None,
    splice_sequence: list[str] | None = None,
) -> tuple[str | None, list[str], list[str]]:
    raw_manifest_scene = manifest_data.get("scene_preset")
    resolved_scene = (
        scene_preset
        if scene_preset
        else (str(raw_manifest_scene) if isinstance(raw_manifest_scene, str) and raw_manifest_scene.strip() else None)
    )

    if states_order:
        resolved_states = list(states_order)
    elif scene_preset:
        try:
            resolved_states = scene_state_order(scene_preset)
        except InputError:
            resolved_states = list(STATE_ORDER)
    elif isinstance(manifest_data.get("states"), list) and manifest_data["states"]:
        manifest_ids = [
            str(item["state_id"])
            for item in manifest_data["states"]
            if isinstance(item, dict) and item.get("state_id")
        ]
        resolved_states = manifest_ids if manifest_ids else list(STATE_ORDER)
    elif resolved_scene:
        try:
            resolved_states = scene_state_order(resolved_scene)
        except InputError:
            resolved_states = list(STATE_ORDER)
    else:
        resolved_states = list(STATE_ORDER)

    if splice_sequence:
        resolved_splice = list(splice_sequence)
    else:
        candidate: list[str] | None = None
        if resolved_scene and resolved_scene != DEFAULT_SCENE_PRESET:
            try:
                seq = scene_splice_sequence(resolved_scene)
                if seq and all(s in resolved_states for s in seq):
                    candidate = seq
            except InputError:
                candidate = None
        if candidate is not None:
            resolved_splice = candidate
        elif resolved_states == list(STATE_ORDER):
            resolved_splice = list(SPLICE_SEQUENCE)
        elif "idle" in resolved_states:
            resolved_splice = ["idle", *[s for s in resolved_states if s != "idle"], "idle"]
        else:
            resolved_splice = list(resolved_states)

    return resolved_scene, resolved_states, resolved_splice


def verify_pack(
    pack_dir: str | Path,
    *,
    anchor_path: str | Path | None = None,
    prefix: str | None = None,
    frames: int | None = None,
    width: int | None = None,
    height: int | None = None,
    fps: int | float | None = None,
    make_demo: bool = True,
    idle_source: str | None = None,
    warnings: list[str] | None = None,
    check_mouth_closure: bool = True,
    avatar_style: str | None = None,
    lip_mode: str | None = None,
    prefer_manifest_counts: bool = True,
    scene_preset: str | None = None,
    states_order: list[str] | None = None,
    splice_sequence: list[str] | None = None,
) -> dict[str, Any]:
    """Run deterministic ffprobe spec checks and lossless concat keyframe verification.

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

    resolved_scene, resolved_states, resolved_splice = _resolve_verify_states(
        manifest_data,
        scene_preset=scene_preset,
        states_order=states_order,
        splice_sequence=splice_sequence,
    )

    clips: dict[str, Path] = {state: _find_clip(pack_dir, state, prefix) for state in resolved_states}
    infos = {state: video_info(clips[state]) for state in resolved_states}

    if fps is not None:
        parsed_explicit = parse_fps_value(fps)
        if parsed_explicit is None:
            raise InputError(f"invalid fps: {fps!r} (must be a finite positive number)")
        resolved_fps: int | float = parsed_explicit
    else:
        parsed_fps = parse_fps_value(manifest_media.get("fps"))
        if parsed_fps is not None:
            resolved_fps = parsed_fps
        else:
            first_info = infos[resolved_states[0]]
            resolved_fps = normalize_fps_value(first_info.fps_num, first_info.fps_den, default=24)

    expected_per_state: dict[str, int]
    if frames is not None:
        expected_per_state = {state: int(frames) for state in resolved_states}
    elif prefer_manifest_counts:
        manifest_counts: dict[str, int] = {}
        if isinstance(manifest_data.get("states"), list):
            for item in manifest_data["states"]:
                if isinstance(item, dict) and item.get("state_id") in resolved_states:
                    raw_cnt = item.get("nb_frames")
                    if raw_cnt is None:
                        raw_cnt = item.get("frame_count")
                    if isinstance(raw_cnt, int) and not isinstance(raw_cnt, bool) and raw_cnt >= 2:
                        manifest_counts[item["state_id"]] = raw_cnt
        if len(manifest_counts) == len(resolved_states):
            expected_per_state = manifest_counts
        else:
            mf = manifest_media.get("frame_count")
            if isinstance(mf, int) and not isinstance(mf, bool) and mf >= 2:
                expected_per_state = {state: mf for state in resolved_states}
            else:
                expected_per_state = {state: max(2, infos[state].nb_frames) for state in resolved_states}
    else:
        expected_per_state = {state: max(2, infos[state].nb_frames) for state in resolved_states}

    unique_expected = set(expected_per_state.values())
    media_frame_count: int | None = next(iter(unique_expected)) if len(unique_expected) == 1 else None
    is_variable_length = len(unique_expected) > 1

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

    per_state: dict[str, dict[str, Any]] = {}
    failed_states: list[str] = []
    mouth_failed_states: list[str] = []
    black_failed_states: list[str] = []
    warned_states: list[str] = []
    qa_warnings: list[str] = []
    items = []

    for state in resolved_states:
        clip = clips[state]
        info = infos[state]
        exp_n = expected_per_state[state]
        kf = keyframe_indices(clip)
        codec = _codec_checks(info, clip, exp_n, width=width, height=height, fps=resolved_fps)
        codec["first_and_last_keyframe"] = kf == [0, exp_n - 1]
        decoded = read_frames(clip)
        if decoded:
            items.append((state, decoded[min(len(decoded) - 1, exp_n // 2)]))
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
        black_check = check_video_black_frames(clip, frames=decoded)
        speed_check = check_video_boundary_speed(clip, frames=decoded)
        loop_check = check_video_loop_and_freeze(clip, frames=decoded, state=state)
        talk_window_check = check_animated_talk_mouth_window(
            clip,
            frames=decoded,
            avatar_style=avatar_style,
            lip_mode=lip_mode,
            state=state,
        )
        mouth_ok = mouth_check.get("status") != "FAIL"
        if not mouth_ok:
            mouth_failed_states.append(state)
        black_ok = black_check.get("status") != "FAIL"
        if not black_ok:
            black_failed_states.append(state)
        state_warnings: list[str] = []
        for check_name, check_obj in (
            ("black_frames", black_check),
            ("boundary_speed", speed_check),
            ("loop_and_freeze", loop_check),
            ("animated_talk_window", talk_window_check),
            ("tail_convergence", tail_check),
        ):
            if check_obj.get("status") == "WARN":
                msg = f"[{check_name.upper()}_WARN] state={state}"
                state_warnings.append(msg)
                qa_warnings.append(msg)
        if state_warnings:
            warned_states.append(state)
        # Only deterministic hard failures (codec/keyframes, dead black frame, mouth_closure FAIL)
        # flip state status to FAIL; heuristic checks remain advisory WARN.
        passed = all(codec.values()) and mouth_ok and black_ok
        if not passed:
            failed_states.append(state)
        per_state[state] = {
            "path": str(clip),
            "sha256": sha256_file(clip),
            "frame_count": info.nb_frames,
            "nb_frames": info.nb_frames,
            "fps": f"{info.fps_num}/{info.fps_den}",
            "duration": round(info.duration, 4),
            "keyframes": kf,
            "codec": codec,
            "mouth_closure": mouth_check,
            "tail_convergence": tail_check,
            "black_frames": black_check,
            "boundary_speed": speed_check,
            "loop_and_freeze": loop_check,
            "animated_talk_window": talk_window_check,
            "status": "PASS" if passed else "FAIL",
        }

    splice_path = qa_dir / "splice_verify.mp4"
    sequence = [clips[s] for s in resolved_splice]
    segment_frames = [expected_per_state[s] for s in resolved_splice]
    expected_total_frames = sum(segment_frames)
    expected_boundaries = compute_splice_boundaries(segment_frames)
    try:
        concat_copy(sequence, splice_path)
        splice_info = video_info(splice_path)
        splice_keyframes = keyframe_indices(splice_path)
        boundary_keyframes_ok = splice_boundaries_are_keyframes(
            splice_keyframes, segment_frames=segment_frames
        )
        lossless_concat_ok = (
            splice_info.nb_frames == expected_total_frames and boundary_keyframes_ok
        )
        splice_report: dict[str, Any] = {
            "path": str(splice_path),
            "frame_count": splice_info.nb_frames,
            "expected_frames": expected_total_frames,
            "duration": round(splice_info.duration, 4),
            "keyframes": len(splice_keyframes),
            "keyframe_indices": splice_keyframes,
            "expected_boundaries": expected_boundaries,
            "segment_frames": segment_frames,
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
        **({"scene_preset": resolved_scene} if resolved_scene else {}),
        "idle_source": idle_source or "unknown",
        "warnings": report_warnings,
        "qa_warnings": qa_warnings,
        "anchor": {"path": str(anchor_path), "sha256": sha256_file(anchor_path)},
        "media_spec": {
            "width": width,
            "height": height,
            "fps": format_fps_ratio(resolved_fps),
            "frame_count": media_frame_count,
            "variable_length": is_variable_length,
            "state_frame_counts": dict(expected_per_state),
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
        "black_failed_states": black_failed_states,
        "warned_states": warned_states,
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
            "black_frames_ok": not black_failed_states,
            "boundary_keyframes_ok": bool(splice_report.get("boundary_keyframes_ok")),
            "lossless_concat_ok": bool(splice_report.get("lossless_concat_ok")),
            "qa_warning_count": len(qa_warnings),
        },
    }
    (qa_dir / "qa_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return report
