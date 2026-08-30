"""Audit trail of agent actions (who asked for what, risk, approval, outcome)."""
from __future__ import annotations

from dataclasses import dataclass

from nova.logging.logger import get_logger, redact
from nova.storage.repositories import AuditRepository

log = get_logger(__name__)


@dataclass
class AuditEntry:
    tool: str
    risk_level: str
    approval: str  # YES | NO | AUTO | N/A
    result: str  # success | failure | denied | cancelled
    request: str | None = None
    action: str | None = None
    detail: str | None = None


class AuditLog:
    def __init__(self, repo: AuditRepository | None) -> None:
        self._repo = repo

    def record(self, entry: AuditEntry) -> None:
        detail = redact(entry.detail or "")
        log.info(
            "audit tool=%s risk=%s approval=%s result=%s",
            entry.tool, entry.risk_level, entry.approval, entry.result,
            extra={"nova_request": redact(entry.request or ""), "nova_action": entry.action},
        )
        if self._repo is not None:
            self._repo.record(
                tool=entry.tool, risk_level=entry.risk_level, approval=entry.approval, result=entry.result,
                request=redact(entry.request or "") or None, action=entry.action, detail=detail or None,
            )

    def recent(self, limit: int = 50) -> list[dict]:
        return self._repo.recent(limit) if self._repo else []
