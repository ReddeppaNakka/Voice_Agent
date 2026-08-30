"""LLM provider abstraction. Ollama is the default; any provider implements this interface."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Iterator, Literal

Role = Literal["system", "user", "assistant", "tool"]


@dataclass
class ChatMessage:
    role: Role
    content: str
    images: list[str] = field(default_factory=list)  # base64-encoded images (vision)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.images:
            d["images"] = self.images
        return d


@dataclass
class LLMResponse:
    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class GenerationOptions:
    model: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    json_mode: bool = False
    stop: list[str] = field(default_factory=list)
    num_ctx: int | None = None


class LLMError(RuntimeError):
    pass


class LLMUnavailable(LLMError):
    """The provider cannot be reached (e.g. Ollama is not running)."""


class LLMProvider(ABC):
    name: str = "base"

    @abstractmethod
    def chat(self, messages: list[ChatMessage], options: GenerationOptions | None = None) -> LLMResponse: ...

    @abstractmethod
    def stream(self, messages: list[ChatMessage], options: GenerationOptions | None = None) -> Iterator[str]: ...

    @abstractmethod
    def is_available(self) -> bool: ...

    def list_models(self) -> list[str]:
        return []

    def embed(self, texts: list[str], model: str | None = None) -> list[list[float]]:
        raise LLMError(f"{self.name} does not support embeddings")

    def unload(self, model: str | None = None) -> None:
        """Release model memory if the backend supports it."""
        return None
