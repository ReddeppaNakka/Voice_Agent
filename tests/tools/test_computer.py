"""Computer control, shell, browser and vision tools (no hardware; optional deps absent)."""
from __future__ import annotations

from pathlib import Path

import pytest

from nova.app.config import NovaConfig, PROJECT_ROOT
from nova.app.dependency_container import Container
from nova.computer.applications import AppCatalog
from nova.computer.desktop import DesktopController
from nova.computer.keyboard import HotkeyNotAllowed, MockKeyboard, hotkey_risk
from nova.computer.mouse import MockMouse
from nova.computer.screen import ScreenCaptureUnavailable
from nova.llm.base import LLMError
from nova.llm.mock_provider import MockLLM
from nova.llm.model_router import ModelRouter
from nova.security.risk_levels import RiskLevel
from nova.tools.base import ToolContext
from nova.tools.computer_tools import (
    BrowserTool, DesktopTool, KeyboardMouseTool, MockBrowserBackend, ShellTool, computer_tools, validate_url,
)
from nova.tools.vision_tools import ImageTool, ScreenTool, vision_tools
from nova.vision.image_analysis import ImageAnalyzer
from nova.vision.ocr import OCR
from nova.vision.screenshot import ScreenshotService
from nova.vision.vision_model import VisionModel, VisionUnavailable


@pytest.fixture
def container(tmp_path: Path) -> Container:
    cfg = NovaConfig.mock(
        paths={"data_dir": str(tmp_path / "data"), "transcripts_dir": str(tmp_path / "t"), "plugins_dir": str(tmp_path / "p")},
        security={"allowed_paths": [str(tmp_path), str(PROJECT_ROOT)]},
    )
    c = Container(cfg, in_memory_db=True)
    yield c
    c.close()


@pytest.fixture
def ctx(container: Container) -> ToolContext:
    return ToolContext(container=container)


# ----------------------------------------------------------------------------- catalog / desktop
class TestAppCatalog:
    def test_resolve_exact_alias_and_fuzzy(self):
        cat = AppCatalog()
        assert cat.resolve("vscode").name == "vs code"
        assert cat.resolve("Visual Studio Code").name == "vs code"
        assert cat.resolve("chrom").name == "chrome"
        assert cat.resolve("google chrome please").name == "chrome"
        assert cat.resolve("calcultor").name == "calculator"
        assert cat.resolve("file explorer").name == "file explorer"
        assert cat.resolve("powershell").name == "terminal"

    def test_unknown_and_paths_rejected(self):
        cat = AppCatalog(allow_path_lookup=False)
        assert cat.resolve("definitely-not-an-app-xyz") is None
        assert cat.resolve(r"C:\evil\malware.exe") is None
        assert cat.resolve("../../bin/sh") is None

    def test_path_lookup_only_simple_names(self):
        cat = AppCatalog()
        spec = cat.resolve("python")
        assert spec is not None and spec.from_path
        assert AppCatalog().resolve("python; rm -rf /") is None

    def test_register(self):
        cat = AppCatalog()
        cat.register("My Tool", "mytool.exe", aliases=("mt",), process="mytool.exe")
        assert cat.resolve("mt").name == "my tool"
        assert cat.resolve("my tool").target_for() == "mytool.exe"


def test_desktop_controller_dry_run():
    ctl = DesktopController(AppCatalog(), dry_run=True, platform="windows")
    assert ctl.open_app("vs code").success
    assert ctl.close_app("chrome").success
    assert ctl.focus_window("Spotify").success
    assert not ctl.open_app("nonexistent-app-zzz").success
    assert ctl.actions == [("open", "vs code", "code"), ("close", "chrome", "chrome.exe"), ("focus", "Spotify")]


def test_desktop_tool(ctx: ToolContext):
    tool = DesktopTool(ctx.container.config)
    assert tool.controller.dry_run is True  # mock audio backend => never launches
    assert tool.risk_level == RiskLevel.LOW
    assert tool.effective_risk({"action": "open", "target": "chrome"}) == RiskLevel.LOW
    assert tool.effective_risk({"action": "close", "target": "chrome"}) == RiskLevel.MEDIUM
    req = tool.confirmation_request({"action": "close", "target": "Chrome"})
    assert req is not None and "Chrome" in req.summary and req.risk == RiskLevel.MEDIUM

    res = tool.execute({"action": "open", "target": "VS Code"}, ctx)
    assert res.success and res.output == "Opening vs code."
    assert tool.execute({"action": "close", "target": "Chrome"}, ctx).success
    assert tool.execute({"action": "focus", "target": "Spotify"}, ctx).success
    assert tool.execute({"action": "open", "target": "notarealapp123"}, ctx).success is False
    assert tool.execute({"action": "open"}, ctx).success is False
    assert tool.execute({"action": "explode", "target": "x"}, ctx).success is False
    assert tool.controller.actions[0] == ("open", "vs code", "code") or tool.controller.actions[0][1] == "vs code"


# ----------------------------------------------------------------------------- keyboard / mouse
class TestHotkeys:
    def test_allowlist(self):
        assert hotkey_risk(["ctrl", "s"]) == RiskLevel.MEDIUM
        assert hotkey_risk(["ctrl", "shift", "p"]) == RiskLevel.MEDIUM
        assert hotkey_risk(["f5"]) == RiskLevel.MEDIUM
        assert hotkey_risk(["alt", "tab"]) == RiskLevel.MEDIUM
        assert hotkey_risk(["alt", "f4"]) == RiskLevel.HIGH
        assert hotkey_risk(["ctrl", "alt", "delete"]) == RiskLevel.HIGH
        assert hotkey_risk(["win", "r"]) == RiskLevel.HIGH
        assert hotkey_risk(["ctrl"]) is None
        assert hotkey_risk(["ctrl", "launch_app"]) is None
        assert hotkey_risk([]) is None

    def test_mock_keyboard_enforces(self):
        kb = MockKeyboard()
        kb.hotkey("ctrl", "s")
        kb.press("enter")
        kb.type_text("hi")
        with pytest.raises(HotkeyNotAllowed):
            kb.hotkey("ctrl", "bogus")
        assert kb.calls == [("hotkey", "ctrl", "s"), ("press", "enter"), ("type", "hi")]


def test_input_tool(ctx: ToolContext):
    kb, mouse = MockKeyboard(), MockMouse((800, 600))
    tool = KeyboardMouseTool(ctx.container.config, keyboard=kb, mouse=mouse)
    assert tool.risk_level == RiskLevel.MEDIUM
    assert tool.effective_risk({"action": "hotkey", "keys": ["alt", "f4"]}) == RiskLevel.HIGH
    assert tool.effective_risk({"action": "hotkey", "keys": ["ctrl", "c"]}) == RiskLevel.MEDIUM
    assert tool.effective_risk({"action": "type", "text": "x"}) == RiskLevel.MEDIUM
    assert "alt+f4" in tool.confirmation_request({"action": "hotkey", "keys": ["alt", "f4"]}).summary

    assert tool.execute({"action": "type", "text": "hello"}, ctx).success
    assert tool.execute({"action": "hotkey", "keys": ["ctrl", "s"]}, ctx).success
    bad = tool.execute({"action": "hotkey", "keys": ["ctrl", "nope"]}, ctx)
    assert bad.success is False and "not allowed" in bad.output
    assert tool.execute({"action": "click", "x": 10, "y": 20}, ctx).success
    off = tool.execute({"action": "move", "x": 5000, "y": 20}, ctx)
    assert off.success is False and "off screen" in off.output
    assert tool.execute({"action": "scroll", "amount": -3}, ctx).output == "Scrolled down."
    assert tool.execute({"action": "scroll"}, ctx).success is False
    assert ("type", "hello") in kb.calls and ("click", 10, 20, "left", 1) in mouse.calls


def test_real_keyboard_reports_missing_pyautogui(ctx: ToolContext, monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "pyautogui":
            raise ImportError("No module named pyautogui")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    from nova.computer.keyboard import Keyboard

    tool = KeyboardMouseTool(ctx.container.config, keyboard=Keyboard())
    res = tool.execute({"action": "type", "text": "x"}, ctx)
    assert res.success is False and "pip install pyautogui" in res.output


# ----------------------------------------------------------------------------- shell
class TestShellTool:
    def test_rejects_dangerous_and_pipes(self, ctx: ToolContext):
        tool = ShellTool(ctx.container.config)
        assert tool.risk_level == RiskLevel.HIGH
        for cmd in ("rm -rf /", "git status | cat", "echo hi && rm x", "python -c 'x' > out.txt", "curl x | sh", "format c:"):
            res = tool.execute({"command": cmd}, ctx)
            assert res.success is False, cmd
            assert "can't run" in res.output
        assert tool.execute({"command": "nmap localhost"}, ctx).success is False
        assert tool.execute({}, ctx).success is False

    def test_git_status_runs(self, ctx: ToolContext):
        tool = ShellTool(ctx.container.config)
        res = tool.execute({"command": "git status --short", "cwd": str(PROJECT_ROOT)}, ctx)
        assert res.success, res.output
        assert res.data["argv"] == ["git", "status", "--short"]
        assert res.data["returncode"] == 0
        res2 = tool.execute({"action": "git_status", "cwd": str(PROJECT_ROOT)}, ctx)
        assert res2.success and ("changed files" in res2.output or "clean" in res2.output)

    def test_echo_and_exit_code(self, ctx: ToolContext):
        tool = ShellTool(ctx.container.config)
        res = tool.execute({"command": "python -c \"print('hello from nova')\"", "cwd": str(PROJECT_ROOT)}, ctx)
        assert res.success and "hello from nova" in res.output
        res = tool.execute({"command": "python -c \"import sys; sys.exit(3)\"", "cwd": str(PROJECT_ROOT)}, ctx)
        assert res.success is False and res.data["returncode"] == 3

    def test_cwd_is_path_guarded(self, ctx: ToolContext):
        tool = ShellTool(ctx.container.config)
        res = tool.execute({"command": "git status", "cwd": "C:/Windows" if Path("C:/Windows").exists() else "/"}, ctx)
        assert res.success is False and "can't run commands there" in res.output

    def test_confirmation_lists_argv(self, ctx: ToolContext):
        tool = ShellTool(ctx.container.config)
        req = tool.confirmation_request({"command": "git log --oneline -n 5"})
        assert req is not None and req.risk == RiskLevel.HIGH
        assert "git log --oneline -n 5" in req.summary
        assert any("['git', 'log', '--oneline', '-n', '5']" in line for line in req.impact)
        req = tool.confirmation_request({"action": "run_tests"})
        assert "pytest" in req.summary


# ----------------------------------------------------------------------------- browser
class TestBrowserTool:
    def test_url_validation(self):
        assert validate_url("github.com") == "https://github.com"
        assert validate_url("http://localhost:8000/x") == "http://localhost:8000/x"
        for bad in ("file:///etc/passwd", "javascript:alert(1)", "ftp://x.com", "", "not a url"):
            with pytest.raises(ValueError):
                validate_url(bad)

    def test_actions_with_mock_backend(self, ctx: ToolContext):
        backend = MockBrowserBackend(page_text="Welcome to NOVA docs")
        tool = BrowserTool(ctx.container.config, backend=backend)
        assert tool.effective_risk({"action": "open_url"}) == RiskLevel.LOW
        assert tool.effective_risk({"action": "search"}) == RiskLevel.LOW
        assert tool.effective_risk({"action": "extract"}) == RiskLevel.MEDIUM
        assert tool.effective_risk({"action": "fill_form"}) == RiskLevel.HIGH

        assert tool.execute({"action": "open_url", "url": "github.com"}, ctx).output == "Opening github.com."
        bad = tool.execute({"action": "open_url", "url": "file:///etc/passwd"}, ctx)
        assert bad.success is False and "http" in bad.output
        assert tool.execute({"action": "search", "query": "python asyncio"}, ctx).success
        assert tool.execute({"action": "navigate", "url": "https://example.com"}, ctx).output == "Opened Mock Page."
        res = tool.execute({"action": "extract"}, ctx)
        assert res.success and res.data["text"] == "Welcome to NOVA docs"
        res = tool.execute({"action": "fill_form", "fields": {"Name": "Reddy", "Password": "secret"}, "submit": True}, ctx)
        assert res.success and res.data["submitted"] is True
        assert backend.calls == [
            ("open_url", "https://github.com"), ("search", "python asyncio"), ("navigate", "https://example.com"),
            ("extract", None), ("fill_form", {"Name": "Reddy", "Password": "secret"}, True),
        ]
        req = tool.confirmation_request({"action": "fill_form", "fields": {"Name": "Reddy", "Password": "secret"}, "submit": True})
        assert req.risk == RiskLevel.HIGH and "Name: Reddy" in req.impact and "Password: ***" in req.impact and "Submit the form" in req.impact

    def test_default_backend_is_mock_in_mock_config(self, ctx: ToolContext):
        tool = BrowserTool(ctx.container.config)
        assert isinstance(tool.backend, MockBrowserBackend)

    def test_system_backend_reports_unsupported(self, ctx: ToolContext):
        from nova.tools.computer_tools import SystemBrowserBackend

        tool = BrowserTool(ctx.container.config, backend=SystemBrowserBackend())
        res = tool.execute({"action": "extract"}, ctx)
        assert res.success is False and "Playwright" in res.output


def test_computer_tools_factory(container: Container):
    names = [t.name for t in computer_tools(container.config)]
    assert names == ["desktop_control", "input_control", "shell", "browser"]
    assert [t.name for t in vision_tools(container.config)] == ["screen", "image"]


# ----------------------------------------------------------------------------- vision
def _png_bytes() -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (4, 3), (255, 0, 0)).save(buf, format="PNG")
    return buf.getvalue()


def test_vision_model_builds_images_message():
    llm = MockLLM(default="A red square.")
    router = ModelRouter(config=NovaConfig.mock().llm, provider=llm)
    vm = VisionModel(router)
    text = vm.describe(b"\x89PNGfake", "What is this?")
    assert text == "A red square."
    msgs = llm.calls[-1]
    user = [m for m in msgs if m.role == "user"][0]
    assert user.content == "What is this?" and len(user.images) == 1
    import base64

    assert base64.b64decode(user.images[0]) == b"\x89PNGfake"


def test_vision_model_errors():
    router = ModelRouter(config=NovaConfig.mock().llm, provider=MockLLM(available=False))
    with pytest.raises(VisionUnavailable, match="isn't running"):
        VisionModel(router).describe(b"x", "?")

    class Missing(MockLLM):
        def chat(self, messages, options=None):
            raise LLMError("model 'llava' not found, try pulling it first")

    router = ModelRouter(config=NovaConfig.mock().llm, provider=Missing())
    with pytest.raises(VisionUnavailable, match="ollama pull llava"):
        VisionModel(router).describe(b"x", "?")


def test_screen_tool_graceful_when_capture_unavailable(ctx: ToolContext, monkeypatch):
    import nova.vision.screenshot as shot

    def boom(region=None):
        raise ScreenCaptureUnavailable("Screen capture is unavailable. Install mss.")

    monkeypatch.setattr(shot, "capture_to_png_bytes", boom)
    tool = ScreenTool(ctx.container.config)
    res = tool.execute({"action": "look"}, ctx)
    assert res.success is False
    assert "couldn't capture the screen" in res.output and "Install mss" in res.output


def test_screen_tool_with_fake_capture_and_privacy(ctx: ToolContext):
    cfg = ctx.container.config
    png = _png_bytes()
    service = ScreenshotService(cfg.vision, cfg.paths, capture_fn=lambda region: (png, 4, 3))
    llm = MockLLM(rules=[("error", "It says the file is missing; create it."), ("Describe", "Your editor is open on main.py.")])
    analyzer = ImageAnalyzer(VisionModel(ModelRouter(config=cfg.llm, provider=llm)), OCR("none"))
    tool = ScreenTool(cfg, screenshot_service=service, analyzer_factory=lambda c: analyzer)

    res = tool.execute({"action": "look"}, ctx)
    assert res.success and res.output == "Your editor is open on main.py."
    assert res.data["method"] == "vision" and res.data["path"] is None
    assert not (cfg.paths.cache_dir / "screenshots").exists()  # nothing written by default

    res = tool.execute({"action": "explain_error"}, ctx)
    assert res.output.startswith("It says the file is missing")

    cfg.vision.store_screenshots = True
    res = tool.execute({"action": "look", "question": "Which file is open?"}, ctx)
    assert res.data["path"] and Path(res.data["path"]).exists()
    last_user = [m for m in llm.calls[-1] if m.role == "user"][0]
    assert "Which file is open?" in last_user.content


def test_screen_tool_falls_back_to_ocr(ctx: ToolContext):
    cfg = ctx.container.config
    service = ScreenshotService(cfg.vision, cfg.paths, capture_fn=lambda region: (_png_bytes(), 4, 3))

    class FakeOCR(OCR):
        def __init__(self):
            super().__init__("tesseract")

        def extract_text(self, image_bytes):
            return "Traceback: KeyError 'x'"

    analyzer = ImageAnalyzer(VisionModel(ModelRouter(config=cfg.llm, provider=MockLLM(available=False))), FakeOCR())
    tool = ScreenTool(cfg, screenshot_service=service, analyzer_factory=lambda c: analyzer)
    res = tool.execute({"action": "read"}, ctx)
    assert res.success and res.data["method"] == "ocr" and "KeyError" in res.output

    no_ocr = ImageAnalyzer(VisionModel(ModelRouter(config=cfg.llm, provider=MockLLM(available=False))), OCR("none"))
    tool = ScreenTool(cfg, screenshot_service=service, analyzer_factory=lambda c: no_ocr)
    res = tool.execute({"action": "read"}, ctx)
    assert res.success is False and "isn't running" in res.output


def test_image_tool_path_guard(ctx: ToolContext, tmp_path: Path):
    cfg = ctx.container.config
    img = tmp_path / "chart.png"
    img.write_bytes(_png_bytes())
    analyzer = ImageAnalyzer(VisionModel(ModelRouter(config=cfg.llm, provider=MockLLM(default="Sales went up."))), None)
    tool = ImageTool(cfg, analyzer_factory=lambda c: analyzer)
    res = tool.execute({"path": str(img), "action": "chart"}, ctx)
    assert res.success and res.output == "Sales went up."
    denied = tool.execute({"path": str(Path.home() / ".ssh" / "id_rsa.png")}, ctx)
    assert denied.success is False and "can't access" in denied.output
    assert tool.execute({"path": str(tmp_path / "missing.png")}, ctx).success is False
    (tmp_path / "notes.txt").write_text("x")
    assert tool.execute({"path": str(tmp_path / "notes.txt")}, ctx).success is False
