"""Voice activity detection: energy-based (default) and WebRTC (optional)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

import numpy as np

from nova.app.config import VADConfig
from nova.audio.audio_utils import rms
from nova.logging.logger import get_logger

log = get_logger(__name__)


class VoiceActivityDetector(ABC):
    """Classifies a single frame as speech or not."""

    @abstractmethod
    def is_speech(self, frame: np.ndarray) -> bool:
        """Return True when the frame contains speech."""

    def reset(self) -> None:
        """Forget adaptive state between recordings (no-op by default)."""


class EnergyVAD(VoiceActivityDetector):
    """RMS threshold detector with a slowly adapting noise floor.

    A frame is speech when its RMS exceeds both the configured ``threshold`` (same
    semantics as the legacy script) and ``noise_floor * margin``; the floor tracks the
    quietest recent frames so a noisy room does not trigger constantly.
    """

    def __init__(self, threshold: float = 0.01, margin: float = 2.5, adapt_rate: float = 0.05) -> None:
        self.threshold = float(threshold)
        self.margin = float(margin)
        self.adapt_rate = float(adapt_rate)
        self.noise_floor = 0.0
        self.last_rms = 0.0

    def reset(self) -> None:
        self.noise_floor = 0.0

    def is_speech(self, frame: np.ndarray) -> bool:
        level = rms(frame)
        self.last_rms = level
        speech = level > self.threshold and level > self.noise_floor * self.margin
        if not speech:
            # Only quiet frames move the floor, and never above the fixed threshold.
            target = min(level, self.threshold)
            self.noise_floor += self.adapt_rate * (target - self.noise_floor)
        return speech


class WebRtcVAD(VoiceActivityDetector):
    """Wrapper around the ``webrtcvad`` package (requires int16 10/20/30 ms frames)."""

    def __init__(self, sample_rate: int = 16000, aggressiveness: int = 2) -> None:
        try:
            import webrtcvad  # lazy: optional dependency
        except ImportError as e:
            raise RuntimeError("webrtcvad is not installed (pip install webrtcvad)") from e
        if sample_rate not in (8000, 16000, 32000, 48000):
            raise ValueError("webrtcvad supports 8/16/32/48 kHz only")
        self.sample_rate = sample_rate
        self._vad: Any = webrtcvad.Vad(int(aggressiveness))

    def is_speech(self, frame: np.ndarray) -> bool:
        data = np.asarray(frame)
        if data.dtype != np.int16:
            data = (np.clip(data.astype(np.float32), -1.0, 1.0) * 32767).astype(np.int16)
        valid = {int(self.sample_rate * ms / 1000) for ms in (10, 20, 30)}
        if data.shape[0] not in valid:
            # Trim to the largest valid size (30 ms) or pad short frames.
            n30 = int(self.sample_rate * 30 / 1000)
            data = data[:n30] if data.shape[0] > n30 else np.pad(data, (0, n30 - data.shape[0]))
        return bool(self._vad.is_speech(data.tobytes(), self.sample_rate))


def create_vad(vad_config: VADConfig, sample_rate: int = 16000) -> VoiceActivityDetector:
    """Build the configured detector, falling back to :class:`EnergyVAD` if webrtcvad is missing."""
    if vad_config.engine == "webrtc":
        try:
            return WebRtcVAD(sample_rate=sample_rate)
        except (RuntimeError, ValueError) as e:
            log.warning("WebRTC VAD unavailable (%s); using energy VAD", e)
    return EnergyVAD(threshold=vad_config.threshold)
