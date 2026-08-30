from __future__ import annotations

from datetime import datetime, timedelta

from nova.agent.events import EventType
from nova.agent.reminder_scheduler import ReminderScheduler
from nova.security.risk_levels import RiskLevel
from nova.tools.base import ToolContext
from nova.tools.notes import NoteTool
from nova.tools.reminders import CLARIFY, ReminderTool
from nova.tools.tasks import TaskTool, fuzzy_pick, infer_priority


# ----------------------------------------------------------------------------- tasks
def test_task_crud_and_due_today(container):
    tool = TaskTool()
    ctx = ToolContext(container, "add a task to finish the report today, it's urgent")
    res = tool.execute({"action": "create", "title": "finish the report today", "description": "urgent"}, ctx)
    assert res.success and res.data["priority"] == "high"
    assert res.data["title"].lower().startswith("finish the report")
    assert res.data["due"].startswith(datetime.now().date().isoformat())

    res2 = tool.execute({"action": "create", "title": "buy groceries", "due": "next Monday"}, ctx)
    assert res2.success and res2.data["priority"] == "medium"

    today = tool.execute({"action": "list", "status": "today"}, ToolContext(container, "what do I need to finish today"))
    assert today.success and today.data["count"] == 1 and today.data["tasks"][0]["title"].lower().startswith("finish")

    inferred = tool.execute({"action": "list"}, ToolContext(container, "what do I need to finish today"))
    assert inferred.data["count"] == 1

    all_open = tool.execute({"action": "list"}, ToolContext(container, "list my tasks"))
    assert all_open.data["count"] == 2

    done = tool.execute({"action": "complete", "title": "the report"}, ctx)
    assert done.success and "report" in done.output.lower()
    assert tool.execute({"action": "list"}, ToolContext(container, "list")).data["count"] == 1

    upd = tool.execute({"action": "update", "title": "groceries", "priority": "high", "due": "tomorrow"}, ctx)
    assert upd.success and upd.data["priority"] == "high"

    assert tool.effective_risk({"action": "delete"}) == RiskLevel.MEDIUM
    assert tool.confirmation_request({"action": "delete", "title": "groceries"}) is not None
    dele = tool.execute({"action": "delete", "title": "grocery shopping"}, ctx)
    assert dele.success
    assert tool.execute({"action": "complete", "title": "nonexistent thing"}, ctx).success is False


def test_infer_priority_and_fuzzy():
    assert infer_priority("this is urgent") == "high"
    assert infer_priority("someday maybe", None) == "low"
    assert infer_priority("x", "low") == "low"
    rows = [{"title": "Finish the quarterly report"}, {"title": "Call the dentist"}]
    assert fuzzy_pick("quarterly report", rows)["title"].startswith("Finish")
    assert fuzzy_pick("dentist call", rows)["title"] == "Call the dentist"
    assert fuzzy_pick("xyz", rows) is None


# ----------------------------------------------------------------------------- reminders
def test_reminder_create_list_delete_and_clarify(container):
    tool = ReminderTool()
    res = tool.execute({"action": "create", "text": "call mom", "when": "tomorrow at 5 pm"}, ToolContext(container, ""))
    assert res.success and "tomorrow at 5 PM" in res.output and res.data["text"] == "call mom"

    res2 = tool.execute({"action": "create", "text": "remind me to take medicine in 30 minutes"}, ToolContext(container, ""))
    assert res2.success and res2.data["text"] == "take medicine"

    listed = tool.execute({"action": "list"}, ToolContext(container, ""))
    assert listed.success and listed.data["count"] == 2

    clarify = tool.execute({"action": "create", "text": "call the bank before deployment"}, ToolContext(container, ""))
    assert clarify.success is False and clarify.output == CLARIFY and clarify.data["needs_clarification"]

    nothing = tool.execute({"action": "create", "text": "water plants"}, ToolContext(container, "remind me to water plants"))
    assert nothing.success is False and nothing.data["needs_clarification"]

    dele = tool.execute({"action": "delete", "text": "medicine"}, ToolContext(container, ""))
    assert dele.success
    assert tool.execute({"action": "list"}, ToolContext(container, "")).data["count"] == 1


def test_scheduler_check_now_fires_event(container):
    fired = []
    container.events.subscribe(lambda e: fired.append(e), EventType.REMINDER)
    past = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
    future = (datetime.now() + timedelta(hours=1)).isoformat(timespec="seconds")
    container.repos.reminders.add("stretch", past)
    container.repos.reminders.add("later", future)
    sched = ReminderScheduler(container.repos.reminders, container.events, poll_seconds=0.05)
    rows = sched.check_now()
    assert len(rows) == 1 and rows[0]["text"] == "stretch"
    assert fired and fired[0].payload["text"] == "stretch"
    assert [r["text"] for r in container.repos.reminders.pending()] == ["later"]
    assert sched.check_now() == []  # already fired
    sched.start()
    assert sched.running
    sched.stop()
    assert not sched.running


# ----------------------------------------------------------------------------- notes
def test_notes(container):
    tool = NoteTool()
    res = tool.execute({"action": "create", "content": "remember that the client meeting is on Friday"}, ToolContext(container, ""))
    assert res.success and res.data["content"] == "The client meeting is on Friday"
    tool.execute({"action": "create", "title": "wifi", "content": "wifi password is hunter2"}, ToolContext(container, ""))

    found = tool.execute({"action": "search", "query": "client meeting"}, ToolContext(container, ""))
    assert found.success and found.data["count"] == 1 and "Friday" in found.output

    recent = tool.execute({"action": "list"}, ToolContext(container, "what notes did I make this week"))
    assert recent.data["count"] == 2

    assert tool.effective_risk({"action": "delete"}) == RiskLevel.MEDIUM
    dele = tool.execute({"action": "delete", "query": "wifi"}, ToolContext(container, ""))
    assert dele.success
    assert tool.execute({"action": "list"}, ToolContext(container, "")).data["count"] == 1
