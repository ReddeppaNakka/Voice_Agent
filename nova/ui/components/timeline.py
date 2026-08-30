"""Tool Execution Timeline: operational steps of the current turn (never chain-of-thought)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from nova.ui.components.status_panel import section_label
from nova.ui.state.view_model import TimelineEntry
from nova.ui.themes.tokens import DARK, Theme

_KIND_COLOUR_KEY = {
    "listening": "accent",
    "transcribing": "accent",
    "understanding": "accent",
    "tool": "secondary",
    "done": "success",
    "failed": "danger",
    "error": "danger",
    "speaking": "secondary",
    "interrupted": "warning",
    "confirmation": "warning",
    "wake_word": "accent",
}


class TimelineWidget(QFrame):
    """Vertical list of :class:`TimelineEntry` rows with timestamp, dot and label."""

    def __init__(self, theme: Theme = DARK, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Panel")
        self._theme = theme
        self._entries: list[TimelineEntry] = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)
        outer.addWidget(section_label("Tool Execution Timeline"))
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._body = QWidget()
        self._rows = QVBoxLayout(self._body)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(4)
        self._rows.addStretch(1)
        self._scroll.setWidget(self._body)
        outer.addWidget(self._scroll, 1)
        self._empty = QLabel("Waiting for activity")
        self._empty.setProperty("role", "muted")
        self._rows.insertWidget(0, self._empty)

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        entries = list(self._entries)
        self.clear()
        for e in entries:
            self.add_entry(e)

    def clear(self) -> None:
        self._entries.clear()
        while self._rows.count() > 1:
            item = self._rows.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._empty = QLabel("Waiting for activity")
        self._empty.setProperty("role", "muted")
        self._rows.insertWidget(0, self._empty)

    def add_entry(self, entry: TimelineEntry) -> None:
        if not self._entries and self._empty is not None:
            self._empty.hide()
        self._entries.append(entry)
        colour = getattr(self._theme, _KIND_COLOUR_KEY.get(entry.kind, "text_muted"))
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 2, 0, 2)
        h.setSpacing(10)
        ts = QLabel(entry.time_text)
        ts.setProperty("role", "muted")
        ts.setStyleSheet(f"font-family: {self._theme.mono_family}; font-size: 11px;")
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {colour}; font-size: 10px;")
        label = QLabel(entry.label)
        label.setWordWrap(True)
        if entry.kind == "tool":
            label.setStyleSheet(f"font-family: {self._theme.mono_family};")
        if entry.detail:
            label.setToolTip(entry.detail)
        h.addWidget(ts)
        h.addWidget(dot)
        h.addWidget(label, 1)
        self._rows.insertWidget(self._rows.count() - 1, row)
        bar = self._scroll.verticalScrollBar()
        bar.setValue(bar.maximum())


__all__ = ["TimelineWidget"]
