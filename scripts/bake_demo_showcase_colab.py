#!/usr/bin/env python3
"""Reusable Colab GPU pipeline: edge-tts + MuseTalk 1.5 HD lip-sync baking.

Synthesizes natural spoken audio with free `edge-tts` (e.g. `zh-CN-XiaoxiaoNeural`
for female anchors, `zh-CN-YunxiNeural` for male/3D anchors), drives MuseTalk 1.5
in a Colab GPU runtime (or local CUDA host) against 1080x1920 / 720x1280 silent
action base clips, and packages web-friendly `+faststart` H.264 `yuv420p` `bt709`
AAC 48 kHz MP4 deliverables at 2.0-3.2 Mbps (never downscaled to 360p).

Zero private dependencies and zero hardcoded secrets. Designed to be executed
either:
  1. Locally in `--prepare-only` mode to synthesize `edge-tts` audio and emit a
     self-contained manifest JSON + remote runner script for `agy-colab` MCP.
  2. Directly inside a Colab GPU runtime with `--mode bake` once MuseTalk 1.5
     weights are installed.

Example:
  python3 scripts/bake_demo_showcase_colab.py \\
    --base-dir ./deliverables_1080p \\
    --lines ./lines.json \\
    --voice zh-CN-XiaoxiaoNeural \\
    --out-dir ./baked_1080p \\
    --mode prepare
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_VOICE_BY_STYLE = {
    "female": "zh-CN-XiaoxiaoNeural",
    "male": "zh-CN-YunxiNeural",
    "3d": "zh-CN-YunxiNeural",
}

DEFAULT_WIDTH = 1080
DEFAULT_HEIGHT = 1920
DEFAULT_CRF = 21
DEFAULT_MAXRATE = "3200k"
DEFAULT_BUFSIZE = "6400k"
DEFAULT_AUDIO_BITRATE = "128k"
DEFAULT_AUDIO_RATE = 48000


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_media(path: Path) -> dict[str, Any]:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(path),
        ],
        text=True,
    )
    return json.loads(out)


def load_lines(lines_path: Path, default_voice: str) -> list[dict[str, Any]]:
    """Load spoken line specs from JSON (`[{state, base_clip, text, voice?, rate?, out_name?}]`)."""
    raw = json.loads(lines_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        items = raw.get("lines", [])
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError(f"Unsupported lines manifest format in {lines_path}")
    if not items:
        raise ValueError(f"No lines found in {lines_path}")

    normalized: list[dict[str, Any]] = []
    for idx, entry in enumerate(items):
        if not isinstance(entry, dict):
            raise ValueError(f"lines[{idx}] must be an object")
        state = str(entry.get("state", "")).strip()
        text = str(entry.get("text", "")).strip()
        if not state or not text:
            raise ValueError(f"lines[{idx}] requires non-empty 'state' and 'text'")
        normalized.append(
            {
                "state": state,
                "text": text,
                "voice": str(entry.get("voice") or default_voice).strip(),
                "rate": str(entry.get("rate") or "+4%").strip(),
                "base_clip": str(entry.get("base_clip") or "").strip(),
                "out_name": str(entry.get("out_name") or f"{state}_voiced_1080p.mp4").strip(),
            }
        )
    return normalized


def find_base_clip(base_dir: Path, state: str, explicit_name: str = "") -> Path:
    if explicit_name:
        p = base_dir / explicit_name
        if p.is_file():
            return p
        raise FileNotFoundError(f"Explicit base_clip not found: {p}")

    candidates = [
        p
        for p in sorted(base_dir.glob("*.mp4"))
        if state in p.stem and "splice" not in p.stem.lower() and "probe" not in p.stem.lower()
    ]
    # Prefer exact state suffix match (e.g. 01_welcome_1080p.mp4 before 01_welcome_alt.mp4)
    for p in candidates:
        stem = p.stem.removesuffix("_1080p").removesuffix("_720p")
        if stem == state or stem.endswith(f"_{state}"):
            return p
    if candidates:
        return candidates[0]
    raise FileNotFoundError(f"No base MP4 found for state {state!r} in {base_dir}")


async def _synthesize_one_tts(text: str, voice: str, rate: str, mp3_path: Path) -> None:
    import edge_tts  # type: ignore[import-not-found]

    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await communicate.save(str(mp3_path))


def synthesize_tts_batch(
    lines: list[dict[str, Any]],
    audio_dir: Path,
    *,
    sample_rate: int = DEFAULT_AUDIO_RATE,
) -> list[dict[str, Any]]:
    audio_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    for item in lines:
        state = item["state"]
        mp3_path = audio_dir / f"{state}.mp3"
        wav_path = audio_dir / f"{state}.wav"
        asyncio.run(_synthesize_one_tts(item["text"], item["voice"], item["rate"], mp3_path))
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(mp3_path),
                "-ar",
                str(sample_rate),
                "-ac",
                "1",
                str(wav_path),
            ],
            check=True,
        )
        info = probe_media(wav_path)
        dur = float(info.get("format", {}).get("duration", 0.0))
        results.append(
            {
                **item,
                "audio_mp3": mp3_path.name,
                "audio_wav": wav_path.name,
                "audio_duration_sec": round(dur, 3),
            }
        )
    return results


def build_pingpong_base_video(src_video: Path, dst_video: Path, target_duration_sec: float, fps: int = 24) -> None:
    """Extend a short seamless action clip via forward/reverse ping-pong so audio never truncates."""
    info = probe_media(src_video)
    src_dur = float(info.get("format", {}).get("duration", 0.0))
    need_dur = max(target_duration_sec + 0.15, src_dur)
    if src_dur <= 0.1 or need_dur <= src_dur + 0.05:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(src_video),
                "-an",
                "-r",
                str(fps),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "16",
                "-pix_fmt",
                "yuv420p",
                str(dst_video),
            ],
            check=True,
        )
        return

    # Stream loop forward+reverse ping-pong cleanly and trim to target length
    filter_complex = "[0:v]split[fwd][revsrc];[revsrc]reverse[rev];[fwd][rev]concat=n=2:v=1:a=0[pp]"
    pp_tmp = dst_video.with_suffix(".pp.mp4")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src_video),
            "-filter_complex",
            filter_complex,
            "-map",
            "[pp]",
            "-an",
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            str(pp_tmp),
        ],
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-stream_loop",
            "-1",
            "-i",
            str(pp_tmp),
            "-t",
            f"{need_dur:.3f}",
            "-an",
            "-c:v",
            "copy",
            str(dst_video),
        ],
        check=True,
    )
    pp_tmp.unlink(missing_ok=True)


def package_hd_web_mp4(
    video_in: Path,
    audio_in: Path | None,
    out_mp4: Path,
    *,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    crf: int = DEFAULT_CRF,
    maxrate: str = DEFAULT_MAXRATE,
    bufsize: str = DEFAULT_BUFSIZE,
    audio_bitrate: str = DEFAULT_AUDIO_BITRATE,
    audio_rate: int = DEFAULT_AUDIO_RATE,
    fps: int = 24,
) -> dict[str, Any]:
    """Transcode into web-friendly +faststart H.264 yuv420p bt709 (AAC 48 kHz when audio provided)."""
    if width < 720 or height < 720:
        raise ValueError(f"Refusing to downscale showcase video below 720p ({width}x{height})")

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    vf = (
        f"scale={width}:{height}:flags=lanczos:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,format=yuv420p"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_in),
    ]
    if audio_in is not None:
        cmd += ["-i", str(audio_in), "-map", "0:v:0", "-map", "1:a:0", "-shortest"]
    else:
        cmd += ["-map", "0:v:0", "-an"]

    cmd += [
        "-vf",
        vf,
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        str(crf),
        "-maxrate",
        maxrate,
        "-bufsize",
        bufsize,
        "-profile:v",
        "high",
        "-pix_fmt",
        "yuv420p",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
    ]
    if audio_in is not None:
        cmd += [
            "-c:a",
            "aac",
            "-b:a",
            audio_bitrate,
            "-ar",
            str(audio_rate),
            "-ac",
            "2",
        ]
    cmd += ["-movflags", "+faststart", str(out_mp4)]
    subprocess.run(cmd, check=True)

    meta = probe_media(out_mp4)
    vstream = next((s for s in meta.get("streams", []) if s.get("codec_type") == "video"), {})
    astream = next((s for s in meta.get("streams", []) if s.get("codec_type") == "audio"), None)
    return {
        "file": out_mp4.name,
        "bytes": out_mp4.stat().st_size,
        "sha256": sha256_file(out_mp4),
        "width": int(vstream.get("width", 0)),
        "height": int(vstream.get("height", 0)),
        "codec": vstream.get("codec_name"),
        "pix_fmt": vstream.get("pix_fmt"),
        "color_space": vstream.get("color_space"),
        "video_bitrate": int(vstream.get("bit_rate", 0) or 0),
        "duration_sec": round(float(meta.get("format", {}).get("duration", 0.0)), 3),
        "audio_codec": astream.get("codec_name") if astream else None,
        "audio_sample_rate": int(astream.get("sample_rate", 0)) if astream else None,
    }


def write_sha256sums(directory: Path) -> Path:
    sums_path = directory / "SHA256SUMS"
    lines = []
    for p in sorted(directory.glob("*.mp4")):
        lines.append(f"{sha256_file(p)}  {p.name}")
    sums_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return sums_path


def run_prepare(args: argparse.Namespace) -> int:
    base_dir = Path(args.base_dir).resolve()
    out_dir = Path(args.out_dir).resolve()
    lines_path = Path(args.lines).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    lines = load_lines(lines_path, args.voice)
    audio_dir = out_dir / "audio"
    enriched = synthesize_tts_batch(lines, audio_dir)

    job_items = []
    for item in enriched:
        base_clip = find_base_clip(base_dir, item["state"], item.get("base_clip", ""))
        job_items.append(
            {
                **item,
                "base_clip_path": str(base_clip),
                "base_clip_name": base_clip.name,
            }
        )

    manifest = {
        "schema_version": "bake-job/1",
        "voice": args.voice,
        "resolution": [args.width, args.height],
        "crf": args.crf,
        "maxrate": args.maxrate,
        "fps": args.fps,
        "musetalk_version": "1.5",
        "items": job_items,
    }
    manifest_path = out_dir / "bake_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[bake_colab] Prepared {len(job_items)} item(s) -> {manifest_path}")
    return 0


def run_bake_local_or_colab(args: argparse.Namespace) -> int:
    """Invoke MuseTalk 1.5 inference repo inside Colab GPU runtime and package HD MP4s."""
    musetalk_dir = Path(args.musetalk_dir).resolve()
    if not (musetalk_dir / "scripts" / "inference.py").is_file():
        raise FileNotFoundError(
            f"MuseTalk inference script not found at {musetalk_dir / 'scripts' / 'inference.py'}. "
            "Install MuseTalk 1.5 (TMElyralab/MuseTalk) and download v1.5 weights first."
        )

    manifest_path = Path(args.manifest).resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    work_dir = manifest_path.parent
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = work_dir / "_bake_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    fps = int(manifest.get("fps", args.fps))
    width, height = int(args.width), int(args.height)
    report: list[dict[str, Any]] = []

    try:
        for item in manifest["items"]:
            state = item["state"]
            base_clip = Path(item.get("base_clip_path") or (Path(args.base_dir) / item["base_clip_name"]))
            audio_wav = work_dir / "audio" / item["audio_wav"]
            audio_dur = float(item["audio_duration_sec"])
            if not base_clip.is_file() or not audio_wav.is_file():
                raise FileNotFoundError(f"Missing input for {state}: {base_clip} / {audio_wav}")

            ext_base = tmp_dir / f"{state}_base_ext.mp4"
            build_pingpong_base_video(base_clip, ext_base, audio_dur, fps=fps)

            task_yaml = tmp_dir / f"{state}_task.yaml"
            task_yaml.write_text(
                "\n".join(
                    [
                        f"task_{state}:",
                        f"  video_path: {json.dumps(str(ext_base))}",
                        f"  audio_path: {json.dumps(str(audio_wav))}",
                        f"  result_name: {json.dumps(f'{state}_raw.mp4')}",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            res_dir = tmp_dir / f"res_{state}"
            res_dir.mkdir(parents=True, exist_ok=True)
            env = os.environ.copy()
            env["PYTHONPATH"] = str(musetalk_dir)
            cmd = [
                sys.executable,
                "-m",
                "scripts.inference",
                "--inference_config",
                str(task_yaml),
                "--result_dir",
                str(res_dir),
                "--unet_model_path",
                str(musetalk_dir / "models" / "musetalkV15" / "unet.pth"),
                "--unet_config",
                str(musetalk_dir / "models" / "musetalkV15" / "musetalk.json"),
                "--version",
                "v15",
                "--fps",
                str(fps),
                "--output_vid_name",
                f"{state}_raw.mp4",
            ]
            subprocess.run(cmd, cwd=str(musetalk_dir), env=env, check=True)

            raw_candidates = list(res_dir.rglob(f"{state}_raw.mp4")) or list(res_dir.rglob("*.mp4"))
            if not raw_candidates:
                raise RuntimeError(f"MuseTalk produced no output MP4 for state={state} under {res_dir}")
            raw_mp4 = raw_candidates[0]

            out_mp4 = out_dir / item["out_name"]
            meta = package_hd_web_mp4(
                raw_mp4,
                audio_wav,
                out_mp4,
                width=width,
                height=height,
                crf=args.crf,
                maxrate=args.maxrate,
                bufsize=args.bufsize,
                fps=fps,
            )
            report.append({"state": state, "text": item["text"], "voice": item["voice"], **meta})
            print(
                f"[bake_colab] Baked {state}: {meta['width']}x{meta['height']} "
                f"{meta['video_bitrate'] / 1e6:.2f}Mbps {meta['duration_sec']}s -> {out_mp4.name}"
            )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    sums_path = write_sha256sums(out_dir)
    report_path = out_dir / "bake_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[bake_colab] Done: {len(report)} file(s), checksums -> {sums_path}")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prepare edge-tts audio and bake MuseTalk 1.5 HD showcase MP4s on Colab GPU."
    )
    parser.add_argument("--mode", choices=("prepare", "bake"), default="prepare")
    parser.add_argument("--base-dir", default="", help="Directory containing silent HD action MP4s")
    parser.add_argument("--lines", default="", help="JSON file describing state/text/voice lines")
    parser.add_argument("--manifest", default="", help="Prepared bake_manifest.json (for --mode bake)")
    parser.add_argument("--voice", default=DEFAULT_VOICE_BY_STYLE["female"])
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--musetalk-dir", default="/content/MuseTalk")
    parser.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    parser.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--crf", type=int, default=DEFAULT_CRF)
    parser.add_argument("--maxrate", default=DEFAULT_MAXRATE)
    parser.add_argument("--bufsize", default=DEFAULT_BUFSIZE)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.mode == "prepare":
        if not args.base_dir or not args.lines:
            raise SystemExit("--base-dir and --lines are required in --mode prepare")
        return run_prepare(args)
    if not args.manifest:
        raise SystemExit("--manifest is required in --mode bake")
    return run_bake_local_or_colab(args)


if __name__ == "__main__":
    raise SystemExit(main())
