"""Long-term memory: persistent facts about the user backed by :class:`MemoryRepository`.

Vectors are stored alongside each row and mirrored in an in-memory
:class:`~nova.memory.retrieval.VectorIndex` so recall never hits the network and needs no
external vector database.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nova.logging.logger import get_logger
from nova.memory.embeddings import Embedder, cosine, from_blob, to_blob
from nova.memory.retrieval import Hit, VectorIndex
from nova.storage.repositories.core import MemoryRepository

log = get_logger(__name__)

DEDUPE_THRESHOLD = 0.92


class MemoryCategory:
    """Well-known memory categories (free-form strings are also accepted)."""

    FACT = "fact"
    PREFERENCE = "preference"
    PROJECT = "project"
    GOAL = "goal"
    PERSON = "person"
    OTHER = "other"
    ALL = (FACT, PREFERENCE, PROJECT, GOAL, PERSON, OTHER)

    @classmethod
    def normalise(cls, value: str | None) -> str:
        v = (value or cls.FACT).strip().lower()
        return v if v in cls.ALL else cls.OTHER


@dataclass
class Memory:
    """A single remembered statement."""

    id: int
    content: str
    category: str = MemoryCategory.FACT
    importance: float = 0.5
    source: str | None = None
    created_at: str = ""
    updated_at: str = ""

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Memory":
        return cls(
            id=int(row["id"]), content=str(row["content"]), category=str(row.get("category") or "fact"),
            importance=float(row.get("importance") or 0.5), source=row.get("source"),
            created_at=str(row.get("created_at") or ""), updated_at=str(row.get("updated_at") or ""),
        )


class LongTermMemory:
    """CRUD + similarity search over persisted memories."""

    def __init__(self, repo: MemoryRepository, embedder: Embedder, dedupe_threshold: float = DEDUPE_THRESHOLD) -> None:
        self.repo = repo
        self.embedder = embedder
        self.dedupe_threshold = dedupe_threshold
        self.index = VectorIndex(embedder.dimensions)
        self._vectors: dict[int, list[float]] = {}
        self.reload()

    # ------------------------------------------------------------------ index
    def reload(self) -> int:
        """Rebuild the vector index from the repository; re-embeds rows whose vector is missing/stale."""
        self.index.clear()
        self._vectors.clear()
        for row in self.repo.active(limit=5000):
            mem = Memory.from_row(row)
            vec = from_blob(row.get("embedding"))
            if len(vec) != self.embedder.dimensions:
                vec = self.embedder.embed_one(mem.content)
                self.repo.update_content(mem.id, mem.content, embedding=to_blob(vec))
            self._index_row(mem, vec)
        return len(self.index)

    def _index_row(self, mem: Memory, vec: list[float]) -> None:
        self.index.add(mem.id, vec, mem)
        self._vectors[mem.id] = vec

    # ------------------------------------------------------------------ CRUD
    def get(self, memory_id: int) -> Memory | None:
        row = self.repo.get(memory_id)
        if not row or row.get("deleted_at"):
            return None
        return Memory.from_row(row)

    def add(self, content: str, category: str = MemoryCategory.FACT, importance: float = 0.5, source: str | None = None) -> Memory:
        """Insert a memory, or update the existing near-duplicate (cosine > threshold)."""
        content = " ".join(content.split())
        category = MemoryCategory.normalise(category)
        importance = float(min(1.0, max(0.0, importance)))
        vec = self.embedder.embed_one(content)
        dup = self._find_duplicate(content, vec)
        if dup is not None:
            log.debug("memory dedupe: updating #%s", dup.id)
            return self.update(dup.id, content, importance=max(importance, dup.importance), embedding=vec)
        row_id = self.repo.add(content, category=category, importance=importance, embedding=to_blob(vec), source=source)
        mem = Memory.from_row(self.repo.get(row_id) or {"id": row_id, "content": content, "category": category, "importance": importance, "source": source})
        self._index_row(mem, vec)
        return mem

    def _find_duplicate(self, content: str, vec: list[float]) -> Memory | None:
        lowered = content.lower()
        for mem_id, payload in self.index.items():
            mem: Memory = payload
            if mem.content.lower() == lowered:
                return mem
            if cosine(vec, self._vectors.get(mem_id, [])) > self.dedupe_threshold:
                return mem
        return None

    def update(self, memory_id: int, content: str, importance: float | None = None, embedding: list[float] | None = None) -> Memory:
        content = " ".join(content.split())
        vec = embedding if embedding is not None else self.embedder.embed_one(content)
        self.repo.update_content(memory_id, content, embedding=to_blob(vec), importance=importance)
        row = self.repo.get(memory_id)
        if row is None:
            raise KeyError(f"memory {memory_id} does not exist")
        mem = Memory.from_row(row)
        self._index_row(mem, vec)
        return mem

    def delete(self, memory_id: int) -> Memory | None:
        """Soft-delete a memory and drop it from the index; returns it if it existed."""
        mem = self.get(memory_id)
        if mem is None:
            return None
        self.repo.soft_delete(memory_id)
        self.index.remove(memory_id)
        self._vectors.pop(memory_id, None)
        return mem

    def list(self, category: str | None = None, limit: int = 500) -> list[Memory]:
        rows = [Memory.from_row(r) for r in self.repo.active(limit=limit)]
        if category:
            rows = [m for m in rows if m.category == category]
        return rows

    def latest(self) -> Memory | None:
        mems = self.list()
        return max(mems, key=lambda m: m.id) if mems else None

    # ------------------------------------------------------------------ search
    def search_text(self, needle: str, limit: int = 20) -> list[Memory]:
        """Plain substring search via SQL ``LIKE``."""
        return [Memory.from_row(r) for r in self.repo.search_text(needle, limit=limit)]

    def search(self, query: str, top_k: int = 5, min_score: float = 0.0, hybrid: bool = True) -> list[Hit]:
        """Vector (or hybrid vector+keyword) search returning ``Hit(id, score, payload=Memory)``."""
        if not len(self.index):
            return []
        qvec = self.embedder.embed_one(query)
        if hybrid:
            return self.index.hybrid_search(query, qvec, top_k=top_k, min_score=min_score, text_of=lambda m: m.content)
        return self.index.search(qvec, top_k=top_k, min_score=min_score)

    def __len__(self) -> int:
        return len(self.index)


__all__ = ["Memory", "MemoryCategory", "LongTermMemory", "DEDUPE_THRESHOLD"]
