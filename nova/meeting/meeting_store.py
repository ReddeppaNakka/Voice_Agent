"""Persistence for meetings: database rows via :class:`MeetingRepository` plus files under ``data/meetings``."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from nova.logging.logger import get_logger
from nova.meeting.summarizer import MeetingSummary, render_markdown
from nova.meeting.transcription import MeetingSegment, MeetingTranscript
from nova.storage.repositories.core import MeetingRepository

log = get_logger(__name__)


class MeetingStore:
    def __init__(self, repo: MeetingRepository, meetings_dir: Path) -> None:
        self.repo = repo
        self.meetings_dir = Path(meetings_dir)

    # ------------------------------------------------------------------ paths
    def transcript_base(self, meeting_id: int) -> Path:
        return self.meetings_dir / f"{meeting_id}"

    def summary_path(self, meeting_id: int) -> Path:
        return self.meetings_dir / f"{meeting_id}.summary.json"

    def markdown_path(self, meeting_id: int) -> Path:
        return self.meetings_dir / f"{meeting_id}.summary.md"

    # ------------------------------------------------------------------ writes
    def start(self, title: str | None) -> int:
        return self.repo.start(title)

    def save_transcript(self, meeting_id: int, transcript: MeetingTranscript) -> Path:
        transcript.meeting_id = meeting_id
        json_path, _ = transcript.save(self.transcript_base(meeting_id))
        for seg in transcript.segments:
            try:
                self.repo.add_segment(meeting_id, seg.text, seg.speaker, seg.start_s, seg.end_s)
            except Exception as e:  # noqa: BLE001
                log.debug("segment insert failed: %s", e)
        return json_path

    def save_summary(self, meeting_id: int, summary: MeetingSummary, transcript_path: Path | None = None) -> Path:
        summary.meeting_id = meeting_id
        self.meetings_dir.mkdir(parents=True, exist_ok=True)
        path = self.summary_path(meeting_id)
        path.write_text(summary.model_dump_json(indent=2), encoding="utf-8")
        try:
            self.markdown_path(meeting_id).write_text(render_markdown(summary), encoding="utf-8")
        except OSError as e:
            log.debug("markdown write failed: %s", e)
        self.repo.finish(
            meeting_id, summary=summary.executive_summary, decisions=summary.decisions,
            participants=summary.participants,
            transcript_path=str(transcript_path) if transcript_path else None,
        )
        return path

    # ------------------------------------------------------------------ reads
    def load_summary(self, meeting_id: int) -> MeetingSummary | None:
        path = self.summary_path(meeting_id)
        if not path.exists():
            return None
        try:
            return MeetingSummary.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            log.warning("could not load summary %s: %s", path, e)
            return None

    def latest_summary(self) -> MeetingSummary | None:
        rows = self.repo.all(order="started_at DESC, id DESC", limit=10)
        for row in rows:
            summary = self.load_summary(int(row["id"]))
            if summary is not None:
                return summary
        return None

    def load_transcript(self, meeting_id: int) -> MeetingTranscript | None:
        base = self.transcript_base(meeting_id).with_suffix(".json")
        if base.exists():
            try:
                return MeetingTranscript.load(base)
            except Exception as e:  # noqa: BLE001
                log.debug("transcript load failed: %s", e)
        rows = self.repo.segments(meeting_id)
        if not rows:
            return None
        meeting = self.repo.get(meeting_id) or {}
        return MeetingTranscript(
            segments=[MeetingSegment(float(r["start_s"] or 0), float(r["end_s"] or 0), r["text"], r["speaker"]) for r in rows],
            title=meeting.get("title"), meeting_id=meeting_id,
        )

    def latest_meeting(self) -> dict[str, Any] | None:
        return self.repo.latest()


__all__ = ["MeetingStore"]
