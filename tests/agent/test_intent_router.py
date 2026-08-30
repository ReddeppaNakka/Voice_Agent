from __future__ import annotations

from pydantic import BaseModel

from nova.agent import intent_router as ir
from nova.agent.intent_router import IntentRouter
from nova.llm.mock_provider import MockLLM
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolResult
from nova.tools.registry import ToolRegistry


class _Params(BaseModel):
    action: str = "open"
    app: str | None = None
    query: str | None = None


def _tool(name: str, description: str = "", online: bool = False) -> Tool:
    class _T(Tool):
        input_model = _Params
        requires_online = online

        def run(self, params, ctx):  # noqa: ANN001
            return ToolResult.ok(f"{name} ran")

    _T.name = name
    _T.description = description or name
    _T.risk_level = RiskLevel.LOW
    return _T()


def _registry(*names: str) -> ToolRegistry:
    reg = ToolRegistry()
    for n in names:
        reg.register(_tool(n))
    return reg


def test_control_intents():
    router = IntentRouter(_registry(), None)
    assert router.route("Stop.").intent == ir.STOP
    assert router.route("cancel").intent == ir.STOP
    assert router.route("goodbye").intent == ir.EXIT


def test_time_and_app_rules():
    router = IntentRouter(_registry("current_time", "desktop_control"), None)
    assert router.route("What time is it?").intent == "current_time"
    i = router.route("Open VS Code.")
    assert i.intent == "desktop_control" and i.parameters == {"action": "open", "target": "vs code"} and i.mode == "computer"
    i = router.route("close chrome")
    assert i.parameters["action"] == "close"


def test_rules_skip_unregistered_tools_and_fall_back_to_chat():
    router = IntentRouter(_registry(), None)
    assert router.route("Open VS Code").intent == ir.CHAT


def test_memory_reminder_task_rules():
    router = IntentRouter(_registry("memory", "reminder", "task_manager", "notes", "meeting", "screen"), None)
    i = router.route("Remember that my API deployment is Friday")
    assert i.intent == "memory" and i.parameters["content"] == "my api deployment is friday"
    assert router.route("What do you remember about me?").intent == ir.MEMORY_QUERY
    assert router.route("forget that").parameters["action"] == "forget"
    assert router.route("Remind me to apply tomorrow").intent == "reminder"
    assert router.route("Add a high priority task to finish the API").intent == "task_manager"
    assert router.route("Mark the API task as completed").parameters == {"action": "complete", "title": "api"}
    assert router.route("Start meeting").parameters["action"] == "start"
    assert router.route("What's on my screen?").intent == "screen"
    assert router.route("Create a note called project ideas").parameters["title"] == "project ideas"


def test_documents_and_mode_switch():
    router = IntentRouter(_registry(), None)
    i = router.route("What projects are in my resume?")
    assert i.intent == ir.DOCUMENTS_QUERY
    i = router.route("switch to developer mode")
    assert i.intent == ir.MODE_SWITCH and i.parameters["mode"] == "developer"
    assert router.route("switch to banana mode").intent == ir.CHAT


def test_llm_classification_validates_tool_names_and_confidence():
    llm = MockLLM(rules=[("play", '{"tool": "spotify", "confidence": 0.9, "parameters": {}}'),
                         ("vague", '{"tool": "weather", "confidence": 0.4, "parameters": {"query": "x"}}'),
                         ("lookup", '{"tool": "weather", "confidence": 0.9, "parameters": {"query": "tomorrow"}}')])
    router = IntentRouter(_registry("weather"), llm)
    assert router.route("play some music").intent == ir.CHAT  # unknown tool -> chat
    low = router.route("something vague")
    assert low.intent == ir.CLARIFY and low.parameters["proposed"] == "weather"
    hi = router.route("lookup")
    assert hi.intent == "weather" and hi.source == "llm" and hi.parameters["query"] == "tomorrow"


def test_confirmation_answers_when_awaiting():
    router = IntentRouter(_registry(), None)
    assert router.route("yes", awaiting_confirmation=True).intent == ir.CONFIRM_YES
    assert router.route("no thanks", awaiting_confirmation=True).intent == ir.CONFIRM_NO
