#!/usr/bin/env python3
"""Zero-GPU 3D stylized avatar showcase synthesizer for TalkAlive Live Demo.

Given a stylized_3d 9-state silent asset pack (native 24/30/60fps, where `idle` and
`thinking` are closed-lip and the other 7 states carry baked cartoon mouth
animation), this script:
  1. Normalizes all 9 silent base clips to web-ready 540x960 at native FPS
     (H.264 High / yuv420p / bt709 / faststart / no audio, no Git LFS).
  2. Writes an updated manifest.json (avatar_style="stylized_3d",
     lip_mode="animated_talk", lip_sync_required=false, native fps) and
     SHA256SUMS covering every generated artifact.
  3. Synthesizes all 24 bilingual spoken showcase clips aligned with
     docs/live-demo/live-demo.js using Edge-TTS (or offline --audio-dir files
     for deterministic testing) and pure ffmpeg 0-GPU full-cycle anchor
     stitching (Plan 2):
       - Hard Rule 1: Strict full-cycle anchor stitching (all state switches
         happen strictly at complete cycle boundaries f_{N-1} -> f_0, never
         mid-cycle hard-trimming).
       - Hard Rule 2: Clause-pause alignment against each cycle's mouth-active
         and closed-lip return windows so speech never collides with anchor
         return windows and finishes cleanly in a closed-lip anchor window.
       - Hard Rule 3: Spoken showcase clips are forbidden from mapping to
         closed-lip states (`idle`, `thinking`); spoken thinking transitions
         map to `nod` (animated_talk), reserving `idle`/`thinking` strictly
         for silent base states.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import re
import subprocess
import tempfile
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

try:
    import cv2  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - fallback when opencv is not installed
    cv2 = None  # type: ignore[assignment]

REPO_ROOT = Path(__file__).resolve().parent.parent

STATE_ORDER: tuple[str, ...] = (
    "idle",
    "welcome",
    "thinking",
    "explain_base",
    "explain_left",
    "explain_right",
    "explain",
    "happy",
    "nod",
)

CLOSED_LIP_STATES: frozenset[str] = frozenset({"idle", "thinking"})

STATE_LABELS: dict[str, tuple[str, str]] = {
    "idle": ("呼吸待机", "Idle breathing"),
    "welcome": ("欢迎开场", "Welcome / greeting"),
    "thinking": ("思考查询", "Thinking / lookup"),
    "explain_base": ("基础讲解", "Explain — base"),
    "explain_left": ("左向讲解", "Explain — gesture left"),
    "explain_right": ("右向讲解", "Explain — gesture right"),
    "explain": ("强调讲解", "Explain — emphasis"),
    "happy": ("开心微笑", "Happy smile"),
    "nod": ("点头认可", "Nod / acknowledge"),
}

EXPLAIN_VARIANT_SEQUENCES: dict[str, list[str]] = {
    "v1": ["explain_base", "explain_left", "explain"],
    "v2": ["explain_left", "explain_right", "explain_base"],
    "v3": ["explain_right", "explain", "explain_left"],
}

# Spoken showcase scenarios must ONLY map to animated_talk states (never idle/thinking).
NON_EXPLAIN_SCENARIOS: tuple[tuple[str, str], ...] = (
    ("rehearsal_1_welcome", "welcome"),
    ("rehearsal_3_thinking", "nod"),
    ("rehearsal_4_nod", "nod"),
    ("rehearsal_5_happy", "happy"),
    ("quick_happy", "happy"),
    ("quick_nod", "nod"),
)

EXPLAIN_SCENARIOS: tuple[str, ...] = (
    "rehearsal_2_explain",
    "quick_explain",
)

DEFAULT_ZH_VOICE = "zh-CN-YunxiNeural"
DEFAULT_EN_VOICE = "en-US-AndrewNeural"

_EMO_TAG_RE = re.compile(r"[\[(]emo:[^\[\]()\r\n]+[\])]", re.IGNORECASE)
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0000FE00-\U0000FE0F"
    "\U0000200D"
    "]+"
)
_CLIP_HEAD_RE = re.compile(
    r"clip:\s*['\"]([a-z0-9_]+)\.mp4['\"]\s*,\s*chunks:\s*\[",
    re.DOTALL,
)


@dataclass(frozen=True)
class ShowcaseClipSpec:
    stem: str
    lang: str
    text_key: str
    text: str
    states: list[str]
    variant: str | None = None


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_fps(raw: Any, default: float = 30.0) -> float:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw) if float(raw) > 0 else default
    text = str(raw or "").strip()
    if "/" in text:
        parts = text.split("/", 1)
        try:
            num, den = float(parts[0]), float(parts[1])
            if num > 0 and den > 0:
                return num / den
        except ValueError:
            return default
    try:
        val = float(text)
        if val > 0:
            return val
    except ValueError:
        pass
    return default


def _format_fps_value(fps: float) -> int | float:
    rounded = round(fps)
    if abs(fps - rounded) < 1e-3:
        return int(rounded)
    return round(fps, 4)


def _run_cmd(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"Command failed ({res.returncode}): {' '.join(cmd)}\n{res.stderr.strip()}")
    return res


def probe_media(path: Path) -> dict[str, Any]:
    """Probe video/audio stream metadata via ffprobe."""
    res = _run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(path),
        ]
    )
    payload = json.loads(res.stdout)
    streams = payload.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = payload.get("format", {})

    duration = float(fmt.get("duration") or (v_stream or {}).get("duration") or (a_stream or {}).get("duration") or 0.0)
    fps = _parse_fps((v_stream or {}).get("r_frame_rate") or (v_stream or {}).get("avg_frame_rate"), default=30.0)
    nb_frames_raw = (v_stream or {}).get("nb_frames")
    nb_frames = int(nb_frames_raw) if nb_frames_raw and str(nb_frames_raw).isdigit() else int(round(duration * fps))

    return {
        "path": str(path),
        "duration": duration,
        "size_bytes": int(fmt.get("size") or path.stat().st_size),
        "has_video": v_stream is not None,
        "width": int(v_stream["width"]) if v_stream and "width" in v_stream else 0,
        "height": int(v_stream["height"]) if v_stream and "height" in v_stream else 0,
        "fps": fps,
        "nb_frames": nb_frames,
        "codec_name": str((v_stream or {}).get("codec_name") or ""),
        "profile": str((v_stream or {}).get("profile") or ""),
        "pix_fmt": str((v_stream or {}).get("pix_fmt") or ""),
        "color_space": str((v_stream or {}).get("color_space") or ""),
        "color_primaries": str((v_stream or {}).get("color_primaries") or ""),
        "color_transfer": str((v_stream or {}).get("color_transfer") or ""),
        "has_audio": a_stream is not None,
        "audio_codec": str((a_stream or {}).get("codec_name") or ""),
        "audio_sample_rate": int(a_stream["sample_rate"]) if a_stream and a_stream.get("sample_rate") else 0,
        "audio_channels": int(a_stream["channels"]) if a_stream and a_stream.get("channels") else 0,
    }


def validate_spoken_states(states: list[str], *, stem: str = "") -> None:
    """Ensure spoken showcase clips never map to closed-lip silent states."""
    if not states:
        raise ValueError(f"Spoken showcase clip '{stem}' must specify at least one state")
    bad = [s for s in states if s in CLOSED_LIP_STATES]
    if bad:
        raise ValueError(
            f"Spoken showcase clip '{stem}' cannot map to closed-lip state(s) {bad}; "
            f"use an animated_talk state (e.g. 'nod') instead."
        )


def _unescape_js_string(raw: str) -> str:
    return (
        raw.replace("\\'", "'")
        .replace('\\"', '"')
        .replace("\\n", " ")
        .replace("\\t", " ")
        .replace("\\\\", "\\")
    )


def _clean_spoken_text(raw: str) -> str:
    text = _EMO_TAG_RE.sub("", raw)
    text = _EMOJI_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _read_js_string_array(src: str, open_bracket_idx: int) -> list[str]:
    """Read a JS array of string literals starting at the index of `[`."""
    parts: list[str] = []
    i = open_bracket_idx + 1
    n = len(src)
    while i < n:
        ch = src[i]
        if ch in ("'", '"'):
            quote = ch
            i += 1
            buf: list[str] = []
            while i < n:
                c = src[i]
                if c == "\\" and i + 1 < n:
                    buf.append(c)
                    buf.append(src[i + 1])
                    i += 2
                    continue
                if c == quote:
                    i += 1
                    break
                buf.append(c)
                i += 1
            parts.append(_unescape_js_string("".join(buf)))
            continue
        if ch == "]":
            break
        i += 1
    return parts


def extract_spoken_texts_from_live_demo(live_demo_js: Path) -> dict[str, str]:
    """Parse sanitized spoken lines from docs/live-demo/live-demo.js."""
    src = live_demo_js.read_text(encoding="utf-8")
    texts: dict[str, str] = {}
    for match in _CLIP_HEAD_RE.finditer(src):
        stem = match.group(1)
        open_idx = match.end() - 1
        parts = _read_js_string_array(src, open_idx)
        cleaned = _clean_spoken_text("".join(parts))
        if cleaned and stem not in texts:
            texts[stem] = cleaned
    return texts


def build_showcase_spec(live_demo_js: Path) -> list[ShowcaseClipSpec]:
    """Build the ordered 24-clip showcase specification aligned with live-demo.js."""
    texts = extract_spoken_texts_from_live_demo(live_demo_js)
    specs: list[ShowcaseClipSpec] = []
    for lang in ("zh", "en"):
        for scenario, state in NON_EXPLAIN_SCENARIOS:
            key = f"{lang}_{scenario}"
            if key not in texts:
                raise ValueError(f"Missing spoken text for '{key}.mp4' in {live_demo_js}")
            validate_spoken_states([state], stem=key)
            specs.append(
                ShowcaseClipSpec(
                    stem=key,
                    lang=lang,
                    text_key=key,
                    text=texts[key],
                    states=[state],
                )
            )
        for scenario in EXPLAIN_SCENARIOS:
            text_key = f"{lang}_{scenario}"
            if text_key not in texts:
                raise ValueError(f"Missing spoken text for '{text_key}.mp4' in {live_demo_js}")
            for variant_id, seq in EXPLAIN_VARIANT_SEQUENCES.items():
                stem = f"{text_key}_{variant_id}"
                validate_spoken_states(list(seq), stem=stem)
                specs.append(
                    ShowcaseClipSpec(
                        stem=stem,
                        lang=lang,
                        text_key=text_key,
                        text=texts[text_key],
                        states=list(seq),
                        variant=variant_id,
                    )
                )
    specs.sort(key=lambda s: s.stem)
    return specs


def _resolve_input_clips(input_dir: Path) -> tuple[dict[str, Path], dict[str, Any]]:
    manifest_path = input_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing input manifest.json: {manifest_path}")
    raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_states = raw_manifest.get("states")
    char_id = str(raw_manifest.get("character_id") or "").strip()

    mapping: dict[str, Path] = {}
    if isinstance(raw_states, dict):
        for state, entry in raw_states.items():
            if isinstance(entry, dict):
                rel = entry.get("video") or entry.get("path")
                if rel:
                    mapping[state] = input_dir / rel
    elif isinstance(raw_states, list):
        for entry in raw_states:
            if isinstance(entry, dict):
                sid = entry.get("state_id") or entry.get("state")
                rel = entry.get("video") or entry.get("path")
                if sid and rel:
                    mapping[str(sid)] = input_dir / rel

    resolved: dict[str, Path] = {}
    for state in STATE_ORDER:
        candidate = mapping.get(state)
        if candidate is None or not candidate.is_file():
            fallbacks = [
                input_dir / f"{state}.mp4",
                input_dir / "clips" / f"{state}.mp4",
            ]
            if char_id:
                fallbacks.insert(0, input_dir / f"{char_id}_{state}.mp4")
                fallbacks.insert(1, input_dir / "clips" / f"{char_id}_{state}.mp4")
            candidate = next((p for p in fallbacks if p.is_file()), None)
        if candidate is None or not candidate.is_file():
            raise FileNotFoundError(f"Missing input clip for state '{state}' in {input_dir}")
        resolved[state] = candidate
    return resolved, raw_manifest


def _bt709_encode_args(
    *,
    fps: float,
    crf: int,
    maxrate: str,
    bufsize: str,
    preset: str = "medium",
) -> list[str]:
    fps_str = str(_format_fps_value(fps))
    return [
        "-r",
        fps_str,
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-profile:v",
        "high",
        "-level:v",
        "4.1",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        str(crf),
        "-maxrate",
        maxrate,
        "-bufsize",
        bufsize,
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-movflags",
        "+faststart",
    ]


def _normalize_base_clip(
    src: Path,
    dst: Path,
    *,
    width: int,
    height: int,
    fps: float,
    crf: int,
    maxrate: str,
) -> None:
    fps_str = str(_format_fps_value(fps))
    vf = (
        f"scale={width}:{height}:flags=lanczos:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},"
        f"fps={fps_str},"
        f"format=yuv420p,"
        f"setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
    )
    bufsize = f"{max(400, int(maxrate.rstrip('kK')) * 2)}k" if maxrate.lower().endswith("k") else maxrate
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-vf",
        vf,
        "-an",
        *_bt709_encode_args(fps=fps, crf=crf, maxrate=maxrate, bufsize=bufsize),
        str(dst),
    ]
    _run_cmd(cmd)


async def _synthesize_edge_tts_async(text: str, voice: str, out_path: Path) -> None:
    try:
        import edge_tts  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "edge-tts is not installed. Install it (`pip install edge-tts`) or pass --audio-dir for offline synthesis."
        ) from exc
    communicate = edge_tts.Communicate(text=text, voice=voice)
    await communicate.save(str(out_path))


def _resolve_or_generate_audio(
    spec: ShowcaseClipSpec,
    *,
    zh_voice: str,
    en_voice: str,
    audio_dir: Path | None,
    cache_dir: Path,
    text_audio_cache: dict[str, Path],
) -> Path:
    if audio_dir is not None:
        for base in (spec.stem, spec.text_key):
            for ext in (".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"):
                candidate = audio_dir / f"{base}{ext}"
                if candidate.is_file():
                    return candidate
        raise FileNotFoundError(
            f"Offline audio file not found in {audio_dir} for '{spec.stem}' (or '{spec.text_key}')"
        )

    if spec.text_key in text_audio_cache:
        return text_audio_cache[spec.text_key]

    voice = zh_voice if spec.lang == "zh" else en_voice
    out_mp3 = cache_dir / f"{spec.text_key}.mp3"
    if not out_mp3.is_file():
        asyncio.run(_synthesize_edge_tts_async(spec.text, voice, out_mp3))
    text_audio_cache[spec.text_key] = out_mp3
    return out_mp3


def _extract_wav_stereo(audio_path: Path, wav_path: Path, sr: int = 44100) -> None:
    _run_cmd(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(audio_path),
            "-vn",
            "-ar",
            str(sr),
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(wav_path),
        ]
    )


def _read_wav_stereo(wav_path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        if ch > 1:
            raw = raw.reshape(-1, ch)[:, :2]
        else:
            raw = np.stack([raw, raw], axis=1)
    return raw, sr


def _write_wav_stereo(wav_path: Path, audio: np.ndarray, sr: int) -> None:
    clipped = np.clip(audio, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())


def _dilate_bool(arr: np.ndarray, radius: int = 4) -> np.ndarray:
    out = np.zeros_like(arr, dtype=bool)
    n = len(arr)
    for i in range(n):
        if np.any(arr[max(0, i - radius) : min(n, i + radius + 1)]):
            out[i] = True
    return out


def _canonical_mouth_profile(nb_frames: int) -> tuple[np.ndarray, np.ndarray]:
    """Fallback mouth-active profile for synthetic/non-face clips."""
    n = max(1, int(nb_frames))
    op = np.zeros(n, dtype=bool)
    lo = int(round(n * 0.15))
    hi = max(lo + 1, int(round(n * 0.80)))
    op[lo:min(n, hi)] = True
    return op, op.copy()


def _load_video_frames(path: Path) -> list[np.ndarray]:
    if cv2 is None:
        return []
    cap = cv2.VideoCapture(str(path))
    frames: list[np.ndarray] = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    return frames


def _build_eye_template(idle_path: Path) -> np.ndarray | None:
    if cv2 is None or not idle_path.is_file():
        return None
    frames = _load_video_frames(idle_path)
    if not frames:
        return None
    h, w = frames[0].shape[:2]
    if h < 400 or w < 420:
        return None
    ref_gray = cv2.cvtColor(frames[0], cv2.COLOR_BGR2GRAY)
    tpl = ref_gray[245:325, 190:350]
    if float(np.std(tpl)) < 2.0:
        return None
    return tpl


def detect_clip_mouth_profile(
    clip_path: Path,
    *,
    nb_frames: int,
    eye_template: np.ndarray | None = None,
    dilate_radius: int = 4,
) -> tuple[np.ndarray, np.ndarray]:
    """Measure per-frame mouth-open and dilated mouth-active flags for a base clip.

    Falls back to a canonical full-cycle active window when OpenCV is unavailable
    or when running on synthetic solid-color test clips.
    """
    if cv2 is None or eye_template is None:
        return _canonical_mouth_profile(nb_frames)
    frames = _load_video_frames(clip_path)
    if not frames:
        return _canonical_mouth_profile(nb_frames)
    h, w = frames[0].shape[:2]
    if h < 400 or w < 420:
        return _canonical_mouth_profile(len(frames))

    flags: list[bool] = []
    for f in frames:
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        search = g[185:385, 125:415]
        res = cv2.matchTemplate(search, eye_template, cv2.TM_CCOEFF_NORMED)
        _, _, _, max_loc = cv2.minMaxLoc(res)
        ox = 125 + max_loc[0]
        oy = 185 + max_loc[1]
        crop = f[oy + 102 : oy + 132, ox + 48 : ox + 104]
        if crop.size == 0:
            flags.append(False)
            continue
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        hue, sat, val = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
        not_bg = ~((hue >= 85) & (hue <= 135) & (sat > 30))
        dm = ((val < 75) & not_bg)[2:-2, 4:-4]
        th = ((val > 180) & (sat < 45))[2:-2, 4:-4]
        col_h = np.sum(dm | th, axis=0)
        max_col_h = int(np.max(col_h)) if col_h.size else 0
        wide_cols = int(np.sum(col_h >= 4))
        dark_px = int(np.sum(dm))
        teeth_px = int(np.sum(th))
        is_open = (wide_cols >= 6 and (dark_px >= 35 or teeth_px >= 25)) or (
            max_col_h >= 6 and wide_cols >= 4
        )
        flags.append(bool(is_open))

    op = np.array(flags, dtype=bool)
    if not op.any():
        return _canonical_mouth_profile(len(op))
    act = _dilate_bool(op, radius=dilate_radius)
    return op, act


def split_audio_clauses(
    audio_stereo: np.ndarray,
    sr: int,
    *,
    pause_thr: float = 0.008,
    min_pause_s: float = 0.28,
    max_clauses: int = 3,
) -> list[tuple[float, float]]:
    """Split audio into voiced clauses separated by silence pauses >= min_pause_s.

    If more than `max_clauses` clauses are detected, merges adjacent clauses
    separated by the shortest pauses until `len(clauses) <= max_clauses`.
    """
    mono = audio_stereo.mean(axis=1)
    total_s = len(mono) / sr if sr > 0 else 0.0
    if total_s <= 0.0:
        return [(0.0, 0.0)]
    hop = max(1, int(sr * 0.01))
    win = max(1, int(sr * 0.03))
    if len(mono) < win:
        return [(0.0, total_s)]
    rms = np.array(
        [
            float(np.sqrt(np.mean(mono[i : i + win] ** 2)))
            for i in range(0, len(mono) - win + 1, hop)
        ]
    )
    voiced = rms > pause_thr
    v_idx = np.where(voiced)[0]
    if len(v_idx) == 0:
        return [(0.0, total_s)]
    s0, e0 = int(v_idx[0]), int(v_idx[-1]) + 1
    pauses: list[tuple[float, float]] = []
    in_s = False
    ps = 0
    for i in range(s0, e0):
        if not voiced[i] and not in_s:
            in_s = True
            ps = i
        elif voiced[i] and in_s:
            in_s = False
            if (i - ps) * 0.01 >= min_pause_s:
                pauses.append((ps * 0.01, i * 0.01))

    clauses: list[tuple[float, float]] = []
    cur = max(0.0, s0 * 0.01 - 0.025)
    for ps_s, pe_s in pauses:
        clauses.append((cur, min(total_s, ps_s + 0.025)))
        cur = max(0.0, pe_s - 0.025)
    clauses.append((cur, min(total_s, e0 * 0.01 + 0.045)))

    while len(clauses) > max(1, max_clauses):
        gaps = [clauses[i + 1][0] - clauses[i][1] for i in range(len(clauses) - 1)]
        merge_idx = int(np.argmin(gaps))
        merged = (clauses[merge_idx][0], clauses[merge_idx + 1][1])
        clauses = clauses[:merge_idx] + [merged] + clauses[merge_idx + 2 :]
    return clauses


def select_full_cycle_states(
    states: list[str],
    *,
    clauses: list[tuple[float, float]],
    cycle_dur_s: float,
    min_head_margin_s: float = 0.08,
    min_tail_margin_s: float = 0.25,
    min_gap_s: float = 0.18,
    stem: str = "",
) -> list[str]:
    """Choose an integer number of full cycles so speech fits without mid-cycle cuts."""
    validate_spoken_states(states, stem=stem)
    if cycle_dur_s <= 0:
        raise ValueError(f"cycle_dur_s must be positive, got {cycle_dur_s}")
    if not clauses:
        return [states[0]]

    speech_span = max(0.0, clauses[-1][1] - clauses[0][0])
    voiced_sum = sum(max(0.0, e - s) for s, e in clauses)
    n_gaps = max(0, len(clauses) - 1)
    packed_dur = voiced_sum + n_gaps * min_gap_s + min_head_margin_s + min_tail_margin_s

    # Scale head/tail margins proportionally when working with very short synthetic test clips.
    eff_tail = min(min_tail_margin_s, cycle_dur_s * 0.20)
    eff_head = min(min_head_margin_s, cycle_dur_s * 0.10)
    eff_packed = voiced_sum + n_gaps * min(min_gap_s, cycle_dur_s * 0.10) + eff_head + eff_tail

    n_cycles = max(1, int(math.ceil(eff_packed / cycle_dur_s)))
    # Also avoid compressing original clause pauses too aggressively.
    while speech_span > n_cycles * cycle_dur_s - max(0.15, eff_tail * 0.6) and n_cycles < 20:
        # If tightening pauses slightly (< 0.8s total) already fits comfortably, keep n_cycles.
        if eff_packed <= n_cycles * cycle_dur_s - 0.05 and (speech_span - voiced_sum) >= 0.45:
            break
        n_cycles += 1

    return [states[i % len(states)] for i in range(n_cycles)]


def render_aligned_audio(
    audio_stereo: np.ndarray,
    sr: int,
    clauses: list[tuple[float, float]],
    starts_s: list[float],
    total_dur_s: float,
) -> np.ndarray:
    n_samples = max(1, int(round(total_dur_s * sr)))
    out = np.zeros((n_samples, 2), dtype=np.float32)
    fade_len = int(round(0.012 * sr))  # 12ms anti-click fade in/out
    for (cs, ce), st_s in zip(clauses, starts_s):
        s_idx = max(0, int(round(cs * sr)))
        e_idx = min(len(audio_stereo), int(round(ce * sr)))
        if e_idx <= s_idx:
            continue
        seg = audio_stereo[s_idx:e_idx].copy()
        if len(seg) > 2 * fade_len:
            ramp = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)[:, None]
            seg[:fade_len] *= ramp
            seg[-fade_len:] *= ramp[::-1]
        i0 = max(0, int(round(st_s * sr)))
        i1 = min(n_samples, i0 + len(seg))
        if i1 > i0:
            out[i0:i1] += seg[: i1 - i0]
    return out


def eval_audio_vs_mouth(
    audio_stereo: np.ndarray,
    sr: int,
    vid_op: np.ndarray,
    vid_act: np.ndarray,
    fps: float,
    thr: float = 0.010,
) -> dict[str, Any]:
    mono = audio_stereo.mean(axis=1)
    total_f = len(vid_op)
    win = max(1, int(round(sr / fps)))
    v = np.zeros(total_f, dtype=bool)
    for i in range(total_f):
        seg = mono[i * win : (i + 1) * win]
        if len(seg) and float(np.sqrt(np.mean(seg ** 2))) > thr:
            v[i] = True
    act_cov = float(np.mean(vid_act[v])) * 100.0 if v.any() else 0.0
    op_cov = float(np.mean(vid_op[v])) * 100.0 if v.any() else 0.0
    sil_op = float(np.mean(vid_op[~v])) * 100.0 if (~v).any() else 0.0
    max_dead = 0
    cur = 0
    for i in range(total_f):
        if v[i] and not vid_act[i]:
            cur += 1
            max_dead = max(max_dead, cur)
        else:
            cur = 0
    return {
        "voiced_frames": int(v.sum()),
        "total_frames": int(total_f),
        "active_in_voiced_pct": round(act_cov, 1),
        "open_in_voiced_pct": round(op_cov, 1),
        "sil_open_pct": round(sil_op, 1),
        "max_dead_frames": int(max_dead),
        "max_dead_s": round(max_dead / fps, 2),
    }


def optimize_clause_starts(
    audio_stereo: np.ndarray,
    sr: int,
    clauses: list[tuple[float, float]],
    vid_op: np.ndarray,
    vid_act: np.ndarray,
    *,
    fps: float,
    total_dur_s: float,
) -> tuple[list[float], list[float], dict[str, Any]]:
    """Align clause start times and inter-clause pauses to full-cycle mouth windows."""
    durs = [max(0.0, e - s) for s, e in clauses]
    orig_gaps = [max(0.0, clauses[i + 1][0] - clauses[i][1]) for i in range(len(clauses) - 1)]
    n_clauses = len(clauses)

    def _search(tail_margin: float) -> tuple[list[float], list[float], dict[str, Any], float]:
        best_score = -1e9
        best_starts: list[float] = []
        best_gaps: list[float] = []
        best_metrics: dict[str, Any] = {}

        if n_clauses == 3:
            g1_lo, g1_hi = max(0.16, orig_gaps[0] - 0.40), min(1.00, orig_gaps[0] + 0.65)
            g2_lo, g2_hi = max(0.16, orig_gaps[1] - 0.35), min(1.10, orig_gaps[1] + 0.85)
            max_s0 = max(0.10, min(0.56, total_dur_s - sum(durs) - g1_lo - g2_lo - tail_margin))
            for s0 in np.arange(0.06, max_s0 + 1e-6, 0.04):
                for g1 in np.arange(g1_lo, g1_hi + 1e-6, 0.05):
                    for g2 in np.arange(g2_lo, g2_hi + 1e-6, 0.05):
                        st = [float(s0), float(s0 + durs[0] + g1), float(s0 + durs[0] + g1 + durs[1] + g2)]
                        if st[-1] + durs[-1] > total_dur_s - tail_margin:
                            continue
                        cand_audio = render_aligned_audio(audio_stereo, sr, clauses, st, total_dur_s)
                        m = eval_audio_vs_mouth(cand_audio, sr, vid_op, vid_act, fps)
                        gap_pen = abs(g1 - orig_gaps[0]) * 3.0 + abs(g2 - orig_gaps[1]) * 3.0
                        score = (
                            m["active_in_voiced_pct"]
                            - 2.0 * m["max_dead_frames"]
                            - 0.12 * m["sil_open_pct"]
                            + 0.15 * m["open_in_voiced_pct"]
                            - gap_pen
                        )
                        if score > best_score:
                            best_score = score
                            best_starts = [round(x, 3) for x in st]
                            best_gaps = [round(float(g1), 3), round(float(g2), 3)]
                            best_metrics = m
        elif n_clauses == 2:
            g1_lo, g1_hi = max(0.16, orig_gaps[0] - 0.35), min(1.15, orig_gaps[0] + 0.75)
            max_s0 = max(0.10, min(0.84, total_dur_s - sum(durs) - g1_lo - tail_margin))
            for s0 in np.arange(0.06, max_s0 + 1e-6, 0.04):
                for g1 in np.arange(g1_lo, g1_hi + 1e-6, 0.05):
                    st = [float(s0), float(s0 + durs[0] + g1)]
                    if st[-1] + durs[-1] > total_dur_s - tail_margin:
                        continue
                    cand_audio = render_aligned_audio(audio_stereo, sr, clauses, st, total_dur_s)
                    m = eval_audio_vs_mouth(cand_audio, sr, vid_op, vid_act, fps)
                    gap_pen = abs(g1 - orig_gaps[0]) * 3.0
                    score = (
                        m["active_in_voiced_pct"]
                        - 2.0 * m["max_dead_frames"]
                        - 0.15 * m["sil_open_pct"]
                        + 0.15 * m["open_in_voiced_pct"]
                        - gap_pen
                    )
                    if score > best_score:
                        best_score = score
                        best_starts = [round(x, 3) for x in st]
                        best_gaps = [round(float(g1), 3)]
                        best_metrics = m
        else:
            max_s0 = max(0.08, min(1.20, total_dur_s - durs[0] - tail_margin))
            for s0 in np.arange(0.06, max_s0 + 1e-6, 0.04):
                st = [float(s0)]
                if st[0] + durs[0] > total_dur_s - tail_margin:
                    continue
                cand_audio = render_aligned_audio(audio_stereo, sr, clauses, st, total_dur_s)
                m = eval_audio_vs_mouth(cand_audio, sr, vid_op, vid_act, fps)
                score = (
                    m["active_in_voiced_pct"]
                    - 2.0 * m["max_dead_frames"]
                    - 0.15 * m["sil_open_pct"]
                    + 0.15 * m["open_in_voiced_pct"]
                )
                if score > best_score:
                    best_score = score
                    best_starts = [round(x, 3) for x in st]
                    best_gaps = []
                    best_metrics = m

        return best_starts, best_gaps, best_metrics, best_score

    for margin in (min(0.28, total_dur_s * 0.12), min(0.12, total_dur_s * 0.05), 0.02):
        starts, gaps, metrics, score = _search(margin)
        if starts:
            return starts, gaps, metrics

    # Safe deterministic fallback if audio nearly fills total_dur_s
    starts = []
    cur = 0.02
    avail_gap = max(0.0, (total_dur_s - 0.04 - sum(durs)) / max(1, n_clauses - 1)) if n_clauses > 1 else 0.0
    for idx, d in enumerate(durs):
        starts.append(round(cur, 3))
        cur += d + (avail_gap if idx < n_clauses - 1 else 0.0)
    gaps = [round(avail_gap, 3)] * max(0, n_clauses - 1)
    cand_audio = render_aligned_audio(audio_stereo, sr, clauses, starts, total_dur_s)
    metrics = eval_audio_vs_mouth(cand_audio, sr, vid_op, vid_act, fps)
    return starts, gaps, metrics


def _stitch_showcase_clip(
    base_clips: dict[str, Path],
    base_infos: dict[str, dict[str, Any]],
    mouth_profiles: dict[str, tuple[np.ndarray, np.ndarray]],
    states: list[str],
    audio_path: Path,
    out_path: Path,
    *,
    stem: str,
    fps: float,
    crf: int,
    maxrate: str,
    cache_dir: Path,
) -> dict[str, Any]:
    validate_spoken_states(states, stem=stem)
    raw_wav = cache_dir / f"{stem}_raw_44k.wav"
    _extract_wav_stereo(audio_path, raw_wav, sr=44100)
    audio_stereo, sr = _read_wav_stereo(raw_wav)
    audio_dur = len(audio_stereo) / sr if sr > 0 else 0.1

    # Use exact full cycle frame count of the base clips (e.g. 96f @ 24fps = 4.000s).
    ref_cycle_frames = int(base_infos[states[0]]["nb_frames"])
    cycle_dur_s = ref_cycle_frames / fps

    clauses = split_audio_clauses(audio_stereo, sr, min_pause_s=0.28, max_clauses=3)
    cycle_states = select_full_cycle_states(
        states,
        clauses=clauses,
        cycle_dur_s=cycle_dur_s,
        stem=stem,
    )

    segment_plan: list[tuple[str, int]] = [(st, int(base_infos[st]["nb_frames"])) for st in cycle_states]
    total_frames = sum(f for _, f in segment_plan)
    total_dur = total_frames / fps

    vid_op = np.concatenate([mouth_profiles[st][0] for st in cycle_states])
    vid_act = np.concatenate([mouth_profiles[st][1] for st in cycle_states])
    starts_s, gaps_s, align_metrics = optimize_clause_starts(
        audio_stereo,
        sr,
        clauses,
        vid_op,
        vid_act,
        fps=fps,
        total_dur_s=total_dur,
    )
    aligned_audio = render_aligned_audio(audio_stereo, sr, clauses, starts_s, total_dur)
    aligned_wav = cache_dir / f"{stem}_aligned_44k.wav"
    _write_wav_stereo(aligned_wav, aligned_audio, sr)

    cmd: list[str] = ["ffmpeg", "-y", "-v", "error"]
    filter_parts: list[str] = []
    concat_labels: list[str] = []

    for idx, (state, frames) in enumerate(segment_plan):
        cmd.extend(["-i", str(base_clips[state])])
        label = f"v{idx}"
        filter_parts.append(
            f"[{idx}:v]trim=start_frame=0:end_frame={frames},setpts=PTS-STARTPTS,"
            f"setsar=1,format=yuv420p,"
            f"setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv[{label}]"
        )
        concat_labels.append(f"[{label}]")

    audio_idx = len(segment_plan)
    cmd.extend(["-i", str(aligned_wav)])
    filter_parts.append(f"{''.join(concat_labels)}concat=n={len(segment_plan)}:v=1:a=0[vout]")
    filter_parts.append(
        f"[{audio_idx}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
        f"apad=whole_dur={total_dur:.6f},atrim=duration={total_dur:.6f},asetpts=PTS-STARTPTS[aout]"
    )

    bufsize = f"{max(400, int(maxrate.rstrip('kK')) * 2)}k" if maxrate.lower().endswith("k") else maxrate
    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            *_bt709_encode_args(fps=fps, crf=crf, maxrate=maxrate, bufsize=bufsize),
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(out_path),
        ]
    )
    _run_cmd(cmd)

    cut_frames: list[int] = []
    acc = 0
    for _, f in segment_plan[:-1]:
        acc += f
        cut_frames.append(acc)

    return {
        "audio_duration": round(audio_dur, 4),
        "total_duration": round(total_dur, 4),
        "total_frames": total_frames,
        "cycle_frames": ref_cycle_frames,
        "n_cycles": len(segment_plan),
        "cut_frames": cut_frames,
        "segments": [{"state": s, "frames": f} for s, f in segment_plan],
        "clauses_orig": [[round(a, 3), round(b, 3)] for a, b in clauses],
        "clause_starts": starts_s,
        "clause_gaps": gaps_s,
        "mouth_alignment": align_metrics,
    }


def _build_output_manifest(
    *,
    avatar_pack: str,
    avatar_prefix: str,
    width: int,
    height: int,
    fps: int | float,
    zh_voice: str,
    en_voice: str,
    base_infos: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    idle_info = base_infos["idle"]
    states: dict[str, Any] = {}
    for state in STATE_ORDER:
        info = base_infos[state]
        label_zh, label_en = STATE_LABELS[state]
        states[state] = {
            "avatar_id": f"{avatar_prefix}_{state}",
            "video": f"{avatar_prefix}_{state}.mp4",
            "label": label_zh,
            "label_zh": label_zh,
            "label_en": label_en,
            "lip_mode": "closed_lips" if state in CLOSED_LIP_STATES else "animated_talk",
            "fps": fps,
            "frame_count": info["nb_frames"],
            "duration_ms": int(round(info["duration"] * 1000)),
            "sha256": info["sha256"],
        }

    p = avatar_prefix
    return {
        "schema_version": "1.2",
        "avatar_pack": avatar_pack,
        "avatar_style": "stylized_3d",
        "lip_mode": "animated_talk",
        "lip_sync_required": False,
        "description": (
            f"Stylized 3D 9-state avatar pack for TalkAlive zero-bake Mock mode "
            f"({width}x{height} web preview, {fps}fps, H.264 High, BT.709, faststart, silent base clips). "
            f"idle/thinking are closed-lip; the other 7 states carry baked cartoon mouth animation."
        ),
        "fps": fps,
        "frame_count": idle_info["nb_frames"],
        "duration_ms": int(round(idle_info["duration"] * 1000)),
        "resolution": [width, height],
        "codec": {
            "name": "h264",
            "profile": "High",
            "pix_fmt": "yuv420p",
            "has_audio": False,
            "faststart": True,
        },
        "color": {
            "matrix": "bt709",
            "primaries": "bt709",
            "transfer": "bt709",
            "range": "tv",
        },
        "idle_source": "raw_dynamic",
        "seam_lock_frames": 0,
        "states": states,
        "emotion_slots": {
            "neutral": {
                "description": "自然呼吸待机或平稳回应（闭唇）",
                "primary": f"{p}_idle",
                "variants": [f"{p}_idle"],
                "repeat_mode": "loop_idle",
                "aliases": ["idle", "calm"],
                "enabled": True,
            },
            "welcome": {
                "description": "热情欢迎、开场问候或道别",
                "primary": f"{p}_welcome",
                "variants": [f"{p}_welcome"],
                "repeat_mode": "once_then_explain",
                "aliases": ["greet", "greeting", "farewell"],
                "short_text_fallback": "welcome",
                "enabled": True,
            },
            "explain": {
                "description": "日常讲解、介绍、引导与重点强调（自动轮换多变体）",
                "primary": f"{p}_explain_base",
                "variants": [
                    f"{p}_explain_base",
                    f"{p}_explain_left",
                    f"{p}_explain_right",
                    f"{p}_explain",
                ],
                "repeat_mode": "alternate_variants",
                "aliases": ["explain_base", "explain_left", "explain_right", "present", "guide", "serious"],
                "short_text_fallback": "nod",
                "rotation_emotions": ["nod"],
                "enabled": True,
            },
            "nod": {
                "description": "点头认可、简短确认或专注倾听",
                "primary": f"{p}_nod",
                "variants": [f"{p}_nod"],
                "repeat_mode": "once_then_explain",
                "aliases": ["agree", "ack", "listening"],
                "enabled": True,
            },
            "happy": {
                "description": "开心微笑、感谢、鼓励或分享好消息",
                "primary": f"{p}_happy",
                "variants": [f"{p}_happy"],
                "repeat_mode": "once_then_explain",
                "aliases": ["smile", "thanks", "encourage", "surprised"],
                "short_text_fallback": "happy",
                "enabled": True,
            },
            "thinking": {
                "description": "思考分析、工具查询或致歉共情（闭唇）",
                "primary": f"{p}_thinking",
                "variants": [f"{p}_thinking"],
                "repeat_mode": "once_then_explain",
                "aliases": ["ponder", "wait", "apologetic"],
                "short_text_fallback": "thinking",
                "optional": True,
                "thinking_trigger_ms": 0,
                "enabled": True,
            },
        },
        "default_profile": {
            "default_speaking_emo": "explain",
            "default_idle_emo": "neutral",
            "tool_only_emo": "thinking",
        },
        "languages": {
            "default_locale": "zh-CN",
            "default_voice_locale": "zh-CN",
            "primary_language": "zh-CN",
            "supported_locales": ["zh-CN", "en-US"],
            "voice": {
                "engine": "edge_tts",
                "primary": "zh-CN",
                "primary_voice": zh_voice,
                "secondary": "en-US",
                "secondary_voice": en_voice,
                "policy": "3D 卡通免烘焙直出轨：语言只影响配音与字幕，9 态底片复用同一套资产",
            },
        },
    }


def build_stylized_3d_showcase(
    *,
    input_dir: Path,
    output_dir: Path,
    live_demo_js: Path = REPO_ROOT / "docs" / "live-demo" / "live-demo.js",
    avatar_pack: str = "demo_3d_9state",
    avatar_prefix: str = "demo_3d",
    zh_voice: str = DEFAULT_ZH_VOICE,
    en_voice: str = DEFAULT_EN_VOICE,
    width: int = 540,
    height: int = 960,
    fps: float | None = None,
    base_crf: int = 21,
    base_maxrate: str = "1200k",
    showcase_crf: int = 24,
    showcase_maxrate: str = "900k",
    tail_pad_s: float = 0.0,
    audio_dir: Path | None = None,
    only_clips: list[str] | None = None,
    skip_existing: bool = False,
    skip_base_clips: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Build normalized 9-state base clips + 24 full-cycle spoken showcase clips."""
    del tail_pad_s  # Deprecated: Plan 2 uses full-cycle anchor return windows instead of mid-cycle idle cuts.
    input_clips, _ = _resolve_input_clips(input_dir)
    idle_probe = probe_media(input_clips["idle"])
    target_fps = float(fps) if fps and fps > 0 else float(idle_probe["fps"])
    fps_val = _format_fps_value(target_fps)

    all_specs = build_showcase_spec(live_demo_js)
    if only_clips:
        wanted = set(only_clips)
        specs = [s for s in all_specs if s.stem in wanted]
        missing = wanted - {s.stem for s in specs}
        if missing:
            raise ValueError(f"Unknown clip stems in --only-clips: {sorted(missing)}")
    else:
        specs = all_specs

    if dry_run:
        return {
            "dry_run": True,
            "input_dir": str(input_dir),
            "output_dir": str(output_dir),
            "fps": fps_val,
            "resolution": [width, height],
            "zh_voice": zh_voice,
            "en_voice": en_voice,
            "stitch_mode": "full_cycle_anchor",
            "base_clips": [
                {"state": st, "src": str(input_clips[st]), "dst": str(output_dir / f"{avatar_prefix}_{st}.mp4")}
                for st in STATE_ORDER
            ],
            "showcase_clips": [
                {
                    **asdict(s),
                    "voice": zh_voice if s.lang == "zh" else en_voice,
                    "dst": str(output_dir / "showcase" / f"{s.stem}.mp4"),
                }
                for s in specs
            ],
        }

    output_dir.mkdir(parents=True, exist_ok=True)
    showcase_dir = output_dir / "showcase"
    showcase_dir.mkdir(parents=True, exist_ok=True)

    # 1. Normalize 9 silent base clips
    base_out_paths: dict[str, Path] = {}
    base_infos: dict[str, dict[str, Any]] = {}
    for state in STATE_ORDER:
        dst = output_dir / f"{avatar_prefix}_{state}.mp4"
        if not ((skip_existing or skip_base_clips) and dst.is_file()):
            _normalize_base_clip(
                input_clips[state],
                dst,
                width=width,
                height=height,
                fps=target_fps,
                crf=base_crf,
                maxrate=base_maxrate,
            )
        info = probe_media(dst)
        info["sha256"] = _sha256_file(dst)
        base_out_paths[state] = dst
        base_infos[state] = info

    # 2. Write manifest.json
    manifest = _build_output_manifest(
        avatar_pack=avatar_pack,
        avatar_prefix=avatar_prefix,
        width=width,
        height=height,
        fps=fps_val,
        zh_voice=zh_voice,
        en_voice=en_voice,
        base_infos=base_infos,
    )
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # 3. Precompute mouth-active profiles for all speaking base clips
    eye_template = _build_eye_template(base_out_paths["idle"])
    mouth_profiles: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    needed_states = sorted({st for spec in specs for st in spec.states})
    for st in needed_states:
        mouth_profiles[st] = detect_clip_mouth_profile(
            base_out_paths[st],
            nb_frames=int(base_infos[st]["nb_frames"]),
            eye_template=eye_template,
        )

    # 4. Synthesize & stitch spoken showcase clips with full-cycle anchor alignment
    showcase_results: list[dict[str, Any]] = []
    text_audio_cache: dict[str, Path] = {}
    with tempfile.TemporaryDirectory(prefix="talkalive_3d_tts_") as tmp_dir:
        cache_dir = Path(tmp_dir)
        for spec in specs:
            out_clip = showcase_dir / f"{spec.stem}.mp4"
            if skip_existing and out_clip.is_file():
                meta = {"skipped": True}
            else:
                audio_path = _resolve_or_generate_audio(
                    spec,
                    zh_voice=zh_voice,
                    en_voice=en_voice,
                    audio_dir=audio_dir,
                    cache_dir=cache_dir,
                    text_audio_cache=text_audio_cache,
                )
                meta = _stitch_showcase_clip(
                    base_out_paths,
                    base_infos,
                    mouth_profiles,
                    spec.states,
                    audio_path,
                    out_clip,
                    stem=spec.stem,
                    fps=target_fps,
                    crf=showcase_crf,
                    maxrate=showcase_maxrate,
                    cache_dir=cache_dir,
                )
            showcase_results.append(
                {
                    "stem": spec.stem,
                    "lang": spec.lang,
                    "states": spec.states,
                    "file": f"showcase/{spec.stem}.mp4",
                    "size_bytes": out_clip.stat().st_size,
                    **meta,
                }
            )

    # 5. Write SHA256SUMS
    tracked_files: list[Path] = [manifest_path, *base_out_paths.values()]
    tracked_files.extend(showcase_dir / f"{s.stem}.mp4" for s in specs)
    lines = sorted(
        f"{_sha256_file(p)}  {p.relative_to(output_dir).as_posix()}"
        for p in tracked_files
    )
    (output_dir / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")

    total_showcase_bytes = sum(r["size_bytes"] for r in showcase_results)
    return {
        "dry_run": False,
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "avatar_pack": avatar_pack,
        "fps": fps_val,
        "resolution": [width, height],
        "stitch_mode": "full_cycle_anchor",
        "base_clips": [p.name for p in base_out_paths.values()],
        "showcase_clips": showcase_results,
        "total_showcase_bytes": total_showcase_bytes,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build normalized 9-state 3D stylized avatar pack + 24 full-cycle zero-GPU spoken showcase clips."
    )
    parser.add_argument("--input-dir", "-i", required=True, help="Input stylized_3d 9-state asset directory")
    parser.add_argument("--output-dir", "-o", required=True, help="Target output directory (e.g. assets/demo-avatar-3d)")
    parser.add_argument("--avatar-pack", default="demo_3d_9state", help="Pack identifier for manifest.json")
    parser.add_argument("--avatar-prefix", default="demo_3d", help="Prefix for output filenames and avatar_ids")
    parser.add_argument("--zh-voice", default=DEFAULT_ZH_VOICE, help=f"Chinese Edge-TTS voice (default: {DEFAULT_ZH_VOICE})")
    parser.add_argument("--en-voice", default=DEFAULT_EN_VOICE, help=f"English Edge-TTS voice (default: {DEFAULT_EN_VOICE})")
    parser.add_argument("--fps", type=float, default=None, help="Override output FPS (default: preserve native FPS)")
    parser.add_argument("--width", type=int, default=540, help="Output width (default: 540)")
    parser.add_argument("--height", type=int, default=960, help="Output height (default: 960)")
    parser.add_argument("--base-crf", type=int, default=21, help="CRF for 9 base clips (default: 21)")
    parser.add_argument("--base-maxrate", default="1200k", help="Max video bitrate for base clips (default: 1200k)")
    parser.add_argument("--showcase-crf", type=int, default=24, help="CRF for 24 showcase clips (default: 24)")
    parser.add_argument("--showcase-maxrate", default="900k", help="Max video bitrate for showcase clips (default: 900k)")
    parser.add_argument("--tail-pad-s", type=float, default=0.0, help="Deprecated (ignored; full-cycle anchor return is used)")
    parser.add_argument("--live-demo-js", default=str(REPO_ROOT / "docs" / "live-demo" / "live-demo.js"), help="Path to live-demo.js")
    parser.add_argument("--audio-dir", default=None, help="Optional offline directory containing pre-generated <stem>.wav/.mp3")
    parser.add_argument("--only-clips", default=None, help="Comma-separated subset of showcase clip stems to synthesize")
    parser.add_argument("--skip-existing", action="store_true", help="Skip clips that already exist on disk")
    parser.add_argument("--skip-base-clips", action="store_true", help="Reuse existing normalized base clips in output-dir")
    parser.add_argument("--dry-run", action="store_true", help="Print synthesis plan as JSON without invoking ffmpeg/edge-tts")

    args = parser.parse_args(argv)
    only_list = [s.strip() for s in args.only_clips.split(",") if s.strip()] if args.only_clips else None
    summary = build_stylized_3d_showcase(
        input_dir=Path(args.input_dir),
        output_dir=Path(args.output_dir),
        live_demo_js=Path(args.live_demo_js),
        avatar_pack=args.avatar_pack,
        avatar_prefix=args.avatar_prefix,
        zh_voice=args.zh_voice,
        en_voice=args.en_voice,
        width=args.width,
        height=args.height,
        fps=args.fps,
        base_crf=args.base_crf,
        base_maxrate=args.base_maxrate,
        showcase_crf=args.showcase_crf,
        showcase_maxrate=args.showcase_maxrate,
        tail_pad_s=args.tail_pad_s,
        audio_dir=Path(args.audio_dir) if args.audio_dir else None,
        only_clips=only_list,
        skip_existing=args.skip_existing,
        skip_base_clips=args.skip_base_clips,
        dry_run=args.dry_run,
    )
    if args.dry_run:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        mb = summary["total_showcase_bytes"] / (1024 * 1024)
        print(
            f"[build_stylized_3d_showcase] Built {summary['output_dir']} "
            f"(9 base + {len(summary['showcase_clips'])} showcase clips, {summary['fps']}fps, {mb:.2f} MiB)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
