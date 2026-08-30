"""System Status panel: one coloured dot per subsystem."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QVBoxLayout, QWidget

from nova.ui.state.view_model import DEFAULT_HEALTH_NAMES, HealthEntry
from nova.ui.themes.tokens import DARK, Theme


def section_label(text: str) -> QLabel:
    """Small uppercase section heading used across panels."""
    label = QLabel(text.upper())
    label.setProperty("role", "section")
    return label


class StatusPanel(QFrame):
    """Grid of subsystem rows: dot, name, state text. Fed by HEALTH events or ``Diagnostics.health()``."""

    def __init__(self, theme: Theme = DARK, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Panel")
        self._theme = theme
        self._rows: dict[str, tuple[QLabel, QLabel, QLabel]] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        layout.addWidget(section_label("System Status"))
        self._grid = QGridLayout()
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(6)
        self._grid.setColumnStretch(1, 1)
        layout.addLayout(self._grid)
        for name in DEFAULT_HEALTH_NAMES:
            self._ensure_row(name)

    def _ensure_row(self, name: str) -> tuple[QLabel, QLabel, QLabel]:
        if name in self._rows:
            return self._rows[name]
        row = len(self._rows)
        dot = QLabel("●")
        dot.setFixedWidth(14)
        dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel(name)
        state = QLabel("unknown")
        state.setProperty("role", "muted")
        state.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._grid.addWidget(dot, row, 0)
        self._grid.addWidget(title, row, 1)
        self._grid.addWidget(state, row, 2)
        self._rows[name] = (dot, title, state)
        self._paint(name, "unknown", "")
        return self._rows[name]

    def _paint(self, name: str, state: str, detail: str) -> None:
        dot, title, label = self._rows[name]
        dot.setStyleSheet(f"color: {self._theme.health_color(state)}; font-size: 11px;")
        label.setText(state)
        tip = detail or state
        for w in (dot, title, label):
            w.setToolTip(tip)

    # ------------------------------------------------------------------ api
    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        for name, (_, _, label) in self._rows.items():
            self._paint(name, label.text(), label.toolTip())

    def update_health(self, entry: HealthEntry) -> None:
        self._ensure_row(entry.name)
        self._paint(entry.name, entry.state, entry.detail)

    def set_all(self, entries: dict[str, HealthEntry]) -> None:
        for entry in entries.values():
            self.update_health(entry)


__all__ = ["StatusPanel", "section_label"]
