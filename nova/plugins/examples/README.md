# Example plugins

Two small, working plugins that double as templates. Copy one into your `plugins/`
directory (see `paths.plugins_dir` in `config.yaml`) and NOVA picks it up on the next start.
The full guide lives in `docs/plugins.md`.

| Plugin           | Tool      | Risk   | Permissions | What it shows                                   |
|------------------|-----------|--------|-------------|-------------------------------------------------|
| `hello_plugin`   | `hello`   | LOW    | none        | Minimal plugin, `config_schema` with a setting  |
| `spotify_plugin` | `spotify` | MEDIUM | `input`     | Optional dependency (pyautogui) with a clean failure, no network, no credentials |

## Structure

```
my_plugin/
  plugin.yaml   # manifest (required for directory plugins)
  plugin.py     # defines class Plugin(NovaPlugin)  -- or a create_plugin() function
```

A single `my_plugin.py` file also works if the `Plugin` class carries a `manifest`
attribute (a `PluginManifest` or a plain dict with the same keys).

## Manifest fields (`plugin.yaml`)

| Field             | Type        | Notes                                                                 |
|-------------------|-------------|-----------------------------------------------------------------------|
| `name`            | string      | Required. `^[a-z][a-z0-9_]*$`. Used for the `plugin:<name>` tool origin and the `nova_plugin_<name>` module name. |
| `version`         | string      | Free-form, default `0.1.0`.                                            |
| `description`     | string      | Shown in `nova --plugins`.                                             |
| `author`          | string      |                                                                       |
| `permissions`     | list        | Any of `network`, `filesystem`, `shell`, `clipboard`, `audio`, `screen`, `input`, `system`. Unknown values are rejected. |
| `risk_level`      | LOW/MEDIUM/HIGH/CRITICAL | **Risk floor** for every tool in the plugin (default LOW).  |
| `requires_online` | bool        | Must be `true` if any tool sets `requires_online = True`.              |
| `config_schema`   | JSON-schema-like object | `properties.<key>.default` supplies defaults; `type`/`enum`/`required` are checked at load. |
| `config`          | mapping     | Default values (override schema defaults).                            |
| `enabled`         | bool        | `false` skips the plugin entirely (status `disabled`).                 |

## Risk and permission rules (enforced by the loader)

1. Every tool's `risk_level` must be **greater than or equal to** the manifest `risk_level`.
   A plugin that says it is MEDIUM cannot sneak in a tool that claims LOW.
2. A tool with `requires_online = True` needs `requires_online: true` **and** the
   `network` permission in the manifest.
3. Tool names must be unique across core tools and all plugins.
4. Any exception while importing, instantiating, or registering is caught and recorded with
   status `error`. The rest of NOVA keeps working.
5. Risk still flows through `PermissionManager` at call time: tools at or above
   `security.confirm_from_risk` ask for confirmation; CRITICAL always does.

## Per-user overrides: `plugins/plugins.yaml`

```yaml
disabled: [spotify_plugin]      # denylist
# enabled: [hello_plugin]       # allowlist (only these load)
config:
  hello_plugin:
    greeting: Hi
    excited: true
```
