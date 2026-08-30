"""Small, dependency-free audio helpers shared by recording, STT and TTS.

Everything works on ``float32`` mono numpy arrays in the range ``[-1, 1]``.  WAV files
are read and written with the standard library ``wave`` module (16-bit PCM), so no
scipy/soundfile is required.
"""
from __future__ import annotations

import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import numpy as np


def rms(frame: np.ndarray) -> float:
    """Root-mean-square energy of a frame (0.0 for an empty frame)."""
    if frame is None or frame.size == 0:
        return 0.0
    data = np.asarray(frame, dtype=np.float32)
    return float(np.sqrt(np.mean(np.square(data))))


def to_float32_mono(samples: np.ndarray) -> np.ndarray:
    """Coerce any numpy audio array (int16/float, 1-D or ``(n, channels)``) to float32 mono."""
    data = np.asarray(samples)
    if data.dtype.kind in "iu":
        scale = float(np.iinfo(data.dtype).max)
        data = data.astype(np.float32) / scale
    else:
        data = data.astype(np.float32, copy=False)
    if data.ndim == 2:
        data = data.mean(axis=1) if data.shape[1] > 1 else data[:, 0]
    return np.ascontiguousarray(data.reshape(-1))


@dataclass
class AudioClip:
    """A mono float32 audio buffer with its sample rate."""

    samples: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    sample_rate: int = 16000

    def __post_init__(self) -> None:
        self.samples = to_float32_mono(self.samples)
        self.sample_rate = int(self.sample_rate)

    # ------------------------------------------------------------------ properties
    @property
    def duration_s(self) -> float:
        """Length in seconds."""
        return float(self.samples.shape[0]) / self.sample_rate if self.sample_rate else 0.0

    @property
    def rms(self) -> float:
        """Overall RMS level of the clip."""
        return rms(self.samples)

    def __len__(self) -> int:
        return int(self.samples.shape[0])

    # ------------------------------------------------------------------ conversion
    def to_int16(self) -> np.ndarray:
        """Return the clip as 16-bit PCM (clipped to the valid range)."""
        clipped = np.clip(self.samples, -1.0, 1.0)
        return (clipped * 32767.0).astype(np.int16)

    def slice(self, start_s: float, end_s: float) -> "AudioClip":
        """Return a sub-clip between two timestamps (seconds)."""
        a = max(0, int(start_s * self.sample_rate))
        b = min(len(self.samples), int(end_s * self.sample_rate))
        return AudioClip(self.samples[a:b].copy(), self.sample_rate)

    # ------------------------------------------------------------------ files
    def save_wav(self, path: str | Path) -> Path:
        """Write a 16-bit mono PCM WAV file using the stdlib ``wave`` module."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(self.to_int16().tobytes())
        return path

    @classmethod
    def load_wav(cls, path: str | Path) -> "AudioClip":
        """Read a PCM WAV file (8/16/32-bit, any channel count) as a mono float32 clip."""
        with wave.open(str(path), "rb") as wf:
            channels = wf.getnchannels()
            width = wf.getsampwidth()
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        if width == 2:
            data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        elif width == 4:
            data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
        elif width == 1:
            data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        else:
            raise ValueError(f"unsupported WAV sample width: {width} bytes")
        if channels > 1:
            data = data.reshape(-1, channels).mean(axis=1)
        return cls(data, sr)

    @classmethod
    def silence(cls, seconds: float, sr: int = 16000) -> "AudioClip":
        """A clip of digital silence."""
        return cls(np.zeros(max(0, int(seconds * sr)), dtype=np.float32), sr)

    @classmethod
    def tone(cls, seconds: float, freq_hz: float = 440.0, sr: int = 16000, amplitude: float = 0.3) -> "AudioClip":
        """A sine tone, useful for tests and audible cues."""
        t = np.arange(int(seconds * sr), dtype=np.float32) / sr
        return cls((amplitude * np.sin(2 * np.pi * freq_hz * t)).astype(np.float32), sr)


def resample(clip: AudioClip, target_sr: int) -> AudioClip:
    """Linear-interpolation resampling (good enough for speech; no scipy needed)."""
    target_sr = int(target_sr)
    if target_sr == clip.sample_rate or len(clip) == 0:
        return AudioClip(clip.samples.copy(), target_sr)
    n_out = max(1, int(round(len(clip) * target_sr / clip.sample_rate)))
    x_old = np.linspace(0.0, 1.0, num=len(clip), endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    return AudioClip(np.interp(x_new, x_old, clip.samples).astype(np.float32), target_sr)


def stretch(clip: AudioClip, speed: float) -> AudioClip:
    """Change playback speed by ``speed`` (>1 faster) via resampling, keeping the sample rate."""
    if speed <= 0 or abs(speed - 1.0) < 1e-3 or len(clip) == 0:
        return clip
    n_out = max(1, int(len(clip) / speed))
    x_old = np.linspace(0.0, 1.0, num=len(clip), endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    return AudioClip(np.interp(x_new, x_old, clip.samples).astype(np.float32), clip.sample_rate)


def concat(clips: Iterable[AudioClip]) -> AudioClip:
    """Join clips end to end, resampling each to the first clip's sample rate."""
    items = list(clips)
    if not items:
        return AudioClip(np.zeros(0, dtype=np.float32), 16000)
    sr = items[0].sample_rate
    parts = [resample(c, sr).samples if c.sample_rate != sr else c.samples for c in items]
    return AudioClip(np.concatenate(parts), sr)
