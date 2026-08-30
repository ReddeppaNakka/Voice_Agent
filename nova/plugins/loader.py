"""Plugin discovery, validation and (un)loading.

Layout of ``config.paths.plugins_dir``::

    plugins/
      plugins.yaml            # optional: enabled/disabled lists + per-plugin settings
      hello_plugin/           # directory plugin
        plugin.yaml           #   manifest
        plugin.py             #   exposes ``Plugin`` class or ``create_plugin()``
      single_file.py          # single-file plugin: defines ``Plugin`` with a ``manifest``

Every failure is caught per plugin and recorded (status ``"error"``) so a broken plugin
can never prevent NOVA from starting.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import traceback
from pathlib import Path
from types import ModuleType
from typing import Any

from nova.app.config import NovaConfig
from nova.logging.logger import get_logger
from nova.plugins.base import (
    NovaPlugin, PluginContext, PluginManifest, plugin_config_from_yaml,
)
from nova.plugins.registry import PluginRecord, PluginRegistry
from nova.security.permissions import PermissionManager
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool
from nova.tools.registry import ToolRegistry

log = get_logger(__name__)

MANIFEST_FILE = "plugin.yaml"
ENTRY_FILE = "plugin.py"
SETTINGS_FILE = "plugins.yaml"
MODULE_PREFIX = "nova_plugin_"


class PluginError(Exception):
    """Raised internally while loading a single plugin; always caught by the manager."""


class PluginManager:
    def __init__(self, config: NovaConfig, permissions: PermissionManager) -> None:
        self._config = config
        self._permissions = permissions
        self.plugins_dir: Path = Path(config.paths.plugins_dir)
        self.registry = PluginRegistry()
        self._settings: dict[str, Any] = {}
        self.disabled_plugins: set[str] = set()
        self.enabled_plugins: set[str] | None = None  # allowlist; None => everything not disabled
        self._read_settings()

    # ---------------------------------------------------------------- settings
    def _read_settings(self) -> None:
        self._settings = {}
        self.disabled_plugins = set()
        self.enabled_plugins = None
        path = self.plugins_dir / SETTINGS_FILE
        if not path.exists():
            return
        try:
            data = plugin_config_from_yaml(path)
        except Exception as e:  # noqa: BLE001
            log.warning("could not read %s: %s", path, e)
            return
        self._settings = data
        self.disabled_plugins = {str(n) for n in _as_list(data.get("disabled"))}
        enabled = data.get("enabled")
        if enabled is not None:
            self.enabled_plugins = {str(n) for n in _as_list(enabled)}

    def plugin_settings(self, name: str) -> dict[str, Any]:
        """Per-plugin overrides from ``plugins.yaml`` (``config: {<name>: {...}}``)."""
        cfg = self._settings.get("config") or {}
        value = cfg.get(name) if isinstance(cfg, dict) else None
        return dict(value) if isinstance(value, dict) else {}

    def is_disabled(self, name: str) -> bool:
        if name in self.disabled_plugins:
            return True
        if self.enabled_plugins is not None and name not in self.enabled_plugins:
            return True
        return False

    # --------------------------------------------------------------- discovery
    def discover(self) -> list[Path]:
        """Candidate plugin paths (directories with a manifest, or ``*.py`` files)."""
        if not self.plugins_dir.exists() or not self.plugins_dir.is_dir():
            log.debug("plugins dir %s does not exist", self.plugins_dir)
            return []
        found: list[Path] = []
        for entry in sorted(self.plugins_dir.iterdir()):
            if entry.name.startswith((".", "_")) or entry.name == "__pycache__":
                continue
            if entry.is_dir():
                if (entry / MANIFEST_FILE).exists() or (entry / ENTRY_FILE).exists():
                    found.append(entry)
            elif entry.suffix == ".py":
                found.append(entry)
        return found

    # ----------------------------------------------------------------- loading
    def load_all(self, registry: ToolRegistry) -> list[str]:
        """Load every discovered plugin. Returns the names that loaded successfully."""
        self._read_settings()
        loaded: list[str] = []
        for path in self.discover():
            record = self.load_path(path, registry)
            if record.status == "loaded":
                loaded.append(record.name)
        return loaded

    def load_path(self, path: Path, registry: ToolRegistry) -> PluginRecord:
        """Load one plugin from ``path``; never raises."""
        record = PluginRecord(name=_default_name(path), path=path)
        try:
            self._load_into(record, registry)
        except Exception as e:  # noqa: BLE001 - any failure is recorded, never propagated
            self._fail(record, e, registry)
        self.registry.add(record)
        return record

    def _load_into(self, record: PluginRecord, registry: ToolRegistry) -> None:
        path = record.path
        is_dir = path.is_dir()
        manifest_data: dict[str, Any] = {}
        if is_dir:
            manifest_path = path / MANIFEST_FILE
            if manifest_path.exists():
                manifest_data = plugin_config_from_yaml(manifest_path)
            entry = path / ENTRY_FILE
            if not entry.exists():
                raise PluginError(f"{path.name}: missing {ENTRY_FILE}")
        else:
            entry = path

        # Manifest from plugin.yaml if present; a single-file plugin may still provide one
        # via ``Plugin.manifest`` after import.
        manifest: PluginManifest | None = None
        if manifest_data:
            manifest = PluginManifest(**manifest_data)
            record.name = manifest.name
            record.manifest = manifest

        if manifest is not None and (not manifest.enabled or self.is_disabled(manifest.name)):
            record.status = "disabled"
            log.info("plugin %s disabled", manifest.name)
            return
        if manifest is None and self.is_disabled(record.name):
            record.status = "disabled"
            return

        module_name = MODULE_PREFIX + record.name
        module = _import_from_path(module_name, entry, package_dir=path if is_dir else None)
        record.module = module

        instance = _instantiate(module, path)
        if manifest is None:
            raw = getattr(type(instance), "manifest", None) or getattr(module, "manifest", None)
            if raw is None:
                raise PluginError(f"{path.name}: no {MANIFEST_FILE} and no 'manifest' attribute on Plugin")
            manifest = raw if isinstance(raw, PluginManifest) else PluginManifest(**dict(raw))
            record.name = manifest.name
            record.manifest = manifest
            if not manifest.enabled or self.is_disabled(manifest.name):
                record.status = "disabled"
                _drop_module(module_name)
                record.module = None
                return
            # Module was imported under the provisional name; re-key it to the manifest name.
            if module_name != MODULE_PREFIX + manifest.name:
                sys.modules.pop(module_name, None)
                module_name = MODULE_PREFIX + manifest.name
                module.__name__ = module_name
                sys.modules[module_name] = module

        # Give the instance its validated manifest (class attribute may be a raw dict/None).
        instance.manifest = manifest  # type: ignore[misc]
        record.instance = instance

        settings = manifest.effective_config(self.plugin_settings(manifest.name))
        problems = manifest.validate_config(settings)
        if problems:
            raise PluginError(f"{manifest.name}: invalid configuration: " + "; ".join(problems))
        record.settings = settings

        context = PluginContext(
            config=self._config,
            permissions=self._permissions,
            plugin_dir=path if is_dir else path.parent,
            settings=settings,
            logger=get_logger(f"plugins.{manifest.name}"),
        )
        instance.on_load(context)

        tools = instance.tools(settings)
        if tools is None:
            tools = []
        tools = list(tools)
        self._validate_tools(manifest, tools, registry)

        origin = f"plugin:{manifest.name}"
        registered: list[str] = []
        try:
            for tool in tools:
                registry.register(tool, origin=origin)
                registered.append(tool.name)
        except Exception:
            for name in registered:
                registry.unregister(name)
            raise
        record.tool_names = registered
        record.status = "loaded"
        record.error = None
        log.info(
            "plugin loaded name=%s version=%s tools=%s risk=%s",
            manifest.name, manifest.version, registered, manifest.risk_level.name,
        )

    def _validate_tools(self, manifest: PluginManifest, tools: list[Tool], registry: ToolRegistry) -> None:
        floor: RiskLevel = manifest.risk_level
        seen: set[str] = set()
        for tool in tools:
            if not isinstance(tool, Tool):
                raise PluginError(f"{manifest.name}: {type(tool).__name__} is not a nova Tool")
            if not tool.name:
                raise PluginError(f"{manifest.name}: {type(tool).__name__} has no name")
            if tool.name in seen:
                raise PluginError(f"{manifest.name}: duplicate tool name '{tool.name}'")
            seen.add(tool.name)
            if tool.name in registry:
                raise PluginError(
                    f"{manifest.name}: tool '{tool.name}' already registered (origin={registry.origin(tool.name)})"
                )
            level = RiskLevel.parse(tool.risk_level)
            if level < floor:
                raise PluginError(
                    f"{manifest.name}: tool '{tool.name}' declares risk {level.name} but the manifest "
                    f"risk floor is {floor.name}; lower the manifest risk_level or raise the tool's"
                )
            if tool.requires_online and not manifest.requires_online:
                raise PluginError(
                    f"{manifest.name}: tool '{tool.name}' requires online access but the manifest "
                    "does not set requires_online: true"
                )
            if tool.requires_online and "network" not in manifest.permissions:
                raise PluginError(
                    f"{manifest.name}: tool '{tool.name}' requires online access but the manifest "
                    "does not declare the 'network' permission"
                )

    def _fail(self, record: PluginRecord, exc: BaseException, registry: ToolRegistry) -> None:
        for name in record.tool_names:
            registry.unregister(name)
        record.tool_names = []
        record.status = "error"
        record.error = f"{type(exc).__name__}: {exc}"
        if record.module is not None:
            _drop_module(record.module.__name__)
            record.module = None
        record.instance = None
        log.warning("plugin %s failed to load: %s", record.name, record.error)
        log.debug("plugin %s traceback:\n%s", record.name, "".join(traceback.format_exception(exc)))

    # --------------------------------------------------------------- lifecycle
    def unload(self, name: str, registry: ToolRegistry) -> bool:
        record = self.registry.get(name)
        if record is None:
            return False
        if record.instance is not None:
            try:
                record.instance.on_unload()
            except Exception as e:  # noqa: BLE001
                log.warning("plugin %s on_unload failed: %s", name, e)
        for tool_name in record.tool_names:
            registry.unregister(tool_name)
        record.tool_names = []
        if record.module is not None:
            _drop_module(record.module.__name__)
        record.module = None
        record.instance = None
        record.status = "unloaded"
        log.info("plugin unloaded name=%s", name)
        return True

    def reload(self, name: str, registry: ToolRegistry) -> PluginRecord | None:
        record = self.registry.get(name)
        if record is None:
            return None
        path = record.path
        self.unload(name, registry)
        self.registry.remove(name)
        self._read_settings()
        return self.load_path(path, registry)

    def list_plugins(self) -> list[dict[str, Any]]:
        return [r.summary() for r in sorted(self.registry, key=lambda r: r.name)]

    def get(self, name: str) -> PluginRecord | None:
        return self.registry.get(name)

    def describe(self) -> str:
        return self.registry.describe()


# ------------------------------------------------------------------ helpers
def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    return [value]


def _default_name(path: Path) -> str:
    return path.stem if path.is_file() else path.name


def _drop_module(module_name: str) -> None:
    for key in [k for k in sys.modules if k == module_name or k.startswith(module_name + ".")]:
        sys.modules.pop(key, None)


class _SourceOnlyLoader(importlib.machinery.SourceFileLoader):
    """Always compile from source: plugin files are edited in place and reloaded, and a
    stale ``__pycache__`` entry (same size + mtime) must never win over the new code."""

    def path_stats(self, path: str) -> dict[str, Any]:  # pragma: no cover - trivial
        raise OSError("bytecode cache disabled for plugins")

    def set_data(self, path: str, data: bytes, *, _mode: int = 0o666) -> None:  # pragma: no cover
        return None


def _import_from_path(module_name: str, entry: Path, package_dir: Path | None) -> ModuleType:
    _drop_module(module_name)
    loader = _SourceOnlyLoader(module_name, str(entry))
    if package_dir is not None:
        # Treat the plugin directory as a package so ``from . import helpers`` works.
        spec = importlib.util.spec_from_file_location(
            module_name, entry, loader=loader, submodule_search_locations=[str(package_dir)]
        )
    else:
        spec = importlib.util.spec_from_file_location(module_name, entry, loader=loader)
    if spec is None or spec.loader is None:
        raise PluginError(f"cannot create import spec for {entry}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        _drop_module(module_name)
        raise
    return module


def _instantiate(module: ModuleType, path: Path) -> NovaPlugin:
    factory = getattr(module, "create_plugin", None)
    cls = getattr(module, "Plugin", None)
    if callable(factory):
        instance = factory()
    elif isinstance(cls, type):
        instance = cls()
    else:
        raise PluginError(f"{path.name}: {ENTRY_FILE if path.is_dir() else path.name} must define a 'Plugin' class or 'create_plugin()'")
    if not isinstance(instance, NovaPlugin):
        raise PluginError(f"{path.name}: {type(instance).__name__} does not extend NovaPlugin")
    return instance


# ------------------------------------------------------------------ scaffolding
_TEMPLATE_MANIFEST = """\
name: {name}
version: 0.1.0
description: Describe what {name} does.
author: {author}
# Capabilities this plugin uses. Known values: network, filesystem, shell, clipboard,
# audio, screen, input, system. Leave empty for a pure local plugin.
permissions: []
# Minimum risk level of every tool in this plugin: LOW | MEDIUM | HIGH | CRITICAL.
risk_level: LOW
# Set to true if any tool needs the internet (also add the "network" permission).
requires_online: false
# Settings users may override in plugins/plugins.yaml under config.{name}.
config_schema:
  type: object
  properties:
    message:
      type: string
      default: "Hello from {name}"
enabled: true
"""

_TEMPLATE_PLUGIN = '''\
"""{title} plugin for NOVA."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from nova.plugins.base import NovaPlugin, PluginContext
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult


class {class_name}Input(BaseModel):
    text: str = Field("", description="Optional text to include in the reply")


class {class_name}Tool(Tool):
    name = "{name}"
    description = "Example tool generated by nova --new-plugin. Replace this description."
    input_model = {class_name}Input
    risk_level = RiskLevel.LOW
    requires_online = False
    examples = ("run {name}",)

    def __init__(self, settings: dict[str, Any]) -> None:
        self._settings = settings

    def run(self, params: {class_name}Input, ctx: ToolContext) -> ToolResult:
        message = self._settings.get("message", "Hello from {name}")
        if params.text:
            message = f"{{message}}: {{params.text}}"
        return ToolResult.ok(message)


class Plugin(NovaPlugin):
    def on_load(self, context: PluginContext) -> None:
        context.logger.debug("{name} loaded with settings %s", context.settings)

    def tools(self, config: dict[str, Any]) -> list[Tool]:
        return [{class_name}Tool(config)]
'''


def scaffold_plugin(directory: Path | str, name: str, author: str = "") -> Path:
    """Write a minimal, loadable plugin named ``name`` under ``directory``. Returns its path."""
    manifest = PluginManifest(name=name)  # validates the name
    target = Path(directory) / manifest.name
    if target.exists():
        raise FileExistsError(f"{target} already exists")
    target.mkdir(parents=True)
    class_name = "".join(part.capitalize() for part in manifest.name.split("_"))
    (target / MANIFEST_FILE).write_text(
        _TEMPLATE_MANIFEST.format(name=manifest.name, author=author or "you"), encoding="utf-8"
    )
    (target / ENTRY_FILE).write_text(
        _TEMPLATE_PLUGIN.format(name=manifest.name, class_name=class_name, title=class_name),
        encoding="utf-8",
    )
    (target / "README.md").write_text(
        f"# {manifest.name}\n\nEdit `plugin.yaml` and `plugin.py`. See docs/plugins.md for the contract.\n",
        encoding="utf-8",
    )
    return target
