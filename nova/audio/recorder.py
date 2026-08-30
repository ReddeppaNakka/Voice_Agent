"""Recording with a VAD state machine (pre-roll, speech, silence timeout, max length).

Behaviour preserved from the legacy ``voice_agent.py``: an RMS threshold decides when
speech starts, ``silence_timeout`` seconds of quiet after speech ends the recording,
and ``record_fixed`` records a fixed duration.  New: a pre-roll buffer so the first
syllable is not clipped, and short blips below ``min_speech_duration`` are rejected.
"""
from __future__ import annotations

import threading
from collections import deque
from typing import Iterator

import numpy as np

from nova.agent.events import EventBus, EventType
from nova.app.config import NovaConfig
from nova.audio.audio_utils import AudioClip
from nova.audio.microphone import Microphone, MockMicrophone, create_microphone
from nova.audio.vad import VoiceActivityDetector, create_vad
from nova.logging.diagnostics import Diagnostics
from nova.logging.logger import get_logger

log = get_logger(__name__)


class Recorder:
    """Captures one utterance from a :class:`Microphone` using a VAD."""

    def __init__(
        self,
        microphone: Microphone,
        vad: VoiceActivityDetector,
        *,
        sample_rate: int = 16000,
        chunk_ms: int = 30,
        silence_timeout: float = 1.2,
        max_recording_seconds: float = 30.0,
        min_speech_duration: float = 0.3,
        pre_roll_ms: int = 300,
        diagnostics: Diagnostics | None = None,
        events: EventBus | None = None,
    ) -> None:
        self.microphone = microphone
        self.vad = vad
        self.sample_rate = int(sample_rate)
        self.chunk_ms = max(1, int(chunk_ms))
        self.silence_timeout = float(silence_timeout)
        self.max_recording_seconds = float(max_recording_seconds)
        self.min_speech_duration = float(min_speech_duration)
        self.pre_roll_ms = int(pre_roll_ms)
        self.diagnostics = diagnostics or Diagnostics()
        self.events = events or EventBus()
        self._closed = False

    @classmethod
    def from_config(
        cls,
        config: NovaConfig,
        microphone: Microphone,
        vad: VoiceActivityDetector | None = None,
        diagnostics: Diagnostics | None = None,
        events: EventBus | None = None,
    ) -> "Recorder":
        """Build a recorder honouring ``config.audio`` and ``config.vad``."""
        return cls(
            microphone,
            vad or create_vad(config.vad, config.audio.sample_rate),
            sample_rate=config.audio.sample_rate,
            chunk_ms=config.audio.chunk_ms,
            silence_timeout=config.vad.silence_timeout,
            max_recording_seconds=config.vad.max_recording_seconds,
            min_speech_duration=config.vad.min_speech_duration,
            pre_roll_ms=config.vad.pre_roll_ms,
            diagnostics=diagnostics,
            events=events,
        )

    # ------------------------------------------------------------------ helpers
    def _chunks_for(self, seconds: float) -> int:
        return max(1, int(round(seconds * 1000 / self.chunk_ms)))

    def _frames(self) -> Iterator[np.ndarray]:
        self.microphone.open()
        return self.microphone.frames(self.chunk_ms)

    # ------------------------------------------------------------------ api
    def record(self, cancel: threading.Event | None = None) -> AudioClip | None:
        """Block until an utterance is captured; return ``None`` if no speech was heard.

        State machine: WAITING (fill pre-roll ring buffer) -> SPEECH (append frames,
        count trailing silence) -> done when silence exceeds ``silence_timeout`` or the
        total length hits ``max_recording_seconds``.  Utterances shorter than
        ``min_speech_duration`` are discarded and waiting resumes.
        """
        if self._closed:
            raise RuntimeError("recorder is closed")
        self.events.publish(EventType.LISTENING)
        self.vad.reset()
        pre_roll: deque[np.ndarray] = deque(maxlen=max(1, self._chunks_for(self.pre_roll_ms / 1000)))
        frames: list[np.ndarray] = []
        needed_silent = self._chunks_for(self.silence_timeout)
        max_chunks = self._chunks_for(self.max_recording_seconds)
        min_speech_chunks = self._chunks_for(self.min_speech_duration)
        speech_started = False
        silent_chunks = 0
        speech_chunks = 0
        result: AudioClip | None = None

        with self.diagnostics.timer("audio.record"):
            for frame in self._frames():
                if cancel is not None and cancel.is_set():
                    break
                is_speech = self.vad.is_speech(frame)
                if not speech_started:
                    pre_roll.append(frame)
                    if is_speech:
                        speech_started = True
                        frames = list(pre_roll)
                        speech_chunks = 1
                        silent_chunks = 0
                    continue
                frames.append(frame)
                if is_speech:
                    speech_chunks += 1
                    silent_chunks = 0
                else:
                    silent_chunks += 1
                    if silent_chunks >= needed_silent:
                        if speech_chunks >= min_speech_chunks:
                            break
                        # Too short: treat as noise and go back to waiting.
                        log.debug("ignored %d-chunk blip below min_speech_duration", speech_chunks)
                        speech_started = False
                        frames = []
                        pre_roll.clear()
                        continue
                if len(frames) >= max_chunks:
                    break
            if speech_started and speech_chunks >= min_speech_chunks and frames:
                result = AudioClip(np.concatenate(frames), self.sample_rate)
        if result is None:
            log.debug("no speech detected")
        else:
            log.debug("recorded %.2fs of audio", result.duration_s)
        return result

    def record_fixed(self, seconds: float, cancel: threading.Event | None = None) -> AudioClip:
        """Record exactly ``seconds`` of audio regardless of speech (legacy ``--duration`` mode)."""
        if self._closed:
            raise RuntimeError("recorder is closed")
        self.events.publish(EventType.LISTENING, fixed_seconds=seconds)
        wanted = int(seconds * self.sample_rate)
        frames: list[np.ndarray] = []
        total = 0
        with self.diagnostics.timer("audio.record"):
            for frame in self._frames():
                if cancel is not None and cancel.is_set():
                    break
                frames.append(frame)
                total += frame.shape[0]
                if total >= wanted:
                    break
        data = np.concatenate(frames) if frames else np.zeros(0, dtype=np.float32)
        return AudioClip(data[:wanted], self.sample_rate)

    def close(self) -> None:
        """Release the microphone."""
        if self._closed:
            return
        self._closed = True
        try:
            self.microphone.close()
        except Exception as e:  # noqa: BLE001
            log.debug("microphone close failed: %s", e)


class MockRecorder(Recorder):
    """Returns queued clips in order, then ``None`` (for tests and the mock backend)."""

    def __init__(
        self,
        clips: list[AudioClip | None] | None = None,
        sample_rate: int = 16000,
        diagnostics: Diagnostics | None = None,
        events: EventBus | None = None,
    ) -> None:
        from nova.audio.vad import EnergyVAD

        super().__init__(
            MockMicrophone(sample_rate=sample_rate), EnergyVAD(), sample_rate=sample_rate,
            diagnostics=diagnostics, events=events,
        )
        self._queue: deque[AudioClip | None] = deque(clips or [])
        self.calls = 0

    def push(self, clip: AudioClip | None) -> None:
        """Queue a clip (or ``None`` for 'nothing heard')."""
        self._queue.append(clip)

    def record(self, cancel: threading.Event | None = None) -> AudioClip | None:
        self.calls += 1
        self.events.publish(EventType.LISTENING)
        with self.diagnostics.timer("audio.record"):
            clip = self._queue.popleft() if self._queue else None
        return clip

    def record_fixed(self, seconds: float, cancel: threading.Event | None = None) -> AudioClip:
        clip = self.record(cancel)
        return clip if clip is not None else AudioClip.silence(seconds, self.sample_rate)


def create_recorder(config: NovaConfig, diagnostics: Diagnostics, events: EventBus) -> Recorder:
    """Factory used by the dependency container."""
    if config.audio.backend == "mock":
        diagnostics.set_health("Microphone", "ready", "mock")
        return MockRecorder(sample_rate=config.audio.sample_rate, diagnostics=diagnostics, events=events)
    try:
        mic = create_microphone(config.audio)
        recorder = Recorder.from_config(config, mic, diagnostics=diagnostics, events=events)
        diagnostics.set_health("Microphone", "ready", f"{config.audio.backend} @ {config.audio.sample_rate} Hz")
        return recorder
    except Exception as e:  # noqa: BLE001
        diagnostics.set_health("Microphone", "unavailable", str(e))
        log.warning("microphone unavailable (%s); using mock recorder", e)
        return MockRecorder(sample_rate=config.audio.sample_rate, diagnostics=diagnostics, events=events)
