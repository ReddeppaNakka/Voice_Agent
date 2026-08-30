"""Memory page: inspect, add and forget long-term memories (``container.memory``)."""
from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPushButton, QWidget

from nova.ui.desktop.pages.common import BasePage, button_row, fill_table, getv, make_table

CATEGORIES = ("fact", "preference", "project", "goal", "person", "other")


class MemoryPage(BasePage):
    title = "Memory"

    def __init__(self, container: Any, parent: QWidget | None = None) -> None:
        super().__init__(container, parent)
        self.header("Memory", "What Nova remembers about you. Forgetting is immediate and local.")
        add_row = QHBoxLayout()
        self.new_text = QLineEdit()
        self.new_text.setPlaceholderText("Remember that…")
        self.new_text.returnPressed.connect(self._add)
        self.category = QComboBox()
        self.category.addItems(CATEGORIES)
        add = QPushButton("Add memory")
        add.setProperty("kind", "primary")
        add.clicked.connect(self._add)
        add_row.addWidget(self.new_text, 1)
        add_row.addWidget(self.category)
        add_row.addWidget(add)
        self.layout_.addLayout(add_row)

        self.table = make_table(["ID", "Category", "Importance", "Content", "Source", "Updated"])
        self.layout_.addWidget(self.table, 1)
        forget = QPushButton("Forget selected")
        forget.setProperty("kind", "danger")
        forget.clicked.connect(self._forget)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        self.layout_.addLayout(button_row(forget, refresh))
        self.layout_.addWidget(self._status)

    def refresh(self) -> None:
        memories = self.guarded(lambda: self.container.memory.list_all(), "Memory store unavailable") or []
        fill_table(
            self.table,
            (
                (
                    getv(m, "id"), getv(m, "category", "fact"), f"{float(getv(m, 'importance', 0.5) or 0):.2f}",
                    getv(m, "content", ""), getv(m, "source", "") or "", str(getv(m, "updated_at", "") or "")[:16],
                )
                for m in memories
            ),
        )
        self.set_status(f"{len(memories)} memor{'y' if len(memories) == 1 else 'ies'}")

    def _selected_id(self) -> int | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        return int(item.text()) if item and item.text().isdigit() else None

    def _add(self) -> None:
        text = self.new_text.text().strip()
        if not text:
            return
        category = self.category.currentText()

        def _remember() -> Any:
            try:
                return self.container.memory.remember(text, category=category)
            except TypeError:
                return self.container.memory.remember(text)

        if self.guarded(_remember, "Could not save memory") is not None:
            self.new_text.clear()
            self.refresh()

    def _forget(self) -> None:
        mid = self._selected_id()
        if mid is None:
            self.set_status("Select a memory first.")
            return
        if self.guarded(lambda: self.container.memory.forget(memory_id=mid), "Could not forget memory") is not None:
            self.refresh()


__all__ = ["MemoryPage"]
