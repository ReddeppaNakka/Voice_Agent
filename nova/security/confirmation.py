"""Confirmation broker — the single gate between 'the agent wants to' and 'the user said yes'.

The broker is UI-agnostic: a *handler* callable answers each request. The CLI installs a
stdin handler, the desktop UI shows a dialog, the voice loop listens for yes/no.
Tests install a scripted handler.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

from nova.security.risk_levels import RiskLevel


class ConfirmationAnswer(str, Enum):
    YES = "yes"
    NO = "no"
    ALWAYS = "always"  # yes, and don't ask again this session for this tool
    CANCELLED = "cancelled"


@dataclass
class ConfirmationRequest:
    tool: str
    risk: RiskLevel
    summary: str  # spoken/visible one-liner: "This will delete 24 files."
    impact: list[str] = field(default_factory=list)  # detailed list shown in UI
    params: dict = field(default_factory=dict)

    def prompt_text(self) -> str:
        return f"{self.summary} Do you want to continue?"


ConfirmationHandler = Callable[[ConfirmationRequest], ConfirmationAnswer]

YES_WORDS = {"yes", "y", "yeah", "yep", "sure", "ok", "okay", "confirm", "do it", "go ahead", "proceed", "haan", "ha", "avunu", "sari"}
NO_WORDS = {"no", "n", "nope", "cancel", "stop", "don't", "dont", "never mind", "nevermind", "nahi", "kaadu", "vaddu", "ledu"}
ALWAYS_WORDS = {"always", "always allow", "don't ask again", "dont ask again"}


def parse_answer(text: str) -> ConfirmationAnswer | None:
    t = text.strip().lower().rstrip(".!")
    if t in ALWAYS_WORDS:
        return ConfirmationAnswer.ALWAYS
    if t in YES_WORDS or t.startswith("yes"):
        return ConfirmationAnswer.YES
    if t in NO_WORDS or t.startswith("no"):
        return ConfirmationAnswer.NO
    return None


class ConfirmationBroker:
    def __init__(self, handler: ConfirmationHandler | None = None) -> None:
        self._handler: ConfirmationHandler = handler or (lambda req: ConfirmationAnswer.NO)
        self._lock = threading.Lock()
        self.history: list[tuple[ConfirmationRequest, ConfirmationAnswer]] = []

    def set_handler(self, handler: ConfirmationHandler) -> None:
        self._handler = handler

    def ask(self, request: ConfirmationRequest) -> ConfirmationAnswer:
        with self._lock:
            try:
                answer = self._handler(request)
            except Exception:
                answer = ConfirmationAnswer.CANCELLED
            self.history.append((request, answer))
            return answer


def stdin_handler(request: ConfirmationRequest) -> ConfirmationAnswer:
    """Interactive terminal handler."""
    print(f"\n[{request.risk.name}] {request.summary}")
    for line in request.impact[:20]:
        print(f"   - {line}")
    if len(request.impact) > 20:
        print(f"   ... and {len(request.impact) - 20} more")
    while True:
        try:
            raw = input("Continue? [y/N/always] ").strip()
        except (EOFError, KeyboardInterrupt):
            return ConfirmationAnswer.CANCELLED
        answer = parse_answer(raw or "no")
        if answer is not None:
            return answer
        print("Please answer yes or no.")


def scripted_handler(*answers: ConfirmationAnswer) -> ConfirmationHandler:
    """Test helper: answers in order, then keeps repeating the last one."""
    queue = list(answers) or [ConfirmationAnswer.NO]

    def _handler(_: ConfirmationRequest) -> ConfirmationAnswer:
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return _handler
