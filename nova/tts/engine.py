"""Text-to-speech engine interface."""
from __future__ import annotations

from abc import ABC, abstractmethod

from nova.audio.audio_utils import AudioClip


class TTSUnavailable(RuntimeError):
    """Raised when an engine cannot initialise or synthesise."""


class TTSEngine(ABC):
    """Turns text into an :class:`AudioClip`."""

    name: str = "tts"
    local: bool = True  # False => OPTIONAL ONLINE (sends text to a third party)

    @abstractmethod
    def synthesize(self, text: str) -> AudioClip | None:
        """Return audio for ``text`` (``None`` means nothing to say, e.g. empty text)."""

    def is_ready(self) -> bool:
        """True when the engine can synthesise right now."""
        return True

    def close(self) -> None:
        """Release resources (no-op by default)."""


class NullTTS(TTSEngine):
    """Engine for ``tts.engine == \"none\"``: never produces audio."""

    name = "none"
    local = True

    def synthesize(self, text: str) -> AudioClip | None:
        return None
