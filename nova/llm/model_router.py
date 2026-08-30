"""Chooses which model to use for a given job (chat, vision, embeddings, fast classification)."""
from __future__ import annotations

from dataclasses import dataclass

from nova.app.config import LLMConfig
from nova.llm.base import LLMProvider
from nova.llm.mock_provider import MockLLM
from nova.llm.ollama_client import OllamaProvider


@dataclass
class ModelRouter:
    config: LLMConfig
    provider: LLMProvider

    @classmethod
    def from_config(cls, config: LLMConfig) -> "ModelRouter":
        provider: LLMProvider = MockLLM() if config.provider == "mock" else OllamaProvider(config)
        return cls(config=config, provider=provider)

    def chat_model(self) -> str:
        return self.config.model

    def vision_model(self) -> str:
        return self.config.vision_model

    def embedding_model(self) -> str:
        return self.config.embedding_model

    def switch_model(self, model: str) -> None:
        self.config.model = model

    def available_models(self) -> list[str]:
        return self.provider.list_models()
