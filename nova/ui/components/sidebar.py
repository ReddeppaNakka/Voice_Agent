"""Left sidebar: brand, page navigation and agent MODES."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QButtonGroup, QFrame, QLabel, QPushButton, QVBoxLayout, QWidget

from nova.agent.agent_state import AGENT_MODES
from nova.ui.components.status_panel import section_label

PAGES: tuple[tuple[str, str], ...] = (
    ("dashboard", "Dashboard"),
    ("conversations", "Conversations"),
    ("memory", "Memory"),
    ("tasks", "Tasks"),
    ("meetings", "Meetings"),
    ("documents", "Documents"),
    ("plugins", "Plugins"),
    ("settings", "Settings"),
    ("diagnostics", "Diagnostics"),
)


class Sidebar(QFrame):
    """Emits ``page_selected(key)`` and ``mode_selected(mode)``."""

    page_selected = Signal(str)
    mode_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(208)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 18, 14, 18)
        layout.setSpacing(4)

        brand = QLabel("NOVA")
        brand.setProperty("role", "brand")
        layout.addWidget(brand)
        tagline = QLabel("Private voice agent")
        tagline.setProperty("role", "muted")
        layout.addWidget(tagline)
        layout.addSpacing(18)

        self._page_group = QButtonGroup(self)
        self._page_group.setExclusive(True)
        self._page_buttons: dict[str, QPushButton] = {}
        for key, title in PAGES:
            btn = QPushButton(title)
            btn.setProperty("kind", "nav")
            btn.setCheckable(True)
            btn.setCursor(self.cursor())
            btn.clicked.connect(lambda _checked=False, k=key: self.page_selected.emit(k))
            self._page_group.addButton(btn)
            self._page_buttons[key] = btn
            layout.addWidget(btn)

        layout.addSpacing(18)
        layout.addWidget(section_label("Modes"))
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_buttons: dict[str, QPushButton] = {}
        for mode in AGENT_MODES:
            btn = QPushButton(mode.title())
            btn.setProperty("kind", "mode")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked=False, m=mode: self.mode_selected.emit(m))
            self._mode_group.addButton(btn)
            self._mode_buttons[mode] = btn
            layout.addWidget(btn)
        layout.addStretch(1)
        self.set_active_page("dashboard")
        self.set_mode("general")

    def set_active_page(self, key: str) -> None:
        btn = self._page_buttons.get(key)
        if btn is not None:
            btn.setChecked(True)

    def set_mode(self, mode: str) -> None:
        btn = self._mode_buttons.get(mode)
        if btn is not None:
            btn.setChecked(True)


__all__ = ["Sidebar", "PAGES"]
