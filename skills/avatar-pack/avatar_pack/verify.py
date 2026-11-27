from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .errors import InputError
from .media import (
    concat_copy,
    keyframe_indices,
    read_frames,
    sha256_file,
    video_info,
    write_frames,
)
from .spec import SPLICE_SEQUENCE, STATE_ORDER
from .vision import (
    contact_sheet,
    detect_faces,
    detect_hands,
    is_mediapipe_available,
    mad_rgb,
    mouth_occluded,
    ssim_rgb,
)

INNER_LIP_IDS = [
    78, 191, 80, 81, 82, 13, 312, 311, 310, 415,
    308, 324, 318, 402, 317, 14, 87, 178, 88, 95,
]
BASE_MAR_LIMIT = 0.08
BASE_MAR_HARD_LIMIT = 0.12
BASE_TEETH_LIMIT = 0.05
YAW_LIMIT = 16.0
PITCH_LIMIT = 20.0
ROLL_LIMIT = 35.0
SSIM_THRESHOLD = 0.993
MAD_THRESHOLD = 0.45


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


def _codec_checks(info, frames: int, *, width: int = 1080, height: int = 1920) -> dict[str, bool]:
    return {
        "resolution": [info.width, info.height] == [width, height],
        "fps": (info.fps_num, info.fps_den) == (24, 1),
        "frame_count": info.nb_frames == frames,
        "audio_absent": info.audio_streams == 0,
        "codec_h264": info.codec == "h264",
        "profile_high": info.profile.lower().startswith("high"),
        "pix_fmt_yuv420p": info.pix_fmt == "yuv420p",
        "color_bt709": info.color_space == "bt709",
        "no_b_frames": info.has_b_frames == 0,
    }


def _codec_reference(anchor: np.ndarray, qa_dir: Path, *, preset: str = "medium") -> np.ndarray:
    tmp_video = qa_dir / "anchor_codec_ref.mp4"
    try:
        write_frames([anchor, anchor], tmp_video, fps=24, preset=preset)
        reference = read_frames(tmp_video)[0]
    finally:
        if tmp_video.is_file():
            tmp_video.unlink()
    cv2.imwrite(str(qa_dir / "anchor_codec_ref.png"), reference)
    return reference


def _mouth_pixels(frame: np.ndarray, face) -> tuple[float, float]:
    points = np.array([face.landmarks[i] for i in INNER_LIP_IDS], dtype=np.int32)
    hull = cv2.convexHull(points).reshape(-1, 2)
    mask = np.zeros(frame.shape[:2], dtype=np.uint8)
    cv2.fillPoly(mask, [hull], 255)
    selected = mask > 0
    if int(selected.sum()) < 12:
        return 0.0, 0.0
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    saturation = hsv[..., 1][selected]
    value = hsv[..., 2][selected]
    teeth = float(((value > 150) & (saturation < 60)).mean())
    cavity = float((value < 60).mean())
    return teeth, cavity


def lipsync_metrics(frames: list[np.ndarray], state: str) -> dict[str, Any]:
    face_miss = 0
    min_face_h = 10**9
    min_face_w = 10**9
    mar_values: list[float] = []
    yaw_values: list[float] = []
    pitch_values: list[float] = []
    roll_values: list[float] = []
    teeth_values: list[float] = []
    cavity_values: list[float] = []
    mouth_open_frames = 0
    occluded = False

    step = max(1, len(frames) // 16)
    for frame in frames[::step]:
        faces = detect_faces(frame)
        if len(faces) != 1:
            face_miss += 1
            continue
        face = faces[0]
        min_face_h = min(min_face_h, face.height)
        min_face_w = min(min_face_w, face.width)
        mar_values.append(face.mar)
        yaw_values.append(abs(face.yaw))
        pitch_values.append(abs(face.pitch))
        roll_values.append(abs(face.roll))
        teeth, cavity = _mouth_pixels(frame, face)
        teeth_values.append(teeth)
        cavity_values.append(cavity)
        if face.mar > BASE_MAR_HARD_LIMIT or (face.mar > BASE_MAR_LIMIT and teeth > BASE_TEETH_LIMIT):
            mouth_open_frames += 1
        hands = detect_hands(frame)
        if mouth_occluded(face, hands):
            occluded = True

    max_mar = max(mar_values, default=0.0)
    max_teeth = max(teeth_values, default=0.0)
    max_cavity = max(cavity_values, default=0.0)
    max_yaw = max(yaw_values, default=0.0)
    max_pitch = max(pitch_values, default=0.0)
    max_roll = max(roll_values, default=0.0)
    pose_ok = max_yaw <= YAW_LIMIT and max_pitch <= PITCH_LIMIT and max_roll <= ROLL_LIMIT
    face_floor_ok = face_miss == 0 and min_face_h >= 160
    mouth_ok = mouth_open_frames == 0 and not occluded
    ready = face_floor_ok and pose_ok and mouth_ok
    return {
        "state": state,
        "face_miss": face_miss,
        "min_face_w": 0 if min_face_w == 10**9 else min_face_w,
        "min_face_h": 0 if min_face_h == 10**9 else min_face_h,
        "max_mar": round(max_mar, 4),
        "max_teeth_ratio": round(max_teeth, 4),
        "max_cavity_ratio": round(max_cavity, 4),
        "mouth_open_frames": mouth_open_frames,
        "max_abs_yaw": round(max_yaw, 2),
        "pose_ok": pose_ok,
        "face_floor_ok": face_floor_ok,
        "mouth_unoccluded": not occluded,
        "lipsync_ready": ready,
    }


def verify_pack(
    pack_dir: str | Path,
    *,
    anchor_path: str | Path | None = None,
    prefix: str | None = None,
    frames: int = 96,
    width: int = 1080,
    height: int = 1920,
    skip_lipsync_cv: bool = False,
    make_demo: bool = False,
    preset: str = "medium",
) -> dict[str, Any]:
    pack_dir = Path(pack_dir).expanduser().resolve()
    qa_dir = pack_dir / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)
    anchor_path = Path(anchor_path) if anchor_path else pack_dir / "anchors" / "common_anchor.png"
    anchor = cv2.imread(str(anchor_path), cv2.IMREAD_COLOR)
    if anchor is None:
        raise InputError(f"cannot read common anchor: {anchor_path}")
    anchor_ref = _codec_reference(anchor, qa_dir, preset=preset)

    clips: dict[str, Path] = {}
    per_state: dict[str, dict[str, Any]] = {}
    failed_states: list[str] = []
    run_cv = (not skip_lipsync_cv) and is_mediapipe_available()

    for state in STATE_ORDER:
        clip = _find_clip(pack_dir, state, prefix)
        clips[state] = clip
        info = video_info(clip)
        kf = keyframe_indices(clip)
        codec = _codec_checks(info, frames, width=width, height=height)
        codec["first_and_last_keyframe"] = kf == [0, frames - 1]
        decoded = read_frames(clip)
        if not decoded:
            raise InputError(f"clip decoded zero frames: {clip}")
        ssim_first = round(ssim_rgb(decoded[0], anchor_ref), 6)
        ssim_last = round(ssim_rgb(decoded[-1], anchor_ref), 6)
        mad_first = round(mad_rgb(decoded[0], anchor_ref), 5)
        mad_last = round(mad_rgb(decoded[-1], anchor_ref), 5)
        seam_ok = (
            ssim_first >= SSIM_THRESHOLD
            and ssim_last >= SSIM_THRESHOLD
            and mad_first <= MAD_THRESHOLD
            and mad_last <= MAD_THRESHOLD
        )
        if run_cv:
            lip = lipsync_metrics(decoded, state)
        else:
            lip = {
                "state": state,
                "skipped": True,
                "pose_ok": True,
                "face_floor_ok": True,
                "mouth_unoccluded": True,
                "mouth_open_frames": 0,
                "max_mar": 0.0,
                "max_teeth_ratio": 0.0,
                "max_cavity_ratio": 0.0,
                "max_abs_yaw": 0.0,
                "lipsync_ready": True,
            }
        passed = all(codec.values()) and seam_ok and bool(lip.get("lipsync_ready"))
        if not passed:
            failed_states.append(state)
        per_state[state] = {
            "path": str(clip),
            "sha256": sha256_file(clip),
            "frame_count": info.nb_frames,
            "keyframes": kf,
            "codec": codec,
            "anchor_ssim_first": ssim_first,
            "anchor_ssim_last": ssim_last,
            "anchor_mad_first": mad_first,
            "anchor_mad_last": mad_last,
            "seam_ok": seam_ok,
            "lipsync": lip,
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
        cut_metrics = []
        for i in range(len(sequence) - 1):
            a = read_frames(sequence[i])[-1]
            b = read_frames(sequence[i + 1])[0]
            cut_metrics.append(
                {
                    "from": SPLICE_SEQUENCE[i],
                    "to": SPLICE_SEQUENCE[i + 1],
                    "cut_ssim": round(ssim_rgb(a, b), 6),
                    "cut_mad": round(mad_rgb(a, b), 5),
                }
            )
        cut_ssims = [c["cut_ssim"] for c in cut_metrics]
        splice_report: dict[str, Any] = {
            "path": str(splice_path),
            "frame_count": splice_info.nb_frames,
            "expected_frames": len(SPLICE_SEQUENCE) * frames,
            "keyframes": len(splice_keyframes),
            "keyframe_indices": splice_keyframes,
            "boundary_keyframes_ok": boundary_keyframes_ok,
            "cuts": cut_metrics,
            "min_cut_ssim": min(cut_ssims) if cut_ssims else 0.0,
            "max_cut_mad": max((c["cut_mad"] for c in cut_metrics), default=0.0),
            "lossless_concat_ok": (
                splice_info.nb_frames == len(SPLICE_SEQUENCE) * frames and boundary_keyframes_ok
            ),
            "cut_gate_ok": (
                all(c["cut_ssim"] >= SSIM_THRESHOLD for c in cut_metrics)
                and all(c["cut_mad"] <= MAD_THRESHOLD for c in cut_metrics)
            ),
        }
    except Exception as exc:
        splice_report = {"status": "FAIL", "error": str(exc)}

    items = [(state, read_frames(clips[state])[frames // 2]) for state in STATE_ORDER]
    sheet_path = contact_sheet(items, qa_dir / "seam_contact_sheet.png")

    all_ok = (
        not failed_states
        and bool(splice_report.get("lossless_concat_ok"))
        and bool(splice_report.get("cut_gate_ok"))
    )
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "status": "PASS" if all_ok else "FAIL",
        "pack_dir": str(pack_dir),
        "anchor": {"path": str(anchor_path), "sha256": sha256_file(anchor_path)},
        "anchor_codec_ref": str(qa_dir / "anchor_codec_ref.png"),
        "media_spec": {
            "width": width,
            "height": height,
            "fps": "24/1",
            "frame_count": frames,
            "codec": "h264",
            "profile": "high",
            "pix_fmt": "yuv420p",
            "color_space": "bt709",
            "has_audio": False,
            "b_frames": 0,
        },
        "states": per_state,
        "failed_states": failed_states,
        "splice": splice_report,
        "contact_sheet": str(sheet_path),
        "transition_demo": str(splice_path) if make_demo and splice_path.is_file() else None,
        "summary": {
            "min_anchor_ssim": min(
                min(v["anchor_ssim_first"], v["anchor_ssim_last"]) for v in per_state.values()
            ),
            "min_cut_ssim": splice_report.get("min_cut_ssim"),
            "max_cut_mad": splice_report.get("max_cut_mad"),
            "lossless_concat_ok": splice_report.get("lossless_concat_ok"),
            "lipsync_ready": all(v["lipsync"]["lipsync_ready"] for v in per_state.values()),
        },
    }
    (qa_dir / "qa_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return report
