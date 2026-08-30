"""Background scheduler that fires due reminders through the event bus (LOCAL)."""
from __future__ import annotations

import threading
from datetime import datetime
from typing import Any

from nova.agent.events import EventBus, EventType
from nova.logging.logger import get_logger
from nova.storage.repositories.core import ReminderRepository

log = get_logger(__name__)


class ReminderScheduler:
    def __init__(self, reminders: ReminderRepository, events: EventBus, poll_seconds: float = 15.0) -> None:
        self._repo = reminders
        self._events = events
        self.poll_seconds = poll_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="nova-reminders", daemon=True)
        self._thread.start()
        log.info("reminder scheduler started (poll=%ss)", self.poll_seconds)

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def check_now(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Fire every reminder due at ``now``; returns the fired rows."""
        now = now or datetime.now()
        fired: list[dict[str, Any]] = []
        with self._lock:
            try:
                due = self._repo.due(now.replace(microsecond=0).isoformat(timespec="seconds"))
            except Exception as e:  # noqa: BLE001
                log.warning("reminder check failed: %s", e)
                return fired
            for row in due:
                try:
                    self._repo.mark_fired(row["id"])
                    self._events.publish(EventType.REMINDER, text=row["text"], reminder_id=row["id"], due_at=row["due_at"])
                    fired.append(row)
                    log.info("reminder fired id=%s", row["id"])
                except Exception as e:  # noqa: BLE001
                    log.warning("could not fire reminder %s: %s", row.get("id"), e)
        return fired

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.check_now()
            self._stop.wait(self.poll_seconds)


__all__ = ["ReminderScheduler"]
