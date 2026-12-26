"""Pure-logic boundary tests for backends/livetalking (PCM v1 state machine, choreography, worker auth)."""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import runtime

REPO_ROOT = Path(runtime.__file__).resolve().parent.parent
LIVETALKING_DIR = str(REPO_ROOT / "backends" / "livetalking")
if LIVETALKING_DIR not in sys.path:
    sys.path.insert(0, LIVETALKING_DIR)

from avatars.auto_choreography import AutoAvatarChoreographer  # noqa: E402
from server.bake_routes import check_worker_auth, is_loopback_host  # noqa: E402
from server.pcm_stream import (  # noqa: E402
    FRAME_SAMPLES,
    WINDOW_SAMPLES,
    PcmStream,
    supports_pcm,
)


class _DummyAvatar:
    def __init__(self, *, cancel_supported: bool = True) -> None:
        self.frames: list[tuple[Any, dict[str, Any]]] = []
        self.flushes = 0
        self.choreography_starts = 0
        if cancel_supported:
            self.flush_talk = self._flush_talk

    def _flush_talk(self) -> None:
        self.flushes += 1

    def begin_auto_choreography(self) -> None:
        self.choreography_starts += 1

    def put_audio_frame(self, samples, meta) -> None:
        self.frames.append((samples, meta))


def _pack_pcm_frame(seq: int, sample_count: int = FRAME_SAMPLES) -> bytes:
    return struct.pack(">I", seq) + (b"\x01\x00" * sample_count)


def test_supports_pcm_strict_bool_rejection_and_env_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PCM_ALLOWED_MODELS", raising=False)
    monkeypatch.delenv("PCM_ALLOWED_AVATAR_PREFIXES", raising=False)

    assert supports_pcm(1, "demo_idle", "musetalk") is True
    # bool is a subclass of int in Python; supports_pcm must strictly reject True
    assert supports_pcm(True, "demo_idle", "musetalk") is False
    assert supports_pcm(2, "demo_idle", "musetalk") is False
    assert supports_pcm(1, "../escape", "musetalk") is False
    assert supports_pcm(1, "a" * 101, "musetalk") is False

    monkeypatch.setenv("PCM_ALLOWED_MODELS", "musetalk")
    assert supports_pcm(1, "demo_idle", "musetalk") is True
    assert supports_pcm(1, "demo_idle", "wav2lip") is False

    monkeypatch.setenv("PCM_ALLOWED_AVATAR_PREFIXES", "boss_mt_,demo_")
    assert supports_pcm(1, "boss_mt_idle", "musetalk") is True
    assert supports_pcm(1, "other_idle", "musetalk") is False


def test_pcm_stream_state_machine_overlap_supersede_and_backpressure() -> None:
    avatar = _DummyAvatar()
    stream = PcmStream(avatar)

    # 1. Valid begin + frame + consume + end
    stream.control(json.dumps({"type": "pcm.begin", "turn_id": "t1", "stream_id": 1}))
    assert avatar.choreography_starts == 1
    stream.frame(_pack_pcm_frame(0, FRAME_SAMPLES))
    assert stream.active is not None and stream.active.submitted == FRAME_SAMPLES

    # 2. Overlapping begin while non-final is rejected WITHOUT dropping active lease
    with pytest.raises(ValueError, match="already active"):
        stream.control(json.dumps({"type": "pcm.begin", "turn_id": "t2", "stream_id": 2}))
    assert stream.active is not None and stream.active.turn_id == "t1"

    # 3. Expired stream_id rejected
    with pytest.raises(ValueError, match="expired"):
        stream.control(json.dumps({"type": "pcm.begin", "turn_id": "t2", "stream_id": 1}))

    # 4. Bad frame sizes, out-of-sequence, and partial frame followed by another frame rejected
    with pytest.raises(ValueError, match="size"):
        stream.frame(b"\x00\x00\x00\x01\x00")  # odd byte length (5)
    with pytest.raises(ValueError, match="size"):
        stream.frame(struct.pack(">I", 1) + b"\x00" * (FRAME_SAMPLES * 2 + 2))
    with pytest.raises(ValueError, match="out of sequence"):
        stream.frame(_pack_pcm_frame(5, FRAME_SAMPLES))

    # Consume seq 0, send partial seq 1, then seq 2 must be rejected
    stream.consume((1, 0, FRAME_SAMPLES))
    assert stream.active.consumed == FRAME_SAMPLES
    stream.frame(_pack_pcm_frame(1, 100))
    assert stream.active.partial is True
    with pytest.raises(ValueError, match="size or state"):
        stream.frame(_pack_pcm_frame(2, 100))

    # 5. Finalize t1 without fully draining, then supersede with t2 -> queues pcm.drained + flush_talk
    stream.control(json.dumps({"type": "pcm.end", "turn_id": "t1", "stream_id": 1, "total_samples": FRAME_SAMPLES + 100}))
    assert stream.active.final is True
    stream.control(json.dumps({"type": "pcm.begin", "turn_id": "t2", "stream_id": 2}))
    assert avatar.flushes == 1
    assert len(stream.reports) == 1
    assert stream.reports[0]["type"] == "pcm.drained"
    assert stream.reports[0]["turn_id"] == "t1"
    assert stream.active is not None and stream.active.turn_id == "t2"

    # 6. Sliding backpressure window (WINDOW_SAMPLES = 32,000 = 100 frames) enforced strictly
    max_frames = WINDOW_SAMPLES // FRAME_SAMPLES
    for seq in range(max_frames):
        stream.frame(_pack_pcm_frame(seq, FRAME_SAMPLES))
    with pytest.raises(ValueError, match="playback window"):
        stream.frame(_pack_pcm_frame(max_frames, FRAME_SAMPLES))

    # 7. Out-of-order consume stops stream fail-closed
    stream.consume((2, 99, FRAME_SAMPLES))
    assert stream.closed is True


def test_auto_avatar_choreographer_full_transitions() -> None:
    # Empty choreographer is immediately finished
    empty = AutoAvatarChoreographer(["", "   "])
    assert empty.has_sequence is False
    assert empty.is_finished is True
    assert empty.on_speech_started() is None

    # Deduplication preserves first-seen order
    ch = AutoAvatarChoreographer([" a ", "b", "a", "c"])
    assert ch.avatar_ids == ("a", "b", "c")
    assert ch.on_speech_started() == "a"
    assert ch.on_speech_frames(5, 10) == "a"
    # Jumping 20 frames advances across 'b' -> 'c'
    assert ch.on_speech_frames(20, 10) == "c"
    # Silence pauses active_id without resetting step_index
    ch.on_silence()
    assert ch.active_id is None
    assert ch.is_finished is False
    assert ch.on_speech_started() == "c"
    # Exhaust sequence -> finished
    assert ch.on_speech_frames(10, 10) is None
    assert ch.is_finished is True

    # begin_turn resets; cancel marks finished
    ch.begin_turn()
    assert ch.is_finished is False
    assert ch.on_speech_started() == "a"
    ch.cancel()
    assert ch.is_finished is True
    assert ch.active_id is None


def test_worker_auth_non_loopback_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    def _req(listenhost: str, header_token: str = ""):
        headers = {"X-Worker-Token": header_token} if header_token else {}
        return SimpleNamespace(
            app={"opt": SimpleNamespace(listenhost=listenhost)},
            headers=headers,
        )

    assert is_loopback_host("127.0.0.1") is True
    assert is_loopback_host("0.0.0.0") is False

    # Non-loopback without WORKER_TOKEN configured -> HTTP 403 WORKER_TOKEN_REQUIRED
    monkeypatch.delenv("WORKER_TOKEN", raising=False)
    monkeypatch.delenv("TALKALIVE_WORKER_TOKEN", raising=False)
    resp = check_worker_auth(_req("0.0.0.0"))
    assert resp is not None and resp.status == 403
    assert json.loads(resp.text)["error_code"] == "WORKER_TOKEN_REQUIRED"

    # Loopback without token -> allowed (None)
    assert check_worker_auth(_req("127.0.0.1")) is None

    # With WORKER_TOKEN set -> missing/wrong rejected on BOTH loopback and 0.0.0.0; exact passes
    monkeypatch.setenv("WORKER_TOKEN", "worker-secret-42")
    assert check_worker_auth(_req("0.0.0.0")).status == 403  # type: ignore[union-attr]
    assert check_worker_auth(_req("0.0.0.0", "wrong")).status == 403  # type: ignore[union-attr]
    assert check_worker_auth(_req("127.0.0.1", "wrong")).status == 403  # type: ignore[union-attr]
    assert check_worker_auth(_req("0.0.0.0", "worker-secret-42")) is None
    assert check_worker_auth(_req("127.0.0.1", "worker-secret-42")) is None


@pytest.mark.xfail(
    strict=True,
    reason="BUG-P2: backends/livetalking/server/pcm_stream.py:169 checks 'not total' instead of 'total <= 0', accepting negative total_samples",
)
def test_xfail_pcm_end_rejects_negative_total_samples() -> None:
    stream = PcmStream(_DummyAvatar())
    stream.control(json.dumps({"type": "pcm.begin", "turn_id": "t1", "stream_id": 1}))
    stream.frame(_pack_pcm_frame(0, FRAME_SAMPLES))
    with pytest.raises(ValueError, match="invalid PCM end"):
        stream.control(json.dumps({"type": "pcm.end", "turn_id": "t1", "stream_id": 1, "total_samples": -5}))
