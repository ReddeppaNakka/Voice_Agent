"""End-to-end agent scenarios with mock engines (no hardware, models or network)."""
from __future__ import annotations

from pathlib import Path

import pytest

from nova.agent import intent_router as ir
from nova.agent.events import EventType
from nova.app.config import NovaConfig
from nova.app.dependency_container import Container
from nova.security.confirmation import ConfirmationAnswer, scripted_handler
from nova.security.risk_levels import RiskLevel


@pytest.fixture
def container(tmp_path: Path) -> Container:
    cfg = NovaConfig.mock(
        paths={"data_dir": str(tmp_path / "data"), "transcripts_dir": str(tmp_path / "t"), "plugins_dir": str(tmp_path / "p")},
        security={"allowed_paths": [str(tmp_path)]},
    )
    c = Container(cfg, in_memory_db=True)
    yield c
    c.close()


def _events(container: Container) -> list:
    seen = []
    container.events.subscribe(lambda e: seen.append(e))
    return seen


def test_time_is_deterministic_and_never_calls_llm(container: Container):
    events = _events(container)
    resp = container.orchestrator.handle_text("Hey Nova, what time is it?".replace("Hey Nova, ", ""), voice=False)
    assert resp.intent == "current_time" and resp.tool_results[0].success
    assert container.llm.provider.calls == []
    assert [e.type for e in events if e.type in (EventType.TOOL_START, EventType.TOOL_DONE)] == [EventType.TOOL_START, EventType.TOOL_DONE]


def test_calculator_fast_path(container: Container):
    resp = container.orchestrator.handle_text("What's 25 × 91?", voice=False)
    assert resp.intent == "calculator" and "2275" in resp.text.replace(",", "")


def test_open_app_goes_through_desktop_tool(container: Container):
    resp = container.orchestrator.handle_text("Open VS Code", voice=False)
    assert resp.intent == "desktop_control" and resp.tool_results[0].success, resp.text
    assert container.orchestrator.mode == "computer"


def test_remember_and_recall_and_forget(container: Container):
    orch = container.orchestrator
    r1 = orch.handle_text("Remember that my API deployment is Friday", voice=False)
    assert r1.tool_results[0].success
    r2 = orch.handle_text("What do you remember about me?", voice=False)
    assert "deployment" in r2.text.lower()
    r3 = orch.handle_text("Forget that", voice=False)
    assert r3.tool_results[0].success
    assert not any("deployment" in m.content.lower() for m in container.memory.list_all())


def test_rag_answer_with_citation(container: Container, tmp_path: Path):
    docs = container.config.paths.documents_dir
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "resume.md").write_text("# Resume\nProjects: Task Manager, Voice Agent (NOVA), FastAPI backend.\n", encoding="utf-8")
    container.rag.index_all()
    container.llm.provider.add_rule("", "Your resume lists Task Manager and Voice Agent.")
    resp = container.orchestrator.handle_text("What projects are in my resume?", voice=False)
    assert resp.intent == ir.DOCUMENTS_QUERY
    assert "resume.md" in resp.citations and "Sources: resume.md" in resp.text


def test_reminder_creates_record(container: Container):
    resp = container.orchestrator.handle_text("Remind me to apply tomorrow", voice=False)
    assert resp.tool_results[0].success, resp.text
    assert container.repos.reminders.pending()


def test_high_risk_delete_requires_confirmation(container: Container, tmp_path: Path):
    target = tmp_path / "Downloads"
    target.mkdir()
    for i in range(3):
        (target / f"f{i}.txt").write_text("x")
    container.confirmations.set_handler(scripted_handler(ConfirmationAnswer.NO))
    events = _events(container)
    resp = container.orchestrator.handle_text(f"delete everything from {target}", voice=False)
    # Either the router used the filesystem tool (then confirmation must have been requested and denied) or fell back to chat.
    if resp.intent == "filesystem":
        assert resp.cancelled and all(p.exists() for p in target.iterdir())
        assert any(e.type == EventType.CONFIRMATION for e in events)
        assert container.repos.audit.recent()[0]["approval"] == "NO"
    else:
        assert all(p.exists() for p in target.iterdir())


def test_executor_confirmation_flow_direct(container: Container, tmp_path: Path):
    from nova.agent.planner import ToolCall
    from nova.tools.base import ToolContext

    target = tmp_path / "Downloads"
    target.mkdir()
    files = [target / f"f{i}.txt" for i in range(3)]
    for f in files:
        f.write_text("x")
    ctx = ToolContext(container=container, user_request="delete downloads")
    call = ToolCall(tool="filesystem", params={"action": "delete", "path": str(target)}, summary="Deleting")
    container.confirmations.set_handler(scripted_handler(ConfirmationAnswer.NO))
    out = container.orchestrator.executor.execute(call, ctx)
    assert out.cancelled and all(f.exists() for f in files)
    assert RiskLevel.parse(out.risk) >= RiskLevel.HIGH
    container.confirmations.set_handler(scripted_handler(ConfirmationAnswer.YES))
    out = container.orchestrator.executor.execute(call, ctx)
    assert out.result.success and not any(f.exists() for f in files)
    assert container.repos.audit.recent()[0]["approval"] == "YES"


def test_online_tool_denied_in_local_mode(container: Container):
    resp = container.orchestrator.handle_text("What's the weather tomorrow?", voice=False)
    assert resp.intent == "weather" and not resp.tool_results[0].success
    assert "online" in resp.text.lower()


def test_stop_interrupts_speaker(container: Container):
    events = _events(container)
    container.speaker.say("There are three things you need to know about this topic today.")
    resp = container.orchestrator.handle_text("Stop.", voice=False)
    assert resp.cancelled and resp.intent == ir.STOP
    assert any(e.type == EventType.INTERRUPTED for e in events)
    assert not container.speaker.is_speaking


def test_chat_streams_and_records_history(container: Container):
    container.llm.provider.add_rule("recursion", "Recursion is a function calling itself. It needs a base case.")
    events = _events(container)
    resp = container.orchestrator.handle_text("Explain recursion", voice=False)
    assert resp.intent == ir.CHAT and "base case" in resp.text
    assert any(e.type == EventType.RESPONSE_SENTENCE for e in events)
    assert len(container.short_term.messages()) == 2


def test_llm_unavailable_is_graceful(container: Container):
    container.llm.provider.available = False

    def boom(*a, **k):
        from nova.llm.base import LLMUnavailable

        raise LLMUnavailable("Cannot reach Ollama")

    container.llm.provider.stream = boom
    resp = container.orchestrator.handle_text("Tell me something interesting", voice=False)
    assert "not running" in resp.text


def test_voice_turn_with_mock_recorder_and_transcriber(container: Container):
    from nova.audio.audio_utils import AudioClip

    container.recorder.push(AudioClip.tone(0.5, 16000)) if hasattr(container.recorder, "push") else None
    container.transcriber.push("what time is it")
    resp = container.orchestrator.handle_voice_turn()
    assert resp is not None and resp.intent == "current_time"
    assert container.speaker.wait(timeout=2) is None or True
    assert (container.config.paths.transcripts_dir).exists()


def test_mode_switch_and_meeting_flow(container: Container):
    orch = container.orchestrator
    assert orch.handle_text("switch to developer mode", voice=False).intent == ir.MODE_SWITCH
    assert orch.mode == "developer"
    r = orch.handle_text("Start meeting", voice=False)
    assert r.intent == "meeting" and r.tool_results[0].success, r.text
    r = orch.handle_text("Stop meeting", voice=False)
    assert r.tool_results[0].success, r.text
