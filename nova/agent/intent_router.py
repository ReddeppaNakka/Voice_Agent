"""Intent router: deterministic fast paths first, LLM classification second.

The router never executes anything. It produces a validated :class:`Intent` that the
planner turns into tool calls. Deterministic tools (clock, calculator, app launch, …)
are matched by rules so the LLM is not consulted for things it should not decide.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field

from nova.agent.agent_state import AGENT_MODES
from nova.llm.base import ChatMessage, GenerationOptions, LLMError, LLMProvider
from nova.llm.structured_output import StructuredOutputError, generate_structured
from nova.logging.logger import get_logger
from nova.tools.registry import ToolRegistry

log = get_logger(__name__)

# Intents that are not tools.
CHAT = "chat"
STOP = "control.stop"
EXIT = "control.exit"
CONFIRM_YES = "control.yes"
CONFIRM_NO = "control.no"
MODE_SWITCH = "control.mode"
DOCUMENTS_QUERY = "documents.query"
MEMORY_QUERY = "memory.query"
CLARIFY = "control.clarify"

LOW_CONFIDENCE = 0.6


class Intent(BaseModel):
    intent: str
    confidence: float = Field(ge=0.0, le=1.0)
    parameters: dict[str, Any] = Field(default_factory=dict)
    mode: str | None = None
    source: Literal["rule", "llm", "fallback"] = "rule"

    @property
    def is_tool(self) -> bool:
        return self.intent not in {CHAT, STOP, EXIT, CONFIRM_YES, CONFIRM_NO, MODE_SWITCH, DOCUMENTS_QUERY, MEMORY_QUERY, CLARIFY}


class _LLMIntent(BaseModel):
    """Schema the LLM must produce."""

    tool: str = Field(description="Tool name from the list, or 'chat' for general conversation, or 'documents' to answer from the user's documents")
    confidence: float = Field(ge=0.0, le=1.0)
    parameters: dict[str, Any] = Field(default_factory=dict)
    mode: str | None = Field(default=None, description="One of the agent modes if the request clearly implies one")


@dataclass(frozen=True)
class _Rule:
    pattern: re.Pattern[str]
    intent: str
    build: Any  # callable(match, text) -> dict params
    confidence: float = 0.95
    mode: str | None = None


def _p(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.I)


STOP_WORDS = {"stop", "cancel", "pause", "wait", "shut up", "be quiet", "quiet", "hold on", "stop talking", "aagu", "ruko", "chup"}
EXIT_WORDS = {"exit", "quit", "goodbye", "bye", "bye bye", "see you", "shutdown nova", "go to sleep"}


def normalize(text: str) -> str:
    t = text.strip().lower()
    t = re.sub(r"[\"“”]", "", t).replace("’", "'").replace("‘", "'")
    t = re.sub(r"\s+", " ", t)
    return t.rstrip(" .!?,")


class IntentRouter:
    def __init__(self, tools: ToolRegistry, provider: LLMProvider | None, chat_model: str | None = None) -> None:
        self.tools = tools
        self.provider = provider
        self.chat_model = chat_model
        self.rules = self._build_rules()

    # ------------------------------------------------------------------ rules
    def _build_rules(self) -> list[_Rule]:
        rules: list[_Rule] = [
            _Rule(_p(r"^(?:switch|change|go) to (?P<mode>\w+) mode$"), MODE_SWITCH, lambda m, t: {"mode": m.group("mode")}),
            _Rule(_p(r"^(?P<mode>developer|study|job|meeting|productivity|computer|vision|general) mode$"), MODE_SWITCH, lambda m, t: {"mode": m.group("mode")}),
            _Rule(_p(r"^(?:what(?:'s| is) the )?(?:current )?(time|date|day)(?: today| now| is it)?(?: today| now)?$"), "current_time", lambda m, t: {}),
            _Rule(_p(r"^what (?:time|day|date) is it"), "current_time", lambda m, t: {}),
            _Rule(_p(r"^(?:start|begin|record) (?:a |the )?meeting"), "meeting", lambda m, t: {"action": "start"}, mode="meeting"),
            _Rule(_p(r"^(?:stop|end|finish) (?:the )?meeting"), "meeting", lambda m, t: {"action": "stop"}, mode="meeting"),
            _Rule(_p(r"^(?:summari[sz]e|recap) (?:my |the |today's |last )?meeting"), "meeting", lambda m, t: {"action": "summarize"}, mode="meeting"),
            _Rule(_p(r"^what (?:tasks|action items) (?:came|come) (?:out of|from) (?:the |my )?meeting"), "meeting", lambda m, t: {"action": "tasks"}, mode="meeting"),
            _Rule(_p(r"^(?:please )?(?:open|launch|start|run) (?:the )?(?:app(?:lication)? )?(?P<app>[\w .+#-]+?)(?: app| application| for me| please)?$"), "desktop_control", lambda m, t: {"action": "open", "target": m.group("app").strip()}, mode="computer"),
            _Rule(_p(r"^(?:please )?(?:close|quit|kill|exit) (?:the )?(?P<app>[\w .+#-]+?)(?: app| application| please)?$"), "desktop_control", lambda m, t: {"action": "close", "target": m.group("app").strip()}, mode="computer"),
            _Rule(_p(r"^(?:switch|go|focus) (?:to|on) (?:the )?(?P<app>[\w .+#-]+?)(?: window)?$"), "desktop_control", lambda m, t: {"action": "focus", "target": m.group("app").strip()}, mode="computer"),
            _Rule(_p(r"^(?:what do you|do you) (?:remember|know) about me"), MEMORY_QUERY, lambda m, t: {"action": "list"}),
            _Rule(_p(r"^what do you remember"), MEMORY_QUERY, lambda m, t: {"action": "list"}),
            _Rule(_p(r"^forget (?:that|it|this)$"), "memory", lambda m, t: {"action": "forget"}),
            _Rule(_p(r"^forget (?:about |that )?(?P<what>.+)$"), "memory", lambda m, t: {"action": "forget", "content": m.group("what")}),
            _Rule(_p(r"^remember (?:that )?(?P<fact>.+)$"), "memory", lambda m, t: {"action": "remember", "content": m.group("fact")}),
            _Rule(_p(r"^remind me (?P<rest>.+)$"), "reminder", lambda m, t: {"action": "create", "text": t}),
            _Rule(_p(r"^(?:what|which) reminders"), "reminder", lambda m, t: {"action": "list"}),
            _Rule(_p(r"^(?:add|create|make) (?:a |an )?(?:new )?(?:high[- ]priority |urgent |low[- ]priority )?task"), "task_manager", lambda m, t: {"action": "create", "title": t, "query": t}),
            _Rule(_p(r"^(?:mark|set) (?:the )?(?P<title>.+?) (?:task )?(?:as )?(?:completed|complete|done|finished)$"), "task_manager", lambda m, t: {"action": "complete", "title": m.group("title")}),
            _Rule(_p(r"^(?:complete|finish|done with) (?:the )?(?P<title>.+?)(?: task)?$"), "task_manager", lambda m, t: {"action": "complete", "title": m.group("title")}),
            _Rule(_p(r"^what (?:do i (?:need|have) to (?:do|finish)|are my tasks|tasks do i have)(?P<when> today| this week| tomorrow)?"), "task_manager", lambda m, t: {"action": "list", "query": t}),
            _Rule(_p(r"^(?:show|list) (?:my |all )?(?:open )?tasks"), "task_manager", lambda m, t: {"action": "list"}),
            _Rule(_p(r"^(?:create|make|add|take) (?:a )?(?:new )?note(?: called| titled| named)? ?(?P<title>.*)$"), "notes", lambda m, t: {"action": "create", "title": m.group("title").strip() or None, "content": m.group("title").strip() or t}),
            _Rule(_p(r"^(?:note|note down|write down) (?:that )?(?P<content>.+)$"), "notes", lambda m, t: {"action": "create", "content": m.group("content")}),
            _Rule(_p(r"^what notes (?:did i|have i) (?:make|made|take|taken)(?P<when>.*)$"), "notes", lambda m, t: {"action": "list", "query": m.group("when").strip() or "this week"}),
            _Rule(_p(r"^(?:look at|check|see|analy[sz]e) (?:my |the )?screen"), "screen", lambda m, t: {"action": "look"}, mode="vision"),
            _Rule(_p(r"^what(?:'s| is) on (?:my |the )?screen"), "screen", lambda m, t: {"action": "look"}, mode="vision"),
            _Rule(_p(r"^(?:explain|find|what'?s|what is) (?:the |this )?error(?: on (?:my |the )?screen| in this screenshot)?$"), "screen", lambda m, t: {"action": "explain_error"}, mode="vision"),
            _Rule(_p(r"^what(?:'s| is) wrong with this code"), "screen", lambda m, t: {"action": "explain_error"}, mode="vision"),
            _Rule(_p(r"^(?:read|explain) this (?:document|page|ui)"), "screen", lambda m, t: {"action": "read"}, mode="vision"),
            _Rule(_p(r"^what does this (?:graph|chart) show"), "screen", lambda m, t: {"action": "chart"}, mode="vision"),
            _Rule(_p(r"\bweather\b"), "weather", lambda m, t: {"when": "tomorrow" if "tomorrow" in t else ("week" if "week" in t else "today")}),
            _Rule(_p(r"\b(?:news|headlines)\b"), "news", lambda m, t: {"query": t}),
            _Rule(_p(r"^(?:search (?:the )?(?:web|internet|online) for|google|search online) (?P<q>.+)$"), "web_search", lambda m, t: {"query": m.group("q")}),
            _Rule(_p(r"^(?:find|locate|where is|search for) (?:my |the )?(?P<q>.+?) (?:file|document|pdf|notes?)$"), "filesystem", lambda m, t: {"action": "find", "query": m.group("q")}),
            _Rule(_p(r"^(?:find|locate|where is) my (?P<q>resume|cv|.+)$"), "filesystem", lambda m, t: {"action": "find", "query": m.group("q")}),
            _Rule(_p(r"^open (?:the )?(?:latest |last |newest )?(?P<q>.+?) (?:file|document|pdf|notes)$"), "filesystem", lambda m, t: {"action": "open", "query": m.group("q")}),
            _Rule(_p(r"^summari[sz]e (?:this |the |my )?(?P<q>.+?\.(?:pdf|docx|txt|md))$"), "filesystem", lambda m, t: {"action": "summarize", "path": m.group("q")}),
            _Rule(_p(r"^(?:search|look through|check) (?:my |the )?(?:project )?(?:documents|docs|files|notes|resume|codebase) for (?P<q>.+)$"), DOCUMENTS_QUERY, lambda m, t: {"query": m.group("q")}),
            _Rule(_p(r"^what(?:'s| is| projects are| skills are|.*?) in my (?:resume|cv|documents|docs|notes)\b"), DOCUMENTS_QUERY, lambda m, t: {"query": t}),
            _Rule(_p(r"^(?:give me |what's |whats )?(?:my )?(?:morning|daily|today's) briefing"), "daily_briefing", lambda m, t: {"action": "daily"}, mode="productivity"),
            _Rule(_p(r"^(?:give me |run )?(?:my )?weekly review"), "daily_briefing", lambda m, t: {"action": "weekly_review"}, mode="productivity"),
            _Rule(_p(r"^(?:show |what's |check )?(?:my )?git status"), "git", lambda m, t: {"action": "status"}, mode="developer"),
            _Rule(_p(r"^run (?:the )?tests"), "shell", lambda m, t: {"action": "run_tests"}, mode="developer"),
            _Rule(_p(r"^(?:show|list) (?:my )?(?:latest |recent )?github repo"), "github", lambda m, t: {"action": "repos"}, mode="developer"),
            _Rule(_p(r"^(?:what(?:'s| is) on my calendar|(?:show|list) (?:my )?(?:calendar|events|meetings)(?: for)?(?P<when>.*))"), "calendar", lambda m, t: {"action": "list", "period": next((w for w in ("today", "tomorrow", "week") if w in (m.group("when") or "")), "today")}),
        ]
        return rules

    def _rule_match(self, text: str) -> Intent | None:
        norm = normalize(text)
        if not norm:
            return None
        if norm in STOP_WORDS or norm.startswith(("stop ", "cancel ")) and len(norm.split()) <= 3:
            return Intent(intent=STOP, confidence=1.0)
        if norm in EXIT_WORDS:
            return Intent(intent=EXIT, confidence=1.0)
        try:
            from nova.tools.calculator import evaluate_expression

            calc = evaluate_expression(norm)
        except Exception:  # noqa: BLE001 - tool may not be importable in partial installs
            calc = None
        if calc is not None and "calculator" in self.tools:
            return Intent(intent="calculator", confidence=0.98, parameters={"expression": norm})
        for rule in self.rules:
            m = rule.pattern.search(norm)
            if not m:
                continue
            if rule.intent not in {MODE_SWITCH, DOCUMENTS_QUERY, MEMORY_QUERY} and rule.intent not in self.tools:
                continue
            params = rule.build(m, norm)
            if rule.intent == MODE_SWITCH and params.get("mode") not in AGENT_MODES:
                continue
            return Intent(intent=rule.intent, confidence=rule.confidence, parameters=params, mode=rule.mode)
        return None

    # ------------------------------------------------------------------ llm
    def _llm_classify(self, text: str, mode: str, online: bool) -> Intent | None:
        if self.provider is None or not self.provider.is_available():
            return None
        specs = self.tools.llm_specs(mode, online)
        if not specs:
            return None
        tool_lines = []
        for s in specs:
            tool = self.tools.get(s["name"])
            ex = f" e.g. {'; '.join(tool.examples[:3])}" if tool and tool.examples else ""
            props = list((s["parameters"].get("properties") or {}).keys())
            tool_lines.append(f"- {s['name']}: {s['description']}{ex} (params: {', '.join(props) or 'none'})")
        system = (
            "You are the intent classifier for a voice assistant. Decide whether the user's request should "
            "be handled by one of the tools below, answered from the user's own documents ('documents'), or is "
            "general conversation/knowledge ('chat'). Only choose a tool when the request clearly asks for that action. "
            "Extract parameters from the request. Never invent parameters the user did not say.\n\nTools:\n"
            + "\n".join(tool_lines)
            + f"\n\nAgent modes: {', '.join(AGENT_MODES)}."
        )
        try:
            result = generate_structured(
                self.provider,
                [ChatMessage("system", system), ChatMessage("user", text)],
                _LLMIntent,
                GenerationOptions(model=self.chat_model, temperature=0.0, max_tokens=300),
                retries=1,
            )
        except (StructuredOutputError, LLMError) as e:
            log.warning("llm intent classification failed: %s", e)
            return None
        name = result.tool.strip()
        if name in {"chat", "", "none", "general"}:
            return Intent(intent=CHAT, confidence=result.confidence, source="llm", mode=result.mode)
        if name in {"documents", "rag", "documents.query"}:
            return Intent(intent=DOCUMENTS_QUERY, confidence=result.confidence, parameters={"query": text}, source="llm")
        if name not in self.tools:
            log.info("llm proposed unknown tool %r -> chat", name)
            return Intent(intent=CHAT, confidence=0.5, source="llm")
        return Intent(intent=name, confidence=result.confidence, parameters=result.parameters, mode=result.mode if result.mode in AGENT_MODES else None, source="llm")

    # ------------------------------------------------------------------ public
    def route(self, text: str, mode: str = "general", online: bool = False, awaiting_confirmation: bool = False) -> Intent:
        if awaiting_confirmation:
            from nova.security.confirmation import ConfirmationAnswer, parse_answer

            answer = parse_answer(text)
            if answer in (ConfirmationAnswer.YES, ConfirmationAnswer.ALWAYS):
                return Intent(intent=CONFIRM_YES, confidence=1.0, parameters={"always": answer == ConfirmationAnswer.ALWAYS})
            if answer == ConfirmationAnswer.NO:
                return Intent(intent=CONFIRM_NO, confidence=1.0)
        rule = self._rule_match(text)
        if rule is not None:
            return rule
        llm = self._llm_classify(text, mode, online)
        if llm is not None:
            if llm.is_tool and llm.confidence < LOW_CONFIDENCE:
                return Intent(intent=CLARIFY, confidence=llm.confidence, parameters={"proposed": llm.intent, "params": llm.parameters}, source="llm")
            return llm
        return Intent(intent=CHAT, confidence=0.5, source="fallback")

    def explain(self, intent: Intent) -> str:
        return json.dumps(intent.model_dump(), ensure_ascii=False)
