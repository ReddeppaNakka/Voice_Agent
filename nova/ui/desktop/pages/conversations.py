"""Conversations page: history from ``repos.conversations``."""
from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QHBoxLayout, QListWidget, QListWidgetItem, QPushButton, QTextEdit, QWidget

from nova.ui.desktop.pages.common import BasePage, button_row


class ConversationsPage(BasePage):
    title = "Conversations"

    def __init__(self, container: Any, parent: QWidget | None = None) -> None:
        super().__init__(container, parent)
        self.header("Conversations", "Everything stays on this machine. Select a session to read the transcript.")
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        self.layout_.addLayout(button_row(refresh))
        body = QHBoxLayout()
        self.list = QListWidget()
        self.list.setFixedWidth(300)
        self.list.currentItemChanged.connect(self._show)
        self.viewer = QTextEdit()
        self.viewer.setReadOnly(True)
        body.addWidget(self.list)
        body.addWidget(self.viewer, 1)
        self.layout_.addLayout(body, 1)
        self.layout_.addWidget(self._status)

    def refresh(self) -> None:
        self.list.clear()
        rows = self.guarded(lambda: self.container.repos.conversations.recent(limit=100), "Could not load conversations")
        for row in rows or []:
            title = row.get("title") or f"Session {row.get('session_id', '')}"
            label = f"{str(row.get('started_at', ''))[:16]}  {title}  [{row.get('mode', 'general')}]"
            item = QListWidgetItem(label)
            item.setData(256, int(row["id"]))
            self.list.addItem(item)
        if not rows:
            self.viewer.setPlainText("No conversations yet.")
        self.set_status(f"{len(rows or [])} conversation(s)")

    def _show(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None = None) -> None:
        if current is None:
            return
        cid = int(current.data(256))
        messages = self.guarded(lambda: self.container.repos.conversations.messages(cid, limit=500), "Could not load messages") or []
        lines = []
        for m in messages:
            who = {"user": "You", "assistant": "Nova"}.get(str(m.get("role")), str(m.get("role", "")).title())
            lines.append(f"[{str(m.get('created_at', ''))[11:19]}] {who}: {m.get('content', '')}")
        conv = self.guarded(lambda: self.container.repos.conversations.get(cid), "Could not load conversation") or {}
        if conv.get("summary"):
            lines.insert(0, f"Summary: {conv['summary']}\n")
        self.viewer.setPlainText("\n".join(lines) or "This conversation has no messages.")


__all__ = ["ConversationsPage"]
