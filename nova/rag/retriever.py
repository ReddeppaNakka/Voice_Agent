"""Hybrid retrieval over indexed document chunks."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from nova.memory.embeddings import Embedder, from_blob, to_blob
from nova.memory.retrieval import VectorIndex
from nova.storage.repositories.core import DocumentRepository


@dataclass
class RetrievedChunk:
    """A chunk returned by :meth:`Retriever.search`."""

    path: Path
    title: str
    content: str
    score: float
    chunk_index: int
    chunk_id: int = 0

    @property
    def file_name(self) -> str:
        return self.path.name


class Retriever:
    """Loads chunk vectors from the repository into a :class:`VectorIndex` and searches them."""

    def __init__(self, doc_repo: DocumentRepository, embedder: Embedder) -> None:
        self.repo = doc_repo
        self.embedder = embedder
        self.index = VectorIndex(embedder.dimensions)
        self._loaded = False

    def reload(self) -> int:
        """(Re)build the index from the database. Chunks with stale vectors are re-embedded."""
        self.index.clear()
        for row in self.repo.all_chunks():
            vec = from_blob(row.get("embedding"))
            if len(vec) != self.embedder.dimensions:
                vec = self.embedder.embed_one(row["content"])
                self.repo.db.execute("UPDATE document_chunks SET embedding = ? WHERE id = ?", (to_blob(vec), row["id"]))
            self.index.add(int(row["id"]), vec, row)
        self._loaded = True
        return len(self.index)

    def invalidate(self) -> None:
        """Mark the index stale so the next search reloads it."""
        self._loaded = False

    def ensure_loaded(self) -> None:
        if not self._loaded:
            self.reload()

    def __len__(self) -> int:
        self.ensure_loaded()
        return len(self.index)

    def search(self, query: str, top_k: int = 4, min_score: float = 0.0) -> list[RetrievedChunk]:
        """Hybrid (vector + keyword) search, best first."""
        self.ensure_loaded()
        if not query.strip() or not len(self.index):
            return []
        qvec = self.embedder.embed_one(query)
        hits = self.index.hybrid_search(query, qvec, top_k=top_k, min_score=min_score, text_of=lambda r: f"{r.get('title') or ''} {r['content']}")
        return [
            RetrievedChunk(
                path=Path(h.payload["path"]), title=str(h.payload.get("title") or Path(h.payload["path"]).stem),
                content=str(h.payload["content"]), score=h.score, chunk_index=int(h.payload["chunk_index"]),
                chunk_id=int(h.id),
            )
            for h in hits
        ]


__all__ = ["Retriever", "RetrievedChunk"]
