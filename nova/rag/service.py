"""RAG facade: indexing, retrieval, citations and sandboxed file discovery.

Everything is local; nothing here touches the network. Indexing is lazy: the retriever is
(re)loaded on first search and invalidated whenever the index changes.
"""
from __future__ import annotations

import difflib
import os
import re
from pathlib import Path
from typing import Any

from nova.app.config import NovaConfig
from nova.logging.logger import get_logger
from nova.memory.embeddings import Embedder
from nova.rag.citation import format_citations
from nova.rag.document_loader import DEFAULT_MAX_BYTES, LoadedDocument, UnsupportedDocument, load_document
from nova.rag.indexer import SKIP_DIRS, DocumentIndexer, IndexReport
from nova.rag.retriever import RetrievedChunk, Retriever
from nova.security.sandbox import PathGuard, SandboxViolation
from nova.storage.repositories.core import DocumentRepository

log = get_logger(__name__)

_WORD_RE = re.compile(r"[a-z0-9]+")


class RAGService:
    """Document indexing and retrieval for the agent."""

    def __init__(self, config: NovaConfig, doc_repo: DocumentRepository, embedder: Embedder, path_guard: PathGuard) -> None:
        self.config = config
        self.repo = doc_repo
        self.embedder = embedder
        self.path_guard = path_guard
        self.indexer = DocumentIndexer(doc_repo, embedder, config.rag.chunk_size, config.rag.chunk_overlap, DEFAULT_MAX_BYTES)
        self.retriever = Retriever(doc_repo, embedder)

    # ------------------------------------------------------------------ locations
    def document_dirs(self) -> list[Path]:
        dirs = [Path(self.config.paths.documents_dir)] + [Path(p) for p in self.config.rag.extra_document_dirs]
        out: list[Path] = []
        for d in dirs:
            d = d.expanduser()
            if d not in out:
                out.append(d)
        return out

    # ------------------------------------------------------------------ indexing
    def index_all(self) -> dict[str, Any]:
        """Index every document directory; returns a summary dict."""
        reports: list[IndexReport] = []
        for d in self.document_dirs():
            if not d.is_dir():
                continue
            if not self.path_guard.is_allowed(d):
                log.warning("document dir %s is outside the sandbox; skipped", d)
                continue
            reports.extend(self.indexer.index_directory(d, recursive=True))
        self.retriever.invalidate()
        return self._summary(reports)

    def index_path(self, path: Path | str, recursive: bool = True) -> dict[str, Any] | str:
        """Index a file or directory. Returns a summary dict, or an error string on sandbox violation."""
        try:
            resolved = self.path_guard.resolve(path)
        except SandboxViolation as e:
            log.warning("index_path refused: %s", e)
            return f"Can't index that location: {e}"
        if resolved.is_dir():
            reports = self.indexer.index_directory(resolved, recursive=recursive)
        elif resolved.is_file():
            reports = [self.indexer.index_file(resolved)]
        else:
            return f"Can't index '{resolved}': it does not exist."
        self.retriever.invalidate()
        return self._summary(reports)

    def remove(self, path: Path | str) -> bool:
        ok = self.indexer.remove(path)
        if ok:
            self.retriever.invalidate()
        return ok

    @staticmethod
    def _summary(reports: list[IndexReport]) -> dict[str, Any]:
        indexed = [r for r in reports if r.indexed]
        unchanged = [r for r in reports if r.skipped_reason == "unchanged"]
        skipped = [r for r in reports if r.skipped_reason not in (None, "unchanged")]
        return {
            "files_seen": len(reports),
            "indexed": len(indexed),
            "unchanged": len(unchanged),
            "skipped": len(skipped),
            "chunks": sum(r.chunks for r in indexed),
            "skipped_files": {str(r.path): r.skipped_reason for r in skipped},
            "indexed_files": [str(r.path) for r in indexed],
        }

    # ------------------------------------------------------------------ retrieval
    def search(self, query: str, top_k: int | None = None, min_score: float | None = None) -> list[RetrievedChunk]:
        if not self.config.rag.enabled:
            return []
        return self.retriever.search(
            query, top_k=top_k or self.config.rag.top_k,
            min_score=self.config.rag.min_score if min_score is None else min_score,
        )

    def context_for(self, query: str, top_k: int | None = None, max_chars: int = 6000) -> tuple[str, list[str]]:
        """Prompt-ready context plus its citations (``("", [])`` when nothing relevant)."""
        chunks = self.search(query, top_k=top_k)
        if not chunks:
            return "", []
        blocks: list[str] = []
        used = 0
        for i, c in enumerate(chunks, start=1):
            block = f"[{i}] From {c.path.name} (part {c.chunk_index + 1}):\n{c.content.strip()}"
            if used + len(block) > max_chars and blocks:
                break
            blocks.append(block)
            used += len(block)
        return "\n\n".join(blocks), format_citations(chunks[: len(blocks)])

    # ------------------------------------------------------------------ files
    def find_files(self, query: str, roots: list[Path | str] | None = None, limit: int = 10, max_entries: int = 50_000) -> list[Path]:
        """Fast filename search (substring + fuzzy) across document dirs and any allowed ``roots``."""
        q = query.strip().lower()
        if not q:
            return []
        q_norm = _normalise_name(q)
        q_words = set(_WORD_RE.findall(q))
        search_roots: list[Path] = []
        for r in self.document_dirs() + [Path(x) for x in (roots or [])]:
            try:
                resolved = self.path_guard.resolve(r)
            except SandboxViolation:
                log.debug("find_files: root %s not allowed", r)
                continue
            if resolved.is_dir() and resolved not in search_roots:
                search_roots.append(resolved)

        scored: list[tuple[float, Path]] = []
        seen = 0
        for root in search_roots:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS]
                for name in filenames:
                    seen += 1
                    if seen > max_entries:
                        break
                    if name.startswith("."):
                        continue
                    score = _name_score(name, q, q_norm, q_words)
                    if score > 0:
                        scored.append((score, Path(dirpath) / name))
                if seen > max_entries:
                    break
        scored.sort(key=lambda t: (-t[0], len(str(t[1])), str(t[1]).lower()))
        out: list[Path] = []
        for _, p in scored:
            if self.path_guard.is_allowed(p):
                out.append(p)
            if len(out) >= limit:
                break
        return out

    def summarize_source(self, path: Path | str) -> LoadedDocument:
        """Load a document (path-guarded) for the LLM to summarise.

        Raises :class:`SandboxViolation` or :class:`UnsupportedDocument`.
        """
        resolved = self.path_guard.resolve(path)
        return load_document(resolved)

    # ------------------------------------------------------------------ status
    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.config.rag.enabled,
            "documents": self.repo.count(),
            "chunks": self._chunk_count(),
            "embedder": self.embedder.name,
            "dimensions": self.embedder.dimensions,
            "document_dirs": [str(d) for d in self.document_dirs()],
            "index_loaded": self.retriever._loaded,
        }

    def _chunk_count(self) -> int:
        row = self.repo.db.fetchone("SELECT COUNT(*) AS n FROM document_chunks")
        return int(row["n"]) if row else 0


def _normalise_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def _name_score(name: str, q: str, q_norm: str, q_words: set[str]) -> float:
    """0 when unrelated; higher for exact/substring/word/fuzzy matches on the file name."""
    low = name.lower()
    stem = Path(low).stem
    if low == q or stem == q:
        return 3.0
    if q in low:
        return 2.0 + (len(q) / max(len(low), 1)) * 0.5
    n_norm = _normalise_name(low)
    if q_norm and q_norm in n_norm:
        return 1.8
    n_words = set(_WORD_RE.findall(low))
    if q_words and n_words:
        overlap = len(q_words & n_words) / len(q_words)
        if overlap >= 0.5:
            return 1.0 + overlap
    ratio = difflib.SequenceMatcher(None, q_norm, _normalise_name(stem)).ratio()
    return ratio if ratio >= 0.72 else 0.0


__all__ = ["RAGService", "UnsupportedDocument", "SandboxViolation"]
