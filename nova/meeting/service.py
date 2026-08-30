"""Meeting intelligence façade used by the meeting tool: record -> diarize -> summarise -> store."""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from nova.logging.logger import get_logger
from nova.meeting.diarization import DiarizationService
from nova.meeting.meeting_store import MeetingStore
from nova.meeting.recorder import MeetingRecorder
from nova.meeting.summarizer import MeetingSummary, render_spoken, summarize
from nova.meeting.transcription import MeetingTranscript

if TYPE_CHECKING:  # pragma: no cover
    from nova.app.dependency_container import Container

log = get_logger(__name__)


class MeetingService:
    """Owns one :class:`MeetingRecorder` at a time and turns recordings into summaries and tasks."""

    def __init__(self, container: "Container", recorder: MeetingRecorder | None = None) -> None:
        self._c = container
        self._config = container.config
        self._recorder = recorder
        self._store = MeetingStore(container.repos.meetings, self._config.paths.meetings_dir)
        self._diarization = DiarizationService(None, self._config.meeting.known_speakers, container.repos.meetings)
        self._meeting_id: int | None = None
        self._title: str | None = None
        self._started_at: datetime | None = None
        self._last_summary: MeetingSummary | None = None

    # ------------------------------------------------------------------ wiring
    @property
    def store(self) -> MeetingStore:
        return self._store

    @property
    def diarization(self) -> DiarizationService:
        return self._diarization

    def _build_recorder(self) -> MeetingRecorder:
        diarizer: Any | None = None
        try:
            from nova.speech.speaker_detection import create_diarizer  # type: ignore[import-not-found]

            diarizer = create_diarizer(self._config.meeting)
        except ImportError:
            diarizer = None
        except Exception as e:  # noqa: BLE001
            log.warning("diarizer unavailable: %s", e)
        language = self._config.whisper.language
        return MeetingRecorder(
            self._c.recorder, self._c.transcriber, diarizer, self._config.meeting, self._c.events, language=language,
        )

    def _provider(self) -> Any | None:
        try:
            provider = self._c.llm.provider
            return provider if provider.is_available() else None
        except Exception as e:  # noqa: BLE001
            log.debug("LLM provider unavailable for meeting summary: %s", e)
            return None

    # ------------------------------------------------------------------ state
    @property
    def is_recording(self) -> bool:
        return self._recorder is not None and self._recorder.is_recording

    @property
    def meeting_id(self) -> int | None:
        return self._meeting_id

    # ------------------------------------------------------------------ actions
    def start(self, title: str | None = None) -> str:
        if self.is_recording:
            return f"A meeting{(' called ' + self._title) if self._title else ''} is already being recorded."
        if self._recorder is None:
            self._recorder = self._build_recorder()
        self._title = (title or "").strip() or f"Meeting {datetime.now().strftime('%b %d %H:%M')}"
        self._meeting_id = self._store.start(self._title)
        self._started_at = datetime.now()
        self._recorder.start(self._title)
        log.info("meeting %s started: %s", self._meeting_id, self._title)
        return f"Recording {self._title}. Say stop meeting when you're done."

    def stop(self) -> MeetingSummary:
        if self._recorder is None or self._meeting_id is None:
            raise RuntimeError("No meeting is being recorded.")
        raw_segments = self._recorder.stop()
        meeting_id = self._meeting_id
        segments = self._diarization.label(None, raw_segments)
        transcript = MeetingTranscript(segments=segments, title=self._title, meeting_id=meeting_id, started_at=self._started_at)
        transcript_path = self._store.save_transcript(meeting_id, transcript)
        known = list(self._config.meeting.known_speakers.values())
        summary = summarize(transcript, self._provider(), known_names=known, model=self._c.llm.chat_model())
        self._store.save_summary(meeting_id, summary, transcript_path)
        created = self._create_tasks(meeting_id, summary)
        log.info("meeting %s stopped: %d segments, %d tasks created", meeting_id, len(segments), created)
        self._last_summary = summary
        self._meeting_id = None
        return summary

    def _create_tasks(self, meeting_id: int, summary: MeetingSummary) -> int:
        repo = self._c.repos.tasks
        count = 0
        confidence_value = {"high": 0.9, "medium": 0.6, "low": 0.3}
        for task in summary.tasks:
            if task.needs_confirmation:
                continue
            try:
                repo.add(
                    task.title, assignee=task.assignee, assigned_by=task.assigned_by, priority=task.priority,
                    due_date=task.deadline.isoformat(timespec="minutes") if task.deadline else None,
                    source=f"meeting:{meeting_id}", confidence=confidence_value.get(task.confidence, 0.5),
                    meeting_id=meeting_id, description=task.quote or None,
                )
                count += 1
            except Exception as e:  # noqa: BLE001
                log.warning("could not store meeting task %r: %s", task.title, e)
        return count

    def status(self) -> str:
        if self.is_recording and self._recorder is not None:
            mins = int(self._recorder.elapsed_s // 60)
            n = len(self._recorder.segments)
            return f"Recording {self._title} for {mins} minute{'s' if mins != 1 else ''} so far, with {n} transcribed segments."
        latest = self._last_summary or self._store.latest_summary()
        if latest is None:
            return "No meeting is being recorded and I don't have any saved meetings yet."
        return f"No meeting is being recorded. The last one was {latest.title or 'untitled'} with {len(latest.tasks)} action items."

    def latest_summary(self) -> MeetingSummary | None:
        return self._last_summary or self._store.latest_summary()

    def spoken_summary(self, summary: MeetingSummary | None = None) -> str:
        s = summary or self.latest_summary()
        return render_spoken(s) if s else "I don't have a meeting summary yet."


__all__ = ["MeetingService"]
