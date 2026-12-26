"""Local CPU Kokoro-82M TTS provider backed by optional sherpa-onnx (0 VRAM, offline)."""

from __future__ import annotations

import array
import asyncio
import os
import re
import sys
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from runtime.contracts import AudioChunk, PCMFormat
from runtime.providers.base import ConfigField, ProbeResult, coerce_float, coerce_int
from runtime.providers.tts.base import BaseTTSProvider
from runtime.providers.tts.clone_common import _resample_linear, pcm16le_to_mp3

DEFAULT_KOKORO_MODEL_DIR = "weights/kokoro-onnx/kokoro-int8-multi-lang-v1_1"
_SPEAKER_META_RE = re.compile(rb"speaker_names\x12[\x80-\xff]*[\x01-\x7f]([a-zA-Z0-9_,]+)")


def _default_model_dir() -> str:
    env_dir = os.environ.get("KOKORO_MODEL_DIR", "").strip()
    if env_dir:
        return env_dir
    return DEFAULT_KOKORO_MODEL_DIR


def _resolve_model_dir(model_dir: str) -> Path:
    from runtime.config import repo_root

    raw = Path(model_dir or _default_model_dir()).expanduser()
    if raw.is_absolute():
        return raw
    return (repo_root() / raw).resolve()


def _detect_model_file(directory: Path) -> Path | None:
    for name in ("model.int8.onnx", "model.onnx"):
        cand = directory / name
        if cand.is_file():
            return cand
    return None


def _load_speaker_names(model_path: Path) -> list[str]:
    """Extract ordered speaker_names list from sherpa-onnx Kokoro ONNX metadata."""
    try:
        file_size = model_path.stat().st_size
        tail_size = min(file_size, 65536)
        with model_path.open("rb") as fh:
            if file_size > tail_size:
                fh.seek(file_size - tail_size)
            tail = fh.read()
        idx = tail.find(b"speaker_names")
        if idx == -1:
            return []
        chunk = tail[idx : idx + 2048]
        match = _SPEAKER_META_RE.search(chunk)
        if match:
            return [s.strip() for s in match.group(1).decode("ascii", errors="ignore").split(",") if s.strip()]
    except OSError:
        return []
    return []


def _float_samples_to_pcm16le(samples: list[float] | Any, src_rate: int, dst_rate: int) -> bytes:
    """Convert normalized float32 samples in [-1, 1] to mono PCM16LE at dst_rate."""
    pcm = array.array("h")
    for s in samples:
        v = float(s)
        if v > 1.0:
            v = 1.0
        elif v < -1.0:
            v = -1.0
        pcm.append(int(round(v * 32767.0)))
    if src_rate > 0 and src_rate != dst_rate:
        pcm = _resample_linear(pcm, src_rate, dst_rate)
    if sys.byteorder != "little":
        pcm.byteswap()
    return pcm.tobytes()


class KokoroLocalTTSProvider(BaseTTSProvider):
    """In-process CPU-only Kokoro-82M TTS via optional sherpa-onnx (Apache-2.0, extra: talkalive[kokoro])."""

    provider_id = "kokoro_local"
    display_name = "Kokoro-82M (本地 CPU · 免显存)"
    display_name_en = "Kokoro-82M (Local CPU · 0 VRAM)"
    protocol = "sherpa-onnx-kokoro"
    mode = "local"
    badge = "轻量离线"
    badge_en = "Light Offline"
    description = "基于可选依赖 sherpa-onnx（pip install -e '.[kokoro]'）纯 CPU 本地合成中英文，约 140 MB 权重、零显存、零联网。"
    description_en = "In-process CPU Chinese/English TTS via optional sherpa-onnx (pip install -e '.[kokoro]', ~140 MB weights, 0 VRAM, offline)."
    config_schema = (
        ConfigField(
            key="model_dir",
            label="模型目录",
            label_en="Model Directory",
            field_type="text",
            default=DEFAULT_KOKORO_MODEL_DIR,
            placeholder=DEFAULT_KOKORO_MODEL_DIR,
        ),
        ConfigField(
            key="voice",
            label="默认音色",
            label_en="Default Voice",
            field_type="select",
            default="zf_001",
            options=(
                {"value": "zf_001", "label": "zf_001（中文女声·默认）"},
                {"value": "zf_002", "label": "zf_002（中文女声·柔和）"},
                {"value": "zf_003", "label": "zf_003（中文女声·清晰）"},
                {"value": "zm_009", "label": "zm_009（中文男声·稳重）"},
                {"value": "zm_010", "label": "zm_010（中文男声·自然）"},
                {"value": "af_maple", "label": "af_maple (EN Female)"},
                {"value": "af_sol", "label": "af_sol (EN Female)"},
                {"value": "bf_vale", "label": "bf_vale (EN UK Female)"},
            ),
        ),
        ConfigField(
            key="speed",
            label="语速倍率",
            label_en="Speed",
            field_type="text",
            default="1.0",
            placeholder="0.8 - 1.3",
        ),
        ConfigField(
            key="num_threads",
            label="CPU 线程数",
            label_en="CPU Threads",
            field_type="integer",
            default=4,
            min_value=1,
            max_value=16,
        ),
    )

    def __init__(
        self,
        *,
        model_dir: str = "",
        default_voice: str = "zf_001",
        speed: float = 1.0,
        num_threads: int = 4,
    ) -> None:
        self.model_dir = model_dir or _default_model_dir()
        self.default_voice = str(default_voice or "zf_001").strip()
        try:
            self.speed = max(0.5, min(2.0, float(speed)))
        except (TypeError, ValueError):
            self.speed = 1.0
        self.num_threads = max(1, min(16, int(num_threads or 4)))
        self.format = PCMFormat(sample_rate=16000, channels=1, sample_width=2)
        self._lock = threading.Lock()
        self._tts: Any = None
        self._speaker_names: list[str] = []

    @classmethod
    def from_params(
        cls,
        params: dict[str, Any] | None,
        *,
        api_key: str = "",
        api_key_env: str = "",
        config: Any = None,
    ) -> KokoroLocalTTSProvider:
        p = params or {}
        return cls(
            model_dir=str(p.get("model_dir") or ""),
            default_voice=str(p.get("voice") or "zf_001"),
            speed=coerce_float(p.get("speed"), 1.0),
            num_threads=coerce_int(p.get("num_threads"), 4),
        )

    def _ensure_loaded(self) -> tuple[Any, list[str]]:
        if self._tts is not None:
            return self._tts, self._speaker_names
        with self._lock:
            if self._tts is not None:
                return self._tts, self._speaker_names
            directory = _resolve_model_dir(self.model_dir)
            model_path = _detect_model_file(directory)
            voices_path = directory / "voices.bin"
            tokens_path = directory / "tokens.txt"
            if model_path is None or not voices_path.is_file() or not tokens_path.is_file():
                raise FileNotFoundError(
                    f"Kokoro ONNX model files missing in {directory}. "
                    "Download and extract kokoro-int8-multi-lang-v1_1.tar.bz2 from "
                    "https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models "
                    "(or run: python scripts/download_weights.py --engine kokoro-local --check)."
                )
            try:
                import sherpa_onnx
            except ModuleNotFoundError as exc:
                raise ModuleNotFoundError(
                    "sherpa-onnx is required for kokoro_local TTS. "
                    "Install the optional extra with: pip install -e '.[kokoro]' (or pip install sherpa-onnx)."
                ) from exc

            lexicons = [
                str(directory / name)
                for name in ("lexicon-us-en.txt", "lexicon-gb-en.txt", "lexicon-zh.txt")
                if (directory / name).is_file()
            ]
            rule_fsts = [
                str(directory / name)
                for name in ("phone-zh.fst", "date-zh.fst", "number-zh.fst")
                if (directory / name).is_file()
            ]
            data_dir = str(directory / "espeak-ng-data") if (directory / "espeak-ng-data").is_dir() else ""
            dict_dir = str(directory / "dict") if (directory / "dict").is_dir() else ""

            cfg = sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(
                    kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                        model=str(model_path),
                        voices=str(voices_path),
                        tokens=str(tokens_path),
                        data_dir=data_dir,
                        dict_dir=dict_dir,
                        lexicon=",".join(lexicons),
                    ),
                    num_threads=self.num_threads,
                    provider="cpu",
                ),
                rule_fsts=",".join(rule_fsts),
                max_num_sentences=1,
            )
            self._tts = sherpa_onnx.OfflineTts(cfg)
            self._speaker_names = _load_speaker_names(model_path)
            return self._tts, self._speaker_names

    def _resolve_speaker_id(self, voice: str, text: str, speaker_names: list[str], num_speakers: int) -> int:
        target = str(voice or self.default_voice or "zf_001").strip()
        if target.isdigit():
            return max(0, min(num_speakers - 1, int(target)))

        if speaker_names and target in speaker_names:
            idx = speaker_names.index(target)
        else:
            idx = speaker_names.index("zf_001") if "zf_001" in speaker_names else min(3, max(0, num_speakers - 1))

        # Auto-pick Chinese or English voice if the requested voice doesn't match text script.
        has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in text)
        has_latin = any("a" <= ch.lower() <= "z" for ch in text)
        if speaker_names and not has_cjk and has_latin and target.startswith(("zf_", "zm_")):
            if "af_maple" in speaker_names:
                return speaker_names.index("af_maple")
        if speaker_names and has_cjk and target.startswith(("af_", "am_", "bf_", "bm_")):
            if "zf_001" in speaker_names:
                return speaker_names.index("zf_001")
        return max(0, min(num_speakers - 1, idx))

    def _synthesize_pcm_sync(self, text: str, voice: str, speed: float | None = None) -> bytes:
        tts, speaker_names = self._ensure_loaded()
        sid = self._resolve_speaker_id(voice, text, speaker_names, tts.num_speakers)
        spd = self.speed if speed is None else max(0.5, min(2.0, float(speed)))
        with self._lock:
            audio = tts.generate(text, sid=sid, speed=spd)
        if not audio or not audio.samples:
            return b""
        return _float_samples_to_pcm16le(audio.samples, int(audio.sample_rate or 24000), self.format.sample_rate)

    async def probe(self) -> ProbeResult:
        started = time.monotonic()
        directory = _resolve_model_dir(self.model_dir)
        model_path = _detect_model_file(directory)
        if model_path is None or not (directory / "voices.bin").is_file():
            return ProbeResult(
                ok=False,
                message=f"模型未就绪：{directory}（请下载 kokoro-int8-multi-lang-v1_1）",
                latency_ms=(time.monotonic() - started) * 1000.0,
            )
        try:
            tts, names = await asyncio.to_thread(self._ensure_loaded)
            return ProbeResult(
                ok=True,
                message=f"本地 CPU 就绪（{tts.num_speakers} 音色，{len(names) or tts.num_speakers} 映射）",
                latency_ms=(time.monotonic() - started) * 1000.0,
            )
        except Exception as exc:
            return ProbeResult(
                ok=False,
                message=f"加载失败：{exc}",
                latency_ms=(time.monotonic() - started) * 1000.0,
            )

    async def synthesize_mp3(self, text: str, voice: str | None = None, *, rate: str | None = None) -> bytes:
        clean = str(text or "").strip()
        if not clean:
            return b""
        speed = self.speed
        if rate:
            raw = str(rate).strip()
            if raw.endswith("%"):
                try:
                    pct = float(raw[:-1])
                    speed = max(0.5, min(2.0, 1.0 + pct / 100.0))
                except ValueError:
                    pass
            else:
                try:
                    speed = max(0.5, min(2.0, float(raw)))
                except ValueError:
                    pass
        pcm_bytes = await asyncio.to_thread(self._synthesize_pcm_sync, clean, voice or self.default_voice, speed)
        if not pcm_bytes:
            return b""
        return await pcm16le_to_mp3(pcm_bytes, fmt=self.format, provider=self.provider_id)

    async def synthesize(self, text: str, voice: str = "") -> AsyncIterator[AudioChunk]:
        clean = str(text or "").strip()
        if not clean:
            return
        pcm_bytes = await asyncio.to_thread(self._synthesize_pcm_sync, clean, voice or self.default_voice, None)
        if not pcm_bytes:
            return
        frame_bytes = self.format.frame_bytes(20)
        aligned_len = (len(pcm_bytes) // self.format.frame_size) * self.format.frame_size
        pcm_bytes = pcm_bytes[:aligned_len]
        seq = 0
        for offset in range(0, len(pcm_bytes), frame_bytes):
            chunk_data = pcm_bytes[offset : offset + frame_bytes]
            yield AudioChunk(
                data=chunk_data,
                format=self.format,
                seq=seq,
                final=offset + frame_bytes >= len(pcm_bytes),
            )
            seq += 1
