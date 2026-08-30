"""Plugin contract for NOVA.

A plugin is a small Python package (or a single ``*.py`` file) that ships one or more
:class:`~nova.tools.base.Tool` implementations together with a *manifest* describing who
wrote it, what it needs (``permissions``), how risky it is, and which settings it accepts.

Plugins are discovered and loaded by :class:`nova.plugins.loader.PluginManager`; core NOVA
never has to change to accept a valid plugin.
"""
from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import BaseModel, Field, field_validator

from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool

if TYPE_CHECKING:  # pragma: no cover
    from nova.app.config import NovaConfig
    from nova.security.permissions import PermissionManager

#: Capabilities a plugin may declare. Anything else fails manifest validation so that a
#: typo can never silently grant an undeclared capability.
KNOWN_PERMISSIONS: frozenset[str] = frozenset(
    {"network", "filesystem", "shell", "clipboard", "audio", "screen", "input", "system"}
)

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class PluginManifest(BaseModel):
    """Contents of ``plugin.yaml`` (or the ``manifest`` attribute of a single-file plugin)."""

    name: str
    version: str = "0.1.0"
    description: str = ""
    author: str = ""
    permissions: list[str] = Field(default_factory=list)
    risk_level: RiskLevel = RiskLevel.LOW
    requires_online: bool = False
    config_schema: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)  # default setting values

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        v = v.strip()
        if not _NAME_RE.match(v):
            raise ValueError(
                f"plugin name {v!r} is invalid: use lowercase letters, digits and underscores, "
                "starting with a letter (max 64 chars)"
            )
        return v

    @field_validator("version", mode="before")
    @classmethod
    def _validate_version(cls, v: Any) -> str:
        v = str(v).strip()
        if not v:
            raise ValueError("version must not be empty")
        return v

    @field_validator("permissions")
    @classmethod
    def _validate_permissions(cls, v: list[str]) -> list[str]:
        cleaned: list[str] = []
        for perm in v:
            p = str(perm).strip().lower()
            if p not in KNOWN_PERMISSIONS:
                raise ValueError(
                    f"unknown permission {perm!r}; known permissions: {', '.join(sorted(KNOWN_PERMISSIONS))}"
                )
            if p not in cleaned:
                cleaned.append(p)
        return cleaned

    @field_validator("risk_level", mode="before")
    @classmethod
    def _parse_risk(cls, v: Any) -> RiskLevel:
        try:
            return RiskLevel.parse(v)
        except (KeyError, ValueError, AttributeError) as e:
            raise ValueError(f"invalid risk_level {v!r}; expected one of LOW, MEDIUM, HIGH, CRITICAL") from e

    @field_validator("config_schema")
    @classmethod
    def _validate_schema(cls, v: dict[str, Any]) -> dict[str, Any]:
        props = v.get("properties")
        if props is not None and not isinstance(props, dict):
            raise ValueError("config_schema.properties must be a mapping")
        return v

    # ----------------------------------------------------------------- helpers
    def schema_defaults(self) -> dict[str, Any]:
        """Default values declared in ``config_schema.properties.<key>.default``."""
        out: dict[str, Any] = {}
        for key, spec in (self.config_schema.get("properties") or {}).items():
            if isinstance(spec, dict) and "default" in spec:
                out[key] = spec["default"]
        return out

    def effective_config(self, *overrides: dict[str, Any] | None) -> dict[str, Any]:
        """Merge schema defaults, the manifest ``config`` block and any overrides (later wins)."""
        cfg = dict(self.schema_defaults())
        cfg.update(self.config)
        for layer in overrides:
            if layer:
                cfg.update(layer)
        return cfg

    def validate_config(self, cfg: dict[str, Any]) -> list[str]:
        """Cheap structural check of ``cfg`` against ``config_schema``. Returns a list of problems."""
        problems: list[str] = []
        props: dict[str, Any] = self.config_schema.get("properties") or {}
        for key in self.config_schema.get("required") or []:
            if key not in cfg:
                problems.append(f"missing required setting '{key}'")
        type_map: dict[str, tuple[type, ...]] = {
            "string": (str,),
            "integer": (int,),
            "number": (int, float),
            "boolean": (bool,),
            "array": (list, tuple),
            "object": (dict,),
        }
        for key, spec in props.items():
            if key not in cfg or not isinstance(spec, dict):
                continue
            expected = spec.get("type")
            value = cfg[key]
            if expected in ("integer", "number") and isinstance(value, bool):
                problems.append(f"setting '{key}' should be {expected}, got bool")
            elif expected in type_map and not isinstance(value, type_map[expected]):
                problems.append(f"setting '{key}' should be {expected}, got {type(value).__name__}")
            choices = spec.get("enum")
            if choices and value not in choices:
                problems.append(f"setting '{key}' must be one of {choices!r}")
        return problems


@dataclass
class PluginContext:
    """Passed to :meth:`NovaPlugin.on_load`. Deliberately narrow: no database, no LLM."""

    config: "NovaConfig"
    permissions: "PermissionManager"
    plugin_dir: Path
    settings: dict[str, Any] = field(default_factory=dict)
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("nova.plugins"))


class NovaPlugin(ABC):
    """Base class every plugin's ``Plugin`` class must extend.

    ``manifest`` may be set as a class attribute (single-file plugins) or supplied by the
    loader from ``plugin.yaml``; the loader always assigns the validated manifest to the
    instance before calling :meth:`tools`.
    """

    manifest: ClassVar[PluginManifest | None] = None  # type: ignore[misc]

    @abstractmethod
    def tools(self, config: dict[str, Any]) -> list[Tool]:
        """Return the tool instances this plugin contributes. ``config`` is the merged settings."""

    def on_load(self, context: PluginContext) -> None:  # noqa: B027 - optional hook
        """Called once after the manifest is validated and before tools are registered."""

    def on_unload(self) -> None:  # noqa: B027 - optional hook
        """Called when the plugin is being unloaded or reloaded."""


def plugin_config_from_yaml(path: Path | str) -> dict[str, Any]:
    """Read a YAML mapping (``plugin.yaml``); returns ``{}`` for a missing or empty file."""
    p = Path(path)
    if not p.exists():
        return {}
    import yaml

    with p.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{p} must contain a mapping at the top level")
    return data


def manifest_from_yaml(path: Path | str) -> PluginManifest:
    """Load and validate a manifest file."""
    return PluginManifest(**plugin_config_from_yaml(path))
