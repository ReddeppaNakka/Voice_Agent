"""Wake-word detection (\"hey nova\") with fuzzy text matching.

The default engine records short clips and runs them through the configured
transcriber; the resulting text is fuzzy-matched against ``config.wake_word.words``.
"""
from __future__ import annotations

import re
import threading
from abc import ABC, abstractmethod
from collections import deque
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Iterable

from nova.agent.events import EventType
from nova.app.config import NovaConfig
from nova.logging.logger import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from nova.app.dependency_container import Container

log = get_logger(__name__)

DEFAULT_WAKE_WORDS = ("hey nova", "nova", "jarvis")
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


def _normalise(text: str) -> list[str]:
    return _PUNCT.sub(" ", text.lower()).split()


def match_wake_word(text: str, words: Iterable[str] = DEFAULT_WAKE_WORDS, threshold: float = 0.8) -> str | None:
    """Return the configured wake word that best matches the start of ``text``.

    Matching is case-insensitive, ignores punctuation and compares the first 1-3 words
    with ``difflib`` (ratio >= ``threshold``) so \"Hey Nova!\", \"hey, nova\" and
    \"Hey Nover\" all match \"hey nova\".
    """
    tokens = _normalise(text)
    if not tokens:
        return None
    best: tuple[float, str | None] = (0.0, None)
    for word in words:
        target = " ".join(_normalise(word))
        if not target:
            continue
        n_target = len(target.split())
        for n in range(1, min(3, len(tokens)) + 1):
            if abs(n - n_target) > 1:
                continue
            candidate = " ".join(tokens[:n])
            ratio = SequenceMatcher(None, candidate, target).ratio()
            if ratio >= threshold and ratio > best[0]:
                best = (ratio, word)
    return best[1]


def strip_wake_word(text: str, words: Iterable[str] = DEFAULT_WAKE_WORDS, threshold: float = 0.8) -> str:
    """Remove a leading wake word (fuzzy) from a command, e.g. \"Hey Nova, what time\" -> \"what time\"."""
    tokens = _normalise(text)
    if not tokens:
        return text.strip()
    best_n = 0
    best_ratio = 0.0
    for word in words:
        target = " ".join(_normalise(word))
        n_target = len(target.split())
        for n in range(1, min(3, len(tokens)) + 1):
            if abs(n - n_target) > 1:
                continue
            ratio = SequenceMatcher(None, " ".join(tokens[:n]), target).ratio()
            if ratio >= threshold and (ratio > best_ratio or (ratio == best_ratio and n > best_n)):
                best_ratio, best_n = ratio, n
    if best_n == 0:
        return text.strip()
    # Drop the first ``best_n`` words from the original string, keeping the rest verbatim.
    remaining = text
    for _ in range(best_n):
        m = re.match(r"^\W*\w+", remaining, re.UNICODE)
        if not m:
            break
        remaining = remaining[m.end():]
    return remaining.lstrip(" ,.!?;:-—").strip()


class WakeWordDetector(ABC):
    """Blocks until a wake word is heard."""

    def __init__(self, words: Iterable[str] = DEFAULT_WAKE_WORDS) -> None:
        self.words = list(words) or list(DEFAULT_WAKE_WORDS)

    @abstractmethod
    def listen(self, cancel: threading.Event) -> str | None:
        """Block until a wake word is detected (return it) or ``cancel`` is set (return None)."""

    def matches(self, text: str) -> str | None:
        """Fuzzy-match ``text`` against the configured wake words."""
        return match_wake_word(text, self.words)

    def strip(self, text: str) -> str:
        """Remove the wake word from a command."""
        return strip_wake_word(text, self.words)

    def close(self) -> None:
        """Release resources (no-op by default)."""


class WhisperWakeWordDetector(WakeWordDetector):
    """Records short utterances with ``container.recorder`` and checks them with ``container.transcriber``."""

    def __init__(self, container: "Container", words: Iterable[str] | None = None) -> None:
        cfg = container.config.wake_word
        super().__init__(words or cfg.words)
        self._container = container
        self.last_text = ""

    def listen(self, cancel: threading.Event) -> str | None:
        recorder = self._container.recorder
        transcriber = self._container.transcriber
        events = self._container.events
        while not cancel.is_set():
            clip = recorder.record(cancel)
            if clip is None:
                continue
            try:
                text = transcriber.transcribe(clip).text
            except Exception as e:  # noqa: BLE001
                log.warning("wake-word transcription failed: %s", e)
                if cancel.wait(0.5):
                    break
                continue
            self.last_text = text
            hit = self.matches(text)
            if hit:
                events.publish(EventType.WAKE_WORD, word=hit, text=text)
                return hit
        return None


class MockWakeWordDetector(WakeWordDetector):
    """Returns scripted hits; ``None`` entries mean 'nothing heard this round'."""

    def __init__(self, hits: list[str | None] | None = None, words: Iterable[str] = DEFAULT_WAKE_WORDS) -> None:
        super().__init__(words)
        self._hits: deque[str | None] = deque(hits or [])
        self.calls = 0

    def push(self, hit: str | None) -> None:
        self._hits.append(hit)

    def listen(self, cancel: threading.Event) -> str | None:
        while not cancel.is_set():
            self.calls += 1
            if not self._hits:
                return None
            hit = self._hits.popleft()
            if hit is not None:
                return hit
        return None


def create_wake_word_detector(config: NovaConfig, container: "Container") -> WakeWordDetector:
    """Factory used by the dependency container."""
    words = config.wake_word.words
    if config.wake_word.engine == "mock":
        return MockWakeWordDetector(words=words)
    if config.wake_word.engine == "openwakeword":
        log.info("openwakeword engine not bundled; using Whisper-based wake-word detection")
    return WhisperWakeWordDetector(container, words)
