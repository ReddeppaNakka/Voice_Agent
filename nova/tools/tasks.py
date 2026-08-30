"""Task manager tool (LOCAL) — persisted through ``TaskRepository``."""
from __future__ import annotations

import difflib
import re
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from nova.security.confirmation import ConfirmationRequest
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult
from nova.tools.dates import describe_when, parse_when, split_when

Action = Literal["create", "list", "complete", "update", "delete"]
Priority = Literal["low", "medium", "high"]

_HIGH_WORDS = re.compile(r"\b(urgent|urgently|asap|critical|important|high\s+priority|top\s+priority|immediately)\b", re.I)
_LOW_WORDS = re.compile(r"\b(low\s+priority|whenever|someday|not\s+urgent|no\s+rush|eventually)\b", re.I)
_PRIORITY_PHRASES = re.compile(
    r"\b(?:it'?s\s+|this\s+is\s+|,?\s*)?(urgent(?:ly)?|asap|high\s+priority|low\s+priority|top\s+priority|"
    r"not\s+urgent|no\s+rush|whenever|someday|immediately|important)\b[.,]?", re.I,
)


def infer_priority(text: str, explicit: str | None = None) -> Priority:
    if explicit in ("low", "medium", "high"):
        return explicit  # type: ignore[return-value]
    if _HIGH_WORDS.search(text or ""):
        return "high"
    if _LOW_WORDS.search(text or ""):
        return "low"
    return "medium"


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat(timespec="seconds")


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def fuzzy_pick(needle: str, rows: list[dict[str, Any]], key: str = "title", cutoff: float = 0.45) -> dict[str, Any] | None:
    """Best fuzzy match of ``needle`` against ``rows[key]`` (substring first, then difflib)."""
    if not needle or not rows:
        return None
    n = needle.strip().lower()
    for r in rows:
        if n == (r.get(key) or "").lower():
            return r
    for r in rows:
        if n in (r.get(key) or "").lower():
            return r
    titles = [(r.get(key) or "").lower() for r in rows]
    best = difflib.get_close_matches(n, titles, n=1, cutoff=cutoff)
    if best:
        return rows[titles.index(best[0])]
    # token overlap fallback (spoken requests often reorder words)
    n_tokens = set(re.findall(r"\w+", n))
    scored = sorted(
        ((len(n_tokens & set(re.findall(r"\w+", t))) / max(len(n_tokens), 1), i) for i, t in enumerate(titles)),
        reverse=True,
    )
    if scored and scored[0][0] >= 0.5:
        return rows[scored[0][1]]
    return None


class TaskInput(BaseModel):
    action: Action = "create"
    title: str | None = Field(default=None, description="Task title or the phrase identifying an existing task.")
    description: str | None = None
    priority: Priority | None = None
    due: str | None = Field(default=None, description="Natural language due date, e.g. 'tomorrow', 'Friday 5 pm'.")
    assignee: str | None = None
    status: str | None = Field(default=None, description="Filter for list: today, overdue, week, open, done, all.")
    task_id: int | None = None
    query: str | None = Field(default=None, description="Free text (used to infer filters like 'today').")


class TaskTool(Tool):
    name = "task_manager"
    description = "Create, list, complete, update and delete personal tasks with priorities and due dates."
    input_model = TaskInput
    risk_level = RiskLevel.LOW
    examples = (
        "add a task to finish the report by Friday",
        "what do I need to finish today",
        "mark the report task as done",
        "list my open tasks",
        "create an urgent task to call the bank tomorrow",
    )

    def effective_risk(self, params: dict[str, Any]) -> RiskLevel:
        return RiskLevel.MEDIUM if params.get("action") == "delete" else RiskLevel.LOW

    def confirmation_request(self, params: dict[str, Any]) -> ConfirmationRequest | None:
        if params.get("action") == "delete":
            target = params.get("title") or f"task {params.get('task_id')}"
            return ConfirmationRequest(self.name, RiskLevel.MEDIUM, f"This will delete the task '{target}'.", params=params)
        return None

    # ------------------------------------------------------------------ dispatch
    def run(self, params: TaskInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        repo = ctx.container.repos.tasks
        handler = {
            "create": self._create, "list": self._list, "complete": self._complete,
            "update": self._update, "delete": self._delete,
        }[params.action]
        return handler(params, repo, ctx)

    def _create(self, p: TaskInput, repo: Any, ctx: ToolContext) -> ToolResult:
        raw_title = (p.title or p.query or ctx.user_request or "").strip()
        if not raw_title:
            return ToolResult.fail("What should the task be called?", needs_clarification=True)
        due_dt = None
        due_desc = ""
        title = raw_title
        if p.due:
            parsed = parse_when(p.due)
            if parsed:
                due_dt = parsed.when
        if due_dt is None:
            rest, parsed = split_when(raw_title)
            if parsed and rest:
                title, due_dt = rest, parsed.when
        priority = infer_priority(f"{raw_title} {p.description or ''} {ctx.user_request}", p.priority)
        title = _PRIORITY_PHRASES.sub("", title).strip(" ,.-")
        title = re.sub(r"\s+", " ", title) or raw_title
        title = title[0].upper() + title[1:]
        row_id = repo.add(
            title, description=p.description, priority=priority, assignee=p.assignee,
            due_date=_iso(due_dt) if due_dt else None, source="voice",
        )
        if due_dt:
            due_desc = f" for {describe_when(due_dt, include_time=False)}"
        pr = " High priority." if priority == "high" else ""
        return ToolResult.ok(f"Done. Task added{due_desc}.{pr}", task_id=row_id, title=title, priority=priority,
                             due=_iso(due_dt) if due_dt else None, assignee=p.assignee)

    def _list(self, p: TaskInput, repo: Any, ctx: ToolContext) -> ToolResult:
        text = f"{p.status or ''} {p.query or ''} {ctx.user_request}".lower()
        now = datetime.now()
        start_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end_day = start_day + timedelta(days=1) - timedelta(seconds=1)
        status = (p.status or "").lower()
        if status == "done" or re.search(r"\b(done|completed|finished)\b", text) and "need to" not in text:
            rows = repo.all("status = 'done'", order="updated_at DESC", limit=20)
            label = "completed"
        elif status == "today" or re.search(r"\b(today|tonight|ivala|aaj)\b", text):
            rows = repo.due_between(_iso(start_day - timedelta(days=3650)), _iso(end_day))  # includes overdue
            label = "due today"
        elif status == "overdue" or "overdue" in text:
            rows = repo.due_between(_iso(start_day - timedelta(days=3650)), _iso(start_day - timedelta(seconds=1)))
            label = "overdue"
        elif status == "week" or re.search(r"\b(this week|week)\b", text):
            rows = repo.due_between(_iso(start_day - timedelta(days=3650)), _iso(start_day + timedelta(days=7)))
            label = "due this week"
        elif status == "high" or "high priority" in text or "important" in text:
            rows = [r for r in repo.open_tasks() if r["priority"] == "high"]
            label = "high priority"
        else:
            rows = repo.open_tasks()
            label = "open"
        if p.assignee:
            rows = [r for r in rows if (r.get("assignee") or "").lower() == p.assignee.lower()]
        if not rows:
            return ToolResult.ok(f"You have no {label} tasks.", tasks=[], count=0, filter=label)
        titles = [r["title"] for r in rows[:3]]
        spoken = ", ".join(titles) + ("" if len(rows) <= 3 else f", and {len(rows) - 3} more")
        n = len(rows)
        return ToolResult.ok(
            f"You have {n} {label} task{'s' if n != 1 else ''}: {spoken}.", tasks=rows, count=n, filter=label,
        )

    def _find(self, p: TaskInput, repo: Any, ctx: ToolContext, include_done: bool = False) -> dict[str, Any] | None:
        if p.task_id:
            return repo.get(p.task_id)
        needle = p.title or p.query or ""
        rows = repo.all(limit=200) if include_done else repo.open_tasks()
        return fuzzy_pick(needle, rows)

    def _complete(self, p: TaskInput, repo: Any, ctx: ToolContext) -> ToolResult:
        row = self._find(p, repo, ctx)
        if not row:
            return ToolResult.fail("I couldn't find a matching open task.", needs_clarification=True)
        repo.update_fields(row["id"], status="done")
        return ToolResult.ok(f"Done. Marked '{row['title']}' as complete.", task_id=row["id"], title=row["title"])

    def _update(self, p: TaskInput, repo: Any, ctx: ToolContext) -> ToolResult:
        row = self._find(p, repo, ctx, include_done=True)
        if not row:
            return ToolResult.fail("I couldn't find that task.", needs_clarification=True)
        fields: dict[str, Any] = {}
        if p.priority:
            fields["priority"] = p.priority
        if p.description:
            fields["description"] = p.description
        if p.assignee:
            fields["assignee"] = p.assignee
        if p.status in ("open", "done", "in_progress"):
            fields["status"] = p.status
        changes = []
        if p.due:
            parsed = parse_when(p.due)
            if not parsed:
                return ToolResult.fail("When should it be due?", needs_clarification=True)
            fields["due_date"] = _iso(parsed.when)
            changes.append(f"due {describe_when(parsed.when, include_time=parsed.has_time)}")
        if not fields:
            return ToolResult.fail("What should I change on that task?", needs_clarification=True)
        repo.update_fields(row["id"], **fields)
        changes += [f"{k.replace('_', ' ')} {v}" for k, v in fields.items() if k != "due_date"]
        return ToolResult.ok(f"Updated '{row['title']}': {', '.join(changes)}.", task_id=row["id"], **fields)

    def _delete(self, p: TaskInput, repo: Any, ctx: ToolContext) -> ToolResult:
        row = self._find(p, repo, ctx, include_done=True)
        if not row:
            return ToolResult.fail("I couldn't find that task.", needs_clarification=True)
        repo.delete(row["id"])
        return ToolResult.ok(f"Deleted the task '{row['title']}'.", task_id=row["id"], title=row["title"])


__all__ = ["TaskTool", "TaskInput", "infer_priority", "fuzzy_pick"]
