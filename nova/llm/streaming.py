"""Turn a token stream into sentence-sized chunks so TTS can start early."""
from __future__ import annotations

import re
import threading
from typing import Callable, Iterator

_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+|(?<=[.!?।])$|\n+")
_ABBREVIATIONS = {"e.g.", "i.e.", "dr.", "mr.", "mrs.", "ms.", "vs.", "etc.", "st.", "no."}


def _is_abbreviation(buf: str) -> bool:
    tail = buf.strip().split(" ")[-1].lower() if buf.strip() else ""
    return tail in _ABBREVIATIONS or (len(tail) <= 2 and tail.endswith("."))


def sentence_chunks(tokens: Iterator[str], min_chars: int = 12, cancel: threading.Event | None = None) -> Iterator[str]:
    """Yield complete sentences/phrases as soon as they are available."""
    buf = ""
    for tok in tokens:
        if cancel is not None and cancel.is_set():
            return
        buf += tok
        pos = 0
        while True:
            m = _SENTENCE_END.search(buf, pos)
            if not m or (m.end() == m.start() and m.end() <= pos):
                break
            candidate = buf[: m.end()]
            if (len(candidate.strip()) < min_chars or _is_abbreviation(candidate)) and "\n" not in m.group(0):
                # Too short or an abbreviation: keep scanning past this boundary.
                pos = m.end()
                continue
            sentence = candidate.strip()
            buf = buf[m.end():]
            pos = 0
            if sentence:
                yield sentence
    if buf.strip():
        yield buf.strip()


class StreamCollector:
    """Consumes a token iterator, forwards sentences to a callback and keeps the full text."""

    def __init__(self, on_sentence: Callable[[str], None] | None = None, on_token: Callable[[str], None] | None = None) -> None:
        self.text = ""
        self.sentences: list[str] = []
        self._on_sentence = on_sentence
        self._on_token = on_token
        self.cancel = threading.Event()

    def _tokens(self, tokens: Iterator[str]) -> Iterator[str]:
        for tok in tokens:
            if self.cancel.is_set():
                return
            self.text += tok
            if self._on_token:
                self._on_token(tok)
            yield tok

    def consume(self, tokens: Iterator[str]) -> str:
        for sentence in sentence_chunks(self._tokens(tokens), cancel=self.cancel):
            self.sentences.append(sentence)
            if self._on_sentence:
                self._on_sentence(sentence)
        return self.text
