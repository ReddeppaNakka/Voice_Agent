"""Meeting intelligence: extraction, summaries, recorder, service and persistence (no hardware, no LLM)."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from nova.app.config import NovaConfig
from nova.app.dependency_container import Container
from nova.llm.mock_provider import MockLLM
from nova.meeting.decisions import extract_decisions, extract_risks
from nova.meeting.recorder import MeetingRecorder
from nova.meeting.service import MeetingService
from nova.meeting.summarizer import MeetingSummary, render_markdown, render_spoken, summarize
from nova.meeting.task_extractor import extract_tasks, refine_with_llm
from nova.meeting.transcription import MeetingSegment, MeetingTranscript
from nova.tools.base import ToolContext
from nova.tools.meeting import MeetingTool, meeting_tools

NOW = datetime(2026, 8, 25, 10, 0)  # a Tuesday
NAMES = ["Reddy", "Munidhar", "Priya"]


def seg(text: str, speaker: str | None = None, start: float = 0.0) -> MeetingSegment:
    return MeetingSegment(start_s=start, end_s=start + 5.0, text=text, speaker=speaker)


@pytest.fixture
def container(tmp_path: Path) -> Container:
    cfg = NovaConfig.mock(
        paths={"data_dir": str(tmp_path / "data"), "transcripts_dir": str(tmp_path / "transcripts"), "plugins_dir": str(tmp_path / "plugins")},
        meeting={"segment_seconds": 0.05, "known_speakers": {"Speaker 1": "Reddy", "Speaker 2": "Munidhar"}},
        security={"allowed_paths": [str(tmp_path)]},
    )
    c = Container(cfg, in_memory_db=True)
    cfg.paths.ensure()
    yield c
    c.close()


# ----------------------------------------------------------------------------- task extraction
class TestTaskExtraction:
    def test_direct_assignment_with_deadline(self):
        tasks = extract_tasks([seg("Reddy, finish the API by Friday.", "Munidhar")], NAMES, NOW)
        assert len(tasks) == 1
        t = tasks[0]
        assert t.title == "finish the API"
        assert t.assignee == "Reddy"
        assert t.assigned_by == "Munidhar"
        assert t.deadline is not None and t.deadline.weekday() == 4
        assert t.deadline > NOW
        assert t.deadline_text.lower() == "friday"
        assert t.confidence == "high"
        assert t.needs_confirmation is False
        assert t.quote == "Reddy, finish the API by Friday."

    def test_direct_please_form_and_priority(self):
        (t,) = extract_tasks([seg("Munidhar please deploy this urgently.", "Reddy")], NAMES, NOW)
        assert t.assignee == "Munidhar"
        assert t.title == "deploy this"
        assert t.priority == "high"
        assert t.kind == "direct"

    def test_self_commitment(self):
        tasks = extract_tasks([seg("I'll finish the API docs tomorrow.", "Reddy"), seg("I can take care of testing when you get a chance.", "Priya")], NAMES, NOW)
        assert [t.assignee for t in tasks] == ["Reddy", "Priya"]
        assert tasks[0].title == "finish the API docs"
        assert tasks[0].deadline.date() == (NOW + timedelta(days=1)).date()
        assert tasks[0].confidence == "high" and not tasks[0].needs_confirmation
        assert tasks[1].priority == "low"
        assert tasks[1].kind == "self"

    def test_implicit_and_unclear(self):
        tasks = extract_tasks([seg("Someone should fix this flaky test.", "Reddy"), seg("We need to update the onboarding docs.", "Munidhar")], NAMES, NOW)
        assert len(tasks) == 2
        assert all(t.assignee is None and t.needs_confirmation for t in tasks)
        assert tasks[0].confidence == "low"
        assert tasks[1].confidence == "medium"
        assert tasks[1].title == "update the onboarding docs"

    def test_unknown_name_is_medium_confidence(self):
        (t,) = extract_tasks([seg("Kiran, send the invoice today.", "Reddy")], NAMES, NOW)
        assert t.assignee == "Kiran"
        assert t.confidence == "medium"
        assert t.needs_confirmation is True
        assert t.deadline.date() == NOW.date()

    def test_code_mixed_forms(self):
        tasks = extract_tasks([seg("Reddy, repu deployment ki ready undali.", "Munidhar"), seg("Kal API complete karna hai.", "Reddy")], NAMES, NOW)
        assert len(tasks) == 2
        telugu, hindi = tasks
        assert telugu.assignee == "Reddy"
        assert telugu.title == "get deployment ready"
        assert telugu.deadline.date() == (NOW + timedelta(days=1)).date()
        assert hindi.title == "complete API"
        assert hindi.deadline.date() == (NOW + timedelta(days=1)).date()
        assert hindi.assignee is None and hindi.needs_confirmation

    def test_non_tasks_are_ignored(self):
        tasks = extract_tasks(
            [seg("I won't be able to join tomorrow.", "Priya"), seg("Reddy, did you finish the report?", "Munidhar"), seg("The weather is nice.", "Reddy")],
            NAMES, NOW,
        )
        assert tasks == []

    def test_refine_with_llm_adds_unconfirmed_and_keeps_rules(self):
        base = extract_tasks([seg("Reddy, finish the API by Friday.", "Munidhar")], NAMES, NOW)
        llm = MockLLM(default='{"tasks": [{"title": "finish the API", "assignee": "Reddy"}, {"title": "book the meeting room", "assignee": "Priya", "confidence": "high"}]}')
        merged = refine_with_llm(base, "transcript", llm)
        assert [t.title for t in merged] == ["finish the API", "book the meeting room"]
        assert merged[0].confidence == "high" and merged[0].deadline is not None
        assert merged[1].needs_confirmation is True and merged[1].confidence == "medium"

    def test_refine_without_provider_is_noop(self):
        base = extract_tasks([seg("I'll write the tests.", "Reddy")], NAMES, NOW)
        assert refine_with_llm(base, "x", None) is base


# ----------------------------------------------------------------------------- decisions / risks
def test_decisions_and_risks():
    segments = [
        seg("After some debate we decided to use Postgres for the new service.", "Reddy"),
        seg("Let's go with the blue theme for the dashboard.", "Priya"),
        seg("The payment integration is blocked on the vendor API keys.", "Munidhar"),
        seg("I'm concerned the migration might be delayed.", "Reddy"),
        seg("Lunch was great.", "Priya"),
    ]
    decisions = extract_decisions(segments)
    assert [d.speaker for d in decisions] == ["Reddy", "Priya"]
    assert "Postgres" in decisions[0].text and decisions[0].quote.startswith("After some debate")
    risks = extract_risks(segments)
    assert len(risks) == 2
    assert risks[0].is_blocker and "vendor" in risks[0].text
    assert not risks[1].is_blocker


# ----------------------------------------------------------------------------- summarizer
MEETING = [
    seg("Okay team, today we are planning the release of the API.", "Reddy", 0),
    seg("We decided to use Postgres for the new service.", "Reddy", 5),
    seg("Reddy, finish the API by Friday.", "Munidhar", 10),
    seg("I'll prepare the release notes.", "Priya", 15),
    seg("The payment integration is blocked on the vendor API keys.", "Munidhar", 20),
    seg("Someone should fix the flaky login test.", "Priya", 25),
    seg("The API release needs the Postgres migration first.", "Reddy", 30),
]


def test_summarize_without_llm():
    transcript = MeetingTranscript(MEETING, title="Release planning")
    summary = summarize(transcript, provider=None, known_names=NAMES, now=NOW)
    assert summary.participants == ["Reddy", "Munidhar", "Priya"]
    assert "Postgres" in summary.decisions[0]
    assert summary.blockers and "vendor" in summary.blockers[0]
    assert {t.title for t in summary.confirmed_tasks} == {"finish the API", "prepare the release notes"}
    assert [t.title for t in summary.unconfirmed_tasks] == ["fix the flaky login test"]
    assert summary.follow_ups == ["fix the flaky login test"]
    assert any(word in summary.topics for word in ("api", "release", "postgres"))
    assert not summary.enriched_by_llm
    spoken = render_spoken(summary)
    assert spoken.count(".") <= 4 and "finish the API" in spoken
    md = render_markdown(summary)
    assert "## Decisions" in md and "- [ ] finish the API" in md and "needs confirmation" in md


def test_summarize_with_mock_llm_json():
    llm = MockLLM(rules=[
        ("Meeting transcript", '{"executive_summary": "The team planned the API release and chose Postgres.", "topics": ["API release"], "decisions": ["Use Postgres"], "risks": [], "follow_ups": ["Confirm vendor keys"]}'),
        ("Tasks found so far", '{"tasks": []}'),
    ])
    summary = summarize(MeetingTranscript(MEETING, title="Release planning"), provider=llm, known_names=NAMES, now=NOW)
    assert summary.enriched_by_llm
    assert summary.executive_summary.startswith("The team planned")
    assert summary.topics[0] == "API release"
    assert "Use Postgres" in summary.decisions and any("Postgres" in d for d in summary.decisions[:1])
    assert "Confirm vendor keys" in summary.follow_ups
    assert {t.title for t in summary.confirmed_tasks} == {"finish the API", "prepare the release notes"}
    assert render_spoken(summary).startswith("The team planned")


def test_summarize_with_unavailable_llm_falls_back():
    summary = summarize(MeetingTranscript(MEETING), provider=MockLLM(available=False), now=NOW)
    assert not summary.enriched_by_llm and summary.executive_summary


# ----------------------------------------------------------------------------- transcript files
def test_transcript_save_and_load(tmp_path: Path):
    transcript = MeetingTranscript([seg("Hello everyone.", "Speaker 1", 72.0), seg("Hi.", "Speaker 2", 80.0)], title="Standup", started_at=NOW)
    json_path, txt_path = transcript.save(tmp_path / "meetings" / "7")
    assert json_path.name == "7.json" and txt_path.name == "7.txt"
    assert txt_path.read_text(encoding="utf-8").splitlines()[0] == "[00:01:12] Speaker 1: Hello everyone."
    loaded = MeetingTranscript.load(json_path)
    assert loaded.title == "Standup" and loaded.started_at == NOW
    assert [s.text for s in loaded.segments] == ["Hello everyone.", "Hi."]
    assert loaded.segments[1].speaker == "Speaker 2" and loaded.duration_s == 85.0


# ----------------------------------------------------------------------------- recorder with fakes
@dataclass
class FakeClip:
    samples: np.ndarray
    sample_rate: int = 16000

    @property
    def duration_s(self) -> float:
        return len(self.samples) / self.sample_rate


@dataclass
class FakeSegment:
    start: float
    end: float
    text: str
    speaker: str | None = None


@dataclass
class FakeResult:
    text: str
    segments: list = field(default_factory=list)
    language: str = "en"
    duration_s: float = 0.0


class FakeRecorder:
    def __init__(self, lines: list[str]) -> None:
        self.lines = list(lines)
        self.calls = 0

    def record_fixed(self, seconds: float) -> FakeClip | None:
        self.calls += 1
        time.sleep(0.005)
        return FakeClip(np.zeros(int(seconds * 16000) or 16, dtype=np.float32))


class FakeTranscriber:
    def __init__(self, lines: list[str]) -> None:
        self.lines = list(lines)

    def transcribe(self, clip, language=None) -> FakeResult:
        if not self.lines:
            return FakeResult(text="")
        text = self.lines.pop(0)
        return FakeResult(text=text, segments=[FakeSegment(0.0, clip.duration_s, text)], duration_s=clip.duration_s)


class FakeDiarizer:
    def diarize(self, clip, segments):
        for i, s in enumerate(segments):
            s.speaker = "Speaker 1" if i % 2 == 0 else "Speaker 2"
        return segments


LINES = [
    "We decided to use Postgres for the new service.",
    "Reddy, finish the API by Friday.",
    "I'll prepare the release notes.",
    "Someone should fix the flaky login test.",
]


def _wait_for(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met in time")


def test_meeting_recorder_collects_segments(container: Container):
    recorder = MeetingRecorder(FakeRecorder(LINES), FakeTranscriber(LINES), FakeDiarizer(), container.config.meeting, container.events)
    assert not recorder.is_recording
    recorder.start("Standup")
    assert recorder.is_recording
    _wait_for(lambda: len(recorder.segments) >= 4)
    segments = recorder.stop()
    assert not recorder.is_recording
    assert [s.text for s in segments] == LINES
    assert segments[0].speaker == "Speaker 1"
    assert segments[1].start_s > segments[0].start_s and segments[1].end_s > segments[1].start_s
    assert recorder.elapsed_s > 0 and not recorder.errors


def test_meeting_recorder_tolerates_failures(container: Container):
    class Boom:
        def transcribe(self, clip, language=None):
            raise RuntimeError("no model")

    recorder = MeetingRecorder(FakeRecorder([]), Boom(), None, container.config.meeting, None)
    recorder.start()
    _wait_for(lambda: len(recorder.errors) >= 1)
    assert recorder.stop() == []


# ----------------------------------------------------------------------------- service + tool
def _service(container: Container) -> MeetingService:
    rec = MeetingRecorder(FakeRecorder(LINES), FakeTranscriber(LINES), None, container.config.meeting, container.events)
    return MeetingService(container, recorder=rec)


def test_meeting_service_stop_creates_tasks(container: Container):
    service = _service(container)
    msg = service.start("Release planning")
    assert "Release planning" in msg and service.is_recording
    _wait_for(lambda: len(service._recorder.segments) >= 4)
    summary = service.stop()
    assert isinstance(summary, MeetingSummary)
    assert not service.is_recording
    assert summary.meeting_id is not None
    assert "Postgres" in summary.decisions[0]

    tasks = container.repos.tasks.open_tasks()
    titles = {t["title"] for t in tasks}
    assert titles == {"finish the API"}  # "I'll prepare" has no speaker -> unconfirmed; "someone should" -> unconfirmed
    task = next(t for t in tasks if t["title"] == "finish the API")
    assert task["assignee"] == "Reddy"
    assert task["source"] == f"meeting:{summary.meeting_id}"
    assert task["confidence"] == pytest.approx(0.9)
    assert task["due_date"].startswith("2026") or task["due_date"]
    assert len(summary.unconfirmed_tasks) == 2

    # persisted files and DB rows
    meetings_dir = container.config.paths.meetings_dir
    assert (meetings_dir / f"{summary.meeting_id}.json").exists()
    assert (meetings_dir / f"{summary.meeting_id}.txt").exists()
    assert (meetings_dir / f"{summary.meeting_id}.summary.json").exists()
    assert len(container.repos.meetings.segments(summary.meeting_id)) == 4
    row = container.repos.meetings.get(summary.meeting_id)
    assert row["ended_at"] and row["summary"]
    assert service.latest_summary().meeting_id == summary.meeting_id
    assert "No meeting is being recorded" in service.status()

    # a fresh service reads the latest summary back from disk
    fresh = MeetingService(container)
    assert fresh.latest_summary().meeting_id == summary.meeting_id


def test_meeting_tool_flow(container: Container):
    container.__dict__["meeting_service"] = _service(container)
    tool = MeetingTool(container.config)
    ctx = ToolContext(container=container)

    assert tool.execute({"action": "stop"}, ctx).success is False
    res = tool.execute({"action": "start", "title": "Standup"}, ctx)
    assert res.success and res.data["recording"] is True
    assert "Recording" in tool.execute({"action": "status"}, ctx).output
    _wait_for(lambda: len(container.__dict__["meeting_service"]._recorder.segments) >= 4)
    res = tool.execute({"action": "stop"}, ctx)
    assert res.success and res.data["summary"]["decisions"]
    assert "## Decisions" in res.data["markdown"]

    res = tool.execute({"action": "summarize"}, ctx)
    assert res.success and res.output
    res = tool.execute({"action": "tasks"}, ctx)
    assert res.success and "finish the API for Reddy by Friday" in res.output
    assert "need your confirmation" in res.output
    assert len(res.data["tasks"]) == 3

    assert [t.name for t in meeting_tools(container.config)] == ["meeting"]
    assert tool.execute({"action": "dance"}, ctx).success is False
