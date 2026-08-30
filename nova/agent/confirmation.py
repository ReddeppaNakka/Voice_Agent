"""Front-end specific confirmation handlers (voice and text) built on the security broker."""
from __future__ import annotations

from typing import TYPE_CHECKING

from nova.security.confirmation import ConfirmationAnswer, ConfirmationRequest, parse_answer, stdin_handler

if TYPE_CHECKING:  # pragma: no cover
    from nova.app.dependency_container import Container


class VoiceConfirmationHandler:
    """Speaks the question, listens for the answer, falls back to the terminal."""

    def __init__(self, container: "Container", attempts: int = 2, allow_stdin: bool = True) -> None:
        self.c = container
        self.attempts = attempts
        self.allow_stdin = allow_stdin

    def __call__(self, request: ConfirmationRequest) -> ConfirmationAnswer:
        prompt = request.prompt_text()
        if request.impact and len(request.impact) <= 5:
            prompt = f"{request.summary} That includes {', '.join(request.impact)}. Do you want to continue?"
        for _ in range(self.attempts):
            try:
                self.c.speaker.say(prompt)
                self.c.speaker.wait(timeout=30)
                clip = self.c.recorder.record()
                if clip is None:
                    continue
                text = self.c.transcriber.transcribe(clip).text
            except Exception:  # noqa: BLE001 - hardware trouble -> fall back to terminal
                break
            answer = parse_answer(text or "")
            if answer is not None:
                return answer
            prompt = "Sorry, was that a yes or a no?"
        if self.allow_stdin:
            return stdin_handler(request)
        return ConfirmationAnswer.CANCELLED


text_handler = stdin_handler
