"""Mock TTS for tests and for running without any voice backend."""
from __future__ import annotations

from nova.audio.audio_utils import AudioClip
from nova.tts.engine import TTSEngine, TTSUnavailable


class MockTTS(TTSEngine):
    """Produces silence proportional to text length and records what was 'spoken'."""

    name = "mock"
    local = True

    def __init__(self, seconds_per_char: float = 0.005, sample_rate: int = 16000, fail: bool = False) -> None:
        self.spoken: list[str] = []
        self.seconds_per_char = seconds_per_char
        self.sample_rate = sample_rate
        self.fail = fail

    def synthesize(self, text: str) -> AudioClip | None:
        text = text.strip()
        if not text:
            return None
        if self.fail:
            raise TTSUnavailable("mock TTS configured to fail")
        self.spoken.append(text)
        seconds = max(0.02, len(text) * self.seconds_per_char)
        return AudioClip.silence(seconds, self.sample_rate)
