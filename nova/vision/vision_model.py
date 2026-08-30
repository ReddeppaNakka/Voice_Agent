"""Vision-language model access through the configured LLM provider (Ollama ``llava`` by default)."""
from __future__ import annotations

import base64
import re

from nova.llm.base import ChatMessage, GenerationOptions, LLMError, LLMUnavailable
from nova.llm.model_router import ModelRouter
from nova.logging.logger import get_logger

log = get_logger(__name__)

_MISSING_MODEL = re.compile(r"(not found|no such model|pull|does not exist|unknown model)", re.I)


class VisionUnavailable(RuntimeError):
    """The vision model cannot be used right now (provider down, model missing)."""


class VisionModel:
    def __init__(self, router: ModelRouter, temperature: float = 0.2) -> None:
        self.router = router
        self.temperature = temperature

    @property
    def model_name(self) -> str:
        return self.router.vision_model()

    def build_message(self, image_bytes: bytes, prompt: str) -> ChatMessage:
        return ChatMessage(role="user", content=prompt, images=[base64.b64encode(image_bytes).decode("ascii")])

    def describe(self, image_bytes: bytes, prompt: str, system: str | None = None) -> str:
        """Ask the vision model about an image. Raises :class:`VisionUnavailable` on failure."""
        if not image_bytes:
            raise VisionUnavailable("There is no image to look at.")
        provider = self.router.provider
        try:
            available = provider.is_available()
        except Exception:  # noqa: BLE001
            available = False
        if not available:
            raise VisionUnavailable("The local model server isn't running, so I can't look at images right now. Start Ollama and try again.")
        model = self.model_name
        messages: list[ChatMessage] = []
        if system:
            messages.append(ChatMessage(role="system", content=system))
        messages.append(self.build_message(image_bytes, prompt))
        options = GenerationOptions(model=model, temperature=self.temperature)
        try:
            response = provider.chat(messages, options)
        except LLMUnavailable as e:
            raise VisionUnavailable(f"The local model server is unavailable: {e}") from e
        except LLMError as e:
            if _MISSING_MODEL.search(str(e)):
                raise VisionUnavailable(f"Vision model '{model}' is not installed. Run: ollama pull {model}") from e
            raise VisionUnavailable(f"The vision model failed: {e}") from e
        text = (response.content or "").strip()
        if not text:
            raise VisionUnavailable("The vision model returned an empty answer.")
        return text


__all__ = ["VisionModel", "VisionUnavailable"]
