"""Daily briefing and weekly review (LOCAL; weather/news only when online tools are enabled and connected)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel

from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult
from nova.tools.dates import describe_when


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat(timespec="seconds")


def _greeting(now: datetime) -> str:
    if now.hour < 12:
        return "Good morning"
    if now.hour < 17:
        return "Good afternoon"
    return "Good evening"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' if n != 1 else ''}"


class BriefingInput(BaseModel):
    action: Literal["daily", "weekly_review"] = "daily"
    include_online: bool = True


class BriefingTool(Tool):
    name = "daily_briefing"
    description = "A spoken summary of today's tasks, meetings, reminders and recent notes (plus weather and news when online)."
    input_model = BriefingInput
    risk_level = RiskLevel.LOW
    examples = ("give me my daily briefing", "what's my day look like", "morning briefing", "weekly review")

    def run(self, params: BriefingInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        return self._weekly(ctx) if params.action == "weekly_review" else self._daily(ctx, params.include_online)

    def _daily(self, ctx: ToolContext, include_online: bool) -> ToolResult:
        repos = ctx.container.repos
        now = datetime.now()
        day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day0 + timedelta(days=1) - timedelta(seconds=1)
        tasks = repos.tasks.due_between(_iso(day0 - timedelta(days=3650)), _iso(day_end))
        overdue = [t for t in tasks if (t.get("due_date") or "") < _iso(day0)]
        events = repos.calendar.between(_iso(day0), _iso(day_end))
        reminders = [r for r in repos.reminders.pending() if r["due_at"] <= _iso(day_end)]
        notes = repos.notes.since((datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds"))
        high = [t for t in tasks if t.get("priority") == "high"]
        top = high[0] if high else (overdue[0] if overdue else (tasks[0] if tasks else None))

        parts = [f"{_greeting(now)}{', ' + ctx.container.config.personality.user_name if ctx.container.config.personality.user_name else ''}."]
        summary = f"You have {_plural(len(tasks), 'task')}, {_plural(len(events), 'meeting')} and {_plural(len(reminders), 'reminder')} today."
        parts.append(summary)
        if overdue:
            parts.append(f"{_plural(len(overdue), 'task')} {'are' if len(overdue) != 1 else 'is'} overdue.")
        if top:
            parts.append(f"Highest priority: {top['title']}.")
        if events:
            first = events[0]
            parts.append(f"First meeting: {first['title']} at {describe_when(datetime.fromisoformat(first['start_at']), now).split(' at ')[-1]}.")
        if notes:
            parts.append(f"You made {_plural(len(notes), 'note')} in the last day.")

        data: dict[str, Any] = {"tasks": tasks, "overdue": overdue, "events": events, "reminders": reminders, "notes": notes, "weather": None, "news": None}
        online = ctx.container.online
        if include_online and online.enabled and online.is_connected():
            data["weather"] = self._weather_line(ctx, parts)
            data["news"] = self._news_line(ctx, parts)
        elif include_online and online.enabled:
            parts.append("You're offline, so I'm skipping weather and news.")
        return ToolResult.ok(" ".join(parts), **data)

    def _weather_line(self, ctx: ToolContext, parts: list[str]) -> dict[str, Any] | None:
        if not ctx.container.config.online.default_location:
            return None  # nothing to ask about; the weather tool would only ask for a city
        try:
            from nova.tools.weather import WeatherTool

            tool = ctx.container.tools.get("weather") if ctx.container.is_loaded("tools") else None
            tool = tool or WeatherTool(ctx.container.config)
            res = tool.execute({"when": "today"}, ToolContext(ctx.container, "weather today"))
            if res.success:
                parts.append(res.output)
                return res.data
        except Exception:  # noqa: BLE001
            pass
        return None

    def _news_line(self, ctx: ToolContext, parts: list[str]) -> dict[str, Any] | None:
        try:
            from nova.tools.news import NewsTool

            tool = ctx.container.tools.get("news") if ctx.container.is_loaded("tools") else None
            tool = tool or NewsTool(ctx.container.config)
            res = tool.execute({"limit": 3}, ToolContext(ctx.container, "headlines"))
            if res.success and res.data.get("headlines"):
                parts.append("In the news: " + "; ".join(h["title"] for h in res.data["headlines"][:2]) + ".")
                return res.data
        except Exception:  # noqa: BLE001
            pass
        return None

    def _weekly(self, ctx: ToolContext) -> ToolResult:
        repos = ctx.container.repos
        now = datetime.now()
        week_ago_local = _iso(now - timedelta(days=7))
        week_ago_utc = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds")
        done = repos.tasks.all("status = 'done' AND updated_at >= ?", (week_ago_utc,), order="updated_at DESC")
        open_tasks = repos.tasks.open_tasks()
        overdue = [t for t in open_tasks if t.get("due_date") and t["due_date"] < _iso(now)]
        notes = repos.notes.since(week_ago_utc)
        events = repos.calendar.between(week_ago_local, _iso(now))
        upcoming = repos.calendar.between(_iso(now), _iso(now + timedelta(days=7)))
        study = repos.study.all("created_at >= ?", (week_ago_utc,))
        parts = [f"Here's your week. You completed {_plural(len(done), 'task')} and have {_plural(len(open_tasks), 'task')} still open"]
        parts[0] += f", {len(overdue)} overdue." if overdue else "."
        parts.append(f"You had {_plural(len(events), 'meeting')} and wrote {_plural(len(notes), 'note')}.")
        if study:
            avg = sum(float(s["score"]) for s in study) / len(study)
            parts.append(f"You did {_plural(len(study), 'study session')} averaging {round(avg * 100)} percent.")
        if upcoming:
            parts.append(f"Next week starts with {upcoming[0]['title']} {describe_when(datetime.fromisoformat(upcoming[0]['start_at']), now)}.")
        if overdue:
            parts.append(f"Consider tackling {overdue[0]['title']} first.")
        return ToolResult.ok(" ".join(parts), completed=done, open=open_tasks, overdue=overdue, notes=notes, meetings=events, upcoming=upcoming, study=study)


__all__ = ["BriefingTool", "BriefingInput"]
