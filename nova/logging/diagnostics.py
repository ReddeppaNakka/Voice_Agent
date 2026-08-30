"""Latency metrics and subsystem health snapshots (observability)."""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator, Literal

HealthState = Literal["ready", "loading", "unavailable", "disabled", "unknown"]


@dataclass
class SubsystemHealth:
    name: str
    state: HealthState = "unknown"
    detail: str = ""
    local: bool = True  # False => OPTIONAL ONLINE


@dataclass
class MetricSummary:
    name: str
    count: int
    last_ms: float
    avg_ms: float
    p95_ms: float
    failures: int


@dataclass
class Diagnostics:
    """Thread-safe collector for latencies and health states."""

    max_samples: int = 200
    _samples: dict[str, deque[float]] = field(default_factory=lambda: defaultdict(lambda: deque(maxlen=200)))
    _failures: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    _health: dict[str, SubsystemHealth] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def record(self, metric: str, ms: float, ok: bool = True) -> None:
        with self._lock:
            self._samples[metric].append(ms)
            if not ok:
                self._failures[metric] += 1

    @contextmanager
    def timer(self, metric: str) -> Iterator[None]:
        t0 = time.perf_counter()
        ok = True
        try:
            yield
        except Exception:
            ok = False
            raise
        finally:
            self.record(metric, (time.perf_counter() - t0) * 1000, ok)

    def set_health(self, name: str, state: HealthState, detail: str = "", local: bool = True) -> None:
        with self._lock:
            self._health[name] = SubsystemHealth(name, state, detail, local)

    def health(self) -> list[SubsystemHealth]:
        with self._lock:
            return sorted(self._health.values(), key=lambda h: h.name)

    def summary(self) -> list[MetricSummary]:
        out: list[MetricSummary] = []
        with self._lock:
            for name, samples in self._samples.items():
                if not samples:
                    continue
                ordered = sorted(samples)
                p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
                out.append(
                    MetricSummary(
                        name=name,
                        count=len(samples),
                        last_ms=round(samples[-1], 1),
                        avg_ms=round(sum(samples) / len(samples), 1),
                        p95_ms=round(p95, 1),
                        failures=self._failures.get(name, 0),
                    )
                )
        return sorted(out, key=lambda m: m.name)

    def render(self) -> str:
        lines = ["System Status", "-" * 40]
        for h in self.health():
            tag = "LOCAL" if h.local else "ONLINE"
            lines.append(f"{h.name:<16}{h.state:<13}{tag:<8}{h.detail}")
        metrics = self.summary()
        if metrics:
            lines += ["", "Latency (ms)", "-" * 40]
            for m in metrics:
                lines.append(f"{m.name:<24}n={m.count:<4} last={m.last_ms:<8} avg={m.avg_ms:<8} p95={m.p95_ms:<8} fail={m.failures}")
        return "\n".join(lines)
