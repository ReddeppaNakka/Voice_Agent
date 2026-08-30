"""Microphone sources: real (sounddevice) and mock (queued clips).

``sounddevice`` is imported lazily so the package imports without audio hardware.
"""
from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections import deque
from typing import Any, Iterator

import numpy as np

from nova.app.config import AudioConfig
from nova.audio.audio_utils import AudioClip, resample, to_float32_mono
from nova.logging.logger import get_logger

log = get_logger(__name__)


class Microphone(ABC):
    """Abstract audio input yielding fixed-size float32 mono frames."""

    sample_rate: int = 16000

    def open(self) -> None:
        """Acquire the device (no-op by default)."""

    def close(self) -> None:
        """Release the device (no-op by default)."""

    def __enter__(self) -> "Microphone":
        self.open()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    @abstractmethod
    def frames(self, chunk_ms: int) -> Iterator[np.ndarray]:
        """Yield successive frames of ``chunk_ms`` milliseconds until closed."""


class SoundDeviceMicrophone(Microphone):
    """Real microphone via ``sounddevice.InputStream``."""

    def __init__(self, sample_rate: int = 16000, input_device: int | str | None = None) -> None:
        self.sample_rate = int(sample_rate)
        self.input_device = input_device
        self._stream: Any = None
        self._lock = threading.Lock()

    def open(self) -> None:
        if self._stream is not None:
            return
        try:
            import sounddevice as sd  # lazy: optional dependency
        except ImportError as e:  # pragma: no cover - depends on environment
            raise RuntimeError("sounddevice is not installed (pip install sounddevice)") from e
        self._stream = sd.InputStream(
            samplerate=self.sample_rate, channels=1, dtype="float32", device=self.input_device
        )
        self._stream.start()
        log.debug("microphone opened (device=%s, sr=%d)", self.input_device, self.sample_rate)

    def close(self) -> None:
        with self._lock:
            stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as e:  # noqa: BLE001
                log.debug("microphone close failed: %s", e)

    def frames(self, chunk_ms: int) -> Iterator[np.ndarray]:
        if self._stream is None:
            self.open()
        n = max(1, int(self.sample_rate * chunk_ms / 1000))
        while self._stream is not None:
            stream = self._stream
            try:
                data, _overflow = stream.read(n)
            except Exception as e:  # noqa: BLE001 - stream closed under us
                log.debug("microphone read ended: %s", e)
                return
            yield to_float32_mono(data)


class MockMicrophone(Microphone):
    """Feeds frames from queued clips, then digital silence (for tests).

    ``max_silence_frames`` bounds how many trailing silent frames are produced so a
    consumer that never sees speech still terminates; ``None`` means unbounded.
    """

    def __init__(
        self,
        clips: list[AudioClip] | None = None,
        sample_rate: int = 16000,
        max_silence_frames: int | None = 2000,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self._queue: deque[AudioClip] = deque(clips or [])
        self.max_silence_frames = max_silence_frames
        self.opened = False
        self.closed = False

    def push(self, clip: AudioClip) -> None:
        """Queue another clip to be delivered after the current ones."""
        self._queue.append(clip)

    def open(self) -> None:
        self.opened = True
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def frames(self, chunk_ms: int) -> Iterator[np.ndarray]:
        n = max(1, int(self.sample_rate * chunk_ms / 1000))
        buffer = np.zeros(0, dtype=np.float32)
        while self._queue and not self.closed:
            clip = self._queue.popleft()
            clip = resample(clip, self.sample_rate) if clip.sample_rate != self.sample_rate else clip
            buffer = np.concatenate([buffer, clip.samples])
            while buffer.shape[0] >= n and not self.closed:
                frame, buffer = buffer[:n], buffer[n:]
                yield frame
        if buffer.shape[0] and not self.closed:
            yield np.concatenate([buffer, np.zeros(n - buffer.shape[0], dtype=np.float32)])
        produced = 0
        while not self.closed and (self.max_silence_frames is None or produced < self.max_silence_frames):
            produced += 1
            yield np.zeros(n, dtype=np.float32)


def create_microphone(audio_config: AudioConfig) -> Microphone:
    """Build a microphone for the configured backend."""
    if audio_config.backend == "mock":
        return MockMicrophone(sample_rate=audio_config.sample_rate)
    return SoundDeviceMicrophone(sample_rate=audio_config.sample_rate, input_device=audio_config.input_device)


def list_input_devices() -> list[dict[str, Any]]:
    """Return available input devices as ``{"index", "name", "channels", "default"}`` dicts."""
    try:
        import sounddevice as sd  # lazy: optional dependency
    except ImportError:
        return []
    out: list[dict[str, Any]] = []
    try:
        default_in = sd.default.device[0]
        for idx, dev in enumerate(sd.query_devices()):
            if int(dev.get("max_input_channels", 0)) > 0:
                out.append(
                    {
                        "index": idx,
                        "name": dev.get("name", f"device {idx}"),
                        "channels": int(dev["max_input_channels"]),
                        "default": idx == default_in,
                    }
                )
    except Exception as e:  # noqa: BLE001
        log.debug("device enumeration failed: %s", e)
    return out
