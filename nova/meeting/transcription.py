"""Meeting transcript model with JSON/plain-text persistence."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable


@dataclass
class MeetingSegment:
    """One transcribed chunk of a meeting."""

    start_s: float
    end_s: float
    text: str
    speaker: str | None = None

    @property
    def duration_s(self) -> float:
        return max(0.0, self.end_s - self.start_s)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MeetingSegment":
        return cls(
            start_s=float(data.get("start_s", 0.0)), end_s=float(data.get("end_s", 0.0)),
            text=str(data.get("text", "")), speaker=data.get("speaker"),
        )


def format_timestamp(seconds: float) -> str:
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


@dataclass
class MeetingTranscript:
    segments: list[MeetingSegment] = field(default_factory=list)
    title: str | None = None
    meeting_id: int | None = None
    started_at: datetime | None = None
    language: str | None = None

    # ------------------------------------------------------------------ views
    @property
    def duration_s(self) -> float:
        return max((s.end_s for s in self.segments), default=0.0)

    @property
    def speakers(self) -> list[str]:
        seen: list[str] = []
        for seg in self.segments:
            if seg.speaker and seg.speaker not in seen:
                seen.append(seg.speaker)
        return seen

    def to_text(self, timestamps: bool = True) -> str:
        """Render as ``[00:01:12] Speaker 1: text`` lines."""
        lines: list[str] = []
        for seg in self.segments:
            text = seg.text.strip()
            if not text:
                continue
            prefix = f"[{format_timestamp(seg.start_s)}] " if timestamps else ""
            who = f"{seg.speaker}: " if seg.speaker else ""
            lines.append(f"{prefix}{who}{text}")
        return "\n".join(lines)

    def plain_text(self) -> str:
        return " ".join(s.text.strip() for s in self.segments if s.text.strip())

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title, "meeting_id": self.meeting_id,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "language": self.language, "duration_s": self.duration_s,
            "segments": [s.to_dict() for s in self.segments],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MeetingTranscript":
        started = data.get("started_at")
        return cls(
            segments=[MeetingSegment.from_dict(s) for s in data.get("segments", [])],
            title=data.get("title"), meeting_id=data.get("meeting_id"),
            started_at=datetime.fromisoformat(started) if started else None, language=data.get("language"),
        )

    # ------------------------------------------------------------------ files
    def save(self, path: str | Path) -> tuple[Path, Path]:
        """Write ``<path>.json`` and ``<path>.txt`` (``path`` may include ``.json``)."""
        base = Path(path)
        if base.suffix.lower() in {".json", ".txt"}:
            base = base.with_suffix("")
        base.parent.mkdir(parents=True, exist_ok=True)
        json_path, txt_path = base.with_suffix(".json"), base.with_suffix(".txt")
        json_path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        txt_path.write_text(self.to_text(), encoding="utf-8")
        return json_path, txt_path

    @classmethod
    def load(cls, path: str | Path) -> "MeetingTranscript":
        p = Path(path)
        if p.suffix.lower() != ".json":
            p = p.with_suffix(".json")
        return cls.from_dict(json.loads(p.read_text(encoding="utf-8")))


def segments_from_dicts(rows: Iterable[dict[str, Any]]) -> list[MeetingSegment]:
    return [MeetingSegment.from_dict(r) for r in rows]


__all__ = ["MeetingSegment", "MeetingTranscript", "format_timestamp", "segments_from_dicts"]
