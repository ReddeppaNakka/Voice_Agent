"""hello_plugin: a minimal NOVA plugin with one LOW-risk tool and a configurable greeting."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from nova.plugins.base import NovaPlugin, PluginContext
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult


class HelloInput(BaseModel):
    name: str = Field("", description="Who to greet. Defaults to the configured user name.")


class HelloTool(Tool):
    name = "hello"
    description = "Say hello to someone (demo plugin tool)."
    input_model = HelloInput
    risk_level = RiskLevel.LOW
    requires_online = False
    examples = ("say hello", "greet Alice")

    def __init__(self, greeting: str = "Hello", excited: bool = False) -> None:
        self._greeting = greeting
        self._excited = excited

    def run(self, params: HelloInput, ctx: ToolContext) -> ToolResult:
        who = params.name.strip()
        if not who:
            try:
                who = ctx.container.config.personality.user_name or "there"
            except Exception:  # noqa: BLE001 - context may be a lightweight stub in tests
                who = "there"
        text = f"{self._greeting}, {who}" + ("!" if self._excited else ".")
        return ToolResult.ok(text, name=who, greeting=self._greeting)


class Plugin(NovaPlugin):
    def on_load(self, context: PluginContext) -> None:
        context.logger.debug("hello_plugin settings: %s", context.settings)

    def tools(self, config: dict[str, Any]) -> list[Tool]:
        return [HelloTool(greeting=str(config.get("greeting", "Hello")), excited=bool(config.get("excited", False)))]
