"""Executor: runs tool calls through permission checks, confirmation, audit and metrics."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from nova.agent.events import EventType
from nova.agent.planner import ToolCall
from nova.logging.audit import AuditEntry
from nova.logging.logger import get_logger
from nova.security.confirmation import ConfirmationAnswer, ConfirmationRequest
from nova.tools.base import ToolContext, ToolResult

if TYPE_CHECKING:  # pragma: no cover
    from nova.app.dependency_container import Container

log = get_logger(__name__)


@dataclass
class ExecutionOutcome:
    call: ToolCall
    result: ToolResult
    approval: str  # YES | NO | AUTO | N/A
    risk: str
    cancelled: bool = False
    denied: bool = False


class Executor:
    def __init__(self, container: "Container") -> None:
        self.c = container

    def execute(self, call: ToolCall, ctx: ToolContext) -> ExecutionOutcome:
        tool = self.c.tools.get(call.tool)
        if tool is None:
            result = ToolResult.fail(f"I don't have a tool called {call.tool}.")
            return ExecutionOutcome(call, result, "N/A", "LOW", denied=True)

        risk = tool.effective_risk(call.params)
        decision = self.c.permissions.check(tool.name, tool.risk_level, tool.requires_online, effective_risk=risk)
        if decision.denied:
            self.c.audit.record(AuditEntry(tool.name, risk.name, "N/A", "denied", ctx.user_request, str(call.params)[:200], decision.reason))
            return ExecutionOutcome(call, ToolResult.fail(decision.reason), "N/A", risk.name, denied=True)

        if tool.requires_online and not self.c.online.is_connected():
            msg = "Online tools are unavailable right now, but local features still work."
            self.c.audit.record(AuditEntry(tool.name, risk.name, "N/A", "failure", ctx.user_request, detail="offline"))
            return ExecutionOutcome(call, ToolResult(success=False, output=msg, error="offline", source="online"), "N/A", risk.name)

        approval = "AUTO"
        if decision.needs_confirmation:
            request = tool.confirmation_request(call.params) or ConfirmationRequest(
                tool=tool.name, risk=risk, summary=f"This will run {tool.name} ({risk.name} risk).", params=call.params
            )
            self.c.state.set(self.c.state.state.__class__.CONFIRMING)
            self.c.events.publish(EventType.CONFIRMATION, request=request, tool=tool.name, risk=risk.name, summary=request.summary, impact=request.impact)
            answer = self.c.confirmations.ask(request)
            if answer == ConfirmationAnswer.ALWAYS:
                self.c.permissions.grant_for_session(tool.name)
                approval = "YES"
            elif answer == ConfirmationAnswer.YES:
                approval = "YES"
            else:
                approval = "NO"
                self.c.audit.record(AuditEntry(tool.name, risk.name, approval, "cancelled", ctx.user_request, request.summary))
                return ExecutionOutcome(call, ToolResult(success=False, output="Okay, cancelled.", error="cancelled", speak=True), approval, risk.name, cancelled=True)

        self.c.events.publish(EventType.TOOL_START, tool=tool.name, summary=call.summary or tool.name, params=call.params)
        t0 = time.perf_counter()
        result = tool.execute(call.params, ctx)
        latency = (time.perf_counter() - t0) * 1000
        self.c.diagnostics.record(f"tool.{tool.name}", latency, result.success)
        try:
            self.c.repos.tool_executions.record(tool.name, call.params, result.success, result.output, result.error, latency)
        except Exception as e:  # noqa: BLE001
            log.debug("tool execution record failed: %s", e)
        self.c.audit.record(
            AuditEntry(tool.name, risk.name, approval, "success" if result.success else "failure", ctx.user_request, str(call.params)[:200], result.error)
        )
        self.c.events.publish(EventType.TOOL_DONE, tool=tool.name, success=result.success, output=result.output, error=result.error, source=result.source)
        log.info("tool=%s success=%s latency_ms=%.0f", tool.name, result.success, latency)
        return ExecutionOutcome(call, result, approval, risk.name)
