"""Agent state machine and per-session state."""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

AGENT_MODES = ("general", "developer", "study", "job", "meeting", "productivity", "computer", "vision")


class AgentState(str, Enum):
    IDLE = "idle"
    PASSIVE = "passive"        # waiting for wake word
    LISTENING = "listening"
    TRANSCRIBING = "transcribing"
    THINKING = "thinking"
    EXECUTING = "executing"
    CONFIRMING = "confirming"
    SPEAKING = "speaking"
    ERROR = "error"
    SHUTTING_DOWN = "shutting_down"


@dataclass
class Session:
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    started_at: datetime = field(default_factory=datetime.now)
    mode: str = "general"
    language: str = "en"
    conversation_id: int | None = None
    meeting_id: int | None = None
    turn_count: int = 0
    pending_confirmation: object | None = None  # ConfirmationRequest awaiting a voice yes/no


class StateMachine:
    def __init__(self) -> None:
        self._state = AgentState.IDLE
        self._lock = threading.Lock()
        self.cancel = threading.Event()  # set by barge-in / "stop"

    @property
    def state(self) -> AgentState:
        return self._state

    def set(self, state: AgentState) -> AgentState:
        with self._lock:
            previous = self._state
            self._state = state
        return previous

    def is_busy(self) -> bool:
        return self._state in {AgentState.THINKING, AgentState.EXECUTING, AgentState.SPEAKING}

    def request_cancel(self) -> None:
        self.cancel.set()

    def clear_cancel(self) -> None:
        self.cancel.clear()
