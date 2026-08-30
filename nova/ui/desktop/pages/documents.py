"""Documents page: index a folder, show indexed files, search chunks with sources.

The RAG service is built by ``container.rag``; the page relies on a small surface:
``index_directory(path) -> int | list``, ``search(query, top_k=...) -> list`` where each hit
exposes ``content``/``text``, ``source``/``path``/``title`` and ``score``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLineEdit, QPushButton, QTextEdit, QWidget

from nova.ui.desktop.pages.common import BasePage, button_row, fill_table, getv, make_table


class DocumentsPage(BasePage):
    title = "Documents"

    def __init__(self, container: Any, parent: QWidget | None = None) -> None:
        super().__init__(container, parent)
        self.header("Documents", "Local retrieval over your own files. Nothing is uploaded anywhere.")
        index_btn = QPushButton("Index folder…")
        index_btn.setProperty("kind", "primary")
        index_btn.clicked.connect(self._index_folder)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        self.layout_.addLayout(button_row(index_btn, refresh))
        self.table = make_table(["ID", "Title", "Path", "Type", "Size", "Indexed"])
        self.table.setMaximumHeight(240)
        self.layout_.addWidget(self.table)

        search_row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Search your documents…")
        self.query.returnPressed.connect(self._search)
        go = QPushButton("Search")
        go.clicked.connect(self._search)
        search_row.addWidget(self.query, 1)
        search_row.addWidget(go)
        self.layout_.addLayout(search_row)
        self.results = QTextEdit()
        self.results.setReadOnly(True)
        self.layout_.addWidget(self.results, 1)
        self.layout_.addWidget(self._status)

    def refresh(self) -> None:
        rows = self.guarded(lambda: self.container.repos.documents.all(order="indexed_at DESC", limit=500), "Could not load documents") or []
        fill_table(
            self.table,
            (
                (d["id"], d.get("title"), d.get("path"), d.get("mime"), _human_size(d.get("size_bytes")), str(d.get("indexed_at", ""))[:16])
                for d in rows
            ),
        )
        chunks = self.guarded(lambda: self.container.repos.documents.count(), "") or 0
        self.set_status(f"{len(rows)} document(s) indexed" if chunks else "No documents indexed yet.")

    def _index_folder(self) -> None:
        start = str(self.container.config.paths.documents_dir)
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder to index", start)
        if not folder:
            return
        self.set_status(f"Indexing {folder}…")
        result = self.guarded(lambda: self.container.rag.index_directory(Path(folder)), "Indexing failed")
        if result is not None:
            count = len(result) if isinstance(result, (list, tuple)) else result
            self.set_status(f"Indexed {count} file(s) from {folder}")
            self.refresh()

    def _search(self) -> None:
        q = self.query.text().strip()
        if not q:
            return
        hits = self.guarded(lambda: self.container.rag.search(q, top_k=self.container.config.rag.top_k), "Search failed")
        if hits is None:
            return
        if not hits:
            self.results.setPlainText("No matching chunks.")
            return
        blocks = []
        for i, h in enumerate(hits, 1):
            payload = getv(h, "payload", h)
            text = getv(payload, "content", None) or getv(payload, "text", "") or ""
            source = getv(payload, "source", None) or getv(payload, "title", None) or getv(payload, "path", "") or "unknown"
            score = getv(h, "score", None)
            score_txt = f"  (score {float(score):.2f})" if isinstance(score, (int, float)) else ""
            blocks.append(f"#{i}  Source: {Path(str(source)).name}{score_txt}\n{text}\n")
        self.results.setPlainText("\n".join(blocks))


def _human_size(n: Any) -> str:
    try:
        size = float(n or 0)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


__all__ = ["DocumentsPage"]
