"""High-level memory facade used by the orchestrator and tools.

Wraps :class:`LongTermMemory` with the user-facing verbs (remember / recall / forget /
describe), deterministic fact extraction from natural language, and a sensitivity filter
that refuses to persist secrets.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from nova.app.config import MemoryConfig
from nova.logging.logger import get_logger
from nova.memory.embeddings import Embedder, create_embedder
from nova.memory.long_term import LongTermMemory, Memory, MemoryCategory
from nova.storage.repositories.core import MemoryRepository

if TYPE_CHECKING:  # pragma: no cover
    from nova.llm.model_router import ModelRouter

log = get_logger(__name__)

# ------------------------------------------------------------------ sensitivity filter
SENSITIVE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?i)\b(password|passwd|passcode|pass\s*phrase|pin)\b\s*(is|:|=)?"),
    re.compile(r"(?i)\b(otp|one[\s-]?time\s+(password|code)|verification\s+code|2fa|mfa)\b"),
    re.compile(r"(?i)\b(api[\s_-]?key|secret[\s_-]?key|access[\s_-]?token|auth[\s_-]?token|private[\s_-]?key|client[\s_-]?secret)\b"),
    re.compile(r"(?i)\bbearer\s+[a-z0-9\-_\.]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\b(credit|debit)\s+card\b"),
    re.compile(r"(?i)\b(cvv|cvc|card\s+number|account\s+number|routing\s+number|iban|ssn|social\s+security)\b"),
    re.compile(r"\b(?:\d[ -]?){13,19}\b"),  # long digit runs: card / account numbers
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]


def is_sensitive(text: str) -> bool:
    """True when ``text`` looks like it contains a credential or financial identifier."""
    return any(p.search(text or "") for p in SENSITIVE_PATTERNS)


# ------------------------------------------------------------------ fact extraction
_NAME = r"(?P<v>[A-Z][\w'\-]*(?:\s+[A-Z][\w'\-]*){0,3})"
_REST = r"(?P<v>[^.!?\n]{2,120})"

_FACT_RULES: list[tuple[re.Pattern[str], str, str, float]] = [
    # (pattern, template with {v}, category, importance)
    (re.compile(r"(?i)\bremember\s+that\s+(?P<v>.+?)\s*[.!]?\s*$"), "{v}", MemoryCategory.FACT, 0.7),
    (re.compile(r"(?i)\b(?:please\s+)?remember\s*[:,]\s*(?P<v>.+?)\s*[.!]?\s*$"), "{v}", MemoryCategory.FACT, 0.7),
    (re.compile(r"(?i)\bmy\s+name\s+is\s+" + _NAME), "The user's name is {v}", MemoryCategory.FACT, 0.9),
    (re.compile(r"(?i)\b(?:call\s+me|you\s+can\s+call\s+me)\s+" + _NAME), "The user likes to be called {v}", MemoryCategory.PREFERENCE, 0.85),
    (re.compile(r"(?i)\bi\s+(?:am|'m)\s+(?:called|named)\s+" + _NAME), "The user's name is {v}", MemoryCategory.FACT, 0.9),
    (re.compile(r"(?i)\bi\s+(?:prefer|'d\s+prefer|would\s+prefer)\s+(?:to\s+)?" + _REST), "The user prefers {v}", MemoryCategory.PREFERENCE, 0.7),
    (re.compile(r"(?i)\bi\s+(?:like|love|enjoy)\s+" + _REST), "The user likes {v}", MemoryCategory.PREFERENCE, 0.5),
    (re.compile(r"(?i)\bi\s+(?:hate|dislike|don't\s+like|do\s+not\s+like)\s+" + _REST), "The user dislikes {v}", MemoryCategory.PREFERENCE, 0.5),
    (re.compile(r"(?i)\bi\s*(?:am|'m)\s+(?:currently\s+)?(?:working|building|developing)\s+(?:on\s+)?" + _REST), "The user is working on {v}", MemoryCategory.PROJECT, 0.7),
    (re.compile(r"(?i)\bmy\s+(?:current\s+)?project\s+is\s+(?:called\s+)?" + _REST), "The user's project is {v}", MemoryCategory.PROJECT, 0.7),
    (re.compile(r"(?i)\bi\s+live\s+in\s+" + _REST), "The user lives in {v}", MemoryCategory.FACT, 0.8),
    (re.compile(r"(?i)\bi\s*(?:am|'m)\s+(?:from|based\s+in)\s+" + _REST), "The user is from {v}", MemoryCategory.FACT, 0.7),
    (re.compile(r"(?i)\bi\s+work\s+(?:at|for)\s+" + _REST), "The user works at {v}", MemoryCategory.FACT, 0.7),
    (re.compile(r"(?i)\bi\s*(?:am|'m)\s+an?\s+(?P<v>[^.!?\n]{2,60}?(?:engineer|developer|student|designer|manager|teacher|researcher|scientist|analyst|founder|doctor|nurse|writer))\b"), "The user is a {v}", MemoryCategory.FACT, 0.6),
    (re.compile(r"(?i)\bmy\s+(?:goal|aim|target|plan)\s+is\s+(?:to\s+)?" + _REST), "The user's goal is to {v}", MemoryCategory.GOAL, 0.7),
    (re.compile(r"(?i)\bi\s+(?:want|plan|intend|hope)\s+to\s+" + _REST), "The user wants to {v}", MemoryCategory.GOAL, 0.55),
    (re.compile(r"(?i)\bmy\s+(?P<who>wife|husband|partner|mother|mom|father|dad|sister|brother|son|daughter|boss|manager|friend|colleague)\s+(?:is\s+(?:called\s+|named\s+)?|'s\s+name\s+is\s+)" + _NAME), "The user's {who} is {v}", MemoryCategory.PERSON, 0.75),
    (re.compile(r"(?i)\bmy\s+(?P<who>birthday|anniversary)\s+is\s+(?:on\s+)?" + _REST), "The user's {who} is {v}", MemoryCategory.FACT, 0.8),
    (re.compile(r"(?i)\bmy\s+(?P<who>[a-z][\w\s]{1,40}?)\s+(?:is|will\s+be|are)\s+(?:on\s+|at\s+|due\s+)?" + _REST), "The user's {who} is {v}", MemoryCategory.FACT, 0.6),
]

_TRAILING_JUNK = re.compile(r"[\s.,;!?]+$")


def extract_facts(text: str) -> list[tuple[str, str, float]]:
    """Deterministically extract memorable statements as ``(content, category, importance)``.

    Sentences are examined one at a time; the first matching rule wins per sentence.
    Sensitive statements are skipped. The ``remember that <x>`` form stores ``<x>`` verbatim.
    """
    facts: list[tuple[str, str, float]] = []
    seen: set[str] = set()
    for sentence in _split_sentences(text):
        if is_sensitive(sentence):
            continue
        for pattern, template, category, importance in _FACT_RULES:
            m = pattern.search(sentence)
            if not m:
                continue
            groups = {k: _TRAILING_JUNK.sub("", (v or "").strip()) for k, v in m.groupdict().items()}
            value = groups.get("v", "")
            if not value:
                continue
            content = template.format(**groups)
            if template == "{v}" and content and content[0].islower():
                content = content[0].upper() + content[1:]
            key = content.lower()
            if key not in seen:
                seen.add(key)
                facts.append((content, category, importance))
            break
    return facts


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+|\s+(?:and|also|,)\s+(?=(?:my|i|call|remember)\b)", text or "", flags=re.I)
    return [p.strip() for p in parts if p and p.strip()]


# ------------------------------------------------------------------ facade
@dataclass
class RememberResult:
    """Outcome of :meth:`MemoryStore.remember`."""

    ok: bool
    memory: Memory | None = None
    reason: str = ""

    def __bool__(self) -> bool:
        return self.ok


class MemoryStore:
    """User-facing memory facade wired by the dependency container."""

    def __init__(self, config: MemoryConfig, repo: MemoryRepository, llm: "ModelRouter | None" = None) -> None:
        self.config = config
        self.repo = repo
        self.llm = llm
        self.embedder: Embedder = create_embedder(config, llm)
        self.long_term = LongTermMemory(repo, self.embedder)
        self._last_remembered: list[int] = []

    # ------------------------------------------------------------------ write
    def remember(
        self, content: str, category: str = MemoryCategory.FACT, importance: float = 0.5, source: str | None = None
    ) -> RememberResult:
        """Persist ``content``. Refuses secrets and empty text; deduplicates near-identical memories."""
        content = " ".join((content or "").split())
        if not content:
            return RememberResult(False, reason="Nothing to remember.")
        if is_sensitive(content):
            log.info("refusing to store sensitive memory")
            return RememberResult(False, reason="I won't store passwords, codes, card numbers or API keys — that's safer for you.")
        if not self.config.enabled:
            return RememberResult(False, reason="Memory is disabled in the configuration.")
        mem = self.long_term.add(content, category=category, importance=importance, source=source)
        self._last_remembered.append(mem.id)
        return RememberResult(True, memory=mem)

    def remember_from_text(self, text: str, source: str | None = "conversation") -> list[Memory]:
        """Extract facts from free text and remember each; returns what was stored."""
        stored: list[Memory] = []
        for content, category, importance in self.extract_facts(text):
            res = self.remember(content, category=category, importance=importance, source=source)
            if res.ok and res.memory is not None:
                stored.append(res.memory)
        return stored

    def extract_facts(self, text: str) -> list[tuple[str, str, float]]:
        return extract_facts(text)

    @staticmethod
    def is_sensitive(text: str) -> bool:
        return is_sensitive(text)

    # ------------------------------------------------------------------ read
    def recall(self, query: str, top_k: int | None = None) -> list[Memory]:
        """Hybrid similarity search honouring ``min_similarity``; best matches first."""
        if not self.config.enabled or not query or not query.strip():
            return []
        k = top_k or self.config.retrieval_top_k
        hits = self.long_term.search(query, top_k=k, min_score=self.config.min_similarity)
        return [h.payload for h in hits]

    def list_all(self) -> list[Memory]:
        return self.long_term.list()

    def get(self, memory_id: int) -> Memory | None:
        return self.long_term.get(memory_id)

    # ------------------------------------------------------------------ delete
    def forget(self, memory_id: int | None = None, query: str | None = None, threshold: float | None = None) -> list[Memory]:
        """Forget by id, or by query (removes strong matches); returns the memories removed."""
        removed: list[Memory] = []
        if memory_id is not None:
            mem = self.long_term.delete(memory_id)
            if mem:
                removed.append(mem)
        elif query:
            thr = threshold if threshold is not None else max(0.45, self.config.min_similarity)
            hits = self.long_term.search(query, top_k=5, min_score=thr)
            if hits:
                best = hits[0].score
                # remove the best match and anything nearly as good (ties), never weak trailing hits
                for h in hits:
                    if h.score >= max(thr, best - 0.1):
                        mem = self.long_term.delete(int(h.id))
                        if mem:
                            removed.append(mem)
        for m in removed:
            if m.id in self._last_remembered:
                self._last_remembered.remove(m.id)
        return removed

    def forget_last(self) -> Memory | None:
        """Forget the most recently remembered memory (this session, else newest in the store)."""
        while self._last_remembered:
            mem = self.long_term.delete(self._last_remembered.pop())
            if mem:
                return mem
        latest = self.long_term.latest()
        return self.long_term.delete(latest.id) if latest else None

    def forget_all(self) -> int:
        n = 0
        for mem in self.list_all():
            if self.long_term.delete(mem.id):
                n += 1
        self._last_remembered.clear()
        return n

    # ------------------------------------------------------------------ rendering
    _CATEGORY_LABELS = {
        MemoryCategory.FACT: "About you", MemoryCategory.PREFERENCE: "Your preferences",
        MemoryCategory.PROJECT: "Your projects", MemoryCategory.GOAL: "Your goals",
        MemoryCategory.PERSON: "People in your life", MemoryCategory.OTHER: "Other things",
    }

    def describe(self, limit: int = 40) -> str:
        """Spoken-friendly summary grouped by category."""
        mems = self.list_all()
        if not mems:
            return "I don't have anything remembered about you yet."
        groups: dict[str, list[Memory]] = {}
        for m in sorted(mems, key=lambda m: (-m.importance, m.id))[:limit]:
            groups.setdefault(m.category, []).append(m)
        parts: list[str] = []
        for cat in MemoryCategory.ALL:
            if cat not in groups:
                continue
            items = "; ".join(_strip_period(m.content) for m in groups[cat])
            parts.append(f"{self._CATEGORY_LABELS.get(cat, cat.title())}: {items}.")
        for cat, items_ in groups.items():
            if cat not in MemoryCategory.ALL:
                parts.append(f"{cat.title()}: " + "; ".join(_strip_period(m.content) for m in items_) + ".")
        return "Here's what I remember about you: " + " ".join(parts)

    def context_for(self, query: str, limit: int | None = None) -> str:
        """Compact ``- fact`` lines for the system prompt; empty string when nothing relevant."""
        mems = self.recall(query, top_k=limit or self.config.retrieval_top_k)
        if not mems:
            return ""
        return "\n".join(f"- [{m.category}] {m.content}" for m in mems)

    def status(self) -> dict[str, object]:
        return {"enabled": self.config.enabled, "memories": len(self.long_term), "embedder": self.embedder.name, "dimensions": self.embedder.dimensions}


def _strip_period(text: str) -> str:
    return text.rstrip(" .")


__all__ = ["MemoryStore", "RememberResult", "SENSITIVE_PATTERNS", "is_sensitive", "extract_facts", "Memory", "MemoryCategory"]
