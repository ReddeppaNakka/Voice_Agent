"""Dashboard: voice area, conversation, and the right-hand status column."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from nova.ui.components.chat_view import ChatView
from nova.ui.components.orb import OrbWidget
from nova.ui.components.status_panel import StatusPanel
from nova.ui.components.tasks_panel import RemindersPanel, TasksPanel
from nova.ui.components.timeline import TimelineWidget
from nova.ui.state.view_model import ChatMessage, HealthEntry, TimelineEntry, UiState
from nova.ui.themes.tokens import Theme


class DashboardPage(QWidget):
    """Emits ``send_text(str)``, ``talk_requested()`` and ``stop_requested()``."""

    title = "Dashboard"
    send_text = Signal(str)
    talk_requested = Signal()
    stop_requested = Signal()
    task_completed = Signal(int)

    def __init__(self, container: Any, theme: Theme, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.container = container
        self._theme = theme
        root = QHBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(16)

        # ------------------------------------------------------------ centre column
        centre = QVBoxLayout()
        centre.setSpacing(12)
        voice = QFrame()
        voice.setObjectName("Panel")
        vl = QVBoxLayout(voice)
        vl.setContentsMargins(20, 18, 20, 18)
        vl.setSpacing(10)
        self.orb = OrbWidget(theme)
        vl.addWidget(self.orb, 0, Qt.AlignmentFlag.AlignHCenter)
        self.state_label = QLabel("Idle")
        self.state_label.setProperty("role", "state")
        self.state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vl.addWidget(self.state_label)
        self.transcript = QLabel("")
        self.transcript.setProperty("role", "muted")
        self.transcript.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.transcript.setWordWrap(True)
        self.transcript.setMinimumHeight(20)
        vl.addWidget(self.transcript)
        controls = QHBoxLayout()
        controls.addStretch(1)
        self.talk_button = QPushButton("Talk")
        self.talk_button.setProperty("kind", "talk")
        self.talk_button.setToolTip("Push to talk: listen once, then respond")
        self.talk_button.clicked.connect(self.talk_requested.emit)
        self.stop_button = QPushButton("Stop")
        self.stop_button.setProperty("kind", "danger")
        self.stop_button.setToolTip("Interrupt Nova while it is speaking")
        self.stop_button.clicked.connect(self.stop_requested.emit)
        self.stop_button.setEnabled(False)
        controls.addWidget(self.talk_button)
        controls.addWidget(self.stop_button)
        controls.addStretch(1)
        vl.addLayout(controls)
        centre.addWidget(voice)

        self.chat = ChatView(theme)
        centre.addWidget(self.chat, 1)

        ask = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setProperty("role", "ask")
        self.input.setPlaceholderText("Ask Nova anything…")
        self.input.returnPressed.connect(self._submit)
        self.send_button = QPushButton("Send")
        self.send_button.setProperty("kind", "primary")
        self.send_button.clicked.connect(self._submit)
        ask.addWidget(self.input, 1)
        ask.addWidget(self.send_button)
        centre.addLayout(ask)
        root.addLayout(centre, 1)

        # ------------------------------------------------------------ right column
        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setFixedWidth(320)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        right_body = QWidget()
        right = QVBoxLayout(right_body)
        right.setContentsMargins(0, 0, 4, 0)
        right.setSpacing(12)
        self.status_panel = StatusPanel(theme)
        self.timeline = TimelineWidget(theme)
        self.timeline.setMinimumHeight(220)
        self.tasks_panel = TasksPanel(theme)
        self.tasks_panel.task_completed.connect(self.task_completed.emit)
        self.reminders_panel = RemindersPanel()
        right.addWidget(self.status_panel)
        right.addWidget(self.timeline, 1)
        right.addWidget(self.tasks_panel)
        right.addWidget(self.reminders_panel)
        right.addStretch(0)
        right_scroll.setWidget(right_body)
        root.addWidget(right_scroll)

    # ------------------------------------------------------------------ actions
    def _submit(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        self.send_text.emit(text)

    def set_busy(self, busy: bool) -> None:
        self.send_button.setEnabled(not busy)
        self.talk_button.setEnabled(not busy)

    # ------------------------------------------------------------------ binding from UiState
    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.orb.set_theme(theme)
        self.chat.set_theme(theme)
        self.status_panel.set_theme(theme)
        self.timeline.set_theme(theme)
        self.tasks_panel.set_theme(theme)

    def apply_state(self, state: UiState) -> None:
        """Full repaint from a :class:`UiState` (used at startup)."""
        self.set_agent_state(state.agent_state, state.state_text)
        self.transcript.setText(state.transcript)
        self.status_panel.set_all(state.health)
        self.timeline.clear()
        for e in state.timeline:
            self.timeline.add_entry(e)
        self.chat.clear()
        for m in state.messages:
            self.chat.add_message(m)

    def set_agent_state(self, state: str, text: str) -> None:
        self.orb.set_state(state)
        self.state_label.setText(text)
        self.stop_button.setEnabled(state in {"speaking", "thinking", "executing"})

    def set_transcript(self, text: str) -> None:
        self.transcript.setText(text)

    def add_timeline(self, entry: TimelineEntry) -> None:
        self.timeline.add_entry(entry)

    def clear_timeline(self) -> None:
        self.timeline.clear()
        self.transcript.setText("")

    def add_message(self, message: ChatMessage) -> None:
        self.chat.add_message(message)

    def update_streaming(self, text: str) -> None:
        self.chat.update_streaming(text)

    def discard_streaming(self) -> None:
        self.chat.discard_streaming()

    def update_health(self, entry: HealthEntry) -> None:
        self.status_panel.update_health(entry)

    def refresh(self) -> None:
        """Reload tasks and reminders from the repositories."""
        try:
            self.tasks_panel.set_tasks(self.container.repos.tasks.open_tasks(limit=12))
            self.reminders_panel.set_reminders(self.container.repos.reminders.pending())
        except Exception:  # noqa: BLE001 - database unavailable; panels stay empty
            self.tasks_panel.set_tasks([])
            self.reminders_panel.set_reminders([])


__all__ = ["DashboardPage"]
