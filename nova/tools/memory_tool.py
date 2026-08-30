"""Long-term memory tool (LOCAL) — thin voice interface over ``Container.memory`` (MemoryStore)."""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult

_LEADING = re.compile(r"^(?:please\s+)?(?:remember\s+that|remember|keep\s+in\s+mind\s+that|note\s+that|don'?t\s+forget\s+that)\s*", re.I)
_RECALL_LEADING = re.compile(r"^(?:what\s+do\s+you\s+(?:know|remember)\s+about|do\s+you\s+remember|recall|what\s+is|what's)\s*", re.I)


def _mem_field(m: Any, name: str, default: Any = None) -> Any:
    if isinstance(m, dict):
        return m.get(name, default)
    return getattr(m, name, default)


def _mem_dict(m: Any) -> dict[str, Any]:
    return {k: _mem_field(m, k) for k in ("id", "content", "category", "importance", "created_at", "source")}


class MemoryInput(BaseModel):
    action: Literal["remember", "recall", "forget", "list"] = "remember"
    content: str | None = Field(default=None, description="Fact to remember, or a query to recall/forget.")
    category: str = Field(default="fact", description="fact, preference, person, project, goal ...")
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    memory_id: int | None = None
    top_k: int = Field(default=5, ge=1, le=20)


class MemoryTool(Tool):
    name = "memory"
    description = "Remember facts and preferences about the user, recall them later, or forget them."
    input_model = MemoryInput
    risk_level = RiskLevel.LOW
    examples = (
        "remember that my sister's birthday is on 12 March",
        "what do you remember about my job search",
        "forget what I said about my diet",
        "what do you know about me",
    )

    def run(self, params: MemoryInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        try:
            store = ctx.container.memory
        except Exception as e:  # noqa: BLE001 - memory subsystem may be missing/disabled
            return ToolResult.fail(f"Memory is unavailable right now. ({type(e).__name__})")
        if params.action == "remember":
            content = _LEADING.sub("", (params.content or ctx.user_request or "").strip()).strip(" .")
            if not content:
                return ToolResult.fail("What should I remember?", needs_clarification=True)
            mem = store.remember(content, category=params.category, importance=params.importance, source="voice")
            if mem is None:
                return ToolResult.ok("I already know that.", stored=False, content=content)
            return ToolResult.ok("Got it, I'll remember that.", stored=True, memory=_mem_dict(mem))
        if params.action == "recall":
            query = _RECALL_LEADING.sub("", (params.content or ctx.user_request or "").strip()).strip(" ?")
            if not query:
                return ToolResult.fail("What should I recall?", needs_clarification=True)
            found = store.recall(query, top_k=params.top_k)
            if not found:
                return ToolResult.ok(f"I don't have anything remembered about {query}.", memories=[], count=0)
            lines = [str(_mem_field(m, "content")) for m in found[:3]]
            return ToolResult.ok("Here's what I remember: " + " ".join(lines), memories=[_mem_dict(m) for m in found], count=len(found))
        if params.action == "list":
            items = list(store.list_all())
            if not items:
                return ToolResult.ok("I haven't stored any memories yet.", memories=[], count=0)
            lines = [str(_mem_field(m, "content")) for m in items[:3]]
            more = f", and {len(items) - 3} more" if len(items) > 3 else ""
            return ToolResult.ok(f"I remember {len(items)} thing{'s' if len(items) != 1 else ''}: " + "; ".join(lines) + more + ".",
                                 memories=[_mem_dict(m) for m in items], count=len(items))
        # forget
        if params.memory_id is not None:
            removed = store.forget(memory_id=params.memory_id)
            return ToolResult.ok("Forgotten.", removed=removed) if removed else ToolResult.fail("I couldn't find that memory.")
        query = _LEADING.sub("", (params.content or "").strip())
        query = re.sub(r"^(?:forget\s+(?:what\s+i\s+said\s+about|about)?|forget)\s*", "", query, flags=re.I).strip(" .")
        if query:
            removed = store.forget(query=query)
            if removed:
                return ToolResult.ok(f"Okay, I've forgotten about {query}.", removed=removed, query=query)
            return ToolResult.fail(f"I don't have anything remembered about {query}.")
        items = list(store.list_all())
        if not items:
            return ToolResult.fail("There is nothing to forget.")
        latest = max(items, key=lambda m: (_mem_field(m, "created_at") or "", _mem_field(m, "id") or 0))
        removed = store.forget(memory_id=_mem_field(latest, "id"))
        return ToolResult.ok(f"Okay, I've forgotten: {_mem_field(latest, 'content')}", removed=removed, memory=_mem_dict(latest))


__all__ = ["MemoryTool", "MemoryInput"]
