"""Pure-Python UI state and view model for the NOVA desktop UI.

Nothing in this module imports Qt. :class:`UiViewModel` subscribes to the agent
:class:`~nova.agent.events.EventBus` and folds every :class:`~nova.agent.events.AgentEvent`
into a typed :class:`UiState`. Interested parties (the Qt bridge, tests, a future web UI)
register ``on_change`` callbacks that receive ``(key, value)`` pairs describing what changed.

The view model only ever exposes *operational status* (listening, transcribing, tool
names, results) - never model chain-of-thought.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from nova.agent.agent_state import AGENT_MODES, AgentState
from nova.agent.events import AgentEvent, EventBus, EventType

ChangeListener = Callable[[str, Any], None]

#: Human-readable label per agent state (shown under the orb).
STATE_LABELS: dict[str, str] = {
    AgentState.IDLE.value: "Idle",
    AgentState.PASSIVE.value: "Waiting for wake word",
    AgentState.LISTENING.value: "Listening",
    AgentState.TRANSCRIBING.value: "Transcribing",
    AgentState.THINKING.value: "Thinking",
    AgentState.EXECUTING.value: "Executing",
    AgentState.CONFIRMING.value: "Awaiting confirmation",
    AgentState.SPEAKING.value: "Speaking",
    AgentState.ERROR.value: "Error",
    AgentState.SHUTTING_DOWN.value: "Shutting down",
}

#: Subsystems always shown in the System Status panel, in display order.
DEFAULT_HEALTH_NAMES: tuple[str, ...] = (
    "Microphone", "Whisper", "Ollama", "TTS", "Database", "Internet", "Wake Word", "Vision",
)

MAX_TIMELINE_ENTRIES = 60
MAX_MESSAGES = 400


@dataclass
class TimelineEntry:
    """One line of the Tool Execution Timeline."""

    label: str
    kind: str  # listening | transcribing | understanding | tool | done | failed | speaking | ...
    at: datetime = field(default_factory=datetime.now)
    detail: str = ""
    success: bool | None = None

    @property
    def time_text(self) -> str:
        return self.at.strftime("%H:%M:%S")


@dataclass
class HealthEntry:
    """Health of one subsystem, mirroring :class:`nova.logging.diagnostics.SubsystemHealth`."""

    name: str
    state: str = "unknown"
    detail: str = ""
    local: bool = True


@dataclass
class ChatMessage:
    """A bubble in the conversation view."""

    role: str  # "user" | "assistant" | "system"
    text: str
    at: datetime = field(default_factory=datetime.now)
    citations: list[str] = field(default_factory=list)
    streaming: bool = False


@dataclass
class UiState:
    """Everything the desktop UI renders. Plain data, safe to copy and inspect in tests."""

    agent_state: str = AgentState.IDLE.value
    mode: str = "general"
    online_label: str = "LOCAL MODE"
    model_name: str = ""
    transcript: str = ""
    transcript_language: str = ""
    current_response: str = ""  # tokens streamed for the in-flight assistant message
    is_speaking: bool = False
    busy: bool = False
    last_intent: str = ""
    last_confidence: float = 0.0
    last_error: str = ""
    pending_confirmation: Any = None
    timeline: list[TimelineEntry] = field(default_factory=list)
    health: dict[str, HealthEntry] = field(
        default_factory=lambda: {n: HealthEntry(n) for n in DEFAULT_HEALTH_NAMES}
    )
    messages: list[ChatMessage] = field(default_factory=list)
    reminders: list[str] = field(default_factory=list)

    @property
    def state_text(self) -> str:
        return STATE_LABELS.get(self.agent_state, self.agent_state.replace("_", " ").title())

    def timeline_lines(self) -> list[str]:
        return [e.label for e in self.timeline]


class UiViewModel:
    """Converts agent events into :class:`UiState` updates and notifies listeners.

    Parameters
    ----------
    events:
        The application :class:`EventBus`. Subscription happens immediately.
    mode, online_label, model_name:
        Initial values for the top bar.
    initial_health:
        Optional iterable of objects with ``name/state/detail/local`` attributes
        (e.g. ``Diagnostics.health()``) used to seed the status panel.
    """

    def __init__(
        self,
        events: EventBus,
        *,
        mode: str = "general",
        online_label: str = "LOCAL MODE",
        model_name: str = "",
        initial_health: Any = None,
    ) -> None:
        self.state = UiState(mode=mode, online_label=online_label, model_name=model_name)
        self.on_change: list[ChangeListener] = []
        self._events = events
        if initial_health:
            for h in initial_health:
                self.state.health[h.name] = HealthEntry(
                    h.name, h.state, getattr(h, "detail", ""), getattr(h, "local", True)
                )
        self._unsubscribe = events.subscribe(self.handle_event)

    # ------------------------------------------------------------------ lifecycle
    def close(self) -> None:
        """Stop receiving events."""
        self._unsubscribe()

    def _emit(self, key: str, value: Any = None) -> None:
        for listener in list(self.on_change):
            try:
                listener(key, value)
            except Exception:  # noqa: BLE001 - a broken listener must never break the agent
                pass

    # ------------------------------------------------------------------ helpers
    def _set_state(self, state: Any) -> None:
        if isinstance(state, AgentState):
            state = state.value
        state = str(state)
        if state != self.state.agent_state:
            self.state.agent_state = state
            self.state.busy = state in {
                AgentState.THINKING.value, AgentState.EXECUTING.value, AgentState.SPEAKING.value,
                AgentState.TRANSCRIBING.value, AgentState.CONFIRMING.value,
            }
            self._emit("agent_state", state)

    def _add_timeline(
        self, label: str, kind: str, detail: str = "", success: bool | None = None, at: datetime | None = None
    ) -> TimelineEntry:
        entry = TimelineEntry(label=label, kind=kind, detail=detail, success=success, at=at or datetime.now())
        self.state.timeline.append(entry)
        if len(self.state.timeline) > MAX_TIMELINE_ENTRIES:
            del self.state.timeline[: len(self.state.timeline) - MAX_TIMELINE_ENTRIES]
        self._emit("timeline", entry)
        return entry

    def _append_message(self, message: ChatMessage) -> None:
        self.state.messages.append(message)
        if len(self.state.messages) > MAX_MESSAGES:
            del self.state.messages[: len(self.state.messages) - MAX_MESSAGES]
        self._emit("message", message)

    # ------------------------------------------------------------------ public actions (called by the UI)
    def begin_turn(self) -> None:
        """Reset per-turn data (timeline, transcript, streaming buffer)."""
        self.state.timeline.clear()
        self.state.transcript = ""
        self.state.transcript_language = ""
        self.state.current_response = ""
        self.state.last_error = ""
        self._emit("turn_started", None)

    def add_user_message(self, text: str) -> ChatMessage:
        """Record a typed user message and start a fresh turn."""
        self.begin_turn()
        msg = ChatMessage(role="user", text=text)
        self._append_message(msg)
        return msg

    def add_system_message(self, text: str) -> ChatMessage:
        """Add a muted system notice to the chat (errors, mode switches)."""
        msg = ChatMessage(role="system", text=text)
        self._append_message(msg)
        return msg

    def apply_response(self, response: Any) -> ChatMessage | None:
        """Fold an ``AgentResponse`` (or dict) returned by the orchestrator into the chat.

        If the final RESPONSE event already produced the assistant bubble this is a no-op,
        which keeps voice and text paths symmetrical.
        """
        text = _get(response, "text", "") or ""
        citations = list(_get(response, "citations", []) or [])
        intent = _get(response, "intent", None)
        mode = _get(response, "mode", None)
        if intent:
            self.state.last_intent = str(intent)
        if mode and mode != self.state.mode:
            self.set_mode(str(mode))
        if not text:
            return None
        last = self.state.messages[-1] if self.state.messages else None
        if last is not None and last.role == "assistant" and last.text == text:
            if citations and not last.citations:
                last.citations = citations
                self._emit("message_updated", last)
            return last
        self.state.current_response = ""
        msg = ChatMessage(role="assistant", text=text, citations=citations)
        self._append_message(msg)
        return msg

    def set_mode(self, mode: str) -> None:
        """Set the agent mode shown in the top bar (validated against ``AGENT_MODES``)."""
        mode = (mode or "general").lower()
        if mode not in AGENT_MODES:
            mode = "general"
        if mode != self.state.mode:
            self.state.mode = mode
            self._emit("mode", mode)

    def set_online_label(self, label: str) -> None:
        if label != self.state.online_label:
            self.state.online_label = label
            self._emit("online_label", label)

    def set_model_name(self, name: str) -> None:
        if name != self.state.model_name:
            self.state.model_name = name
            self._emit("model_name", name)

    def set_health(self, name: str, state: str, detail: str = "", local: bool = True) -> None:
        entry = HealthEntry(name, str(state), detail or "", bool(local))
        self.state.health[name] = entry
        self._emit("health", entry)

    def clear_error(self) -> None:
        self.state.last_error = ""
        self._emit("error", "")

    # ------------------------------------------------------------------ event handling
    def handle_event(self, event: AgentEvent) -> None:
        """EventBus subscriber. Safe to call from any thread; listeners marshal as needed."""
        p = event.payload
        t = event.type
        if t == EventType.STATE:
            self._set_state(p.get("state", self.state.agent_state))
        elif t == EventType.LISTENING:
            self.begin_turn()
            self._set_state(AgentState.LISTENING.value)
            self._add_timeline("Listening", "listening", at=event.at)
        elif t == EventType.WAKE_WORD:
            self._add_timeline("Wake word detected", "wake_word", detail=str(p.get("word", "")), at=event.at)
        elif t == EventType.TRANSCRIBING:
            self._set_state(AgentState.TRANSCRIBING.value)
            self._add_timeline("Transcribing", "transcribing", at=event.at)
        elif t == EventType.TRANSCRIPT:
            text = str(p.get("text", "") or "")
            self.state.transcript = text
            self.state.transcript_language = str(p.get("language", "") or "")
            self._emit("transcript", text)
            if text:
                last = self.state.messages[-1] if self.state.messages else None
                if not (last is not None and last.role == "user" and last.text == text):
                    self._append_message(ChatMessage(role="user", text=text, at=event.at))
        elif t == EventType.UNDERSTANDING:
            self._set_state(AgentState.THINKING.value)
            self._add_timeline("Understanding", "understanding", at=event.at)
        elif t == EventType.INTENT:
            self.state.last_intent = str(p.get("intent", "") or "")
            try:
                self.state.last_confidence = float(p.get("confidence", 0.0) or 0.0)
            except (TypeError, ValueError):
                self.state.last_confidence = 0.0
            self._emit("intent", (self.state.last_intent, self.state.last_confidence))
        elif t == EventType.TOOL_START:
            self._set_state(AgentState.EXECUTING.value)
            tool = str(p.get("tool", "") or "tool")
            self._add_timeline(tool, "tool", detail=str(p.get("summary", "") or ""), at=event.at)
        elif t == EventType.TOOL_DONE:
            ok = bool(p.get("success", True))
            label = "Completed" if ok else "Failed"
            detail = str(p.get("output", "") or p.get("error", "") or "")
            self._add_timeline(label, "done" if ok else "failed", detail=detail[:200], success=ok, at=event.at)
        elif t == EventType.CONFIRMATION:
            self._set_state(AgentState.CONFIRMING.value)
            self.state.pending_confirmation = p.get("request")
            self._add_timeline("Waiting for confirmation", "confirmation", at=event.at)
            self._emit("confirmation", self.state.pending_confirmation)
        elif t == EventType.RESPONSE_TOKEN:
            if self.state.agent_state not in {AgentState.EXECUTING.value, AgentState.SPEAKING.value}:
                self._set_state(AgentState.THINKING.value)
            self.state.current_response += str(p.get("token", "") or "")
            self._emit("response_token", self.state.current_response)
        elif t == EventType.RESPONSE_SENTENCE:
            self._emit("response_sentence", str(p.get("text", "") or ""))
        elif t == EventType.RESPONSE:
            self.state.pending_confirmation = None
            text = str(p.get("text", "") or self.state.current_response)
            citations = list(p.get("citations", []) or [])
            self.state.current_response = ""
            if text:
                self._append_message(ChatMessage(role="assistant", text=text, citations=citations, at=event.at))
            self._emit("response", text)
        elif t == EventType.SPEAKING:
            self.state.is_speaking = True
            self._set_state(AgentState.SPEAKING.value)
            self._add_timeline("Speaking", "speaking", at=event.at)
            self._emit("speaking", True)
        elif t == EventType.SPEAK_DONE:
            self.state.is_speaking = False
            self._set_state(AgentState.IDLE.value)
            self._emit("speaking", False)
        elif t == EventType.INTERRUPTED:
            self.state.is_speaking = False
            self.state.current_response = ""
            self._set_state(AgentState.IDLE.value)
            self._add_timeline("Interrupted", "interrupted", at=event.at)
            self._emit("speaking", False)
        elif t == EventType.ERROR:
            message = str(p.get("message", "") or "Unknown error")
            self.state.last_error = message
            self.state.is_speaking = False
            self._set_state(AgentState.ERROR.value)
            self._add_timeline(f"Error: {message}", "error", success=False, at=event.at)
            self._emit("error", message)
        elif t == EventType.HEALTH:
            name = str(p.get("name", "") or "")
            if name:
                self.set_health(
                    name, str(p.get("state", "unknown")), str(p.get("detail", "") or ""), bool(p.get("local", True))
                )
        elif t == EventType.REMINDER:
            text = str(p.get("text", "") or "")
            if text:
                self.state.reminders.append(text)
                self._emit("reminder", text)
        elif t == EventType.MODE:
            self.set_mode(str(p.get("mode", self.state.mode)))
        self._emit("event", event)


def _get(obj: Any, name: str, default: Any = None) -> Any:
    """Attribute-or-key accessor so both dataclasses and dicts work."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


__all__ = [
    "UiState", "UiViewModel", "TimelineEntry", "HealthEntry", "ChatMessage",
    "STATE_LABELS", "DEFAULT_HEALTH_NAMES",
]
