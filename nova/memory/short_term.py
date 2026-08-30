"""Short-term (conversation window) memory.

Holds the recent :class:`~nova.llm.base.ChatMessage` objects that are sent to the LLM,
with a bounded size and a compaction mechanism that folds old turns into a summary.
"""
from __future__ import annotations

from nova.llm.base import ChatMessage, Role

SUMMARY_PREFIX = "Summary of the earlier conversation: "


class ShortTermMemory:
    """Bounded rolling window of chat messages with optional running summary."""

    def __init__(self, max_messages: int = 30) -> None:
        self.max_messages = max(2, int(max_messages))
        self._messages: list[ChatMessage] = []
        self.summary: str | None = None

    # ------------------------------------------------------------------ basic ops
    def add(self, role: Role, content: str, images: list[str] | None = None) -> ChatMessage:
        """Append a message; the oldest non-summary message is dropped when over capacity."""
        msg = ChatMessage(role=role, content=content, images=list(images or []))
        self._messages.append(msg)
        while len(self._messages) > self.max_messages:
            self._messages.pop(0)
        return msg

    def add_message(self, message: ChatMessage) -> None:
        self.add(message.role, message.content, message.images)

    def messages(self) -> list[ChatMessage]:
        """Messages to send: the summary (if any) as a system message, then the window."""
        out: list[ChatMessage] = []
        if self.summary:
            out.append(ChatMessage(role="system", content=SUMMARY_PREFIX + self.summary))
        out.extend(self._messages)
        return out

    def raw_messages(self) -> list[ChatMessage]:
        """The window without the synthetic summary message."""
        return list(self._messages)

    def last_user(self) -> str | None:
        for m in reversed(self._messages):
            if m.role == "user":
                return m.content
        return None

    def last_assistant(self) -> str | None:
        for m in reversed(self._messages):
            if m.role == "assistant":
                return m.content
        return None

    def clear(self) -> None:
        self._messages.clear()
        self.summary = None

    def __len__(self) -> int:
        return len(self._messages)

    # ------------------------------------------------------------------ budget
    def estimate_tokens(self) -> int:
        """Rough token count (~4 characters per token) including the summary."""
        chars = sum(len(m.content) for m in self._messages)
        if self.summary:
            chars += len(self.summary) + len(SUMMARY_PREFIX)
        return (chars + 3) // 4

    def needs_compaction(self, token_budget: int) -> bool:
        return self.estimate_tokens() > max(0, int(token_budget))

    def older_messages(self, keep_last: int = 6) -> list[ChatMessage]:
        """The messages that :meth:`compact` would fold away (useful to build the summary)."""
        keep_last = max(0, int(keep_last))
        return list(self._messages[: max(0, len(self._messages) - keep_last)])

    def compact(self, summary_text: str, keep_last: int = 6) -> int:
        """Replace all but the last ``keep_last`` messages with ``summary_text``.

        Returns the number of messages removed. The summary is merged with any previous
        summary so nothing is silently forgotten.
        """
        keep_last = max(0, int(keep_last))
        removed = self._messages[: max(0, len(self._messages) - keep_last)]
        if not removed and not summary_text:
            return 0
        self._messages = self._messages[len(removed):]
        summary_text = (summary_text or "").strip()
        if summary_text:
            self.summary = f"{self.summary} {summary_text}".strip() if self.summary else summary_text
        return len(removed)


__all__ = ["ShortTermMemory", "SUMMARY_PREFIX"]
