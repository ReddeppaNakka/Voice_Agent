"""Thread bridge between the agent (worker thread) and Qt (UI thread).

* :class:`UiBridge` - a ``QObject`` whose signals carry view-model changes, orchestrator
  responses, errors and confirmation requests to the UI thread. Qt delivers cross-thread
  signal emissions as queued events, so slots always run on the UI thread.
* :class:`WorkerThread` - a ``QThread`` that owns every blocking orchestrator call
  (``handle_text``, ``handle_voice_turn``) so the window never freezes.
* :class:`ConfirmationGate` + :func:`make_confirmation_handler` - block the worker while a
  modal confirmation dialog is shown on the UI thread.

This module imports PySide6 at import time and must only be imported after
:func:`nova.ui.desktop.app.launch_ui` has verified that PySide6 is installed.
"""
from __future__ import annotations

import queue
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from PySide6.QtCore import QCoreApplication, QObject, QThread, Signal

from nova.logging.logger import get_logger
from nova.security.confirmation import ConfirmationAnswer, ConfirmationRequest

log = get_logger(__name__)


class UiBridge(QObject):
    """Signals that marshal agent-side activity onto the UI thread."""

    #: ``{"key": str, "value": Any}`` - one view-model change (see ``UiViewModel.on_change``).
    event = Signal(dict)
    #: A completed orchestrator turn: ``{"text", "spoken_text", "intent", "confidence", "citations", "mode", "tool_results"}``.
    response = Signal(dict)
    #: A worker-side failure message.
    error = Signal(str)
    #: A :class:`ConfirmationGate` awaiting an answer from the UI thread.
    confirmation = Signal(object)
    #: Emitted when the worker becomes idle/busy.
    busy = Signal(bool)

    def forward_change(self, key: str, value: Any) -> None:
        """``UiViewModel.on_change`` listener that re-emits on the UI thread."""
        self.event.emit({"key": key, "value": value})


@dataclass
class ConfirmationGate:
    """Holds one confirmation request while the worker waits for the UI's answer."""

    request: ConfirmationRequest
    answer: ConfirmationAnswer = ConfirmationAnswer.CANCELLED
    _done: threading.Event = field(default_factory=threading.Event)

    def resolve(self, answer: ConfirmationAnswer) -> None:
        self.answer = answer
        self._done.set()

    def wait(self, timeout: float | None = None) -> ConfirmationAnswer:
        self._done.wait(timeout)
        return self.answer


def _on_ui_thread() -> bool:
    app = QCoreApplication.instance()
    return app is not None and QThread.currentThread() is app.thread()


def make_confirmation_handler(
    bridge: UiBridge,
    direct: Callable[[ConfirmationRequest], ConfirmationAnswer],
    always_allowed: set[str] | None = None,
) -> Callable[[ConfirmationRequest], ConfirmationAnswer]:
    """Build a ``ConfirmationBroker`` handler that shows the dialog on the UI thread.

    ``direct`` opens the dialog synchronously (used when the request originates on the
    UI thread). Otherwise the request is posted through ``bridge.confirmation`` and the
    worker blocks on the gate until the dialog resolves it.
    """
    allowed = always_allowed if always_allowed is not None else set()

    def handler(request: ConfirmationRequest) -> ConfirmationAnswer:
        if request.tool in allowed:
            return ConfirmationAnswer.YES
        if _on_ui_thread():
            answer = direct(request)
        else:
            gate = ConfirmationGate(request)
            bridge.confirmation.emit(gate)
            answer = gate.wait()
        if answer == ConfirmationAnswer.ALWAYS:
            allowed.add(request.tool)
        return answer

    return handler


@dataclass
class Job:
    """A unit of work for the :class:`WorkerThread`."""

    kind: str  # "text" | "voice" | "call"
    text: str = ""
    func: Callable[[], Any] | None = None
    on_result: str = ""  # bridge.event key emitted with the callable's return value


class WorkerThread(QThread):
    """Runs orchestrator calls off the UI thread, one at a time, in submission order."""

    def __init__(self, orchestrator_getter: Callable[[], Any], bridge: UiBridge, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._get_orchestrator = orchestrator_getter
        self._bridge = bridge
        self._jobs: "queue.Queue[Job | None]" = queue.Queue()
        self._stopping = False

    # ------------------------------------------------------------------ submission (UI thread)
    def submit_text(self, text: str) -> None:
        self._jobs.put(Job(kind="text", text=text))

    def submit_voice_turn(self) -> None:
        self._jobs.put(Job(kind="voice"))

    def submit_call(self, func: Callable[[], Any], on_result: str = "") -> None:
        """Run an arbitrary callable on the worker; its result is emitted as ``bridge.event``."""
        self._jobs.put(Job(kind="call", func=func, on_result=on_result))

    def stop(self) -> None:
        self._stopping = True
        self._jobs.put(None)

    # ------------------------------------------------------------------ execution (worker thread)
    def run(self) -> None:  # noqa: D401 - QThread entry point
        while not self._stopping:
            job = self._jobs.get()
            if job is None:
                break
            self._bridge.busy.emit(True)
            try:
                self._execute(job)
            except Exception as e:  # noqa: BLE001 - surface, never crash the UI
                log.exception("worker job failed")
                self._bridge.error.emit(str(e) or type(e).__name__)
            finally:
                self._bridge.busy.emit(False)

    def _execute(self, job: Job) -> None:
        if job.kind == "call":
            result = job.func() if job.func else None
            if job.on_result:
                self._bridge.event.emit({"key": job.on_result, "value": result})
            return
        orchestrator = self._get_orchestrator()
        if job.kind == "text":
            response = orchestrator.handle_text(job.text)
        else:
            response = orchestrator.handle_voice_turn()
        self._bridge.response.emit(response_to_dict(response))


def response_to_dict(response: Any) -> dict[str, Any]:
    """Convert an ``AgentResponse`` (dataclass, pydantic model, dict or None) to a plain dict."""
    if response is None:
        return {}
    if isinstance(response, dict):
        data = dict(response)
    elif hasattr(response, "model_dump"):
        data = response.model_dump()
    else:
        data = {k: getattr(response, k) for k in ("text", "spoken_text", "intent", "confidence", "citations", "mode", "tool_results") if hasattr(response, k)}
    tools = []
    for tr in data.get("tool_results") or []:
        if isinstance(tr, dict):
            tools.append(tr)
        elif hasattr(tr, "model_dump"):
            tools.append(tr.model_dump())
        else:
            tools.append({"success": getattr(tr, "success", True), "output": getattr(tr, "output", str(tr))})
    data["tool_results"] = tools
    data["citations"] = list(data.get("citations") or [])
    return data


__all__ = ["UiBridge", "WorkerThread", "ConfirmationGate", "make_confirmation_handler", "response_to_dict"]
