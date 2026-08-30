"""Speaker labelling for meetings and the persistent "Speaker 1 -> Reddy" mapping."""
from __future__ import annotations

from typing import Any, Iterable

from nova.logging.logger import get_logger
from nova.meeting.transcription import MeetingSegment
from nova.storage.repositories.base import now_iso
from nova.storage.repositories.core import MeetingRepository

log = get_logger(__name__)


class DiarizationService:
    def __init__(
        self,
        diarizer: Any | None = None,
        known_speakers: dict[str, str] | None = None,
        repo: MeetingRepository | None = None,
    ) -> None:
        self._diarizer = diarizer
        self.known_speakers: dict[str, str] = dict(known_speakers or {})
        self._repo = repo
        if repo is not None:
            self.known_speakers.update(self._load_persisted())

    # ------------------------------------------------------------------ labelling
    def label(self, clip: Any | None, segments: Iterable[MeetingSegment]) -> list[MeetingSegment]:
        """Assign speaker labels (via the diarizer, if any) and map known labels to names."""
        segs = list(segments)
        if self._diarizer is not None and clip is not None:
            try:
                raw = self._diarizer.diarize(clip, segs)
                labelled = []
                for original, out in zip(segs, raw):
                    speaker = out.get("speaker") if isinstance(out, dict) else getattr(out, "speaker", None)
                    labelled.append(MeetingSegment(original.start_s, original.end_s, original.text, speaker or original.speaker))
                segs = labelled
            except Exception as e:  # noqa: BLE001
                log.debug("diarizer failed: %s", e)
        return self.apply_names(segs)

    def apply_names(self, segments: Iterable[MeetingSegment]) -> list[MeetingSegment]:
        out: list[MeetingSegment] = []
        for seg in segments:
            name = self.known_speakers.get(seg.speaker or "", None) if seg.speaker else None
            out.append(MeetingSegment(seg.start_s, seg.end_s, seg.text, name or seg.speaker))
        return out

    def rename(self, label: str, name: str) -> None:
        """Remember that ``label`` (e.g. "Speaker 1") is ``name`` and persist it."""
        label, name = label.strip(), name.strip()
        if not label or not name:
            return
        self.known_speakers[label] = name
        if self._repo is None:
            return
        try:
            db = self._repo.db
            row = db.fetchone("SELECT id FROM speakers WHERE label = ?", (label,))
            if row:
                db.update("speakers", int(row["id"]), {"name": name})
            else:
                db.insert("speakers", {"label": label, "name": name, "created_at": now_iso()})
        except Exception as e:  # noqa: BLE001
            log.debug("persisting speaker mapping failed: %s", e)

    def _load_persisted(self) -> dict[str, str]:
        try:
            rows = self._repo.db.fetchall("SELECT label, name FROM speakers WHERE name IS NOT NULL")  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            return {}
        return {str(r["label"]): str(r["name"]) for r in rows if r["name"]}


__all__ = ["DiarizationService"]
