"""Builds the message list sent to the LLM: system prompt + memory + RAG + compacted history."""
from __future__ import annotations

from typing import TYPE_CHECKING

from nova.llm.base import ChatMessage, GenerationOptions, LLMError
from nova.logging.logger import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from nova.app.dependency_container import Container

log = get_logger(__name__)


class ContextManager:
    def __init__(self, container: "Container") -> None:
        self.c = container

    def memory_context(self, query: str) -> str:
        if not self.c.config.memory.enabled:
            return ""
        try:
            return self.c.memory.context_for(query, limit=self.c.config.memory.retrieval_top_k)
        except Exception as e:  # noqa: BLE001
            log.debug("memory context failed: %s", e)
            return ""

    def rag_context(self, query: str) -> tuple[str, list[str]]:
        if not self.c.config.rag.enabled:
            return "", []
        try:
            return self.c.rag.context_for(query)
        except Exception as e:  # noqa: BLE001
            log.debug("rag context failed: %s", e)
            return "", []

    def maybe_compact(self) -> None:
        """Summarise old history with the LLM when the budget is exceeded."""
        st = self.c.short_term
        budget = self.c.config.llm.context_token_budget
        if not st.needs_compaction(budget):
            return
        provider = self.c.llm.provider
        try:
            transcript = "\n".join(f"{m.role}: {m.content}" for m in st.messages() if m.role != "system")
            resp = provider.chat(
                [
                    ChatMessage("system", "Summarise the conversation so far in under 120 words, keeping facts, names, decisions and open requests."),
                    ChatMessage("user", transcript[-8000:]),
                ],
                GenerationOptions(temperature=0.0, max_tokens=200),
            )
            st.compact(resp.content.strip())
            log.info("conversation compacted")
        except LLMError as e:
            log.warning("compaction failed: %s", e)
            st.compact("(earlier conversation omitted)")

    def build(self, user_text: str, mode: str, language: str = "en", voice: bool = True, extra_context: str = "") -> list[ChatMessage]:
        self.maybe_compact()
        context_parts = []
        mem = self.memory_context(user_text)
        if mem:
            context_parts.append("What you know about the user:\n" + mem)
        if extra_context:
            context_parts.append(extra_context)
        system = self.c.prompts.system_prompt(mode=mode, voice=voice, context="\n\n".join(context_parts), language=language)
        history = [m for m in self.c.short_term.messages()][-self.c.config.llm.max_history_messages :]
        return [ChatMessage("system", system), *history, ChatMessage("user", user_text)]
