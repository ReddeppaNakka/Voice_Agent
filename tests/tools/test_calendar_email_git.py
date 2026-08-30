from __future__ import annotations

from datetime import datetime, timedelta

from nova.app.config import PROJECT_ROOT
from nova.security.risk_levels import RiskLevel
from nova.tools.base import ToolContext
from nova.tools.calendar import CalendarTool, LocalCalendarProvider, provider_factory
from nova.tools.email import EmailTool, LocalDraftProvider, make_email_provider
from nova.tools.github import GitTool


def test_calendar_add_list_delete(container):
    tool = CalendarTool()
    ctx = ToolContext(container, "")
    res = tool.execute({"action": "add", "title": "Meeting with Ravi", "when": "tomorrow at 3 pm"}, ctx)
    assert res.success and "tomorrow at 3 PM" in res.output
    assert tool.execute({"action": "add", "title": "schedule a call with the client on Friday at 10 am"}, ctx).success
    today = tool.execute({"action": "list", "period": "today"}, ctx)
    assert today.success and today.data["count"] == 0
    tomorrow = tool.execute({"action": "list"}, ToolContext(container, "what's on my calendar tomorrow"))
    assert tomorrow.data["count"] == 1 and tomorrow.data["events"][0]["title"] == "Meeting with Ravi"
    week = tool.execute({"action": "list", "period": "week"}, ctx)
    assert week.data["count"] >= 1
    no_when = tool.execute({"action": "add", "title": "dentist"}, ctx)
    assert no_when.success is False and no_when.data["needs_clarification"]
    assert tool.effective_risk({"action": "delete"}) == RiskLevel.MEDIUM
    dele = tool.execute({"action": "delete", "title": "ravi"}, ctx)
    assert dele.success
    assert tool.execute({"action": "list", "period": "tomorrow"}, ctx).data["count"] == 0
    assert isinstance(provider_factory(container.config, container.secrets, container.repos.calendar), LocalCalendarProvider)


def test_email_draft_and_send(container, tmp_path):
    provider = make_email_provider(container.config, container.secrets, container.path_guard)
    assert isinstance(provider, LocalDraftProvider)  # no secrets -> local drafts only
    tool = EmailTool(provider)
    container.llm.provider.add_rule("Write an email to", "Subject: Rescheduling tomorrow's meeting\n\nHi Priya,\nCould we move tomorrow's meeting to 4 PM?\nThanks,\nUday")
    res = tool.execute({"action": "draft", "to": "priya@example.com", "instructions": "reschedule tomorrow's meeting to 4 pm"}, ToolContext(container, ""))
    assert res.success and res.data["sent"] is False and "not sent" in res.output
    draft_path = tmp_path / "data" / "drafts"
    files = list(draft_path.glob("*.txt"))
    assert len(files) == 1 and "To: priya@example.com" in files[0].read_text(encoding="utf-8")
    assert res.data["draft"]["subject"] == "Rescheduling tomorrow's meeting"

    drafts = tool.execute({"action": "drafts"}, ToolContext(container, ""))
    assert drafts.success and len(drafts.data["drafts"]) == 1
    listed = tool.execute({"action": "list"}, ToolContext(container, ""))
    assert listed.success and listed.data["mailbox"] is False

    assert tool.effective_risk({"action": "send"}) == RiskLevel.HIGH
    assert tool.effective_risk({"action": "draft"}) == RiskLevel.LOW
    req = tool.confirmation_request({"action": "send", "to": "priya@example.com", "subject": "Hi"})
    assert req and req.risk == RiskLevel.HIGH and "priya@example.com" in req.summary and "Hi" in req.summary
    send = tool.execute({"action": "send", "to": "priya@example.com", "subject": "Hi", "body": "x"}, ToolContext(container, ""))
    assert send.success is False and "only save drafts" in send.output


def test_git_status_on_this_repo(container):
    tool = GitTool(default_path=PROJECT_ROOT)
    ctx = ToolContext(container, "git status")
    res = tool.execute({"action": "status"}, ctx)
    assert res.success and res.data["branch"] and "branch" in res.output.lower()
    log = tool.execute({"action": "log", "limit": 2}, ctx)
    assert log.success and log.data["commits"]
    branch = tool.execute({"action": "branch"}, ctx)
    assert branch.success and branch.data["current"]
    summary = tool.execute({"action": "summary"}, ctx)
    assert summary.success and summary.data["repo"]
    diff = tool.execute({"action": "diff"}, ctx)
    assert diff.success
    not_repo = tool.execute({"action": "status", "path": str(container.config.paths.data_dir)}, ctx)
    assert not_repo.success is False
