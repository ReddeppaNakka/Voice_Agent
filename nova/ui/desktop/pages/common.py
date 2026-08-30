"""Shared helpers for desktop pages."""
from __future__ import annotations

from typing import Any, Callable, Iterable

from PySide6.QtWidgets import QHBoxLayout, QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget


class BasePage(QWidget):
    """A page with a title row and a ``refresh`` hook the main window calls on navigation."""

    title: str = ""

    def __init__(self, container: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.container = container
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(24, 20, 24, 20)
        self.layout_.setSpacing(14)
        self._status = QLabel("")
        self._status.setProperty("role", "muted")
        self._status.setWordWrap(True)

    def header(self, title: str, subtitle: str = "") -> None:
        row = QVBoxLayout()
        t = QLabel(title)
        t.setProperty("role", "title")
        row.addWidget(t)
        if subtitle:
            s = QLabel(subtitle)
            s.setProperty("role", "muted")
            s.setWordWrap(True)
            row.addWidget(s)
        self.layout_.addLayout(row)

    def set_status(self, text: str, error: bool = False) -> None:
        self._status.setText(text)
        self._status.setProperty("role", "error" if error else "muted")
        self._status.style().unpolish(self._status)
        self._status.style().polish(self._status)

    def refresh(self) -> None:
        """Reload data from the container. Subclasses override."""

    def guarded(self, action: Callable[[], Any], failure: str) -> Any:
        """Run ``action``; on exception show ``failure`` in the status line and return ``None``."""
        try:
            return action()
        except Exception as e:  # noqa: BLE001 - UI must keep working when a subsystem is unavailable
            self.set_status(f"{failure}: {e}", error=True)
            return None


def make_table(headers: Iterable[str]) -> QTableWidget:
    headers = list(headers)
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    return table


def fill_table(table: QTableWidget, rows: Iterable[Iterable[Any]]) -> None:
    table.setRowCount(0)
    for row in rows:
        r = table.rowCount()
        table.insertRow(r)
        for c, value in enumerate(row):
            item = QTableWidgetItem("" if value is None else str(value))
            table.setItem(r, c, item)
    table.resizeColumnsToContents()


def button_row(*widgets: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    for w in widgets:
        row.addWidget(w)
    row.addStretch(1)
    return row


def getv(obj: Any, name: str, default: Any = None) -> Any:
    """Read ``name`` from a dict or an object."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


__all__ = ["BasePage", "make_table", "fill_table", "button_row", "getv"]
