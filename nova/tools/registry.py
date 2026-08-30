"""Central tool registry — discoverable by the agent, the UI and plugins."""
from __future__ import annotations

from typing import Any, Iterator

from nova.logging.logger import get_logger
from nova.tools.base import Tool

log = get_logger(__name__)


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self._origins: dict[str, str] = {}

    def register(self, tool: Tool, origin: str = "core", replace: bool = False) -> None:
        if not tool.name:
            raise ValueError(f"{type(tool).__name__} has no name")
        if tool.name in self._tools and not replace:
            raise ValueError(f"Tool '{tool.name}' is already registered (origin={self._origins[tool.name]})")
        self._tools[tool.name] = tool
        self._origins[tool.name] = origin
        log.debug("tool registered name=%s origin=%s risk=%s", tool.name, origin, tool.risk_level.name)

    def register_many(self, tools: list[Tool], origin: str = "core") -> None:
        for t in tools:
            self.register(t, origin)

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)
        self._origins.pop(name, None)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def __iter__(self) -> Iterator[Tool]:
        return iter(self._tools.values())

    def __len__(self) -> int:
        return len(self._tools)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def origin(self, name: str) -> str:
        return self._origins.get(name, "unknown")

    def for_mode(self, mode: str, online: bool) -> list[Tool]:
        return [
            t for t in self._tools.values()
            if (not t.modes or mode in t.modes) and (online or not t.requires_online)
        ]

    def llm_specs(self, mode: str = "general", online: bool = False) -> list[dict[str, Any]]:
        return [t.to_llm_spec() for t in self.for_mode(mode, online)]

    def describe(self) -> str:
        lines = []
        for t in sorted(self._tools.values(), key=lambda t: t.name):
            tag = "ONLINE" if t.requires_online else "LOCAL"
            lines.append(f"{t.name:<22}{t.risk_level.name:<9}{tag:<7}{t.description}")
        return "\n".join(lines)
