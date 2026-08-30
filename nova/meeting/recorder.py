"""Background meeting recorder: capture fixed-length chunks -> transcribe -> (diarize) -> segments.

The recorder, transcriber and diarizer are duck-typed so tests can inject fakes:

* ``recorder.record_fixed(seconds) -> AudioClip | None``
* ``transcriber.transcribe(clip, language=None) -> object`` with ``.text`` and optional
  ``.segments`` (each with ``start``, ``end``, ``text``, ``speaker``)
* ``diarizer.diarize(clip, segments) -> segments`` (optional)
"""
from __future__ import annotations

import threading
import time
from typing import Any

from nova.agent.events import EventBus, EventType
from nova.app.config import MeetingConfig
from nova.logging.logger import get_logger
from nova.meeting.transcription import MeetingSegment

log = get_logger(__name__)


class MeetingRecorder:
    def __init__(
        self,
        recorder: Any,
        transcriber: Any,
        diarizer: Any | None,
        config: MeetingConfig,
        events: EventBus | None = None,
        language: str | None = None,
    ) -> None:
        self._recorder = recorder
        self._transcriber = transcriber
        self._diarizer = diarizer
        self._config = config
        self._events = events
        self._language = None if language in (None, "", "auto") else language
        self._segments: list[MeetingSegment] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._started_at: float | None = None
        self._stopped_at: float | None = None
        self._offset_s = 0.0
        self.title: str | None = None
        self.errors: list[str] = []

    # ------------------------------------------------------------------ state
    @property
    def is_recording(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    @property
    def elapsed_s(self) -> float:
        if self._started_at is None:
            return 0.0
        end = self._stopped_at if self._stopped_at is not None else time.monotonic()
        return max(0.0, end - self._started_at)

    @property
    def segments(self) -> list[MeetingSegment]:
        with self._lock:
            return list(self._segments)

    # ------------------------------------------------------------------ control
    def start(self, title: str | None = None) -> None:
        if self.is_recording:
            raise RuntimeError("A meeting is already being recorded.")
        self.title = title
        self._segments = []
        self.errors = []
        self._offset_s = 0.0
        self._stop.clear()
        self._started_at = time.monotonic()
        self._stopped_at = None
        self._thread = threading.Thread(target=self._loop, name="nova-meeting-recorder", daemon=True)
        self._thread.start()
        self._publish(EventType.LISTENING, meeting=True, title=title)

    def stop(self, timeout: float | None = None) -> list[MeetingSegment]:
        """Signal the loop to stop, wait for the in-flight chunk, and return all segments."""
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            wait = timeout if timeout is not None else max(5.0, float(self._config.segment_seconds) + 5.0)
            thread.join(wait)
        self._stopped_at = time.monotonic()
        self._thread = None
        return self.segments

    # ------------------------------------------------------------------ loop
    def _loop(self) -> None:
        seconds = float(self._config.segment_seconds)
        while not self._stop.is_set():
            chunk_start = self._offset_s
            try:
                clip = self._recorder.record_fixed(seconds)
            except Exception as e:  # noqa: BLE001
                self.errors.append(f"record: {e}")
                log.warning("meeting recorder chunk failed: %s", e)
                if self._stop.wait(0.2):
                    break
                continue
            if clip is None:
                if self._stop.wait(0.05):
                    break
                continue
            duration = float(getattr(clip, "duration_s", seconds) or seconds)
            self._offset_s = chunk_start + duration
            try:
                self._process_chunk(clip, chunk_start)
            except Exception as e:  # noqa: BLE001
                self.errors.append(f"transcribe: {e}")
                log.warning("meeting chunk transcription failed: %s", e)

    def _process_chunk(self, clip: Any, offset: float) -> None:
        result = self._transcriber.transcribe(clip, language=self._language)
        raw_segments = list(getattr(result, "segments", None) or [])
        new: list[MeetingSegment] = []
        if raw_segments:
            if self._diarizer is not None:
                try:
                    raw_segments = list(self._diarizer.diarize(clip, raw_segments))
                except Exception as e:  # noqa: BLE001
                    log.debug("diarization failed for chunk: %s", e)
            for seg in raw_segments:
                text = str(_attr(seg, "text", "")).strip()
                if not text:
                    continue
                new.append(MeetingSegment(
                    start_s=offset + float(_attr(seg, "start", 0.0) or 0.0),
                    end_s=offset + float(_attr(seg, "end", 0.0) or 0.0),
                    text=text, speaker=_attr(seg, "speaker", None),
                ))
        else:
            text = str(getattr(result, "text", "") or "").strip()
            if text:
                duration = float(getattr(clip, "duration_s", 0.0) or getattr(result, "duration_s", 0.0) or 0.0)
                new.append(MeetingSegment(start_s=offset, end_s=offset + duration, text=text, speaker=None))
        if not new:
            return
        with self._lock:
            self._segments.extend(new)
        for seg in new:
            self._publish(EventType.TRANSCRIPT, text=seg.text, speaker=seg.speaker, meeting=True, start_s=seg.start_s)

    def _publish(self, event_type: EventType, **payload: Any) -> None:
        if self._events is not None:
            try:
                self._events.publish(event_type, **payload)
            except Exception:  # noqa: BLE001
                pass


def _attr(obj: Any, name: str, default: Any) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


__all__ = ["MeetingRecorder"]
