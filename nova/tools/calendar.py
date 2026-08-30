"""Calendar tool (LOCAL by default).

``CalendarProvider`` is the seam for external calendars. Only the local SQLite provider ships;
see :func:`provider_factory` for how to plug in Google or Outlook without touching the tool.
"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from nova.app.config import NovaConfig
from nova.security.confirmation import ConfirmationRequest
from nova.security.risk_levels import RiskLevel
from nova.security.secrets import SecretStore
from nova.storage.repositories.core import CalendarRepository
from nova.tools.base import Tool, ToolContext, ToolResult
from nova.tools.dates import describe_when, parse_when, split_when
from nova.tools.tasks import fuzzy_pick


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat(timespec="seconds")


@dataclass
class CalendarEvent:
    id: int | str
    title: str
    start: datetime
    end: datetime | None = None
    location: str | None = None
    notes: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "start": _iso(self.start), "end": _iso(self.end) if self.end else None,
                "location": self.location, "notes": self.notes}


class CalendarProvider(ABC):
    name = "base"

    @abstractmethod
    def list_events(self, start: datetime, end: datetime) -> list[CalendarEvent]: ...

    @abstractmethod
    def add_event(self, title: str, start: datetime, end: datetime | None = None, location: str | None = None, notes: str | None = None) -> CalendarEvent: ...

    def delete_event(self, event_id: int | str) -> bool:  # optional for read-only providers
        return False


class LocalCalendarProvider(CalendarProvider):
    name = "local"

    def __init__(self, repo: CalendarRepository) -> None:
        self._repo = repo

    @staticmethod
    def _row(r: dict[str, Any]) -> CalendarEvent:
        return CalendarEvent(r["id"], r["title"], datetime.fromisoformat(r["start_at"]),
                             datetime.fromisoformat(r["end_at"]) if r.get("end_at") else None, r.get("location"), r.get("notes"))

    def list_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        return [self._row(r) for r in self._repo.between(_iso(start), _iso(end))]

    def add_event(self, title: str, start: datetime, end: datetime | None = None, location: str | None = None, notes: str | None = None) -> CalendarEvent:
        row_id = self._repo.add(title, _iso(start), _iso(end) if end else None, location, notes)
        return CalendarEvent(row_id, title, start, end, location, notes)

    def delete_event(self, event_id: int | str) -> bool:
        return self._repo.delete(int(event_id))

    def all_upcoming(self, limit: int = 200) -> list[CalendarEvent]:
        return [self._row(r) for r in self._repo.all("start_at >= ?", (_iso(datetime.now() - timedelta(days=1)),), order="start_at ASC", limit=limit)]


def provider_factory(config: NovaConfig, secrets: SecretStore, repo: CalendarRepository) -> CalendarProvider:
    """Return the calendar backend.

    Only the local provider exists today. To add another backend:

    1. Subclass :class:`CalendarProvider` (e.g. ``GoogleCalendarProvider``) implementing
       ``list_events``/``add_event`` (and optionally ``delete_event``) with the vendor SDK or
       plain ``httpx`` calls. Mark it OPTIONAL ONLINE and never raise for network failures the
       tool should report — raise ``ConnectionError`` and the tool turns it into a spoken failure.
    2. Read credentials only through ``secrets.get("NOVA_GOOGLE_CALENDAR_TOKEN")`` (never config).
    3. Return it here when the secret is present, e.g.
       ``if secrets.has("NOVA_GOOGLE_CALENDAR_TOKEN"): return GoogleCalendarProvider(secrets)``.
    """
    return LocalCalendarProvider(repo)


_TITLE_LEADING = re.compile(
    r"^(?:please\s+)?(?:add|schedule|create|put|book|set\s+up)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:meeting|event|appointment|call)?\s*"
    r"(?:with|for|about|called|titled|named|to)?\s*", re.I,
)
_TRAILING = re.compile(r"\s+(?:to|on|in|at)\s+(?:my\s+)?calendar\s*$", re.I)


class CalendarInput(BaseModel):
    action: Literal["add", "list", "delete"] = "list"
    title: str | None = None
    when: str | None = Field(default=None, description="Start time in natural language.")
    duration_minutes: int = Field(default=60, ge=5, le=24 * 60)
    location: str | None = None
    notes: str | None = None
    period: Literal["today", "tomorrow", "week", "upcoming"] | None = Field(default=None, description="Range for list.")
    event_id: int | None = None


class CalendarTool(Tool):
    name = "calendar"
    description = "Add and review calendar events for today, tomorrow or this week."
    input_model = CalendarInput
    risk_level = RiskLevel.LOW
    examples = (
        "what's on my calendar today",
        "schedule a meeting with Ravi tomorrow at 3 pm",
        "what meetings do I have this week",
        "add dentist appointment on Friday at 10 am",
    )

    def __init__(self, provider: CalendarProvider | None = None) -> None:
        self._provider = provider

    def effective_risk(self, params: dict[str, Any]) -> RiskLevel:
        return RiskLevel.MEDIUM if params.get("action") == "delete" else RiskLevel.LOW

    def confirmation_request(self, params: dict[str, Any]) -> ConfirmationRequest | None:
        if params.get("action") == "delete":
            return ConfirmationRequest(self.name, RiskLevel.MEDIUM, f"This will remove the event '{params.get('title') or params.get('event_id')}' from your calendar.", params=params)
        return None

    def _get_provider(self, ctx: ToolContext) -> CalendarProvider:
        if self._provider is None:
            self._provider = provider_factory(ctx.container.config, ctx.container.secrets, ctx.container.repos.calendar)
        return self._provider

    def run(self, params: CalendarInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        provider = self._get_provider(ctx)
        now = datetime.now()
        if params.action == "add":
            raw = (params.title or "").strip()
            parsed = parse_when(params.when) if params.when else None
            title = raw
            if parsed is None:
                rest, parsed = split_when(raw or ctx.user_request)
                if parsed:
                    title = rest if raw else rest
            if parsed is None:
                return ToolResult.fail("When should I schedule it?", needs_clarification=True)
            title = _TRAILING.sub("", _TITLE_LEADING.sub("", title)).strip(" ,.") or "Meeting"
            title = title[0].upper() + title[1:]
            start = parsed.when
            end = start + timedelta(minutes=params.duration_minutes)
            try:
                event = provider.add_event(title, start, end, params.location, params.notes)
            except Exception as e:  # noqa: BLE001
                return ToolResult.fail(f"I couldn't save that event. ({type(e).__name__}: {e})")
            return ToolResult.ok(f"Scheduled {title} {describe_when(start, now)}.", event=event.to_dict())

        if params.action == "list":
            period = params.period or _infer_period(ctx.user_request)
            start, end, label = _range_for(period, now)
            try:
                events = provider.list_events(start, end)
            except Exception as e:  # noqa: BLE001
                return ToolResult.fail(f"I couldn't read your calendar. ({type(e).__name__}: {e})")
            if not events:
                return ToolResult.ok(f"Nothing on your calendar {label}.", events=[], count=0, period=period)
            parts = [f"{e.title} {describe_when(e.start, now) if period != 'today' else 'at ' + describe_when(e.start, now).split(' at ')[-1]}" for e in events[:3]]
            more = f", and {len(events) - 3} more" if len(events) > 3 else ""
            return ToolResult.ok(f"You have {len(events)} event{'s' if len(events) != 1 else ''} {label}: {'; '.join(parts)}{more}.",
                                 events=[e.to_dict() for e in events], count=len(events), period=period)

        # delete
        start, end, _ = _range_for("upcoming", now)
        events = provider.list_events(start, end)
        target = None
        if params.event_id is not None:
            target = next((e for e in events if str(e.id) == str(params.event_id)), None)
        else:
            rows = [{"id": e.id, "title": e.title} for e in events]
            hit = fuzzy_pick(params.title or ctx.user_request, rows)
            target = next((e for e in events if hit and e.id == hit["id"]), None)
        if target is None:
            return ToolResult.fail("I couldn't find that event.", needs_clarification=True)
        if not provider.delete_event(target.id):
            return ToolResult.fail("That calendar doesn't allow deleting events from here.")
        return ToolResult.ok(f"Removed {target.title} from your calendar.", event=target.to_dict())


def _infer_period(text: str) -> str:
    t = (text or "").lower()
    if "tomorrow" in t or "repu" in t or "kal" in t:
        return "tomorrow"
    if "week" in t:
        return "week"
    if "today" in t or "ivala" in t or "aaj" in t:
        return "today"
    return "upcoming"


def _range_for(period: str, now: datetime) -> tuple[datetime, datetime, str]:
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "today":
        return day0, day0 + timedelta(days=1) - timedelta(seconds=1), "today"
    if period == "tomorrow":
        return day0 + timedelta(days=1), day0 + timedelta(days=2) - timedelta(seconds=1), "tomorrow"
    if period == "week":
        return day0, day0 + timedelta(days=7), "this week"
    return day0, day0 + timedelta(days=90), "coming up"


__all__ = ["CalendarTool", "CalendarProvider", "LocalCalendarProvider", "CalendarEvent", "provider_factory", "CalendarInput"]
