"""Modal confirmation dialog for risky tool actions."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QListWidget, QPushButton, QVBoxLayout, QWidget

from nova.security.confirmation import ConfirmationAnswer, ConfirmationRequest
from nova.ui.themes.tokens import DARK, Theme


class ConfirmationDialog(QDialog):
    """Shows risk badge, summary and impact list; returns a :class:`ConfirmationAnswer`."""

    def __init__(self, request: ConfirmationRequest, theme: Theme = DARK, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Nova needs your confirmation")
        self.setModal(True)
        self.setMinimumWidth(460)
        self.answer = ConfirmationAnswer.CANCELLED
        risk = getattr(request.risk, "name", str(request.risk))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)

        head = QHBoxLayout()
        badge = QLabel(risk.upper())
        badge.setStyleSheet(
            f"background-color: {theme.risk_color(risk)}; color: #0B0D12; font-weight: 700; font-size: 11px;"
            f"padding: 3px 9px; border-radius: 9px; letter-spacing: 1px;"
        )
        tool = QLabel(request.tool)
        tool.setStyleSheet(f"font-family: {theme.mono_family}; color: {theme.text_muted};")
        head.addWidget(badge)
        head.addWidget(tool)
        head.addStretch(1)
        layout.addLayout(head)

        summary = QLabel(request.summary)
        summary.setWordWrap(True)
        summary.setProperty("role", "title")
        layout.addWidget(summary)

        if request.impact:
            impact_label = QLabel("This will:")
            impact_label.setProperty("role", "muted")
            layout.addWidget(impact_label)
            impacts = QListWidget()
            impacts.setSelectionMode(QListWidget.SelectionMode.NoSelection)
            impacts.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            for line in request.impact[:50]:
                impacts.addItem(str(line))
            if len(request.impact) > 50:
                impacts.addItem(f"... and {len(request.impact) - 50} more")
            impacts.setMaximumHeight(180)
            layout.addWidget(impacts)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(lambda: self._finish(ConfirmationAnswer.NO))
        once = QPushButton("Allow once")
        once.setProperty("kind", "primary")
        once.clicked.connect(lambda: self._finish(ConfirmationAnswer.YES))
        always = QPushButton("Always this session")
        always.clicked.connect(lambda: self._finish(ConfirmationAnswer.ALWAYS))
        for b in (cancel, always, once):
            buttons.addWidget(b)
        layout.addLayout(buttons)
        cancel.setDefault(True)

    def _finish(self, answer: ConfirmationAnswer) -> None:
        self.answer = answer
        self.accept()

    def reject(self) -> None:  # noqa: D401 - Esc / close button
        self.answer = ConfirmationAnswer.NO
        super().reject()

    @classmethod
    def ask(cls, request: ConfirmationRequest, theme: Theme = DARK, parent: QWidget | None = None) -> ConfirmationAnswer:
        """Open the dialog synchronously on the UI thread and return the user's answer."""
        dialog = cls(request, theme, parent)
        dialog.exec()
        return dialog.answer


__all__ = ["ConfirmationDialog"]
