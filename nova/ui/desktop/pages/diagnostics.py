"""Diagnostics page: subsystem health, latency metrics and the audit log."""
from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from nova.ui.desktop.pages.common import BasePage, button_row, fill_table, make_table


class DiagnosticsPage(BasePage):
    title = "Diagnostics"

    def __init__(self, container: Any, parent: QWidget | None = None) -> None:
        super().__init__(container, parent)
        self.header("Diagnostics", "Health, latency and the audit trail of every tool Nova ran.")
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        self.layout_.addLayout(button_row(refresh))

        for title, attr, headers in (
            ("Subsystem health", "health_table", ["Subsystem", "State", "Scope", "Detail"]),
            ("Latency (ms)", "metrics_table", ["Metric", "Count", "Last", "Average", "p95", "Failures"]),
            ("Audit log", "audit_table", ["When", "Tool", "Risk", "Approval", "Result", "Request", "Detail"]),
        ):
            lbl = QLabel(title.upper())
            lbl.setProperty("role", "section")
            self.layout_.addWidget(lbl)
            table = make_table(headers)
            setattr(self, attr, table)
            self.layout_.addWidget(table, 1)
        self.layout_.addWidget(self._status)

    def refresh(self) -> None:
        diag = self.container.diagnostics
        fill_table(
            self.health_table,
            ((h.name, h.state, "LOCAL" if h.local else "ONLINE", h.detail) for h in diag.health()),
        )
        fill_table(
            self.metrics_table,
            ((m.name, m.count, m.last_ms, m.avg_ms, m.p95_ms, m.failures) for m in diag.summary()),
        )
        audit = self.guarded(lambda: self.container.repos.audit.recent(limit=200), "Audit log unavailable") or []
        fill_table(
            self.audit_table,
            (
                (
                    str(a.get("created_at", ""))[:19].replace("T", " "), a.get("tool"), a.get("risk_level"), a.get("approval"),
                    a.get("result"), (a.get("request") or "")[:80], (a.get("detail") or "")[:120],
                )
                for a in audit
            ),
        )
        self.set_status(f"{len(audit)} audit entries")


__all__ = ["DiagnosticsPage"]
