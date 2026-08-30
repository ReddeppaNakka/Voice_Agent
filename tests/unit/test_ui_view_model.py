"""Tests for the Qt-free UI view model and the graceful PySide6 fallback."""
from __future__ import annotations

import builtins
import importlib
import sys

import pytest

from nova.agent.agent_state import AgentState
from nova.agent.events import EventBus, EventType
from nova.security.confirmation import ConfirmationRequest
from nova.security.risk_levels import RiskLevel
from nova.ui.state.view_model import UiViewModel


@pytest.fixture()
def bus() -> EventBus:
    return EventBus()


@pytest.fixture()
def vm(bus: EventBus) -> UiViewModel:
    return UiViewModel(bus, mode="general", model_name="mistral")


def test_timeline_records_steps_in_order(bus: EventBus, vm: UiViewModel) -> None:
    bus.publish(EventType.LISTENING)
    bus.publish(EventType.TRANSCRIBING)
    bus.publish(EventType.TRANSCRIPT, text="what's the weather", language="en")
    bus.publish(EventType.UNDERSTANDING)
    bus.publish(EventType.TOOL_START, tool="weather", summary="Checking the weather")
    bus.publish(EventType.TOOL_DONE, tool="weather", success=True, output="Sunny")
    bus.publish(EventType.SPEAKING)

    assert vm.state.timeline_lines() == ["Listening", "Transcribing", "Understanding", "weather", "Completed", "Speaking"]
    assert vm.state.transcript == "what's the weather"
    assert vm.state.transcript_language == "en"
    assert vm.state.messages[0].role == "user"
    assert vm.state.agent_state == AgentState.SPEAKING.value
    assert vm.state.state_text == "Speaking"
    assert [e.time_text for e in vm.state.timeline]  # timestamps present
    tool_entry = vm.state.timeline[3]
    assert tool_entry.kind == "tool" and tool_entry.detail == "Checking the weather"


def test_failed_tool_is_marked(bus: EventBus, vm: UiViewModel) -> None:
    bus.publish(EventType.TOOL_START, tool="shell", summary="Running git status")
    bus.publish(EventType.TOOL_DONE, tool="shell", success=False, error="not allowed")
    assert vm.state.timeline_lines()[-1] == "Failed"
    assert vm.state.timeline[-1].success is False
    assert vm.state.agent_state == AgentState.EXECUTING.value


def test_health_map_updates(bus: EventBus, vm: UiViewModel) -> None:
    assert "Microphone" in vm.state.health and vm.state.health["Microphone"].state == "unknown"
    bus.publish(EventType.HEALTH, name="Whisper", state="ready", detail="base model", local=True)
    bus.publish(EventType.HEALTH, name="Internet", state="disabled", detail="online tools off", local=False)
    assert vm.state.health["Whisper"].state == "ready"
    assert vm.state.health["Whisper"].detail == "base model"
    assert vm.state.health["Internet"].local is False


def test_initial_health_seeded_from_diagnostics(bus: EventBus) -> None:
    from nova.logging.diagnostics import Diagnostics

    diag = Diagnostics()
    diag.set_health("Ollama", "loading", "pulling mistral")
    model = UiViewModel(bus, initial_health=diag.health())
    assert model.state.health["Ollama"].state == "loading"


def test_streaming_tokens_accumulate_then_finalise(bus: EventBus, vm: UiViewModel) -> None:
    seen: list[tuple[str, object]] = []
    vm.on_change.append(lambda k, v: seen.append((k, v)))
    for tok in ("Hel", "lo", " there"):
        bus.publish(EventType.RESPONSE_TOKEN, token=tok)
    assert vm.state.current_response == "Hello there"
    assert vm.state.agent_state == AgentState.THINKING.value
    assert [v for k, v in seen if k == "response_token"] == ["Hel", "Hello", "Hello there"]

    bus.publish(EventType.RESPONSE, text="Hello there", citations=["resume.pdf"])
    assert vm.state.current_response == ""
    last = vm.state.messages[-1]
    assert last.role == "assistant" and last.text == "Hello there" and last.citations == ["resume.pdf"]


def test_interrupted_clears_speaking(bus: EventBus, vm: UiViewModel) -> None:
    bus.publish(EventType.SPEAKING)
    assert vm.state.is_speaking is True
    bus.publish(EventType.INTERRUPTED)
    assert vm.state.is_speaking is False
    assert vm.state.agent_state == AgentState.IDLE.value
    assert vm.state.timeline_lines()[-1] == "Interrupted"
    bus.publish(EventType.SPEAKING)
    bus.publish(EventType.SPEAK_DONE)
    assert vm.state.is_speaking is False and vm.state.agent_state == AgentState.IDLE.value


def test_mode_change_via_event_and_api(bus: EventBus, vm: UiViewModel) -> None:
    changes: list[str] = []
    vm.on_change.append(lambda k, v: changes.append(v) if k == "mode" else None)
    bus.publish(EventType.MODE, mode="developer")
    assert vm.state.mode == "developer"
    vm.set_mode("STUDY")
    assert vm.state.mode == "study"
    vm.set_mode("not-a-mode")
    assert vm.state.mode == "general"
    assert changes == ["developer", "study", "general"]


def test_apply_response_dedupes_with_response_event(bus: EventBus, vm: UiViewModel) -> None:
    vm.add_user_message("who am I")
    bus.publish(EventType.RESPONSE, text="You are Reddy.", citations=[])
    vm.apply_response({"text": "You are Reddy.", "citations": ["resume.pdf"], "intent": "memory.recall", "mode": "general"})
    assistant = [m for m in vm.state.messages if m.role == "assistant"]
    assert len(assistant) == 1
    assert assistant[0].citations == ["resume.pdf"]
    assert vm.state.last_intent == "memory.recall"


def test_typed_text_and_transcript_do_not_duplicate_user_bubble(bus: EventBus, vm: UiViewModel) -> None:
    vm.add_user_message("hello")
    bus.publish(EventType.TRANSCRIPT, text="hello")
    assert [m.text for m in vm.state.messages if m.role == "user"] == ["hello"]


def test_error_confirmation_reminder_and_intent(bus: EventBus, vm: UiViewModel) -> None:
    req = ConfirmationRequest(tool="delete_file", risk=RiskLevel.HIGH, summary="Delete 3 files", impact=["a", "b"])
    bus.publish(EventType.CONFIRMATION, request=req)
    assert vm.state.pending_confirmation is req
    assert vm.state.agent_state == AgentState.CONFIRMING.value
    bus.publish(EventType.INTENT, intent="files.delete", confidence="0.9")
    assert vm.state.last_intent == "files.delete" and vm.state.last_confidence == pytest.approx(0.9)
    bus.publish(EventType.REMINDER, text="Stand up")
    assert vm.state.reminders == ["Stand up"]
    bus.publish(EventType.ERROR, message="Ollama is not running")
    assert vm.state.last_error == "Ollama is not running"
    assert vm.state.agent_state == AgentState.ERROR.value
    assert vm.state.timeline_lines()[-1] == "Error: Ollama is not running"


def test_listening_starts_a_fresh_turn(bus: EventBus, vm: UiViewModel) -> None:
    bus.publish(EventType.LISTENING)
    bus.publish(EventType.SPEAKING)
    assert len(vm.state.timeline) == 2
    bus.publish(EventType.LISTENING)
    assert vm.state.timeline_lines() == ["Listening"]


def test_close_unsubscribes(bus: EventBus, vm: UiViewModel) -> None:
    vm.close()
    bus.publish(EventType.LISTENING)
    assert vm.state.timeline == []


def test_bad_listener_does_not_break_events(bus: EventBus, vm: UiViewModel) -> None:
    def boom(_k: str, _v: object) -> None:
        raise RuntimeError("listener bug")

    vm.on_change.append(boom)
    bus.publish(EventType.LISTENING)
    assert vm.state.timeline_lines() == ["Listening"]


def test_launch_ui_without_pyside_returns_1(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    real_import = builtins.__import__

    def fake_import(name: str, *args, **kwargs):
        if name == "PySide6" or name.startswith("PySide6."):
            raise ImportError("No module named 'PySide6'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    for mod in [m for m in sys.modules if m.startswith("PySide6")]:
        monkeypatch.delitem(sys.modules, mod, raising=False)
    app = importlib.import_module("nova.ui.desktop.app")
    assert app.pyside_available() is False
    assert app.launch_ui(container=object()) == 1
    out = capsys.readouterr().out
    assert "pip install nova[ui]" in out and "PySide6" in out


def test_ui_modules_import_without_qt() -> None:
    importlib.import_module("nova.ui.desktop.app")
    importlib.import_module("nova.ui.state")
    themes = importlib.import_module("nova.ui.themes")
    assert "#0B0D12" in themes.DARK_QSS
    assert themes.get_theme("light").name == "light"
    assert themes.DARK.health_color("ready") == themes.DARK.success
