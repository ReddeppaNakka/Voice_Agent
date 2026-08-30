# NOVA plugin development guide

Plugins add new *tools* to NOVA without touching core code. Drop a plugin into the
plugins directory (`paths.plugins_dir`, default `<project>/plugins`), restart NOVA, and its
tools become available to the agent, the permission system, the audit log and the UI.

Generate a starting point with:

```
nova --new-plugin my_plugin
```

## 1. Structure

```
plugins/
  plugins.yaml               # optional: enable/disable lists and per-plugin settings
  my_plugin/                 # directory plugin (recommended)
    plugin.yaml              # manifest
    plugin.py                # exposes `Plugin` (subclass of NovaPlugin) or `create_plugin()`
    helpers.py               # optional; import it with `from . import helpers`
  quick_plugin.py            # single-file plugin: `Plugin` class with a `manifest` attribute
```

Each plugin is imported from its file path under a unique module name
`nova_plugin_<name>`, so plugins never collide with each other or with `nova.*`.
Directories starting with `.` or `_` are ignored.

## 2. The manifest (`plugin.yaml`)

```yaml
name: my_plugin            # ^[a-z][a-z0-9_]*$ - required
version: 0.1.0
description: One line shown in `nova --plugins`.
author: Your Name
permissions: []            # network | filesystem | shell | clipboard | audio | screen | input | system
risk_level: LOW            # floor for every tool in the plugin
requires_online: false     # true if any tool needs the internet
config_schema:             # JSON-schema-like; `default` values become the plugin settings
  type: object
  properties:
    greeting: {type: string, default: Hello}
  required: []
config: {}                 # optional explicit defaults (override schema defaults)
enabled: true              # false = skip
```

The manifest is validated with pydantic (`nova.plugins.base.PluginManifest`). Unknown
permissions, malformed names and bad risk levels are rejected before any code is imported.

Settings resolution (later wins): `config_schema` defaults -> manifest `config` ->
`plugins.yaml` `config.<name>`. The merged dict is passed to `Plugin.tools(config)` and is
available as `context.settings` in `on_load`. `type`, `enum` and `required` are checked;
a mismatch marks the plugin as `error`.

## 3. The plugin class

```python
from typing import Any
from nova.plugins.base import NovaPlugin, PluginContext
from nova.tools.base import Tool

class Plugin(NovaPlugin):
    def on_load(self, context: PluginContext) -> None:   # optional
        # context.config (NovaConfig), context.permissions, context.plugin_dir,
        # context.settings, context.logger
        ...

    def tools(self, config: dict[str, Any]) -> list[Tool]:
        return [MyTool(config)]

    def on_unload(self) -> None:                          # optional
        ...
```

Alternatively expose `def create_plugin() -> NovaPlugin`. The loader assigns the validated
manifest to `instance.manifest` before calling `tools()`.

## 4. The Tool contract

Tools extend `nova.tools.base.Tool`:

```python
from pydantic import BaseModel, Field
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult

class MyInput(BaseModel):
    query: str = Field(..., description="What to look up")

class MyTool(Tool):
    name = "my_tool"                # unique across core + plugins
    description = "What it does, one sentence, used by the LLM router."
    input_model = MyInput           # pydantic model -> JSON schema for the LLM
    risk_level = RiskLevel.LOW      # LOW | MEDIUM | HIGH | CRITICAL
    requires_online = False
    modes = ()                      # empty = every mode
    examples = ("look up cats",)    # sample utterances

    def run(self, params: MyInput, ctx: ToolContext) -> ToolResult:
        return ToolResult.ok("Done.", query=params.query)
```

Rules of thumb:

* Return `ToolResult.fail(...)` for expected failures; never raise. Unexpected exceptions are
  converted to a failed result by `Tool.execute`, but a clear message is better for voice.
* `output` is spoken to the user: keep it short and natural. Put structured details in `data`.
* Override `effective_risk(params)` if risk depends on the request (read vs delete).
* Optional heavy dependencies must be imported lazily inside `run` and produce a friendly
  failure when missing (see `spotify_plugin`).

## 5. Risk and permission rules

The loader enforces these before a tool is registered; violation => plugin status `error`:

| Rule | Why |
|------|-----|
| `tool.risk_level >= manifest.risk_level` | The manifest is the honest floor a user reviews; tools may be riskier, never safer. |
| `tool.requires_online` implies manifest `requires_online: true` and permission `network` | Privacy-first: online access must be declared up front. |
| Unique tool names | A plugin cannot shadow a core tool. |
| Only known permissions | Typos never widen capability silently. |

At call time `PermissionManager` applies the same policy as for core tools: tools at or above
`security.confirm_from_risk` require confirmation, CRITICAL always does, online tools are
blocked while `online.enabled` is false, and `security.disabled_tools` still applies.

Declaring `permissions` is documentation and review metadata; it does not grant capabilities
by itself. NOVA's `PathGuard`/`CommandGuard` are available through `ctx.container` if your
tool touches files or shells and you want the same sandboxing core tools use.

## 6. Enabling, disabling, configuring

`plugins/plugins.yaml`:

```yaml
disabled: [spotify_plugin]     # denylist
# enabled: [hello_plugin]      # allowlist: when present only these load
config:
  hello_plugin:
    greeting: Hey
```

A plugin can also ship `enabled: false` in its own manifest.

## 7. Lifecycle API

```python
manager = container.plugins                     # PluginManager(config, permissions)
manager.load_all(container.tools)               # -> ["hello_plugin", ...]
manager.list_plugins()                          # [{name, version, status, tools, error, ...}]
manager.describe()                              # table for the CLI
manager.unload("hello_plugin", registry)
manager.reload("hello_plugin", registry)        # re-reads plugin.yaml/plugins.yaml and code
```

Statuses: `loaded`, `disabled`, `error` (with `error` text), `unloaded`.

## 8. Testing a plugin

```python
from pathlib import Path
from nova.app.config import NovaConfig
from nova.plugins.loader import PluginManager
from nova.security.permissions import PermissionManager
from nova.tools.registry import ToolRegistry

def test_my_plugin(tmp_path: Path):
    cfg = NovaConfig.mock(paths={"plugins_dir": str(Path("plugins").resolve())})
    manager = PluginManager(cfg, PermissionManager(cfg.security))
    registry = ToolRegistry()
    assert "my_plugin" in manager.load_all(registry)
    tool = registry.get("my_tool")
    assert registry.origin("my_tool") == "plugin:my_plugin"
```

Call tools directly with a lightweight `ToolContext` (`container` may be a stub) and check
the `ToolResult`. See `tests/unit/test_plugins.py` for complete examples, including a
deliberately broken plugin and risk-floor enforcement.

## 9. Examples

* `nova/plugins/examples/hello_plugin` - LOW, no permissions, configurable greeting.
* `nova/plugins/examples/spotify_plugin` - MEDIUM, `input` permission, lazy `pyautogui`,
  play/pause/next/previous through OS media keys. No network, no credentials.
