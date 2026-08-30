"""Rule-based extraction of decisions and risks/blockers from meeting segments."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from nova.meeting.transcription import MeetingSegment

_DECISION_PATTERNS = [
    re.compile(r"\bwe(?:'ve| have)? (?:decided|agreed)\b", re.I),
    re.compile(r"\blet'?s go with\b", re.I),
    re.compile(r"\b(?:it'?s |it is )?agreed\b", re.I),
    re.compile(r"\bfinal (?:decision|call|answer)\b", re.I),
    re.compile(r"\bwe(?:'ll| will) (?:use|go with|stick with|move to|switch to|adopt)\b", re.I),
    re.compile(r"\bdecision (?:is|was)\b", re.I),
    re.compile(r"\bthe plan is\b", re.I),
    re.compile(r"\bwe(?:'re| are) going (?:to go )?with\b", re.I),
]
_RISK_PATTERNS = [
    re.compile(r"\bblock(?:er|ed|ing)\b", re.I),
    re.compile(r"\brisk(?:y|s)?\b", re.I),
    re.compile(r"\bconcern(?:ed|s)?\b", re.I),
    re.compile(r"\bdelay(?:ed|s)?\b", re.I),
    re.compile(r"\bbehind schedule\b", re.I),
    re.compile(r"\bmight not (?:make|finish|be ready)\b", re.I),
    re.compile(r"\bwaiting on\b", re.I),
    re.compile(r"\bproblem with\b", re.I),
    re.compile(r"\bnot (?:going to|gonna) make it\b", re.I),
]
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


@dataclass
class Decision:
    text: str
    speaker: str | None
    quote: str


@dataclass
class Risk:
    text: str
    speaker: str | None
    quote: str
    is_blocker: bool = False


def _sentences(segment: MeetingSegment) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(segment.text.strip()) if s.strip()]


def _clean(sentence: str) -> str:
    text = re.sub(r"\s+", " ", sentence).strip()
    return text[0].upper() + text[1:] if text else text


def extract_decisions(segments: Iterable[MeetingSegment]) -> list[Decision]:
    out: list[Decision] = []
    seen: set[str] = set()
    for seg in segments:
        for sentence in _sentences(seg):
            if any(p.search(sentence) for p in _DECISION_PATTERNS):
                text = _clean(sentence)
                key = text.lower()
                if key in seen:
                    continue
                seen.add(key)
                out.append(Decision(text=text, speaker=seg.speaker, quote=sentence))
    return out


def extract_risks(segments: Iterable[MeetingSegment]) -> list[Risk]:
    out: list[Risk] = []
    seen: set[str] = set()
    for seg in segments:
        for sentence in _sentences(seg):
            if any(p.search(sentence) for p in _RISK_PATTERNS):
                text = _clean(sentence)
                key = text.lower()
                if key in seen:
                    continue
                seen.add(key)
                blocker = bool(re.search(r"\bblock(?:er|ed|ing)\b|\bwaiting on\b", sentence, re.I))
                out.append(Risk(text=text, speaker=seg.speaker, quote=sentence, is_blocker=blocker))
    return out


__all__ = ["Decision", "Risk", "extract_decisions", "extract_risks"]
