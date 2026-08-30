"""Reminder tool (LOCAL). Due reminders are fired by :mod:`nova.agent.reminder_scheduler`."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from nova.security.confirmation import ConfirmationRequest
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult
from nova.tools.dates import describe_when, parse_when, split_when
from nova.tools.tasks import fuzzy_pick

CLARIFY = "When exactly should I remind you?"
MIN_AMBIGUOUS_CONFIDENCE = 0.6


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat(timespec="seconds")


class ReminderInput(BaseModel):
    action: Literal["create", "list", "delete"] = "create"
    text: str | None = Field(default=None, description="What to remind about (may include the time phrase).")
    when: str | None = Field(default=None, description="Natural language time, e.g. 'tomorrow at 5 pm'.")
    reminder_id: int | None = None


class ReminderTool(Tool):
    name = "reminder"
    description = "Set, list and delete timed reminders that NOVA announces when due."
    input_model = ReminderInput
    risk_level = RiskLevel.LOW
    examples = (
        "remind me to call mom tomorrow at 5 pm",
        "set a reminder to drink water in 30 minutes",
        "what reminders do I have",
        "delete the reminder about the dentist",
    )

    def effective_risk(self, params: dict[str, Any]) -> RiskLevel:
        return RiskLevel.LOW

    def confirmation_request(self, params: dict[str, Any]) -> ConfirmationRequest | None:
        return None

    def run(self, params: ReminderInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        repo = ctx.container.repos.reminders
        if params.action == "list":
            rows = repo.pending()
            if not rows:
                return ToolResult.ok("You have no pending reminders.", reminders=[], count=0)
            now = datetime.now()
            parts = []
            for r in rows[:3]:
                dt = datetime.fromisoformat(r["due_at"])
                parts.append(f"{r['text']} {describe_when(dt, now)}")
            more = f", and {len(rows) - 3} more" if len(rows) > 3 else ""
            return ToolResult.ok(f"You have {len(rows)} reminder{'s' if len(rows) != 1 else ''}: {'; '.join(parts)}{more}.",
                                 reminders=rows, count=len(rows))
        if params.action == "delete":
            rows = repo.pending()
            row = repo.get(params.reminder_id) if params.reminder_id else fuzzy_pick(params.text or ctx.user_request, rows, key="text")
            if not row:
                return ToolResult.fail("I couldn't find that reminder.", needs_clarification=True)
            repo.delete(row["id"])
            return ToolResult.ok(f"Deleted the reminder to {row['text']}.", reminder_id=row["id"])

        # create
        text = (params.text or "").strip()
        parsed = parse_when(params.when) if params.when else None
        if parsed is None:
            rest, parsed = split_when(text or ctx.user_request)
            if parsed:
                text = rest or text
        if not text:
            rest, _ = split_when(ctx.user_request)
            text = rest
        if parsed is None or (parsed.ambiguous and parsed.confidence < MIN_AMBIGUOUS_CONFIDENCE):
            return ToolResult(success=False, output=CLARIFY, error="time missing or ambiguous",
                              data={"needs_clarification": True, "text": text})
        if not text:
            return ToolResult(success=False, output="What should I remind you about?",
                              data={"needs_clarification": True, "when": _iso(parsed.when)})
        if parsed.when <= datetime.now():
            return ToolResult.fail("That time has already passed. When should I remind you?", needs_clarification=True)
        row_id = repo.add(text, _iso(parsed.when))
        spoken = describe_when(parsed.when)
        return ToolResult.ok(f"Okay, I'll remind you to {text} {spoken}.", reminder_id=row_id, text=text,
                             due_at=_iso(parsed.when), ambiguous=parsed.ambiguous, confidence=parsed.confidence)


__all__ = ["ReminderTool", "ReminderInput", "CLARIFY"]
