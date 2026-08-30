"""Speech-to-text interface, result types, mock implementation and factory."""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field

from nova.app.config import WhisperConfig
from nova.audio.audio_utils import AudioClip
from nova.logging.diagnostics import Diagnostics
from nova.logging.logger import get_logger

log = get_logger(__name__)


class TranscriptionUnavailable(RuntimeError):
    """Raised when no speech-recognition backend can be used."""


@dataclass
class Segment:
    """A timed piece of a transcript (seconds), optionally attributed to a speaker."""

    start: float
    end: float
    text: str
    speaker: str | None = None

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class TranscriptionResult:
    text: str
    language: str = "en"
    segments: list[Segment] = field(default_factory=list)
    duration_s: float = 0.0
    latency_ms: float = 0.0

    @property
    def is_empty(self) -> bool:
        return not self.text.strip()


class Transcriber(ABC):
    """Converts an :class:`AudioClip` to text."""

    name: str = "transcriber"

    @abstractmethod
    def transcribe(self, clip: AudioClip, language: str | None = None) -> TranscriptionResult:
        """Transcribe a clip. ``language`` overrides the configured one (``None`` = auto)."""

    def is_ready(self) -> bool:
        """True when the model is loaded and can transcribe."""
        return True

    def load(self) -> None:
        """Eagerly load the model (no-op by default)."""

    def unload(self) -> None:
        """Free model memory (no-op by default)."""


class MockTranscriber(Transcriber):
    """Returns queued strings in order; an empty string once the queue is exhausted."""

    name = "mock"

    def __init__(self, responses: list[str] | None = None, language: str = "en") -> None:
        self._queue: deque[str] = deque(responses or [])
        self.language = language
        self.clips: list[AudioClip] = []

    def push(self, text: str) -> None:
        """Queue another response."""
        self._queue.append(text)

    def transcribe(self, clip: AudioClip, language: str | None = None) -> TranscriptionResult:
        t0 = time.perf_counter()
        self.clips.append(clip)
        text = self._queue.popleft() if self._queue else ""
        segments = [Segment(0.0, clip.duration_s, text)] if text else []
        return TranscriptionResult(
            text=text, language=language or self.language, segments=segments,
            duration_s=clip.duration_s, latency_ms=(time.perf_counter() - t0) * 1000,
        )


class UnavailableTranscriber(Transcriber):
    """Placeholder returned when the configured engine cannot be imported."""

    name = "unavailable"

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def is_ready(self) -> bool:
        return False

    def transcribe(self, clip: AudioClip, language: str | None = None) -> TranscriptionResult:
        raise TranscriptionUnavailable(f"Speech recognition is unavailable: {self.reason}")


def create_transcriber(whisper_config: WhisperConfig, diagnostics: Diagnostics) -> Transcriber:
    """Build the configured transcriber; never raises, sets health \"Whisper\"."""
    engine = whisper_config.engine
    if engine == "mock":
        diagnostics.set_health("Whisper", "ready", "mock")
        return MockTranscriber()

    from nova.speech.whisper_engine import FasterWhisperTranscriber, OpenAIWhisperTranscriber, probe_engine

    reason = probe_engine(engine)
    if reason:
        diagnostics.set_health("Whisper", "unavailable", reason)
        log.warning("speech recognition unavailable: %s", reason)
        return UnavailableTranscriber(reason)
    if engine == "faster":
        transcriber: Transcriber = FasterWhisperTranscriber(whisper_config, diagnostics)
    else:
        transcriber = OpenAIWhisperTranscriber(whisper_config, diagnostics)
    diagnostics.set_health("Whisper", "loading", f"{engine}/{whisper_config.model} (loads on first use)")
    return transcriber
