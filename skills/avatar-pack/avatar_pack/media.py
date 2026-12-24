from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from fractions import Fraction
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


def read_first_frame(path: str | Path) -> np.ndarray | None:
    """Decode only frame 0 to uint8 BGR using the exact same FFmpeg color matrix as read_frames."""
    path = Path(path)
    if not path.is_file():
        return None
    try:
        data = ffprobe_json(path)
        streams = data.get("streams") or []
        video = next((s for s in streams if s.get("codec_type") == "video"), None)
        if not video:
            return None
        width, height = _display_dimensions(video)
        if width <= 0 or height <= 0:
            return None
        ffmpeg = _require("ffmpeg")
        cmd = [
            ffmpeg,
            "-v",
            "error",
            "-i",
            str(path),
            "-vf",
            _READ_BGR24_VF,
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-",
        ]
        frame_bytes = width * height * 3
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        if proc.returncode != 0 or len(proc.stdout) < frame_bytes:
            return None
        return np.frombuffer(proc.stdout[:frame_bytes], dtype=np.uint8).reshape(height, width, 3).copy()
    except Exception:
        return None


# Empirical default CRF for 1080x1920 seam-locked master clips:
# CRF 8 preserves high-frequency knit/fabric textures (tail-to-head SSIM >= 0.998 vs 0.9877 at CRF 14).
DEFAULT_CRF = 8


_NTSC_FPS_RATIOS = (
    (24000 / 1001, "24000/1001"),
    (30000 / 1001, "30000/1001"),
    (60000 / 1001, "60000/1001"),
    (120000 / 1001, "120000/1001"),
)


def normalize_fps_value(fps_num: int, fps_den: int, default: int | float = 24) -> int | float:
    """Convert an ffprobe rational frame rate to an exact int when integral, else float."""
    if fps_num <= 0 or fps_den <= 0:
        return default
    if fps_num % fps_den == 0:
        return fps_num // fps_den
    return fps_num / fps_den


def parse_fps_value(raw: object) -> int | float | None:
    """Parse an int, float, or 'num/den' string into a normalized positive fps value."""
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, float):
        if not math.isfinite(raw) or raw <= 0:
            return None
        return int(raw) if raw.is_integer() else raw
    if isinstance(raw, str) and raw.strip():
        text = raw.strip()
        if "/" in text:
            num_s, _, den_s = text.partition("/")
            try:
                num, den = int(num_s), int(den_s or 1)
                if num > 0 and den > 0:
                    return normalize_fps_value(num, den)
            except ValueError:
                return None
        else:
            try:
                val = float(text)
                if math.isfinite(val) and val > 0:
                    return int(val) if val.is_integer() else val
            except ValueError:
                return None
    return None


def format_fps_arg(fps: int | float) -> str:
    """Format a positive fps value for ffmpeg CLI arguments (-r / fps=)."""
    if isinstance(fps, int) or (isinstance(fps, float) and fps.is_integer()):
        return str(int(fps))
    val = float(fps)
    for target, ratio in _NTSC_FPS_RATIOS:
        if abs(val - target) <= 0.01:
            return ratio
    return f"{val:.6g}"


def format_fps_ratio(fps: int | float) -> str:
    """Format a positive fps value as a rational 'num/den' string for manifests/reports."""
    if isinstance(fps, int) or (isinstance(fps, float) and fps.is_integer()):
        return f"{int(fps)}/1"
    val = float(fps)
    for target, ratio in _NTSC_FPS_RATIOS:
        if abs(val - target) <= 0.01:
            return ratio
    frac = Fraction(val).limit_denominator(1001)
    return f"{frac.numerator}/{frac.denominator}"


def fps_matches(info_num: int, info_den: int, expected_fps: int | float, *, tol: float = 0.05) -> bool:
    """Check whether an ffprobe rational fps matches expected_fps (supports arbitrary int & float fps)."""
    if info_num <= 0 or info_den <= 0 or float(expected_fps) <= 0:
        return False
    if isinstance(expected_fps, int) or (isinstance(expected_fps, float) and expected_fps.is_integer()):
        return info_num == int(expected_fps) * info_den
    return abs((info_num / info_den) - float(expected_fps)) <= tol


def encoding_args(
    frames: int,
    *,
    fps: int | float = 24,
    preset: str = "medium",
    crf: int = DEFAULT_CRF,
) -> list[str]:
    """H.264 High, yuv420p, bt709, zero B-frames, closed GOP with forced first & last I-frames."""
    last = max(0, frames - 1)
    fps_str = format_fps_arg(fps)
    return [
        "-r",
        fps_str,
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
    fps: int | float = 24,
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
    fps_str = format_fps_arg(fps)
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
        fps_str,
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


WAN27_TRIM_START = 3
WAN27_TRIM_TAIL = 1
WAN27_TRIM_MIN_FRAMES = 24


def resolve_auto_edge_trim(
    nb_frames: int,
    *,
    video_model: str | None = None,
    trim_start: int | None = None,
    trim_end: int | None = None,
    auto_edge_trim: bool = True,
) -> tuple[int, int]:
    """Resolve safe edge-frame trim bounds, auto-applying [3:-1] for wan2.7-i2v.

    Real-world wan2.7-i2v outputs carry a ~+3.1 luma jump on frames 0..2 and the final
    frame; trimming [3:-1] reduces seam MAD from ~3.00-3.83 down to ~0.06-0.62 when
    `nb_frames >= 24`. Pass `auto_edge_trim=False` or explicit `trim_start`/`trim_end`
    to override.
    """
    if trim_start is not None or trim_end is not None:
        resolved_start = max(0, int(trim_start or 0))
        if trim_end is None or int(trim_end) == 0:
            resolved_end = 0
        elif int(trim_end) < 0:
            resolved_end = max(0, nb_frames + int(trim_end))
        else:
            resolved_end = min(nb_frames, int(trim_end))
        return resolved_start, resolved_end

    if (
        auto_edge_trim
        and video_model == "wan2.7-i2v"
        and nb_frames >= WAN27_TRIM_MIN_FRAMES
    ):
        return WAN27_TRIM_START, nb_frames - WAN27_TRIM_TAIL
    return 0, 0


def normalize_video(
    src: str | Path,
    out: str | Path,
    *,
    frames: int | None = None,
    fps: int | float | None = None,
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
    src_info = video_info(src)
    native_fps = normalize_fps_value(src_info.fps_num, src_info.fps_den, default=24)
    target_fps: int | float = fps if fps is not None else native_fps
    need_fps_filter = fps is not None and not fps_matches(src_info.fps_num, src_info.fps_den, target_fps)

    eff_start = max(0, int(trim_start))
    if trim_end < 0:
        eff_end = src_info.nb_frames + int(trim_end)
    elif trim_end > 0:
        eff_end = min(src_info.nb_frames, int(trim_end))
    else:
        eff_end = 0
    if (eff_end > 0 and eff_end - eff_start < 2) or (eff_end == 0 and src_info.nb_frames - eff_start < 2):
        raise RuntimeFailure(
            f"invalid trim range [{trim_start}, {trim_end}] for {src_info.nb_frames}-frame clip: {src}"
        )

    src_eff = (eff_end if eff_end else src_info.nb_frames) - eff_start
    if frames is not None:
        target_frames = frames
    elif need_fps_filter and src_info.fps > 0:
        target_frames = max(2, int(round(max(2, src_eff) * float(target_fps) / src_info.fps)))
    else:
        target_frames = max(2, src_eff)

    filters = []
    if eff_start or eff_end:
        end = f":end_frame={eff_end}" if eff_end else ""
        filters.append(f"trim=start_frame={eff_start}{end},setpts=PTS-STARTPTS")
    if frames is not None or need_fps_filter:
        filters.append("tpad=stop_mode=clone:stop_duration=1.0")
    if need_fps_filter:
        filters.append(f"fps={format_fps_arg(target_fps)}")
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
        *encoding_args(target_frames, fps=target_fps, preset=preset, crf=crf),
    ]
    if frames is not None or need_fps_filter:
        cmd.extend(["-frames:v", str(target_frames)])
    cmd.append(str(out))
    proc = run(cmd)
    if proc.returncode != 0 or not out.is_file():
        raise RuntimeFailure(f"normalize failed for {src}: {proc.stderr.strip()[:1200]}")
    info = video_info(out)
    if frames is not None and info.nb_frames != frames:
        raise RuntimeFailure(f"normalize produced {info.nb_frames} frames, expected {frames}: {out}")
    if info.nb_frames < 2:
        raise RuntimeFailure(f"normalize produced fewer than 2 frames ({info.nb_frames}): {out}")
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


_FACE_CASCADES: list[cv2.CascadeClassifier] | None = None


def _get_face_cascades() -> list[cv2.CascadeClassifier]:
    global _FACE_CASCADES
    if _FACE_CASCADES is None:
        cascades: list[cv2.CascadeClassifier] = []
        base = getattr(getattr(cv2, "data", None), "haarcascades", "")
        for name in ("haarcascade_frontalface_alt2.xml", "haarcascade_frontalface_default.xml"):
            xml = Path(base) / name if base else Path(name)
            if xml.is_file():
                cas = cv2.CascadeClassifier(str(xml))
                if not cas.empty():
                    cascades.append(cas)
        _FACE_CASCADES = cascades
    return _FACE_CASCADES


def _detect_primary_face_cv2(bgr: np.ndarray) -> tuple[int, int, int, int] | None:
    """Deterministic OpenCV Haar frontal face detector (zero MediaPipe solutions dependency)."""
    cascades = _get_face_cascades()
    if not cascades:
        return None
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape[:2]
    if h < 48 or w < 48:
        return None
    scale = min(1.0, 540.0 / float(w))
    small = (
        cv2.resize(gray, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))), interpolation=cv2.INTER_AREA)
        if scale < 1.0
        else gray
    )
    for cas in cascades:
        faces = cas.detectMultiScale(small, scaleFactor=1.08, minNeighbors=4, minSize=(40, 40))
        if len(faces) > 0:
            x, y, fw, fh = max(faces, key=lambda b: int(b[2]) * int(b[3]))
            return (
                int(round(x / scale)),
                int(round(y / scale)),
                int(round(fw / scale)),
                int(round(fh / scale)),
            )
    return None


def _load_video_frames_cv2(video_path: str | Path) -> list[np.ndarray]:
    target = Path(video_path)
    if not target.is_file() or target.stat().st_size < 256:
        return []
    cap = cv2.VideoCapture(str(target))
    if not cap.isOpened():
        return []
    frames: list[np.ndarray] = []
    try:
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            frames.append(frame)
    finally:
        cap.release()
    return frames


def check_video_mouth_closure(
    video_path: str | Path,
    *,
    frames: list[np.ndarray] | None = None,
    sample_count: int = 32,
    fail_max_dark_ratio: float = 0.20,
    fail_p90_dark_ratio: float = 0.15,
    extreme_max_dark_ratio: float = 0.25,
    warn_max_dark_ratio: float = 0.12,
    warn_min_face_corr: float = 0.45,
    fail_max_bright_teeth_ratio: float = 0.12,
    fail_p90_bright_teeth_ratio: float = 0.08,
    extreme_max_bright_teeth_ratio: float = 0.16,
    warn_max_bright_teeth_ratio: float = 0.07,
    teeth_min_face_corr: float = 0.72,
    avatar_style: str = "realistic",
    lip_mode: str = "auto",
) -> dict:
    """Deterministic closed-lips QA gate using OpenCV upper-face template tracking, oral-cavity delta,
    and center-lip-band bright-teeth detection.

    Runs reliably without `mediapipe.solutions` (e.g. MediaPipe 1.2.3+) and without network/LLM calls.
    Returns `status="SKIPPED"` cleanly for unreadable/mock fixtures, synthetic images without a face,
    or `stylized_3d` / `animated_talk` clips where human Haar closed-lip gating does not apply.
    """
    effective_lip_mode = (
        ("animated_talk" if avatar_style == "stylized_3d" else "closed_lips")
        if lip_mode == "auto"
        else lip_mode
    )
    if avatar_style == "stylized_3d" or effective_lip_mode == "animated_talk":
        reason = (
            "stylized_3d_animated_talk"
            if effective_lip_mode == "animated_talk"
            else "stylized_3d_non_human_face"
        )
        return {
            "status": "SKIPPED",
            "reason": reason,
            "avatar_style": avatar_style,
            "lip_mode": effective_lip_mode,
        }
    decoded = frames if frames is not None else _load_video_frames_cv2(video_path)
    total = len(decoded)
    if total < 4:
        return {"status": "SKIPPED", "reason": "unreadable_or_too_few_frames", "frame_count": total}

    f0 = decoded[0]
    fb = _detect_primary_face_cv2(f0)
    if fb is None:
        return {"status": "SKIPPED", "reason": "no_face_detected", "frame_count": total}

    fx, fy, fw, fh = fb
    h, w = f0.shape[:2]
    ux0 = max(0, fx + int(0.18 * fw))
    uy0 = max(0, fy + int(0.15 * fh))
    ux1 = min(w, fx + int(0.82 * fw))
    uy1 = min(h, fy + int(0.58 * fh))
    if (ux1 - ux0) < 16 or (uy1 - uy0) < 12:
        return {"status": "SKIPPED", "reason": "face_roi_too_small", "frame_count": total, "face_width_px": int(fw)}

    g0 = cv2.cvtColor(f0, cv2.COLOR_BGR2GRAY)
    tpl = g0[uy0:uy1, ux0:ux1]

    def _extract_mouth(bgr: np.ndarray, dx: int, dy: int) -> np.ndarray | None:
        mx0 = max(0, fx + dx + int(0.28 * fw))
        my0 = max(0, fy + dy + int(0.66 * fh))
        mx1 = min(w, fx + dx + int(0.72 * fw))
        my1 = min(h, fy + dy + int(0.86 * fh))
        if (mx1 - mx0) < 8 or (my1 - my0) < 6:
            return None
        return cv2.resize(bgr[my0:my1, mx0:mx1], (96, 48), interpolation=cv2.INTER_AREA)

    def _extract_upper(bgr: np.ndarray, dx: int, dy: int) -> np.ndarray | None:
        x0 = max(0, ux0 + dx)
        y0 = max(0, uy0 + dy)
        x1 = min(w, ux1 + dx)
        y1 = min(h, uy1 + dy)
        if (x1 - x0) < 8 or (y1 - y0) < 6:
            return None
        return cv2.resize(bgr[y0:y1, x0:x1], (96, 64), interpolation=cv2.INTER_AREA)

    m0 = _extract_mouth(f0, 0, 0)
    u0 = _extract_upper(f0, 0, 0)
    if m0 is None or u0 is None:
        return {"status": "SKIPPED", "reason": "mouth_roi_out_of_bounds", "frame_count": total}

    m0_g = cv2.cvtColor(m0, cv2.COLOR_BGR2GRAY).astype(np.float32)
    u0_g = cv2.cvtColor(u0, cv2.COLOR_BGR2GRAY).astype(np.float32)
    ref_mean0 = float(m0_g.mean())
    c0 = m0_g[8:40, 18:78]
    # Center lip band (rows 14:34, cols 20:76 of 96x48 mouth ROI) for bright-teeth delta vs frame 0.
    b0 = m0_g[14:34, 20:76]
    a0 = cv2.cvtColor(m0, cv2.COLOR_BGR2LAB)[14:34, 20:76, 1].astype(np.float32)

    # Tracking window. A nod moves the head *down*, so the downward range stays generous, but the
    # tracked upper-face template may never drift far *above* its anchor position: a match up there
    # is a decoy (hairline / brow / eye-band texture), and the mouth ROI derived from it would land
    # on the eyes (white sclera => bright-teeth false positive).
    pad_x = int(0.45 * fw)
    pad_down = int(0.45 * fh)
    pad_up = int(0.12 * fh)
    sx0, sy0 = max(0, ux0 - pad_x), max(0, uy0 - pad_up)
    sx1, sy1 = min(w, ux1 + pad_x), min(h, uy1 + pad_down)
    # Frame-to-frame continuity: search first around the previous accepted offset, then fall back to
    # the full (asymmetric) window only when the local search cannot find a confident match.
    local_rx = max(4, int(0.15 * fw))
    local_ry = max(4, int(0.20 * fh))
    prev_dx, prev_dy = 0, 0

    def _match(x_lo: int, y_lo: int, x_hi: int, y_hi: int, gf: np.ndarray) -> tuple[float, int, int] | None:
        x_lo, y_lo = max(sx0, x_lo), max(sy0, y_lo)
        x_hi, y_hi = min(sx1, x_hi), min(sy1, y_hi)
        search = gf[y_lo:y_hi, x_lo:x_hi]
        if search.shape[0] < tpl.shape[0] or search.shape[1] < tpl.shape[1]:
            return None
        res = cv2.matchTemplate(search, tpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        return float(max_val), (x_lo + max_loc[0]) - ux0, (y_lo + max_loc[1]) - uy0

    step = max(1, total // max(1, sample_count))
    dark_ratios: list[float] = []
    bright_ratios: list[float] = []
    frame_indices: list[int] = []
    min_corr = 1.0
    max_dy = 0

    for idx in range(0, total, step):
        frame = decoded[idx]
        gf = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        best = _match(
            ux0 + prev_dx - local_rx,
            uy0 + prev_dy - local_ry,
            ux1 + prev_dx + local_rx,
            uy1 + prev_dy + local_ry,
            gf,
        )
        if best is None or best[0] < 0.55:
            best = _match(sx0, sy0, sx1, sy1, gf)
        if best is None:
            continue
        corr, dx, dy = best
        if corr >= 0.55:
            prev_dx, prev_dy = dx, dy
        if corr < min_corr:
            min_corr = corr
        if abs(dy) > max_dy:
            max_dy = abs(dy)
        if corr < 0.55:
            continue

        mi = _extract_mouth(frame, dx, dy)
        ui = _extract_upper(frame, dx, dy)
        if mi is None or ui is None:
            continue
        mi_g = cv2.cvtColor(mi, cv2.COLOR_BGR2GRAY).astype(np.float32)
        ui_g = cv2.cvtColor(ui, cv2.COLOR_BGR2GRAY).astype(np.float32)
        luma_shift = float(ui_g.mean() - u0_g.mean())
        mi_norm = mi_g - luma_shift
        ci = mi_norm[8:40, 18:78]

        dark_mask = ((ci - c0) < -22.0) & (ci < ref_mean0 * 0.65)
        dark_ratios.append(float(dark_mask.mean()))

        bright_ratio = 0.0
        if corr >= teeth_min_face_corr:
            bi = mi_norm[14:34, 20:76]
            si = cv2.cvtColor(mi, cv2.COLOR_BGR2HSV)[14:34, 20:76, 1].astype(np.float32)
            ai = cv2.cvtColor(mi, cv2.COLOR_BGR2LAB)[14:34, 20:76, 1].astype(np.float32)
            border = np.concatenate([mi_norm[:8, :], mi_norm[40:, :]], axis=0)
            border_p75 = float(np.percentile(border, 75))
            teeth_mask = ((bi - b0) > 22.0) & (si < 90.0) & ((ai - a0) < -4.0) & (bi > border_p75)
            bright_ratio = float(teeth_mask.mean())
        bright_ratios.append(bright_ratio)
        frame_indices.append(int(idx))

    if not dark_ratios:
        return {
            "status": "WARN",
            "method": "cv2_upper_face_track_oral_cavity",
            "frame_count": total,
            "sampled_frames": 0,
            "face_width_px": int(fw),
            "max_bright_teeth_ratio": 0.0,
            "p90_bright_teeth_ratio": 0.0,
            "teeth_peak_frame": None,
            "min_face_corr": round(min_corr, 3),
            "max_head_dy_ratio": round(max_dy / max(1, fh), 3),
            "head_pose_warning": True,
            "reason": "extreme_head_motion_lost_face_track",
        }

    max_idx = int(np.argmax(dark_ratios))
    max_dark = float(dark_ratios[max_idx])
    p90_dark = float(np.percentile(dark_ratios, 90))
    peak_frame = frame_indices[max_idx]

    teeth_max_idx = int(np.argmax(bright_ratios))
    max_bright = float(bright_ratios[teeth_max_idx])
    p90_bright = float(np.percentile(bright_ratios, 90))
    teeth_peak_frame = frame_indices[teeth_max_idx]

    head_pose_warning = min_corr < warn_min_face_corr

    dark_fail = (max_dark >= fail_max_dark_ratio and p90_dark >= fail_p90_dark_ratio) or max_dark >= extreme_max_dark_ratio
    teeth_fail = (
        (max_bright >= fail_max_bright_teeth_ratio and p90_bright >= fail_p90_bright_teeth_ratio)
        or max_bright >= extreme_max_bright_teeth_ratio
    )
    if dark_fail and teeth_fail:
        status = "FAIL"
        reason = "open_mouth_and_bright_teeth_detected"
    elif dark_fail:
        status = "FAIL"
        reason = "open_mouth_detected"
    elif teeth_fail:
        status = "FAIL"
        reason = "bright_teeth_detected"
    elif max_dark >= warn_max_dark_ratio or head_pose_warning:
        status = "WARN"
        reason = "possible_mouth_motion_or_head_drop"
    elif max_bright >= warn_max_bright_teeth_ratio:
        status = "WARN"
        reason = "possible_bright_teeth_detected"
    else:
        status = "PASS"
        reason = "lips_closed"

    return {
        "status": status,
        "method": "cv2_upper_face_track_oral_cavity",
        "frame_count": total,
        "sampled_frames": len(dark_ratios),
        "face_width_px": int(fw),
        "max_dark_cavity_ratio": round(max_dark, 4),
        "p90_dark_cavity_ratio": round(p90_dark, 4),
        "peak_frame": int(peak_frame),
        "max_bright_teeth_ratio": round(max_bright, 4),
        "p90_bright_teeth_ratio": round(p90_bright, 4),
        "teeth_peak_frame": int(teeth_peak_frame),
        "min_face_corr": round(min_corr, 3),
        "max_head_dy_ratio": round(max_dy / max(1, fh), 3),
        "head_pose_warning": head_pose_warning,
        "reason": reason,
    }


def check_video_tail_convergence(
    video_path: str | Path,
    *,
    frames: list[np.ndarray] | None = None,
    tail_window: int = 10,
    warn_f_minus_4_mad: float = 10.0,
) -> dict:
    """Measure tail foreground convergence toward frame 0 to detect late-return seam drift."""
    decoded = frames if frames is not None else _load_video_frames_cv2(video_path)
    total = len(decoded)
    if total < 4:
        return {"status": "SKIPPED", "reason": "unreadable_or_too_few_frames", "frame_count": total}

    f0 = decoded[0]
    max_c = f0.max(axis=2)
    fg = (max_c > 15) if float((max_c <= 10).mean()) > 0.05 else None
    if fg is not None and float(fg.mean()) < 0.01:
        fg = None

    f0_ref = f0[fg].astype(np.float32) if fg is not None else f0.astype(np.float32)
    start = max(0, total - tail_window)
    series: list[float] = []
    for idx in range(start, total):
        cur = decoded[idx][fg].astype(np.float32) if fg is not None else decoded[idx].astype(np.float32)
        series.append(round(float(np.abs(cur - f0_ref).mean()), 2))

    f_minus_4 = series[-4] if len(series) >= 4 else series[0]
    f_minus_2 = series[-2] if len(series) >= 2 else series[-1]
    f_last = series[-1]
    status = "WARN" if f_minus_4 > warn_f_minus_4_mad else "PASS"
    return {
        "status": status,
        "frame_count": total,
        "tail_window": len(series),
        "tail_f_minus_4_fg_mad": f_minus_4,
        "tail_f_minus_2_fg_mad": f_minus_2,
        "tail_last_fg_mad": f_last,
        "tail_window_fg_mad_mean": round(float(np.mean(series)), 2),
        "tail_fg_mad_series": series,
    }


def _downsample_for_metrics(frames: list[np.ndarray], max_side: int = 270) -> list[np.ndarray]:
    """Downsample frames proportionally for fast, low-memory deterministic luma/motion metrics."""
    if not frames:
        return []
    h, w = frames[0].shape[:2]
    longest = max(h, w)
    if longest <= max_side:
        return frames
    scale = max_side / float(longest)
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))
    return [cv2.resize(f, (nw, nh), interpolation=cv2.INTER_AREA) for f in frames]


def _detect_black_bg_fg_mask(frame: np.ndarray) -> np.ndarray | None:
    """Return foreground mask when frame has a significant pure-black backdrop, else None."""
    max_c = frame.max(axis=2)
    if float((max_c <= 10).mean()) <= 0.05:
        return None
    fg = max_c > 15
    if float(fg.mean()) < 0.01:
        return None
    return fg


def check_video_black_frames(
    video_path: str | Path,
    *,
    frames: list[np.ndarray] | None = None,
    dead_mean_threshold: float = 3.0,
    dead_p99_threshold: float = 10.0,
    flash_luma_ratio: float = 0.35,
    min_ref_luma_for_flash: float = 20.0,
) -> dict:
    """Detect dead black frames (FAIL) and sudden dark flashes (WARN) without flagging pure-black backdrops.

    Pure-black (`#000000`) hologram portraits remain valid as long as foreground/p99 luminance
    stays well above zero.
    """
    decoded = _downsample_for_metrics(frames if frames is not None else _load_video_frames_cv2(video_path))
    total = len(decoded)
    if total < 2:
        return {"status": "SKIPPED", "reason": "unreadable_or_too_few_frames", "frame_count": total}

    fg_ref = _detect_black_bg_fg_mask(decoded[0])
    has_black_bg = fg_ref is not None

    frame_means: list[float] = []
    fg_means: list[float] = []
    p99s: list[float] = []
    for frame in decoded:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
        mean_val = float(gray.mean())
        frame_means.append(mean_val)
        fg_means.append(float(gray[fg_ref].mean()) if fg_ref is not None else mean_val)
        p99s.append(float(np.percentile(gray, 99)))

    ref_luma = float(np.median(fg_means))
    black_indices: list[int] = []
    dark_flash_indices: list[int] = []
    for idx in range(total):
        if frame_means[idx] < dead_mean_threshold and p99s[idx] < dead_p99_threshold:
            black_indices.append(idx)
        elif ref_luma >= min_ref_luma_for_flash and fg_means[idx] < ref_luma * flash_luma_ratio:
            dark_flash_indices.append(idx)

    if black_indices:
        status = "FAIL"
    elif dark_flash_indices:
        status = "WARN"
    else:
        status = "PASS"

    return {
        "status": status,
        "frame_count": total,
        "has_black_bg": has_black_bg,
        "ref_luma": round(ref_luma, 2),
        "min_frame_luma": round(min(frame_means), 2),
        "min_fg_luma": round(min(fg_means), 2),
        "min_frame_p99": round(min(p99s), 2),
        "black_frame_count": len(black_indices),
        "black_frame_indices": black_indices[:20],
        "dark_flash_count": len(dark_flash_indices),
        "dark_flash_indices": dark_flash_indices[:20],
    }


def check_video_boundary_speed(
    video_path: str | Path,
    *,
    frames: list[np.ndarray] | None = None,
    boundary_window: int = 5,
    warn_abs_spd: float = 18.0,
    warn_rel_abs_floor: float = 8.0,
    warn_rel_ratio: float = 4.0,
) -> dict:
    """Measure head/tail frame-to-frame motion speed to warn on whip-pan or abrupt boundary jumps."""
    decoded = _downsample_for_metrics(frames if frames is not None else _load_video_frames_cv2(video_path))
    total = len(decoded)
    if total < 4:
        return {"status": "SKIPPED", "reason": "unreadable_or_too_few_frames", "frame_count": total}

    fg = _detect_black_bg_fg_mask(decoded[0])
    arr = [f[fg].astype(np.float32) if fg is not None else f.astype(np.float32) for f in decoded]
    speeds = [float(np.abs(arr[i + 1] - arr[i]).mean()) for i in range(total - 1)]

    win = max(1, min(boundary_window, len(speeds) // 4 or 1))
    head_max = max(speeds[:win])
    tail_max = max(speeds[-win:])
    mid_slice = speeds[win : len(speeds) - win] if len(speeds) > 2 * win else speeds
    mid_med = float(np.median(mid_slice))
    denom = max(mid_med, 1.0)
    head_ratio = head_max / denom
    tail_ratio = tail_max / denom

    warn_reasons: list[str] = []
    if head_max > warn_abs_spd or (head_max > warn_rel_abs_floor and head_ratio > warn_rel_ratio):
        warn_reasons.append("head_speed_spike")
    if tail_max > warn_abs_spd or (tail_max > warn_rel_abs_floor and tail_ratio > warn_rel_ratio):
        warn_reasons.append("tail_speed_spike")

    return {
        "status": "WARN" if warn_reasons else "PASS",
        "frame_count": total,
        "boundary_window": win,
        "head_max_spd": round(head_max, 2),
        "tail_max_spd": round(tail_max, 2),
        "mid_median_spd": round(mid_med, 2),
        "head_ratio": round(head_ratio, 2),
        "tail_ratio": round(tail_ratio, 2),
        "warn_reasons": warn_reasons,
    }


def check_video_loop_and_freeze(
    video_path: str | Path,
    *,
    frames: list[np.ndarray] | None = None,
    state: str | None = None,
    ping_pong_min_peak_mad: float = 3.0,
    ping_pong_max_sym_mad: float = 1.5,
    ping_pong_max_sym_ratio: float = 0.12,
    frozen_step_threshold: float = 0.15,
    warn_frozen_ratio: float = 0.85,
) -> dict:
    """Detect reverse ping-pong symmetry (`rev_sym_mad`) and stuck/frozen frames (`frozen_ratio`).

    Heuristic checks emit `WARN` only so legitimate subtle idle loops are never hard-failed.
    """
    decoded = _downsample_for_metrics(frames if frames is not None else _load_video_frames_cv2(video_path))
    total = len(decoded)
    if total < 6:
        return {"status": "SKIPPED", "reason": "unreadable_or_too_few_frames", "frame_count": total}

    fg = _detect_black_bg_fg_mask(decoded[0])
    arr = [f[fg].astype(np.float32) if fg is not None else f.astype(np.float32) for f in decoded]
    f0 = arr[0]

    half = total // 2
    sym_diffs = [float(np.abs(arr[i] - arr[total - 1 - i]).mean()) for i in range(half)]
    rev_sym_mad = float(np.mean(sym_diffs))

    peak_from_f0 = max(float(np.abs(cur - f0).mean()) for cur in arr)
    speeds = [float(np.abs(arr[i + 1] - arr[i]).mean()) for i in range(total - 1)]
    frozen_ratio = float(np.mean([s < frozen_step_threshold for s in speeds])) if speeds else 0.0

    rev_sym_ratio = rev_sym_mad / max(peak_from_f0, 1.0)
    is_ping_pong = (
        peak_from_f0 >= ping_pong_min_peak_mad
        and rev_sym_mad <= ping_pong_max_sym_mad
        and rev_sym_ratio <= ping_pong_max_sym_ratio
    )
    is_idle = state == "idle"
    is_frozen = (not is_idle) and frozen_ratio >= warn_frozen_ratio

    warn_reasons: list[str] = []
    if is_ping_pong:
        warn_reasons.append("ping_pong_reverse_symmetry")
    if is_frozen:
        warn_reasons.append("high_frozen_frame_ratio")

    return {
        "status": "WARN" if warn_reasons else "PASS",
        "frame_count": total,
        "rev_sym_mad": round(rev_sym_mad, 3),
        "peak_from_f0_mad": round(peak_from_f0, 2),
        "rev_sym_ratio": round(rev_sym_ratio, 3),
        "frozen_ratio": round(frozen_ratio, 3),
        "is_ping_pong_suspect": is_ping_pong,
        "is_frozen_suspect": is_frozen,
        "warn_reasons": warn_reasons,
    }


def check_animated_talk_mouth_window(
    video_path: str | Path,
    *,
    frames: list[np.ndarray] | None = None,
    avatar_style: str = "realistic",
    lip_mode: str = "auto",
    state: str | None = None,
    face_bbox: tuple[int, int, int, int] | None = None,
    mouth_roi: tuple[int, int, int, int] | None = None,
    silent_states: frozenset[str] = frozenset({"idle", "thinking"}),
    min_active_delta: float = 1.5,
    active_peak_fraction: float = 0.20,
    warn_trailing_still_ratio: float = 0.35,
) -> dict:
    """Detect the active mouth-motion window `[active_start, active_end]` for `animated_talk` clips.

    Reusable by 3D speaking loop scripts to avoid trailing closed-lip stillness while TTS plays.
    Cleanly returns `SKIPPED` for `closed_lips`, silent states, unreadable/mock clips, or when
    no face/mouth ROI is available.
    """
    effective_lip_mode = (
        ("animated_talk" if avatar_style == "stylized_3d" else "closed_lips")
        if lip_mode == "auto"
        else lip_mode
    )
    if effective_lip_mode != "animated_talk":
        return {
            "status": "SKIPPED",
            "reason": "closed_lips_mode",
            "avatar_style": avatar_style,
            "lip_mode": effective_lip_mode,
        }
    if state in silent_states:
        return {
            "status": "SKIPPED",
            "reason": "silent_state",
            "state": state,
            "avatar_style": avatar_style,
            "lip_mode": effective_lip_mode,
        }

    decoded = frames if frames is not None else _load_video_frames_cv2(video_path)
    total = len(decoded)
    if total < 4:
        return {"status": "SKIPPED", "reason": "unreadable_or_too_few_frames", "frame_count": total}

    h, w = decoded[0].shape[:2]
    if mouth_roi is not None:
        mx0, my0, mx1, my1 = mouth_roi
    else:
        fb = face_bbox if face_bbox is not None else _detect_primary_face_cv2(decoded[0])
        if fb is None:
            return {"status": "SKIPPED", "reason": "no_face_detected", "frame_count": total}
        fx, fy, fw, fh = fb
        mx0 = fx + int(0.25 * fw)
        my0 = fy + int(0.60 * fh)
        mx1 = fx + int(0.75 * fw)
        my1 = fy + int(0.90 * fh)

    mx0, my0 = max(0, int(mx0)), max(0, int(my0))
    mx1, my1 = min(w, int(mx1)), min(h, int(my1))
    if (mx1 - mx0) < 8 or (my1 - my0) < 6:
        return {"status": "SKIPPED", "reason": "mouth_roi_too_small", "frame_count": total}

    rois = [
        cv2.cvtColor(f[my0:my1, mx0:mx1], cv2.COLOR_BGR2GRAY).astype(np.float32)
        for f in decoded
    ]
    ref = rois[0]
    deltas = [float(np.abs(r - ref).mean()) for r in rois]
    peak_delta = max(deltas) if deltas else 0.0
    threshold = max(min_active_delta, active_peak_fraction * peak_delta)
    active_indices = [idx for idx, val in enumerate(deltas) if val >= threshold]

    if not active_indices:
        return {
            "status": "WARN",
            "reason": "no_active_mouth_motion_detected",
            "frame_count": total,
            "mouth_roi": [mx0, my0, mx1, my1],
            "peak_mouth_delta": round(peak_delta, 2),
            "threshold": round(threshold, 2),
            "active_start": None,
            "active_end": None,
            "active_frame_count": 0,
            "trailing_still_frames": total,
            "trailing_still_ratio": 1.0,
        }

    active_start = active_indices[0]
    active_end = active_indices[-1]
    trailing_still_frames = (total - 1) - active_end
    trailing_still_ratio = trailing_still_frames / float(total)
    status = "WARN" if trailing_still_ratio > warn_trailing_still_ratio else "PASS"
    return {
        "status": status,
        "reason": "trailing_closed_lips_detected" if status == "WARN" else "active_mouth_window_ok",
        "frame_count": total,
        "mouth_roi": [mx0, my0, mx1, my1],
        "peak_mouth_delta": round(peak_delta, 2),
        "threshold": round(threshold, 2),
        "active_start": int(active_start),
        "active_end": int(active_end),
        "active_frame_count": len(active_indices),
        "trailing_still_frames": int(trailing_still_frames),
        "trailing_still_ratio": round(trailing_still_ratio, 3),
    }
