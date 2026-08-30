"""Deterministic LLM for tests and hardware-free demos.

Responses are chosen by matching the last user message against ``rules`` (substring or
regex -> response). Unmatched messages get a generic echo reply. Supports JSON-mode
requests by returning canned intent JSON when a rule provides it.
"""
from __future__ import annotations

import re
import time
from typing import Callable, Iterator

from nova.llm.base import ChatMessage, GenerationOptions, LLMProvider, LLMResponse
from nova.memory.embeddings import hash_embedding

Rule = tuple[str | re.Pattern[str], str | Callable[[str], str]]


class MockLLM(LLMProvider):
    name = "mock"

    def __init__(self, rules: list[Rule] | None = None, default: str | None = None, available: bool = True) -> None:
        self.rules: list[Rule] = rules or []
        self.default = default
        self.available = available
        self.calls: list[list[ChatMessage]] = []

    def add_rule(self, pattern: str | re.Pattern[str], response: str | Callable[[str], str]) -> None:
        self.rules.append((pattern, response))

    def _respond(self, messages: list[ChatMessage], options: GenerationOptions | None) -> str:
        last_user = next((m.content for m in reversed(messages) if m.role == "user"), "")
        for pattern, response in self.rules:
            hit = pattern.search(last_user) if isinstance(pattern, re.Pattern) else pattern.lower() in last_user.lower()
            if hit:
                return response(last_user) if callable(response) else response
        if self.default is not None:
            return self.default
        if options and options.json_mode:
            return '{"intent": "general.chat", "confidence": 0.5, "parameters": {}}'
        return f"(mock) You said: {last_user[:200]}"

    def chat(self, messages: list[ChatMessage], options: GenerationOptions | None = None) -> LLMResponse:
        self.calls.append(list(messages))
        t0 = time.perf_counter()
        content = self._respond(messages, options)
        return LLMResponse(content=content, model="mock", latency_ms=(time.perf_counter() - t0) * 1000)

    def stream(self, messages: list[ChatMessage], options: GenerationOptions | None = None) -> Iterator[str]:
        content = self.chat(messages, options).content
        for word in re.split(r"(\s+)", content):
            if word:
                yield word

    def is_available(self) -> bool:
        return self.available

    def list_models(self) -> list[str]:
        return ["mock"]

    def embed(self, texts: list[str], model: str | None = None) -> list[list[float]]:
        return [hash_embedding(t) for t in texts]


__all__ = ["MockLLM", "Rule", "hash_embedding"]
