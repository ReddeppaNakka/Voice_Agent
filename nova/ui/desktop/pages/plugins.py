"""Plugins page: loaded plugins (``container.plugins.list_plugins()``) and every registered tool."""
from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from nova.ui.desktop.pages.common import BasePage, button_row, fill_table, getv, make_table


class PluginsPage(BasePage):
    title = "Plugins"

    def __init__(self, container: Any, parent: QWidget | None = None) -> None:
        super().__init__(container, parent)
        self.header("Plugins", "Drop a folder into the plugins directory and restart Nova to load it.")
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        self.layout_.addLayout(button_row(refresh))
        lbl = QLabel("PLUGINS")
        lbl.setProperty("role", "section")
        self.layout_.addWidget(lbl)
        self.plugins_table = make_table(["Name", "Version", "Status", "Origin", "Description"])
        self.layout_.addWidget(self.plugins_table, 1)
        lbl2 = QLabel("REGISTERED TOOLS")
        lbl2.setProperty("role", "section")
        self.layout_.addWidget(lbl2)
        self.tools_table = make_table(["Tool", "Risk", "Scope", "Origin", "Description"])
        self.layout_.addWidget(self.tools_table, 1)
        self.layout_.addWidget(self._status)

    def refresh(self) -> None:
        plugins = self.guarded(lambda: self.container.plugins.list_plugins(), "Plugin manager unavailable") or []
        fill_table(
            self.plugins_table,
            (
                (
                    getv(p, "name", ""), getv(p, "version", ""), getv(p, "status", "loaded"),
                    getv(p, "origin", getv(p, "path", "")), getv(p, "description", ""),
                )
                for p in plugins
            ),
        )
        registry = self.guarded(lambda: self.container.tools, "Tool registry unavailable")
        if registry is not None:
            rows = []
            for name in registry.names():
                tool = registry.get(name)
                risk = getattr(getattr(tool, "risk_level", None), "name", "")
                scope = "ONLINE" if getattr(tool, "requires_online", False) else "LOCAL"
                rows.append((name, risk, scope, registry.origin(name), getattr(tool, "description", "")))
            fill_table(self.tools_table, rows)
            self.set_status(f"{len(plugins)} plugin(s), {len(rows)} tool(s)")


__all__ = ["PluginsPage"]
