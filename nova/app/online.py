"""OPTIONAL ONLINE — connectivity detection. Never contacts the network unless online tools are enabled."""
from __future__ import annotations

import threading
import time

from nova.agent.events import EventBus, EventType
from nova.app.config import OnlineConfig
from nova.logging.diagnostics import Diagnostics


class OnlineStatus:
    def __init__(self, config: OnlineConfig, diagnostics: Diagnostics, events: EventBus, ttl_seconds: float = 30.0) -> None:
        self.config = config
        self._diag = diagnostics
        self._events = events
        self._ttl = ttl_seconds
        self._last_check = 0.0
        self._connected = False
        self._lock = threading.Lock()
        if not config.enabled:
            diagnostics.set_health("Internet", "disabled", "online tools off", local=False)

    @property
    def enabled(self) -> bool:
        return self.config.enabled

    def set_enabled(self, enabled: bool) -> None:
        self.config.enabled = enabled
        self._last_check = 0.0
        if not enabled:
            self._diag.set_health("Internet", "disabled", "online tools off", local=False)

    def is_connected(self, force: bool = False) -> bool:
        if not self.config.enabled:
            return False
        with self._lock:
            now = time.monotonic()
            if not force and now - self._last_check < self._ttl:
                return self._connected
            self._last_check = now
            self._connected = self._probe()
            self._diag.set_health(
                "Internet", "ready" if self._connected else "unavailable",
                "connected" if self._connected else "no connection", local=False,
            )
            self._events.publish(EventType.HEALTH, name="Internet", state="ready" if self._connected else "unavailable")
            return self._connected

    def _probe(self) -> bool:
        try:
            import httpx

            r = httpx.get(self.config.check_url, timeout=3.0, follow_redirects=True)
            return r.status_code < 500
        except Exception:  # noqa: BLE001
            return False

    def mode_label(self) -> str:
        if not self.config.enabled:
            return "LOCAL MODE"
        return "ONLINE TOOLS AVAILABLE" if self.is_connected() else "OFFLINE MODE"
