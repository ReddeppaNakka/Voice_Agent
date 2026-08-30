"""Turn files into embedded chunks stored in :class:`DocumentRepository`."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from nova.logging.logger import get_logger
from nova.memory.embeddings import Embedder, to_blob
from nova.rag.chunker import chunk_text
from nova.rag.document_loader import DEFAULT_MAX_BYTES, SUPPORTED_EXTENSIONS, UnsupportedDocument, load_document
from nova.storage.repositories.core import DocumentRepository

log = get_logger(__name__)

SKIP_DIRS: frozenset[str] = frozenset({
    "node_modules", "__pycache__", ".git", ".hg", ".svn", ".venv", "venv", "env", ".env", ".tox", ".mypy_cache",
    ".pytest_cache", ".idea", ".vscode", "dist", "build", "site-packages", ".cache", "target",
})


@dataclass
class IndexReport:
    """What happened to one file during indexing."""

    path: Path
    chunks: int = 0
    skipped_reason: str | None = None

    @property
    def indexed(self) -> bool:
        return self.skipped_reason is None


def content_hash(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def iter_files(root: Path, recursive: bool = True, extensions: Iterable[str] | None = None) -> Iterable[Path]:
    """Yield supported files under ``root`` skipping hidden and dependency directories."""
    exts = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in (extensions or SUPPORTED_EXTENSIONS)}
    root = Path(root)
    if root.is_file():
        if root.suffix.lower() in exts:
            yield root
        return
    if not root.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            p = Path(dirpath) / name
            if p.suffix.lower() in exts:
                yield p
        if not recursive:
            break


class DocumentIndexer:
    """Loads, chunks, embeds and stores documents. Unchanged files are skipped by hash."""

    def __init__(
        self, doc_repo: DocumentRepository, embedder: Embedder, chunk_size: int = 800, overlap: int = 120,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ) -> None:
        self.repo = doc_repo
        self.embedder = embedder
        self.chunk_size = chunk_size
        self.overlap = overlap
        self.max_bytes = max_bytes

    def index_file(self, path: Path | str, force: bool = False) -> IndexReport:
        p = Path(path)
        try:
            if not p.is_file():
                return IndexReport(p, skipped_reason="not a file")
            if p.stat().st_size > self.max_bytes:
                return IndexReport(p, skipped_reason="file too large")
            digest = content_hash(p.read_bytes())
            key = str(p.resolve())
            existing = self.repo.by_path(key)
            if existing and existing.get("content_hash") == digest and not force:
                return IndexReport(p, chunks=self._chunk_count(int(existing["id"])), skipped_reason="unchanged")
            doc = load_document(p, max_bytes=self.max_bytes)
        except UnsupportedDocument as e:
            return IndexReport(p, skipped_reason=str(e))
        except OSError as e:
            return IndexReport(p, skipped_reason=f"read error: {e}")

        pieces = chunk_text(doc.text, self.chunk_size, self.overlap)
        doc_id = self.repo.upsert(key, doc.title, digest, doc.mime, p.stat().st_size)
        if not pieces:
            return IndexReport(p, chunks=0, skipped_reason="empty document")
        vectors = self.embedder.embed(pieces)
        self.repo.add_chunks(doc_id, [(i, text, to_blob(vec)) for i, (text, vec) in enumerate(zip(pieces, vectors))])
        log.debug("indexed %s (%d chunks)", p.name, len(pieces))
        return IndexReport(p, chunks=len(pieces))

    def _chunk_count(self, document_id: int) -> int:
        row = self.repo.db.fetchone("SELECT COUNT(*) AS n FROM document_chunks WHERE document_id = ?", (document_id,))
        return int(row["n"]) if row else 0

    def index_directory(self, directory: Path | str, recursive: bool = True, extensions: Iterable[str] | None = None) -> list[IndexReport]:
        return [self.index_file(p) for p in iter_files(Path(directory), recursive=recursive, extensions=extensions)]

    def remove(self, path: Path | str) -> bool:
        p = Path(path)
        key = str(p.resolve()) if p.exists() else str(p)
        return self.repo.remove_by_path(key) or self.repo.remove_by_path(str(p))


__all__ = ["DocumentIndexer", "IndexReport", "content_hash", "iter_files", "SKIP_DIRS"]
