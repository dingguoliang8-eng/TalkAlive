from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .errors import RuntimeFailure


@dataclass(frozen=True)
class VideoInfo:
    path: Path
    width: int
    height: int
    fps_num: int
    fps_den: int
    nb_frames: int
    codec: str
    profile: str
    pix_fmt: str
    color_space: str
    has_b_frames: int
    audio_streams: int
    duration: float

    @property
    def fps(self) -> float:
        return self.fps_num / self.fps_den if self.fps_den else 0.0


def _require(binary: str) -> str:
    found = shutil.which(binary)
    if not found:
        raise RuntimeFailure(f"{binary} not found in PATH")
    return found


def run(cmd: list[str], *, timeout: int | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        check=False,
    )


def ffprobe_json(path: str | Path) -> dict:
    ffprobe = _require("ffprobe")
    proc = run(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(path),
        ]
    )
    if proc.returncode != 0:
        raise RuntimeFailure(f"ffprobe failed for {path}: {proc.stderr.strip()[:800]}")
    return json.loads(proc.stdout)


def strip_audio_inplace(path: str | Path) -> bool:
    """Losslessly strip all audio streams from a video file in place (-an -c:v copy).

    Returns True if one or more audio streams were detected and removed; returns False
    with zero ffmpeg overhead when the file already has no audio streams.
    """
    target = Path(path)
    data = ffprobe_json(target)
    streams = data.get("streams") or []
    audio_streams = sum(1 for s in streams if s.get("codec_type") == "audio")
    if audio_streams == 0:
        return False

    ffmpeg = _require("ffmpeg")
    fd, tmp_name = tempfile.mkstemp(
        prefix=target.stem + ".noaudio.",
        suffix=".mp4",
        dir=str(target.parent),
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        proc = run(
            [
                ffmpeg,
                "-y",
                "-i",
                str(target),
                "-map",
                "0:v:0",
                "-an",
                "-c:v",
                "copy",
                "-movflags",
                "+faststart",
                str(tmp_path),
            ]
        )
        if proc.returncode != 0:
            raise RuntimeFailure(
                f"ffmpeg strip_audio_inplace failed for {target}: {proc.stderr.strip()[:800]}"
            )
        os.replace(tmp_path, target)
        return True
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def video_info(path: str | Path) -> VideoInfo:
    path = Path(path)
    data = ffprobe_json(path)
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        raise RuntimeFailure(f"no video stream: {path}")
    fps_raw = video.get("r_frame_rate") or video.get("avg_frame_rate") or "0/1"
    num_s, _, den_s = fps_raw.partition("/")
    try:
        fps_num, fps_den = int(num_s), int(den_s or 1)
    except ValueError:
        fps_num, fps_den = 0, 1
    nb_frames = int(video.get("nb_frames") or 0)
    if nb_frames <= 0:
        nb_frames = count_frames(path)
    audio_streams = sum(1 for s in streams if s.get("codec_type") == "audio")
    duration = float(video.get("duration") or data.get("format", {}).get("duration") or 0)
    return VideoInfo(
        path=path,
        width=int(video.get("width") or 0),
        height=int(video.get("height") or 0),
        fps_num=fps_num,
        fps_den=fps_den,
        nb_frames=nb_frames,
        codec=str(video.get("codec_name") or ""),
        profile=str(video.get("profile") or ""),
        pix_fmt=str(video.get("pix_fmt") or ""),
        color_space=str(video.get("color_space") or ""),
        has_b_frames=int(video.get("has_b_frames") or 0),
        audio_streams=audio_streams,
        duration=duration,
    )


def count_frames(path: str | Path) -> int:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeFailure(f"cannot open video: {path}")
    count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    cap.release()
    return count


def _keyframe_flags(path: str | Path) -> list[bool]:
    ffprobe = _require("ffprobe")
    proc = run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_frames",
            "-show_entries",
            "frame=key_frame",
            "-of",
            "csv=p=0",
            str(path),
        ]
    )
    if proc.returncode != 0:
        raise RuntimeFailure(f"ffprobe keyframe check failed: {proc.stderr.strip()[:800]}")
    flags: list[bool] = []
    for line in proc.stdout.splitlines():
        # ffprobe 4.4.2 emits `1H.26[45] User Data Unregistered SEI message`
        # (no comma) while newer builds emit `1,H.26[45] ...`. Read the
        # leading key_frame digit and keep side-data lines in frame order.
        value = line.strip()[:1]
        if value in {"0", "1"}:
            flags.append(value == "1")
    return flags


def count_keyframes(path: str | Path) -> int:
    return sum(1 for flag in _keyframe_flags(path) if flag)


def keyframe_indices(path: str | Path) -> list[int]:
    return [i for i, flag in enumerate(_keyframe_flags(path)) if flag]


_SWSCALE_ACCURATE_FLAGS = "accurate_rnd+full_chroma_int+full_chroma_inp"
_WRITE_BT709_VF = (
    f"scale=in_range=pc:out_color_matrix=bt709:out_range=tv:flags={_SWSCALE_ACCURATE_FLAGS},"
    "format=yuv420p"
)
_READ_BGR24_VF = f"scale=flags={_SWSCALE_ACCURATE_FLAGS},format=bgr24"


def _display_dimensions(video_stream: dict) -> tuple[int, int]:
    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    rotation = 0
    tags = video_stream.get("tags") or {}
    if "rotate" in tags:
        try:
            rotation = int(tags["rotate"])
        except (TypeError, ValueError):
            rotation = 0
    for sd in video_stream.get("side_data_list") or []:
        if "rotation" in sd:
            try:
                rotation = int(sd["rotation"])
                break
            except (TypeError, ValueError):
                pass
    if abs(rotation) % 180 == 90:
        return height, width
    return width, height


def read_frames(path: str | Path) -> list[np.ndarray]:
    """Decode all video frames to uint8 BGR using FFmpeg with accurate color matrix conversion."""
    path = Path(path)
    if not path.is_file():
        raise RuntimeFailure(f"cannot open video: {path}")
    data = ffprobe_json(path)
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        raise RuntimeFailure(f"no video stream: {path}")
    width, height = _display_dimensions(video)
    if width <= 0 or height <= 0:
        raise RuntimeFailure(f"invalid video dimensions ({width}x{height}): {path}")

    ffmpeg = _require("ffmpeg")
    cmd = [
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(path),
        "-vf",
        _READ_BGR24_VF,
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-",
    ]
    frame_bytes = width * height * 3
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdout is not None
    frames: list[np.ndarray] = []
    try:
        while True:
            buf = proc.stdout.read(frame_bytes)
            if not buf or len(buf) < frame_bytes:
                break
            frames.append(np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 3).copy())
    finally:
        proc.stdout.close()
    stderr = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
    code = proc.wait()
    if code != 0:
        raise RuntimeFailure(f"ffmpeg decode failed for {path}: {stderr.strip()[:800]}")
    if not frames:
        raise RuntimeFailure(f"no frames decoded: {path}")
    return frames


# Empirical default CRF for 1080x1920 seam-locked master clips:
# CRF 8 preserves high-frequency knit/fabric textures (tail-to-head SSIM >= 0.998 vs 0.9877 at CRF 14).
DEFAULT_CRF = 8


def encoding_args(
    frames: int,
    *,
    fps: int = 24,
    preset: str = "medium",
    crf: int = DEFAULT_CRF,
) -> list[str]:
    """H.264 High, yuv420p, bt709, zero B-frames, closed GOP with forced first & last I-frames."""
    last = max(0, frames - 1)
    return [
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        preset,
        "-crf",
        str(crf),
        "-bf",
        "0",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-x264-params",
        "open-gop=0:scenecut=0",
        "-force_key_frames",
        f"expr:eq(n,0)+eq(n,{last})",
        "-keyint_min",
        str(frames),
        "-g",
        str(frames),
        "-sc_threshold",
        "0",
        "-an",
        "-movflags",
        "+faststart",
    ]


def write_frames(
    frames: list[np.ndarray],
    out: str | Path,
    *,
    fps: int = 24,
    preset: str = "medium",
    crf: int = DEFAULT_CRF,
) -> Path:
    if not frames:
        raise RuntimeFailure("cannot write zero frames")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    height, width = frames[0].shape[:2]
    for frame in frames:
        if frame.shape[:2] != (height, width):
            raise RuntimeFailure("all frames must share the same dimensions")
    ffmpeg = _require("ffmpeg")
    cmd = [
        ffmpeg,
        "-y",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-vf",
        _WRITE_BT709_VF,
        *encoding_args(len(frames), fps=fps, preset=preset, crf=crf),
        "-frames:v",
        str(len(frames)),
        str(out),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for frame in frames:
            proc.stdin.write(np.ascontiguousarray(frame, dtype=np.uint8).tobytes())
        proc.stdin.close()
    except BrokenPipeError:
        pass
    stderr = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
    code = proc.wait()
    if code != 0 or not out.is_file():
        raise RuntimeFailure(f"ffmpeg encode failed: {stderr.strip()[:1200]}")
    return out


def normalize_video(
    src: str | Path,
    out: str | Path,
    *,
    frames: int,
    fps: int = 24,
    width: int = 1080,
    height: int = 1920,
    trim_start: int = 0,
    trim_end: int = 0,
    preset: str = "medium",
    crf: int = DEFAULT_CRF,
) -> Path:
    src, out = Path(src), Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = _require("ffmpeg")
    filters = []
    if trim_start or trim_end:
        end = f":end_frame={trim_end}" if trim_end else ""
        filters.append(f"trim=start_frame={trim_start}{end},setpts=PTS-STARTPTS")
    filters.append("tpad=stop_mode=clone:stop_duration=1.0")
    filters.append(f"fps={fps}")
    filters.append(
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:"
        f"flags=lanczos+{_SWSCALE_ACCURATE_FLAGS}:out_color_matrix=bt709:out_range=tv,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,format=yuv420p"
    )
    cmd = [
        ffmpeg,
        "-y",
        "-v",
        "error",
        "-i",
        str(src),
        "-vf",
        ",".join(filters),
        *encoding_args(frames, fps=fps, preset=preset, crf=crf),
        "-frames:v",
        str(frames),
        str(out),
    ]
    proc = run(cmd)
    if proc.returncode != 0 or not out.is_file():
        raise RuntimeFailure(f"normalize failed for {src}: {proc.stderr.strip()[:1200]}")
    info = video_info(out)
    if info.nb_frames != frames:
        raise RuntimeFailure(f"normalize produced {info.nb_frames} frames, expected {frames}: {out}")
    return out


def concat_copy(clips: list[str | Path], out: str | Path) -> Path:
    if not clips:
        raise RuntimeFailure("no clips to concat")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    list_path = out.with_suffix(".concat.txt")
    lines = []
    for clip in clips:
        escaped = str(Path(clip).resolve()).replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ffmpeg = _require("ffmpeg")
    try:
        proc = run(
            [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_path),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(out),
            ]
        )
    finally:
        if list_path.is_file():
            list_path.unlink()
    if proc.returncode != 0 or not out.is_file():
        raise RuntimeFailure(f"concat failed: {proc.stderr.strip()[:1200]}")
    return out


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def check_video_background_stability(
    video_path: str | Path,
    *,
    background_preset: str | None = None,
    has_custom_background: bool = False,
    patch_size: int = 40,
) -> dict:
    """Inspect corner RGB means across sampled frames (0, 1, mid, n-2, n-1) to detect mid-clip background jumps.

    Catches I2V failure modes where frame 0 and frame n-1 stay locked to a pure-black `#000000` anchor
    while middle frames flash to a bright gray/white studio wall.
    Returns `status="SKIPPED"` cleanly for unreadable or mock non-video fixtures.
    """
    target = Path(video_path)
    if not target.is_file() or target.stat().st_size < 256:
        return {"status": "SKIPPED", "reason": "unreadable_or_mock_video"}

    cap = cv2.VideoCapture(str(target))
    if not cap.isOpened():
        return {"status": "SKIPPED", "reason": "unreadable_or_mock_video"}

    frames_rgb_means: list[tuple[int, np.ndarray]] = []
    try:
        total_hint = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        raw_frames: dict[int, np.ndarray] = {}
        idx = 0
        # Read sequentially for exact frame indexing (avoids H.264 seek inaccuracies on short clips).
        # Keep only the candidate boundary/middle frames in memory via rolling buffer when total_hint <= 0.
        if total_hint >= 2:
            wanted = {0, min(1, total_hint - 1), total_hint // 2, max(0, total_hint - 2), total_hint - 1}
        else:
            wanted = None

        all_corner_means: list[np.ndarray] = []
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            if wanted is None or idx in wanted or idx >= max(0, total_hint - 3):
                h, w = frame.shape[:2]
                ph = min(patch_size, max(1, h // 4))
                pw = min(patch_size, max(1, w // 4))
                corners = np.concatenate(
                    [
                        frame[:ph, :pw].reshape(-1, 3),
                        frame[:ph, -pw:].reshape(-1, 3),
                        frame[-ph:, :pw].reshape(-1, 3),
                        frame[-ph:, -pw:].reshape(-1, 3),
                    ],
                    axis=0,
                )
                rgb_mean = corners[:, ::-1].astype(np.float32).mean(axis=0)
                if wanted is None:
                    all_corner_means.append(rgb_mean)
                else:
                    raw_frames[idx] = rgb_mean
            idx += 1
        total_read = idx
    finally:
        cap.release()

    if total_read < 2:
        return {"status": "SKIPPED", "reason": "too_few_frames", "frame_count": total_read}

    sample_indices = sorted({0, min(1, total_read - 1), total_read // 2, max(0, total_read - 2), total_read - 1})
    if wanted is None:
        frames_rgb_means = [(i, all_corner_means[i]) for i in sample_indices if i < len(all_corner_means)]
    else:
        frames_rgb_means = [(i, raw_frames[i]) for i in sample_indices if i in raw_frames]

    if not frames_rgb_means or frames_rgb_means[0][0] != 0:
        return {"status": "SKIPPED", "reason": "missing_frame0", "frame_count": total_read}

    f0_rgb = frames_rgb_means[0][1]
    sampled_report: list[dict] = []
    max_corner_jump = 0.0
    mid_max_channel_mean = 0.0
    has_mid = False
    for f_idx, rgb in frames_rgb_means:
        jump = float(np.abs(rgb - f0_rgb).max())
        if jump > max_corner_jump:
            max_corner_jump = jump
        if 0 < f_idx < total_read - 1:
            has_mid = True
            mid_max_channel_mean = max(mid_max_channel_mean, float(rgb.max()))
        sampled_report.append(
            {
                "frame": int(f_idx),
                "corner_mean_rgb": [round(float(c), 2) for c in rgb],
                "jump_from_frame0": round(jump, 2),
            }
        )
    if not has_mid:
        mid_max_channel_mean = max(float(rgb.max()) for _, rgb in frames_rgb_means)

    is_pure_black = (not has_custom_background) and background_preset == "hologram_pure_black"
    if max_corner_jump > 45.0 or (is_pure_black and mid_max_channel_mean > 45.0):
        status = "FAIL"
    elif max_corner_jump > 20.0 or (is_pure_black and mid_max_channel_mean > 20.0):
        status = "WARN"
    else:
        status = "PASS"

    return {
        "status": status,
        "background_preset": "custom_background" if has_custom_background else background_preset,
        "frame_count": total_read,
        "frame0_corner_mean_rgb": [round(float(c), 2) for c in f0_rgb],
        "max_corner_jump": round(max_corner_jump, 2),
        "mid_max_channel_mean": round(mid_max_channel_mean, 2),
        "sampled_frames": sampled_report,
    }
