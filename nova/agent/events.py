"""Event bus for safe operational status (never chain-of-thought).

UI, CLI and logs subscribe here. Publishing is synchronous and exception-safe.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable


class EventType(str, Enum):
    STATE = "state"                    # agent state changed (idle/listening/...)
    LISTENING = "listening"
    WAKE_WORD = "wake_word"
    TRANSCRIBING = "transcribing"
    TRANSCRIPT = "transcript"          # payload: text, language
    UNDERSTANDING = "understanding"
    INTENT = "intent"                  # payload: intent, confidence
    TOOL_START = "tool_start"          # payload: tool, summary
    TOOL_DONE = "tool_done"            # payload: tool, success, output
    CONFIRMATION = "confirmation"      # payload: request
    RESPONSE_TOKEN = "response_token"
    RESPONSE_SENTENCE = "response_sentence"
    RESPONSE = "response"              # payload: text, citations
    SPEAKING = "speaking"
    SPEAK_DONE = "speak_done"
    INTERRUPTED = "interrupted"
    ERROR = "error"
    HEALTH = "health"                  # payload: name, state
    REMINDER = "reminder"              # payload: text
    MODE = "mode"


@dataclass
class AgentEvent:
    type: EventType
    payload: dict[str, Any] = field(default_factory=dict)
    at: datetime = field(default_factory=datetime.now)

    @property
    def status_line(self) -> str:
        """Timeline-friendly text for the UI."""
        p = self.payload
        mapping = {
            EventType.LISTENING: "Listening",
            EventType.TRANSCRIBING: "Transcribing",
            EventType.UNDERSTANDING: "Understanding request",
            EventType.TOOL_START: f"{p.get('summary') or p.get('tool', 'Working')}",
            EventType.TOOL_DONE: ("Completed" if p.get("success") else f"Failed: {p.get('error', '')}"),
            EventType.SPEAKING: "Speaking",
            EventType.INTERRUPTED: "Interrupted",
            EventType.ERROR: f"Error: {p.get('message', '')}",
            EventType.CONFIRMATION: "Waiting for confirmation",
            EventType.WAKE_WORD: "Wake word detected",
        }
        return mapping.get(self.type, self.type.value)


Subscriber = Callable[[AgentEvent], None]


class EventBus:
    def __init__(self) -> None:
        self._subs: list[tuple[EventType | None, Subscriber]] = []
        self._lock = threading.Lock()

    def subscribe(self, handler: Subscriber, event_type: EventType | None = None) -> Callable[[], None]:
        with self._lock:
            entry = (event_type, handler)
            self._subs.append(entry)

        def _unsubscribe() -> None:
            with self._lock:
                if entry in self._subs:
                    self._subs.remove(entry)

        return _unsubscribe

    def publish(self, event_type: EventType, **payload: Any) -> AgentEvent:
        event = AgentEvent(event_type, payload)
        with self._lock:
            subs = list(self._subs)
        for wanted, handler in subs:
            if wanted is None or wanted == event_type:
                try:
                    handler(event)
                except Exception:  # noqa: BLE001 - a bad subscriber must not break the agent
                    pass
        return event
