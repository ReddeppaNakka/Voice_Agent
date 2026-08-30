"""Notes tool (LOCAL) — quick capture and search through ``NoteRepository``."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from nova.security.confirmation import ConfirmationRequest
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult
from nova.tools.tasks import fuzzy_pick

_LEADING = re.compile(
    r"^(?:please\s+)?(?:nova[, ]+)?(?:remember\s+that|remember|note\s+that|note\s+down\s+that|note\s+down|"
    r"take\s+a\s+note\s+that|take\s+a\s+note|make\s+a\s+note\s+that|make\s+a\s+note|write\s+down\s+that|"
    r"write\s+down|save\s+a\s+note\s+that|save\s+a\s+note|jot\s+down)\s*[:,]?\s*", re.I,
)


def clean_note_content(text: str) -> str:
    t = _LEADING.sub("", (text or "").strip())
    t = t.strip(" .,:")
    return t[0].upper() + t[1:] if t else t


def derive_title(content: str, max_words: int = 6) -> str:
    words = re.findall(r"\S+", content)
    title = " ".join(words[:max_words]).rstrip(",.;:")
    return title + ("..." if len(words) > max_words else "")


def _period_start(text: str, now: datetime) -> tuple[datetime, str]:
    t = (text or "").lower()
    if "today" in t or "24 hours" in t:
        return now - timedelta(days=1), "from the last day"
    if "month" in t:
        return now - timedelta(days=30), "from this month"
    if "yesterday" in t:
        return now - timedelta(days=2), "since yesterday"
    return now - timedelta(days=7), "from this week"


class NoteInput(BaseModel):
    action: Literal["create", "search", "list", "delete"] = "create"
    title: str | None = None
    content: str | None = Field(default=None, description="Note body; leading 'remember that' is stripped.")
    query: str | None = Field(default=None, description="Search text, or a period like 'this week' for list.")
    note_id: int | None = None
    tags: list[str] = Field(default_factory=list)


class NoteTool(Tool):
    name = "notes"
    description = "Capture, search, list and delete short notes ('remember that the client meeting is on Friday')."
    input_model = NoteInput
    risk_level = RiskLevel.LOW
    examples = (
        "remember that the client meeting is on Friday",
        "take a note: buy a new charger",
        "search my notes for wifi password",
        "what notes did I make this week",
    )

    def effective_risk(self, params: dict[str, Any]) -> RiskLevel:
        return RiskLevel.MEDIUM if params.get("action") == "delete" else RiskLevel.LOW

    def confirmation_request(self, params: dict[str, Any]) -> ConfirmationRequest | None:
        if params.get("action") == "delete":
            target = params.get("title") or params.get("query") or f"note {params.get('note_id')}"
            return ConfirmationRequest(self.name, RiskLevel.MEDIUM, f"This will delete the note '{target}'.", params=params)
        return None

    def run(self, params: NoteInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        repo = ctx.container.repos.notes
        if params.action == "create":
            content = clean_note_content(params.content or params.query or ctx.user_request)
            if not content:
                return ToolResult.fail("What should the note say?", needs_clarification=True)
            title = (params.title or derive_title(content)).strip()
            row_id = repo.add(content, title=title, tags=params.tags)
            return ToolResult.ok("Noted.", note_id=row_id, title=title, content=content)
        if params.action == "search":
            needle = (params.query or params.title or params.content or "").strip()
            if not needle:
                return ToolResult.fail("What should I search your notes for?", needs_clarification=True)
            rows = repo.search(needle)
            if not rows:
                # fall back to keyword-wise search for spoken queries
                seen: dict[int, dict[str, Any]] = {}
                for word in re.findall(r"\w{3,}", needle):
                    for r in repo.search(word):
                        seen.setdefault(r["id"], r)
                rows = list(seen.values())
            if not rows:
                return ToolResult.ok(f"I found no notes about {needle}.", notes=[], count=0)
            first = rows[0]
            more = f" and {len(rows) - 1} more" if len(rows) > 1 else ""
            return ToolResult.ok(f"I found {len(rows)} note{'s' if len(rows) != 1 else ''}{more}. The latest says: {first['content']}",
                                 notes=rows, count=len(rows))
        if params.action == "list":
            now = datetime.now(timezone.utc)
            since, label = _period_start(f"{params.query or ''} {ctx.user_request}", now)
            rows = repo.since(since.isoformat(timespec="seconds"))
            if not rows:
                return ToolResult.ok(f"You have no notes {label}.", notes=[], count=0)
            titles = ", ".join((r.get("title") or derive_title(r["content"])) for r in rows[:3])
            more = f", and {len(rows) - 3} more" if len(rows) > 3 else ""
            return ToolResult.ok(f"You have {len(rows)} note{'s' if len(rows) != 1 else ''} {label}: {titles}{more}.",
                                 notes=rows, count=len(rows))
        # delete
        row = None
        if params.note_id:
            row = repo.get(params.note_id)
        else:
            needle = params.title or params.query or params.content or ""
            rows = repo.all(limit=200)
            row = fuzzy_pick(needle, rows, key="title") or fuzzy_pick(needle, rows, key="content")
        if not row:
            return ToolResult.fail("I couldn't find that note.", needs_clarification=True)
        repo.delete(row["id"])
        return ToolResult.ok(f"Deleted the note '{row.get('title') or derive_title(row['content'])}'.", note_id=row["id"])


__all__ = ["NoteTool", "NoteInput", "clean_note_content", "derive_title"]
