"""Planner: turns a validated Intent into an executable Plan."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from nova.agent import intent_router as ir
from nova.agent.intent_router import Intent

ResponseStrategy = Literal["tool_output", "llm_chat", "rag_answer", "memory_summary", "control", "clarify"]


@dataclass
class ToolCall:
    tool: str
    params: dict[str, Any] = field(default_factory=dict)
    summary: str = ""  # status-line text, e.g. "Opening VS Code"


@dataclass
class Plan:
    intent: Intent
    calls: list[ToolCall] = field(default_factory=list)
    strategy: ResponseStrategy = "llm_chat"
    query: str = ""
    new_mode: str | None = None


_SUMMARIES = {
    "desktop_control": lambda p: f"{str(p.get('action', 'open')).capitalize()}ing {p.get('app', 'application')}".replace("Openinging", "Opening").replace("Closeing", "Closing").replace("Focusing", "Focusing"),
    "calculator": lambda p: "Calculating",
    "current_time": lambda p: "Checking the clock",
    "weather": lambda p: "Checking the weather (online)",
    "news": lambda p: "Fetching news (online)",
    "web_search": lambda p: "Searching the web (online)",
    "filesystem": lambda p: f"{str(p.get('action', 'find')).capitalize()} file",
    "task_manager": lambda p: f"Task: {p.get('action', 'update')}",
    "reminder": lambda p: "Setting reminder" if p.get("action", "create") == "create" else "Checking reminders",
    "notes": lambda p: "Saving note" if p.get("action", "create") == "create" else "Looking up notes",
    "memory": lambda p: {"remember": "Saving to memory", "forget": "Forgetting", "recall": "Recalling"}.get(str(p.get("action")), "Memory"),
    "meeting": lambda p: f"Meeting: {p.get('action', 'status')}",
    "screen": lambda p: "Looking at the screen",
    "shell": lambda p: "Running command",
    "git": lambda p: "Checking git",
    "daily_briefing": lambda p: "Preparing briefing",
}


class Planner:
    def plan(self, intent: Intent, user_text: str) -> Plan:
        if intent.intent in {ir.STOP, ir.EXIT, ir.CONFIRM_YES, ir.CONFIRM_NO}:
            return Plan(intent=intent, strategy="control", query=user_text)
        if intent.intent == ir.MODE_SWITCH:
            return Plan(intent=intent, strategy="control", query=user_text, new_mode=intent.parameters.get("mode"))
        if intent.intent == ir.CLARIFY:
            return Plan(intent=intent, strategy="clarify", query=user_text)
        if intent.intent == ir.DOCUMENTS_QUERY:
            return Plan(intent=intent, strategy="rag_answer", query=intent.parameters.get("query") or user_text, new_mode=intent.mode)
        if intent.intent == ir.MEMORY_QUERY:
            return Plan(intent=intent, strategy="memory_summary", query=user_text)
        if intent.intent == ir.CHAT:
            return Plan(intent=intent, strategy="llm_chat", query=user_text, new_mode=intent.mode)
        params = dict(intent.parameters)
        params.setdefault("text", user_text) if intent.intent in {"reminder", "task_manager", "notes"} else None
        summary_fn = _SUMMARIES.get(intent.intent)
        summary = summary_fn(params) if summary_fn else f"Running {intent.intent}"
        return Plan(
            intent=intent,
            calls=[ToolCall(tool=intent.intent, params=params, summary=summary)],
            strategy="tool_output",
            query=user_text,
            new_mode=intent.mode,
        )
