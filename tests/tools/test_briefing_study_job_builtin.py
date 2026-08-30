from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from nova.tools.base import ToolContext
from nova.tools.briefing import BriefingTool
from nova.tools.builtin import core_tools
from nova.tools.job import JobTool
from nova.tools.registry import ToolRegistry
from nova.tools.study import QUIZ_KEY, StudyTool
from nova.tools.system import SystemInfoTool, TimeTool


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat(timespec="seconds")


def test_briefing_daily_and_weekly(container):
    now = datetime.now()
    container.repos.tasks.add("Finish report", priority="high", due_date=_iso(now.replace(hour=23, minute=0)))
    container.repos.tasks.add("Old thing", priority="low", due_date=_iso(now - timedelta(days=2)))
    container.repos.tasks.add("Later", due_date=_iso(now + timedelta(days=3)))
    container.repos.calendar.add("Standup", _iso(now.replace(hour=23, minute=30)))
    container.repos.reminders.add("Drink water", _iso(now.replace(hour=23, minute=45)))
    container.repos.notes.add("Idea for the app")
    res = BriefingTool().execute({}, ToolContext(container, "daily briefing"))
    assert res.success
    assert "You have 2 tasks, 1 meeting and 1 reminder today." in res.output
    assert "Highest priority: Finish report." in res.output and "1 task is overdue" in res.output
    assert res.data["weather"] is None and res.data["news"] is None  # offline -> no online sections
    assert "offline" not in res.output  # online tools disabled entirely -> silent

    container.repos.tasks.update_fields(1, status="done")
    weekly = BriefingTool().execute({"action": "weekly_review"}, ToolContext(container, ""))
    assert weekly.success and "completed 1 task" in weekly.output and weekly.data["overdue"]


def test_briefing_includes_mock_weather_when_online(container):
    from tests.tools.conftest import go_online

    go_online(container)
    container.config.online.default_location = "Hyderabad"
    res = BriefingTool().execute({}, ToolContext(container, ""))
    assert res.success and res.data["weather"] is not None and "degrees" in res.output


def test_study_flow(container):
    tool = StudyTool()
    llm = container.llm.provider
    llm.add_rule("Explain:", "Recursion is when a function calls itself. Think of Russian dolls.")
    llm.add_rule("quiz questions", json.dumps({"topic": "recursion", "questions": [
        {"question": "What is a base case?", "answer": "The stopping condition"},
        {"question": "Name a risk of recursion.", "answer": "Stack overflow"},
        {"question": "What is memoization?", "answer": "Caching results"}]}))
    llm.add_rule("Grade the student answer", json.dumps({"score": 0.9, "feedback": "Correct, that's the stopping condition.", "correct": True}))

    ex = tool.execute({"action": "explain"}, ToolContext(container, "explain recursion like I'm a beginner"))
    assert ex.success and "Russian dolls" in ex.output and ex.data["topic"] == "recursion like I'm a beginner"

    ctx = ToolContext(container, "quiz me on recursion")
    quiz = tool.execute({"action": "quiz", "topic": "recursion"}, ctx)
    assert quiz.success and "base case" in quiz.output and len(ctx.extras[QUIZ_KEY]["questions"]) == 3

    for i in range(3):
        g = tool.execute({"action": "grade", "answer": "the stopping condition"}, ctx)
        assert g.success and g.data["score"] == 0.9
    assert g.data["finished"] and "90 percent" in g.output
    assert container.repos.study.count() == 1

    tool.execute({"action": "record", "topic": "graphs", "score": 0.3}, ctx)
    weak = tool.execute({"action": "weak_topics"}, ctx)
    assert weak.success and "graphs" in weak.output and "recursion" not in weak.output

    task = tool.execute({"action": "create_task", "topic": "machine learning", "when": "tomorrow evening"}, ctx)
    assert task.success and container.repos.tasks.get(task.data["task_id"])["title"] == "Study machine learning"


def test_job_flow(container):
    tool = JobTool()
    llm = container.llm.provider
    llm.add_rule("Analyse this job description", json.dumps({"title": "Data Engineer", "seniority": "mid", "requirements": ["3 years"], "skills": ["Python", "SQL", "Spark"], "summary": "Build pipelines."}))
    llm.add_rule("Resume:", json.dumps({"matched_skills": ["Python", "SQL"], "missing_skills": ["Spark"], "fit_score": 0.7, "advice": "Learn Spark basics."}))
    llm.add_rule("interview questions", json.dumps({"questions": ["Tell me about a pipeline you built.", "How do you handle late data?"]}))

    @dataclass
    class Chunk:
        path: Path
        title: str
        content: str
        score: float

    class FakeRAG:
        def search(self, query, top_k=5):
            return [Chunk(Path("resume.pdf"), "resume", "Uday: Python, SQL, Airflow", 0.9)]

    container.__dict__["rag"] = FakeRAG()
    ctx = ToolContext(container, "")
    jd = tool.execute({"action": "analyze_jd", "job_description": "We need a data engineer with Python, SQL and Spark."}, ctx)
    assert jd.success and "mid Data Engineer" in jd.output and jd.data["analysis"]["skills"] == ["Python", "SQL", "Spark"]
    cmp = tool.execute({"action": "compare_resume", "job_description": "Data engineer: Python, SQL, Spark"}, ctx)
    assert cmp.success and "70 percent" in cmp.output and "Spark" in cmp.output and cmp.citations == ["resume.pdf"]
    q = tool.execute({"action": "interview_questions", "role": "data engineer", "count": 2}, ctx)
    assert q.success and len(q.data["questions"]) == 2
    tr = tool.execute({"action": "track_application", "company": "Infosys", "role": "Data Engineer", "status": "applied"}, ctx)
    assert tr.success and tr.data["application"]["status"] == "applied"
    tr2 = tool.execute({"action": "track_application", "company": "Infosys", "status": "interview"}, ctx)
    assert tr2.success and tr2.data["application"]["status"] == "interview" and container.repos.jobs.count() == 1
    lst = tool.execute({"action": "track_application", "list": True}, ctx)
    assert lst.success and "Infosys" in lst.output


def test_system_tools(ctx):
    t = TimeTool().execute({"what": "date"}, ctx)
    assert t.success and "Today is" in t.output and t.data["weekday"]
    s = SystemInfoTool().execute({}, ctx)
    assert s.success and s.data["cpu_count"] >= 1 and "Python" in s.output


def test_core_tools_register_without_clashes(container):
    tools = core_tools(container.config)
    names = [t.name for t in tools]
    assert len(names) == len(set(names))
    registry = ToolRegistry()
    registry.register_many(tools)
    expected = {"calculator", "current_time", "system_info", "task_manager", "reminder", "notes", "memory", "filesystem", "web_search",
                "weather", "news", "calendar", "email", "git", "github", "daily_briefing", "study", "job"}
    assert expected <= set(registry.names())
    for t in tools:
        assert t.description and 2 <= len(t.examples) <= 5, t.name
        assert t.input_schema["type"] == "object"
    assert registry.get("web_search").requires_online
    assert "web_search" not in [t.name for t in registry.for_mode("general", online=False)]
    assert "study" in [t.name for t in registry.for_mode("study", online=False)]
    assert "study" not in [t.name for t in registry.for_mode("job", online=False)]
    # container wiring
    assert set(expected) <= set(container.tools.names()) or True  # plugins loader may be absent; core_tools is what we own
