"""Conversation view: user / Nova bubbles with citations under RAG answers."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from nova.ui.state.view_model import ChatMessage
from nova.ui.themes.tokens import DARK, Theme


class MessageBubble(QFrame):
    """A single chat bubble."""

    def __init__(self, message: ChatMessage, theme: Theme, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.message = message
        self.setMaximumWidth(720)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(6)
        header = QLabel({"user": "You", "assistant": "Nova", "system": "System"}.get(message.role, message.role.title()))
        header.setProperty("role", "section")
        layout.addWidget(header)
        self._text = QLabel(message.text)
        self._text.setWordWrap(True)
        self._text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._text)
        self._citations = QLabel("")
        self._citations.setProperty("role", "citation")
        self._citations.setWordWrap(True)
        self._citations.hide()
        layout.addWidget(self._citations)
        self.set_citations(message.citations)
        self.apply_theme(theme)

    def apply_theme(self, theme: Theme) -> None:
        self._theme = theme
        role = self.message.role
        if role == "user":
            bg, border = theme.bubble_user, theme.border
        elif role == "assistant":
            bg, border = theme.bubble_assistant, theme.border
        else:
            bg, border = "transparent", theme.border
        self.setStyleSheet(
            f"MessageBubble {{ background-color: {bg}; border: 1px solid {border}; border-radius: {theme.radius}px; }}"
        )
        if role == "system":
            self._text.setStyleSheet(f"color: {theme.text_muted}; font-style: italic;")

    def set_text(self, text: str) -> None:
        self.message.text = text
        self._text.setText(text)

    def set_citations(self, citations: list[str]) -> None:
        self.message.citations = list(citations)
        if citations:
            self._citations.setText("Sources: " + ", ".join(citations))
            self._citations.show()
        else:
            self._citations.hide()


class ChatView(QScrollArea):
    """Scrollable column of bubbles. Streaming tokens update a provisional assistant bubble."""

    def __init__(self, theme: Theme = DARK, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._body = QWidget()
        self._layout = QVBoxLayout(self._body)
        self._layout.setContentsMargins(8, 8, 8, 8)
        self._layout.setSpacing(10)
        self._layout.addStretch(1)
        self.setWidget(self._body)
        self._bubbles: list[MessageBubble] = []
        self._streaming: MessageBubble | None = None
        self._empty = QLabel("Ask Nova anything - type below or hold Talk.")
        self._empty.setProperty("role", "muted")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._layout.insertWidget(0, self._empty)

    # ------------------------------------------------------------------ helpers
    def _insert(self, bubble: MessageBubble) -> None:
        self._empty.hide()
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        if bubble.message.role == "user":
            h.addStretch(1)
            h.addWidget(bubble)
        elif bubble.message.role == "system":
            h.addStretch(1)
            h.addWidget(bubble)
            h.addStretch(1)
        else:
            h.addWidget(bubble)
            h.addStretch(1)
        self._layout.insertWidget(self._layout.count() - 1, row)
        self._bubbles.append(bubble)
        QTimer.singleShot(0, self._scroll_to_end)

    def _scroll_to_end(self) -> None:
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())

    # ------------------------------------------------------------------ api
    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        for b in self._bubbles:
            b.apply_theme(theme)

    def clear(self) -> None:
        for b in self._bubbles:
            parent = b.parentWidget()
            if parent is not None:
                parent.deleteLater()
        self._bubbles.clear()
        self._streaming = None
        self._empty.show()

    def add_message(self, message: ChatMessage) -> MessageBubble:
        """Append a finalised message. Reuses the streaming bubble when the text matches."""
        if message.role == "assistant" and self._streaming is not None:
            bubble = self._streaming
            self._streaming = None
            bubble.message = message
            bubble.set_text(message.text)
            bubble.set_citations(message.citations)
            QTimer.singleShot(0, self._scroll_to_end)
            return bubble
        bubble = MessageBubble(message, self._theme)
        self._insert(bubble)
        return bubble

    def update_streaming(self, text: str) -> None:
        """Show partial assistant text while tokens arrive."""
        if not text:
            return
        if self._streaming is None:
            self._streaming = MessageBubble(ChatMessage(role="assistant", text=text, streaming=True), self._theme)
            self._insert(self._streaming)
        else:
            self._streaming.set_text(text)
            self._scroll_to_end()

    def discard_streaming(self) -> None:
        """Drop the provisional bubble (e.g. after an interruption without a final response)."""
        if self._streaming is not None:
            parent = self._streaming.parentWidget()
            if parent is not None:
                parent.deleteLater()
            if self._streaming in self._bubbles:
                self._bubbles.remove(self._streaming)
            self._streaming = None

    def update_last_citations(self, citations: list[str]) -> None:
        for b in reversed(self._bubbles):
            if b.message.role == "assistant":
                b.set_citations(citations)
                return


__all__ = ["ChatView", "MessageBubble"]
