"""Book-keeping of loaded plugins (separate from the *tool* registry)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, Iterator, Literal

from nova.plugins.base import NovaPlugin, PluginManifest

PluginStatus = Literal["loaded", "disabled", "error", "unloaded"]


@dataclass
class PluginRecord:
    name: str
    path: Path
    manifest: PluginManifest | None = None
    module: ModuleType | None = None
    instance: NovaPlugin | None = None
    tool_names: list[str] = field(default_factory=list)
    status: PluginStatus = "unloaded"
    error: str | None = None
    settings: dict[str, Any] = field(default_factory=dict)

    @property
    def version(self) -> str:
        return self.manifest.version if self.manifest else "?"

    def summary(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "status": self.status,
            "path": str(self.path),
            "tools": list(self.tool_names),
            "risk_level": self.manifest.risk_level.name if self.manifest else None,
            "permissions": list(self.manifest.permissions) if self.manifest else [],
            "requires_online": bool(self.manifest.requires_online) if self.manifest else False,
            "error": self.error,
        }


class PluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, PluginRecord] = {}

    def add(self, record: PluginRecord) -> PluginRecord:
        self._plugins[record.name] = record
        return record

    def remove(self, name: str) -> PluginRecord | None:
        return self._plugins.pop(name, None)

    def get(self, name: str) -> PluginRecord | None:
        return self._plugins.get(name)

    def __contains__(self, name: str) -> bool:
        return name in self._plugins

    def __iter__(self) -> Iterator[PluginRecord]:
        return iter(self._plugins.values())

    def __len__(self) -> int:
        return len(self._plugins)

    def names(self, status: PluginStatus | None = None) -> list[str]:
        return sorted(r.name for r in self._plugins.values() if status is None or r.status == status)

    def loaded(self) -> list[PluginRecord]:
        return [r for r in self._plugins.values() if r.status == "loaded"]

    def tool_owner(self, tool_name: str) -> str | None:
        for r in self._plugins.values():
            if tool_name in r.tool_names:
                return r.name
        return None

    def describe(self) -> str:
        if not self._plugins:
            return "(no plugins)"
        lines = []
        for r in sorted(self._plugins.values(), key=lambda r: r.name):
            tools = ", ".join(r.tool_names) or "-"
            risk = r.manifest.risk_level.name if r.manifest else "?"
            line = f"{r.name:<20}{r.version:<10}{r.status:<10}{risk:<9}{tools}"
            if r.error:
                line += f"  !! {r.error}"
            lines.append(line)
        return "\n".join(lines)
