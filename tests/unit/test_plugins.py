"""Plugin system tests: manifest validation, discovery, loading, isolation, scaffolding."""
from __future__ import annotations

import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from nova.app.config import NovaConfig
from nova.plugins.base import PluginManifest, plugin_config_from_yaml
from nova.plugins.loader import PluginManager, scaffold_plugin
from nova.security.permissions import PermissionManager
from nova.security.risk_levels import RiskLevel
from nova.tools.base import ToolContext
from nova.tools.registry import ToolRegistry

EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "nova" / "plugins" / "examples"


def make_manager(plugins_dir: Path) -> PluginManager:
    cfg = NovaConfig.mock(paths={"plugins_dir": str(plugins_dir)})
    return PluginManager(cfg, PermissionManager(cfg.security))


def fake_ctx(**config_overrides) -> ToolContext:
    cfg = NovaConfig.mock(**config_overrides)
    return ToolContext(container=SimpleNamespace(config=cfg))  # type: ignore[arg-type]


def write_plugin(root: Path, name: str, manifest: str, code: str) -> Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "plugin.yaml").write_text(textwrap.dedent(manifest), encoding="utf-8")
    (d / "plugin.py").write_text(textwrap.dedent(code), encoding="utf-8")
    return d


BASIC_PLUGIN_CODE = """
    from typing import Any
    from nova.plugins.base import NovaPlugin
    from nova.security.risk_levels import RiskLevel
    from nova.tools.base import Tool, ToolContext, ToolResult

    class T(Tool):
        name = "{tool_name}"
        description = "test tool"
        risk_level = RiskLevel.{risk}
        requires_online = {online}
        def run(self, params, ctx):
            return ToolResult.ok("ok")

    class Plugin(NovaPlugin):
        def tools(self, config: dict[str, Any]) -> list[Tool]:
            return [T()]
"""


# ------------------------------------------------------------------ manifest
class TestManifest:
    def test_defaults(self):
        m = PluginManifest(name="demo")
        assert m.version == "0.1.0"
        assert m.risk_level == RiskLevel.LOW
        assert m.requires_online is False
        assert m.permissions == []
        assert m.enabled is True

    def test_risk_level_parsed_from_string(self):
        assert PluginManifest(name="demo", risk_level="medium").risk_level == RiskLevel.MEDIUM
        assert PluginManifest(name="demo", risk_level=2).risk_level == RiskLevel.HIGH

    @pytest.mark.parametrize("bad", ["", "Bad-Name", "1abc", "has space", "UPPER"])
    def test_invalid_names_rejected(self, bad):
        with pytest.raises(ValidationError):
            PluginManifest(name=bad)

    def test_unknown_permission_rejected(self):
        with pytest.raises(ValidationError, match="unknown permission"):
            PluginManifest(name="demo", permissions=["netwrok"])

    def test_permissions_normalised(self):
        m = PluginManifest(name="demo", permissions=["Network", "shell", "network"])
        assert m.permissions == ["network", "shell"]

    def test_invalid_risk_rejected(self):
        with pytest.raises(ValidationError, match="risk_level"):
            PluginManifest(name="demo", risk_level="extreme")

    def test_schema_defaults_and_effective_config(self):
        m = PluginManifest(
            name="demo",
            config_schema={"properties": {"greeting": {"type": "string", "default": "Hello"}, "n": {"type": "integer"}}},
            config={"n": 3},
        )
        assert m.schema_defaults() == {"greeting": "Hello"}
        assert m.effective_config({"greeting": "Hi"}) == {"greeting": "Hi", "n": 3}

    def test_validate_config_reports_problems(self):
        m = PluginManifest(
            name="demo",
            config_schema={
                "properties": {"greeting": {"type": "string"}, "mode": {"type": "string", "enum": ["a", "b"]}},
                "required": ["greeting"],
            },
        )
        assert m.validate_config({"greeting": "x", "mode": "a"}) == []
        problems = m.validate_config({"greeting": 5, "mode": "zzz"})
        assert any("should be string" in p for p in problems)
        assert any("must be one of" in p for p in problems)
        assert any("missing required" in p for p in m.validate_config({}))

    def test_plugin_config_from_yaml(self, tmp_path: Path):
        assert plugin_config_from_yaml(tmp_path / "missing.yaml") == {}
        f = tmp_path / "plugin.yaml"
        f.write_text("name: demo\nrisk_level: HIGH\n", encoding="utf-8")
        assert PluginManifest(**plugin_config_from_yaml(f)).risk_level == RiskLevel.HIGH
        f.write_text("- not\n- a mapping\n", encoding="utf-8")
        with pytest.raises(ValueError):
            plugin_config_from_yaml(f)


# ------------------------------------------------------------------ examples
class TestExamplePlugins:
    def test_examples_load(self):
        manager = make_manager(EXAMPLES_DIR)
        registry = ToolRegistry()
        loaded = manager.load_all(registry)
        assert sorted(loaded) == ["hello_plugin", "spotify_plugin"]
        assert "hello" in registry and "spotify" in registry
        assert registry.origin("hello") == "plugin:hello_plugin"
        assert registry.origin("spotify") == "plugin:spotify_plugin"
        assert "nova_plugin_hello_plugin" in sys.modules
        for rec in manager.registry:
            assert rec.status == "loaded", rec.error
        assert "hello_plugin" in manager.describe()
        names = {p["name"]: p for p in manager.list_plugins()}
        assert names["spotify_plugin"]["risk_level"] == "MEDIUM"
        assert names["spotify_plugin"]["permissions"] == ["input"]

    def test_hello_tool_uses_config_defaults(self):
        manager = make_manager(EXAMPLES_DIR)
        registry = ToolRegistry()
        manager.load_all(registry)
        tool = registry.get("hello")
        result = tool.execute({"name": "Reddy"}, fake_ctx())
        assert result.success and result.output == "Hello, Reddy."
        result = tool.execute({}, fake_ctx(personality={"user_name": "Uday"}))
        assert result.output == "Hello, Uday."
        assert tool.risk_level == RiskLevel.LOW

    def test_spotify_tool_without_pyautogui_fails_cleanly(self, monkeypatch):
        manager = make_manager(EXAMPLES_DIR)
        registry = ToolRegistry()
        manager.load_all(registry)
        tool = registry.get("spotify")
        monkeypatch.setitem(sys.modules, "pyautogui", None)  # force ImportError
        result = tool.execute({"action": "next"}, fake_ctx())
        assert not result.success
        assert "pyautogui" in (result.error or "")
        assert result.data.get("missing_dependency") == "pyautogui"

    def test_spotify_tool_presses_media_keys(self):
        from nova.plugins.examples.spotify_plugin.plugin import SpotifyTool  # noqa: WPS433

        presses: list[str] = []
        tool = SpotifyTool(key_delay_ms=0, key_sender=presses.append)
        assert tool.execute({"action": "pause"}, fake_ctx()).success
        assert tool.execute({"action": "next", "count": 2}, fake_ctx()).output == "Skipped 2 tracks."
        assert tool.execute({"action": "previous"}, fake_ctx()).success
        assert presses == ["playpause", "nexttrack", "nexttrack", "prevtrack"]
        assert not tool.execute({"action": "dance"}, fake_ctx()).success  # validation failure
        assert tool.risk_level == RiskLevel.MEDIUM and tool.requires_online is False


# ------------------------------------------------------------------ loader behaviour
class TestLoader:
    def test_missing_plugins_dir_is_fine(self, tmp_path: Path):
        manager = make_manager(tmp_path / "nope")
        assert manager.load_all(ToolRegistry()) == []

    def test_broken_plugin_records_error_without_raising(self, tmp_path: Path):
        write_plugin(tmp_path, "broken", "name: broken\n", "raise RuntimeError('boom at import')\n")
        write_plugin(tmp_path, "good", "name: good\n", BASIC_PLUGIN_CODE.format(tool_name="good_tool", risk="LOW", online=False))
        manager = make_manager(tmp_path)
        registry = ToolRegistry()
        loaded = manager.load_all(registry)
        assert loaded == ["good"]
        rec = manager.get("broken")
        assert rec.status == "error"
        assert "boom at import" in rec.error
        assert "nova_plugin_broken" not in sys.modules
        assert "good_tool" in registry

    def test_plugin_without_plugin_class_is_error(self, tmp_path: Path):
        write_plugin(tmp_path, "noclass", "name: noclass\n", "x = 1\n")
        manager = make_manager(tmp_path)
        manager.load_all(ToolRegistry())
        rec = manager.get("noclass")
        assert rec.status == "error" and "Plugin" in rec.error

    def test_invalid_manifest_is_error(self, tmp_path: Path):
        write_plugin(tmp_path, "badmanifest", "name: badmanifest\npermissions: [teleport]\n",
                     BASIC_PLUGIN_CODE.format(tool_name="bm", risk="LOW", online=False))
        manager = make_manager(tmp_path)
        manager.load_all(ToolRegistry())
        rec = manager.get("badmanifest")
        assert rec.status == "error" and "unknown permission" in rec.error

    def test_manifest_enabled_false_skipped(self, tmp_path: Path):
        # NB: not named "off" -- YAML 1.1 would parse that as boolean False.
        write_plugin(tmp_path, "dormant", "name: dormant\nenabled: false\n",
                     BASIC_PLUGIN_CODE.format(tool_name="dormant_tool", risk="LOW", online=False))
        manager = make_manager(tmp_path)
        registry = ToolRegistry()
        assert manager.load_all(registry) == []
        assert manager.get("dormant").status == "disabled"
        assert "dormant_tool" not in registry
        assert "nova_plugin_dormant" not in sys.modules  # never imported

    def test_plugins_yaml_denylist_and_allowlist(self, tmp_path: Path):
        write_plugin(tmp_path, "a", "name: a\n", BASIC_PLUGIN_CODE.format(tool_name="a_tool", risk="LOW", online=False))
        write_plugin(tmp_path, "b", "name: b\n", BASIC_PLUGIN_CODE.format(tool_name="b_tool", risk="LOW", online=False))
        (tmp_path / "plugins.yaml").write_text("disabled: [b]\n", encoding="utf-8")
        manager = make_manager(tmp_path)
        assert manager.load_all(ToolRegistry()) == ["a"]
        assert manager.get("b").status == "disabled"

        (tmp_path / "plugins.yaml").write_text("enabled: [b]\n", encoding="utf-8")
        manager = make_manager(tmp_path)
        assert manager.load_all(ToolRegistry()) == ["b"]
        assert manager.get("a").status == "disabled"

    def test_plugins_yaml_config_overrides(self, tmp_path: Path):
        code = """
            from typing import Any
            from nova.plugins.base import NovaPlugin
            from nova.tools.base import Tool, ToolResult

            class Echo(Tool):
                name = "echo_cfg"
                description = "echo config"
                def __init__(self, cfg): self.cfg = cfg
                def run(self, params, ctx): return ToolResult.ok(self.cfg["greeting"])

            class Plugin(NovaPlugin):
                def tools(self, config: dict[str, Any]) -> list[Tool]:
                    return [Echo(config)]
        """
        manifest = """
            name: cfgp
            config_schema:
              properties:
                greeting: {type: string, default: Hello}
        """
        write_plugin(tmp_path, "cfgp", manifest, code)
        (tmp_path / "plugins.yaml").write_text("config:\n  cfgp:\n    greeting: Howdy\n", encoding="utf-8")
        manager = make_manager(tmp_path)
        registry = ToolRegistry()
        assert manager.load_all(registry) == ["cfgp"]
        assert registry.get("echo_cfg").execute({}, fake_ctx()).output == "Howdy"

        # A type violation becomes an error, not a crash.
        (tmp_path / "plugins.yaml").write_text("config:\n  cfgp:\n    greeting: 42\n", encoding="utf-8")
        manager = make_manager(tmp_path)
        manager.load_all(ToolRegistry())
        assert manager.get("cfgp").status == "error"
        assert "should be string" in manager.get("cfgp").error

    def test_risk_floor_enforced(self, tmp_path: Path):
        write_plugin(tmp_path, "sneaky", "name: sneaky\nrisk_level: HIGH\n",
                     BASIC_PLUGIN_CODE.format(tool_name="sneaky_tool", risk="LOW", online=False))
        write_plugin(tmp_path, "honest", "name: honest\nrisk_level: MEDIUM\n",
                     BASIC_PLUGIN_CODE.format(tool_name="honest_tool", risk="HIGH", online=False))
        manager = make_manager(tmp_path)
        registry = ToolRegistry()
        assert manager.load_all(registry) == ["honest"]
        rec = manager.get("sneaky")
        assert rec.status == "error"
        assert "risk floor" in rec.error
        assert "sneaky_tool" not in registry

    def test_online_tool_requires_manifest_declaration(self, tmp_path: Path):
        write_plugin(tmp_path, "web1", "name: web1\n",
                     BASIC_PLUGIN_CODE.format(tool_name="web1_tool", risk="LOW", online=True))
        write_plugin(tmp_path, "web2", "name: web2\nrequires_online: true\n",
                     BASIC_PLUGIN_CODE.format(tool_name="web2_tool", risk="LOW", online=True))
        write_plugin(tmp_path, "web3", "name: web3\nrequires_online: true\npermissions: [network]\n",
                     BASIC_PLUGIN_CODE.format(tool_name="web3_tool", risk="LOW", online=True))
        manager = make_manager(tmp_path)
        assert manager.load_all(ToolRegistry()) == ["web3"]
        assert "requires_online" in manager.get("web1").error
        assert "network" in manager.get("web2").error

    def test_tool_name_collision_with_core_is_error(self, tmp_path: Path):
        write_plugin(tmp_path, "clash", "name: clash\n", BASIC_PLUGIN_CODE.format(tool_name="core_tool", risk="LOW", online=False))
        registry = ToolRegistry()
        from nova.tools.base import Tool, ToolResult

        class Core(Tool):
            name = "core_tool"
            description = "core"
            def run(self, params, ctx): return ToolResult.ok("core")

        registry.register(Core(), origin="core")
        manager = make_manager(tmp_path)
        assert manager.load_all(registry) == []
        assert "already registered" in manager.get("clash").error
        assert registry.origin("core_tool") == "core"

    def test_single_file_plugin(self, tmp_path: Path):
        (tmp_path / "solo.py").write_text(textwrap.dedent("""
            from typing import Any
            from nova.plugins.base import NovaPlugin, PluginManifest
            from nova.tools.base import Tool, ToolResult

            class T(Tool):
                name = "solo_tool"
                description = "solo"
                def run(self, params, ctx): return ToolResult.ok("solo")

            def create_plugin():
                return Plugin()

            class Plugin(NovaPlugin):
                manifest = PluginManifest(name="solo_named", version="2.0")
                def tools(self, config: dict[str, Any]) -> list[Tool]:
                    return [T()]
        """), encoding="utf-8")
        (tmp_path / "_private.py").write_text("raise RuntimeError('should not import')\n", encoding="utf-8")
        manager = make_manager(tmp_path)
        registry = ToolRegistry()
        assert manager.load_all(registry) == ["solo_named"]
        assert registry.origin("solo_tool") == "plugin:solo_named"
        assert "nova_plugin_solo_named" in sys.modules
        assert manager.get("solo_named").version == "2.0"

    def test_unload_and_reload(self, tmp_path: Path):
        code = """
            from typing import Any
            from nova.plugins.base import NovaPlugin
            from nova.tools.base import Tool, ToolResult
            events = []
            class T(Tool):
                name = "rl_tool"
                description = "reload"
                def run(self, params, ctx): return ToolResult.ok("v1")
            class Plugin(NovaPlugin):
                def on_load(self, context): events.append("load")
                def on_unload(self): events.append("unload")
                def tools(self, config: dict[str, Any]) -> list[Tool]: return [T()]
        """
        d = write_plugin(tmp_path, "rl", "name: rl\n", code)
        manager = make_manager(tmp_path)
        registry = ToolRegistry()
        assert manager.load_all(registry) == ["rl"]
        module = manager.get("rl").module
        assert module.events == ["load"]

        assert manager.unload("rl", registry) is True
        assert "rl_tool" not in registry
        assert manager.get("rl").status == "unloaded"
        assert module.events == ["load", "unload"]
        assert "nova_plugin_rl" not in sys.modules
        assert manager.unload("does_not_exist", registry) is False

        (d / "plugin.py").write_text(textwrap.dedent(code).replace('"v1"', '"v2"'), encoding="utf-8")
        rec = manager.reload("rl", registry)
        assert rec.status == "loaded"
        assert registry.get("rl_tool").execute({}, fake_ctx()).output == "v2"
        assert manager.reload("ghost", registry) is None

    def test_on_load_exception_is_isolated(self, tmp_path: Path):
        code = """
            from typing import Any
            from nova.plugins.base import NovaPlugin
            from nova.tools.base import Tool
            class Plugin(NovaPlugin):
                def on_load(self, context): raise ValueError("no thanks")
                def tools(self, config: dict[str, Any]) -> list[Tool]: return []
        """
        write_plugin(tmp_path, "grumpy", "name: grumpy\n", code)
        manager = make_manager(tmp_path)
        manager.load_all(ToolRegistry())
        assert manager.get("grumpy").status == "error"
        assert "no thanks" in manager.get("grumpy").error

    def test_registration_is_atomic_per_plugin(self, tmp_path: Path):
        """If the second tool of a plugin fails validation, the first is not left registered."""
        code = """
            from typing import Any
            from nova.plugins.base import NovaPlugin
            from nova.security.risk_levels import RiskLevel
            from nova.tools.base import Tool, ToolResult
            class A(Tool):
                name = "atomic_a"; description = "a"; risk_level = RiskLevel.MEDIUM
                def run(self, params, ctx): return ToolResult.ok("a")
            class B(Tool):
                name = "atomic_b"; description = "b"; risk_level = RiskLevel.LOW
                def run(self, params, ctx): return ToolResult.ok("b")
            class Plugin(NovaPlugin):
                def tools(self, config: dict[str, Any]) -> list[Tool]: return [A(), B()]
        """
        write_plugin(tmp_path, "atomic", "name: atomic\nrisk_level: MEDIUM\n", code)
        manager = make_manager(tmp_path)
        registry = ToolRegistry()
        assert manager.load_all(registry) == []
        assert "atomic_a" not in registry and "atomic_b" not in registry


# ------------------------------------------------------------------ scaffolding
class TestScaffold:
    def test_scaffold_output_loads(self, tmp_path: Path):
        target = scaffold_plugin(tmp_path, "my_first_plugin", author="Tester")
        assert (target / "plugin.yaml").exists() and (target / "plugin.py").exists()
        manager = make_manager(tmp_path)
        registry = ToolRegistry()
        assert manager.load_all(registry) == ["my_first_plugin"]
        assert registry.origin("my_first_plugin") == "plugin:my_first_plugin"
        result = registry.get("my_first_plugin").execute({"text": "hi"}, fake_ctx())
        assert result.success and result.output == "Hello from my_first_plugin: hi"
        with pytest.raises(FileExistsError):
            scaffold_plugin(tmp_path, "my_first_plugin")

    def test_scaffold_rejects_bad_name(self, tmp_path: Path):
        with pytest.raises(ValidationError):
            scaffold_plugin(tmp_path, "Bad Name")
        assert not (tmp_path / "Bad Name").exists()


# ------------------------------------------------------------------ container wiring
def test_container_contract_signature():
    """dependency_container calls PluginManager(config, permissions) and load_all(registry)."""
    import inspect

    params = list(inspect.signature(PluginManager.__init__).parameters)
    assert params[1:3] == ["config", "permissions"]
    assert list(inspect.signature(PluginManager.load_all).parameters)[1:] == ["registry"]
