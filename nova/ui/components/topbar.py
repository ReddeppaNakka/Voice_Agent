"""Top bar: page title, mode chip, connectivity indicator, model name, theme toggle."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from nova.ui.themes.tokens import DARK, Theme


class TopBar(QFrame):
    """Emits ``theme_toggled()`` when the user clicks the theme button."""

    theme_toggled = Signal()

    def __init__(self, theme: Theme = DARK, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TopBar")
        self.setFixedHeight(56)
        self._theme = theme
        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 0, 20, 0)
        layout.setSpacing(12)

        self._title = QLabel("Dashboard")
        self._title.setProperty("role", "title")
        layout.addWidget(self._title)
        layout.addStretch(1)

        self._mode = QLabel("General")
        self._mode.setProperty("role", "chip")
        self._mode.setToolTip("Current agent mode")
        layout.addWidget(self._mode)

        self._online = QLabel("LOCAL MODE")
        self._online.setProperty("role", "status")
        layout.addWidget(self._online)

        self._model = QLabel("")
        self._model.setProperty("role", "muted")
        self._model.setToolTip("Active language model")
        layout.addWidget(self._model)

        self._theme_btn = QPushButton("Light theme")
        self._theme_btn.setProperty("kind", "ghost")
        self._theme_btn.clicked.connect(self.theme_toggled.emit)
        layout.addWidget(self._theme_btn)
        self.set_theme(theme)

    def set_title(self, title: str) -> None:
        self._title.setText(title)

    def set_mode(self, mode: str) -> None:
        self._mode.setText(mode.title())

    def set_online_label(self, label: str) -> None:
        self._online.setText(label)
        colour = self._theme.secondary if label == "ONLINE TOOLS AVAILABLE" else (
            self._theme.warning if label == "OFFLINE MODE" else self._theme.text_muted
        )
        self._online.setStyleSheet(f"color: {colour};")

    def set_model_name(self, name: str) -> None:
        self._model.setText(name)

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self._theme_btn.setText("Light theme" if theme.name == "dark" else "Dark theme")
        self.set_online_label(self._online.text())


__all__ = ["TopBar"]
