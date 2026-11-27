"""Wav2Lip 256 & 384 inference model exports (SyncNet excluded)."""

from .wav2lip_v2 import Wav2Lip, Wav2Lip_disc_qual

__all__ = ["Wav2Lip", "Wav2Lip_disc_qual"]
