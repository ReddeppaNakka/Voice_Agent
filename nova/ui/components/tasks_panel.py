"""Today's Focus (open tasks) and Upcoming Reminders panels for the dashboard."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from nova.ui.components.status_panel import section_label
from nova.ui.themes.tokens import DARK, Theme

_PRIORITY_KEY = {"high": "danger", "medium": "warning", "low": "text_muted"}


def _clear_layout(layout: QVBoxLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.deleteLater()


def _fmt_when(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return dt.astimezone().strftime("%a %d %b, %H:%M")
    except ValueError:
        return str(iso)


class TasksPanel(QFrame):
    """Shows up to ``limit`` open tasks; ticking a checkbox emits ``task_completed(id)``."""

    task_completed = Signal(int)

    def __init__(self, theme: Theme = DARK, limit: int = 6, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Panel")
        self._theme = theme
        self._limit = limit
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        layout.addWidget(section_label("Today's Focus"))
        self._rows = QVBoxLayout()
        self._rows.setSpacing(6)
        layout.addLayout(self._rows)

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme

    def set_tasks(self, tasks: list[dict[str, Any]]) -> None:
        _clear_layout(self._rows)
        if not tasks:
            empty = QLabel("No open tasks. Say \"add a task\" to create one.")
            empty.setProperty("role", "muted")
            empty.setWordWrap(True)
            self._rows.addWidget(empty)
            return
        for task in tasks[: self._limit]:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(8)
            box = QCheckBox(str(task.get("title", "")))
            box.setChecked(False)
            box.toggled.connect(lambda checked, tid=int(task["id"]): checked and self.task_completed.emit(tid))
            prio = str(task.get("priority") or "medium").lower()
            tag = QLabel(prio)
            colour = getattr(self._theme, _PRIORITY_KEY.get(prio, "text_muted"))
            tag.setStyleSheet(f"color: {colour}; font-size: 11px; font-weight: 600;")
            tag.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            h.addWidget(box, 1)
            h.addWidget(tag)
            due = task.get("due_date")
            if due:
                box.setToolTip(f"Due {_fmt_when(due)}")
            self._rows.addWidget(row)


class RemindersPanel(QFrame):
    """Lists pending reminders from the repository plus reminders fired during this session."""

    def __init__(self, limit: int = 6, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Panel")
        self._limit = limit
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        layout.addWidget(section_label("Upcoming Reminders"))
        self._rows = QVBoxLayout()
        self._rows.setSpacing(6)
        layout.addLayout(self._rows)

    def set_reminders(self, reminders: list[dict[str, Any]]) -> None:
        _clear_layout(self._rows)
        if not reminders:
            empty = QLabel("Nothing scheduled.")
            empty.setProperty("role", "muted")
            self._rows.addWidget(empty)
            return
        for r in reminders[: self._limit]:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            text = QLabel(str(r.get("text", "")))
            text.setWordWrap(True)
            when = QLabel(_fmt_when(r.get("due_at")))
            when.setProperty("role", "muted")
            when.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            h.addWidget(text, 1)
            h.addWidget(when)
            self._rows.addWidget(row)


__all__ = ["TasksPanel", "RemindersPanel"]
