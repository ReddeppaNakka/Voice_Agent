"""In-memory vector index with cosine search plus keyword/hybrid scoring.

The index is tiny by design (thousands of vectors, not millions): a numpy matrix that is
rebuilt lazily whenever rows are added or removed. Hybrid search blends cosine similarity
with token overlap so that the model-free hash embedder still retrieves sensibly.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Hashable

import numpy as np

_TOKEN_RE = re.compile(r"[a-z0-9ऀ-෿]+")
_STOPWORDS = frozenset(
    "a an the and or of to in on at for is are was were be been being i me my we our you your "
    "it its this that these those with as by from about do does did what which who whom how when "
    "where why not no so if then than too very can could would should will shall may might have "
    "has had tell show give find get".split()
)


def tokenize(text: str) -> list[str]:
    """Lower-cased alphanumeric tokens (Latin, digits and Indic scripts)."""
    return _TOKEN_RE.findall(text.lower())


def keyword_score(query: str, text: str) -> float:
    """Fraction of informative query tokens that appear in ``text`` (0..1).

    Stop-words are ignored unless the query consists only of stop-words. A small bonus
    is given when the whole query appears verbatim.
    """
    q_tokens = tokenize(query)
    if not q_tokens:
        return 0.0
    informative = [t for t in q_tokens if t not in _STOPWORDS] or q_tokens
    t_tokens = set(tokenize(text))
    if not t_tokens:
        return 0.0
    t_stems = {_stem(t) for t in t_tokens}
    hits = sum(1 for t in set(informative) if t in t_tokens or _stem(t) in t_stems or _prefix_hit(t, t_tokens))
    score = hits / len(set(informative))
    if len(informative) > 1 and query.strip().lower() in text.lower():
        score = min(1.0, score + 0.1)
    return score


def _stem(token: str) -> str:
    """Very light suffix stripping so 'preferred', 'prefers' and 'prefer' agree."""
    if len(token) <= 4:
        return token
    if token.endswith("ies") and len(token) > 5:
        token = token[:-3] + "y"
    elif token.endswith("s") and not token.endswith(("ss", "us", "is")):
        token = token[:-1]
    for suf in ("ation", "ing", "ed"):
        if token.endswith(suf) and len(token) - len(suf) >= 4:
            token = token[: -len(suf)]
            break
    if len(token) >= 4 and token[-1] == token[-2] and token[-1] not in "aeiou":
        token = token[:-1]
    return token


def _prefix_hit(token: str, vocab: set[str]) -> bool:
    """Cheap stemming: 'deploy' matches 'deployment', 'deploying'."""
    if len(token) < 4:
        return False
    return any(v.startswith(token) or token.startswith(v) and len(v) >= 4 for v in vocab)


@dataclass(frozen=True)
class Hit:
    """One search result."""

    id: Hashable
    score: float
    payload: Any = field(compare=False)


class VectorIndex:
    """List of ``(id, vector, payload)`` rows with numpy cosine search."""

    def __init__(self, dimensions: int | None = None) -> None:
        self._ids: list[Hashable] = []
        self._vectors: list[list[float]] = []
        self._payloads: list[Any] = []
        self._matrix: np.ndarray | None = None
        self.dimensions = dimensions

    # ------------------------------------------------------------------ mutation
    def __len__(self) -> int:
        return len(self._ids)

    def __contains__(self, item_id: Hashable) -> bool:
        return item_id in self._ids

    def clear(self) -> None:
        self._ids, self._vectors, self._payloads, self._matrix = [], [], [], None

    def add(self, item_id: Hashable, vector: list[float], payload: Any = None) -> None:
        """Insert or replace the row with ``item_id``."""
        if self.dimensions is None and vector:
            self.dimensions = len(vector)
        if item_id in self._ids:
            self.remove(item_id)
        self._ids.append(item_id)
        self._vectors.append(list(vector))
        self._payloads.append(payload)
        self._matrix = None

    def remove(self, item_id: Hashable) -> bool:
        try:
            i = self._ids.index(item_id)
        except ValueError:
            return False
        del self._ids[i], self._vectors[i], self._payloads[i]
        self._matrix = None
        return True

    def payload(self, item_id: Hashable) -> Any:
        return self._payloads[self._ids.index(item_id)]

    def items(self) -> list[tuple[Hashable, Any]]:
        return list(zip(self._ids, self._payloads))

    # ------------------------------------------------------------------ search
    def _ensure_matrix(self) -> np.ndarray:
        if self._matrix is None:
            dims = self.dimensions or (len(self._vectors[0]) if self._vectors else 0)
            rows = []
            for v in self._vectors:
                row = np.zeros(dims, dtype=np.float32)
                n = min(dims, len(v))
                row[:n] = v[:n]
                rows.append(row)
            m = np.vstack(rows) if rows else np.zeros((0, dims), dtype=np.float32)
            norms = np.linalg.norm(m, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            self._matrix = m / norms
        return self._matrix

    def scores(self, query_vec: list[float]) -> np.ndarray:
        """Cosine similarity of ``query_vec`` against every row (same order as :meth:`items`)."""
        if not self._ids:
            return np.zeros(0, dtype=np.float32)
        m = self._ensure_matrix()
        q = np.zeros(m.shape[1], dtype=np.float32)
        n = min(len(q), len(query_vec))
        q[:n] = query_vec[:n]
        qn = np.linalg.norm(q)
        if qn == 0:
            return np.zeros(len(self._ids), dtype=np.float32)
        return m @ (q / qn)

    def search(self, query_vec: list[float], top_k: int = 5, min_score: float = 0.0) -> list[Hit]:
        """Top-``k`` rows by cosine similarity, best first, dropping anything below ``min_score``."""
        sims = self.scores(query_vec)
        return self._rank(sims, top_k, min_score)

    def hybrid_search(
        self,
        query: str,
        query_vec: list[float],
        top_k: int = 5,
        min_score: float = 0.0,
        text_of: Any = None,
        vector_weight: float = 0.5,
    ) -> list[Hit]:
        """Blend cosine and keyword overlap: ``w * cosine + (1 - w) * keyword``.

        ``text_of(payload) -> str`` extracts the searchable text; by default the payload is
        used as-is when it is a string, otherwise its ``content``/``text`` attribute or key.
        """
        if not self._ids:
            return []
        sims = self.scores(query_vec)
        extract = text_of or _default_text
        kw = np.array([keyword_score(query, extract(p)) for p in self._payloads], dtype=np.float32)
        w = min(1.0, max(0.0, vector_weight))
        blended = w * np.clip(sims, 0.0, 1.0) + (1.0 - w) * kw
        return self._rank(blended, top_k, min_score)

    def _rank(self, sims: np.ndarray, top_k: int, min_score: float) -> list[Hit]:
        if sims.size == 0 or top_k <= 0:
            return []
        order = np.argsort(-sims, kind="stable")[: max(top_k, 0)]
        hits: list[Hit] = []
        for i in order:
            s = float(sims[i])
            if s < min_score:
                continue
            hits.append(Hit(id=self._ids[i], score=s, payload=self._payloads[i]))
        return hits


def _default_text(payload: Any) -> str:
    if payload is None:
        return ""
    if isinstance(payload, str):
        return payload
    if isinstance(payload, dict):
        return str(payload.get("content") or payload.get("text") or "")
    return str(getattr(payload, "content", None) or getattr(payload, "text", None) or "")


__all__ = ["Hit", "VectorIndex", "keyword_score", "tokenize"]
