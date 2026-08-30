"""Split documents into overlapping, boundary-aware chunks.

Preference order for split points: paragraph break, sentence end, whitespace. Words are
never cut in half (unless a single token is longer than the chunk size), and overlap is
taken from whole sentences/words at the tail of the previous chunk.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_PARAGRAPH_RE = re.compile(r"\n\s*\n")
_SENTENCE_RE = re.compile(r"(?<=[.!?।])\s+|(?<=\n)")


@dataclass(frozen=True)
class Chunk:
    """A piece of a document with its position."""

    index: int
    text: str


def _sentences(paragraph: str) -> list[str]:
    return [s for s in (p.strip() for p in _SENTENCE_RE.split(paragraph)) if s]


def _split_long(text: str, size: int) -> list[str]:
    """Split a single over-long sentence on whitespace (hard-splitting only giant tokens)."""
    out: list[str] = []
    words = text.split()
    cur = ""
    for w in words:
        while len(w) > size:  # a single monster token: cut it
            if cur:
                out.append(cur)
                cur = ""
            out.append(w[:size])
            w = w[size:]
        candidate = f"{cur} {w}".strip() if cur else w
        if len(candidate) <= size:
            cur = candidate
        else:
            if cur:
                out.append(cur)
            cur = w
    if cur:
        out.append(cur)
    return out


def _tail(text: str, overlap: int) -> str:
    """Last ``overlap`` characters of ``text`` rounded to a word boundary."""
    if overlap <= 0 or len(text) <= overlap:
        return text if overlap > 0 else ""
    cut = text[-overlap:]
    if not text[-overlap - 1].isspace() and not cut[0].isspace():
        sp = cut.find(" ")
        cut = cut[sp + 1:] if sp >= 0 else ""
    return cut.strip()


def chunk_text(text: str, chunk_size: int = 800, overlap: int = 120) -> list[str]:
    """Return chunk strings of at most ``chunk_size`` characters with ~``overlap`` carried over."""
    chunk_size = max(50, int(chunk_size))
    overlap = max(0, min(int(overlap), chunk_size // 2))
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []

    units: list[str] = []  # sentence-ish units, each <= chunk_size
    for para in _PARAGRAPH_RE.split(text):
        para = para.strip()
        if not para:
            continue
        for sent in _sentences(para):
            units.extend(_split_long(sent, chunk_size) if len(sent) > chunk_size else [sent])
        units.append("\n\n")  # paragraph marker

    chunks: list[str] = []
    cur = ""
    for unit in units:
        if unit == "\n\n":
            if cur and not cur.endswith("\n\n"):
                cur += "\n\n"
            continue
        sep = "" if not cur or cur.endswith("\n") else " "
        if len(cur) + len(sep) + len(unit) <= chunk_size:
            cur = f"{cur}{sep}{unit}"
            continue
        if cur.strip():
            chunks.append(cur.strip())
        carry = _tail(cur.strip(), overlap)
        cur = f"{carry} {unit}".strip() if carry and len(carry) + 1 + len(unit) <= chunk_size else unit
    if cur.strip():
        chunks.append(cur.strip())
    return chunks


def chunk_document(text: str, chunk_size: int = 800, overlap: int = 120) -> list[Chunk]:
    """Like :func:`chunk_text` but returns indexed :class:`Chunk` objects."""
    return [Chunk(i, t) for i, t in enumerate(chunk_text(text, chunk_size, overlap))]


__all__ = ["Chunk", "chunk_text", "chunk_document"]
