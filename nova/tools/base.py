"""Universal tool contract.

Every capability NOVA can *do* (as opposed to *say*) is a :class:`Tool`. Tools declare a
JSON schema for their inputs, a risk level, and whether they need the internet, and they
return a :class:`ToolResult` — never raise for expected failures.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from pydantic import BaseModel, Field, ValidationError

from nova.security.risk_levels import RiskLevel

if TYPE_CHECKING:  # pragma: no cover
    from nova.app.dependency_container import Container
    from nova.security.confirmation import ConfirmationRequest


Source = Literal["local", "online"]


class ToolResult(BaseModel):
    success: bool
    output: str = ""  # human/voice friendly summary
    data: dict[str, Any] = Field(default_factory=dict)  # structured payload for UI / follow-ups
    error: str | None = None
    source: Source = "local"
    citations: list[str] = Field(default_factory=list)
    speak: bool = True  # whether ``output`` should be spoken as-is

    @classmethod
    def ok(cls, output: str, **data: Any) -> "ToolResult":
        return cls(success=True, output=output, data=data)

    @classmethod
    def fail(cls, error: str, output: str | None = None, **data: Any) -> "ToolResult":
        return cls(success=False, output=output or error, error=error, data=data)


@dataclass
class ToolContext:
    """What a tool may access while executing. Built by the executor per call."""

    container: "Container"
    user_request: str = ""
    session_id: str = ""
    mode: str = "general"
    language: str = "en"
    extras: dict[str, Any] = field(default_factory=dict)


class Tool(ABC):
    """Base class for all tools. Subclasses set the class attributes and implement ``run``."""

    name: ClassVar[str] = ""
    description: ClassVar[str] = ""
    input_model: ClassVar[type[BaseModel] | None] = None  # pydantic model for params (preferred)
    risk_level: ClassVar[RiskLevel] = RiskLevel.LOW
    requires_online: ClassVar[bool] = False
    modes: ClassVar[tuple[str, ...]] = ()  # empty => available in every mode
    examples: ClassVar[tuple[str, ...]] = ()  # example utterances (help the router)

    @property
    def input_schema(self) -> dict[str, Any]:
        if self.input_model is None:
            return {"type": "object", "properties": {}}
        return self.input_model.model_json_schema()

    def validate(self, params: dict[str, Any]) -> BaseModel | dict[str, Any]:
        if self.input_model is None:
            return params
        try:
            return self.input_model(**params)
        except ValidationError as e:
            raise ToolInputError(str(e)) from e

    def effective_risk(self, params: dict[str, Any]) -> RiskLevel:
        """Tools may escalate risk based on the concrete request (e.g. delete vs read)."""
        return self.risk_level

    def confirmation_request(self, params: dict[str, Any]) -> "ConfirmationRequest | None":
        """Describe the impact of the call for the confirmation dialog. ``None`` => generic text."""
        return None

    @abstractmethod
    def run(self, params: BaseModel | dict[str, Any], ctx: ToolContext) -> ToolResult: ...

    def execute(self, params: dict[str, Any], ctx: ToolContext) -> ToolResult:
        """Validate then run; never raises for ordinary failures."""
        try:
            validated = self.validate(params)
        except ToolInputError as e:
            return ToolResult.fail(f"Invalid input for {self.name}: {e}")
        try:
            return self.run(validated, ctx)
        except ToolExecutionError as e:
            return ToolResult.fail(str(e))
        except Exception as e:  # noqa: BLE001 - tools must not crash the agent
            return ToolResult.fail(f"{self.name} failed: {type(e).__name__}: {e}")

    def to_llm_spec(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.input_schema,
            "risk": self.risk_level.name,
            "online": self.requires_online,
        }


class ToolInputError(ValueError):
    pass


class ToolExecutionError(RuntimeError):
    pass
