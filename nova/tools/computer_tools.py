"""Computer-control tools: desktop apps, keyboard/mouse, a guarded shell, and the browser."""
from __future__ import annotations

import os
import re
import subprocess
import webbrowser
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, ClassVar, Literal
from urllib.parse import quote_plus, urlsplit

from pydantic import BaseModel, Field

from nova.app.config import NovaConfig
from nova.computer.applications import AppCatalog
from nova.computer.desktop import DesktopController
from nova.computer.keyboard import AutomationUnavailable, HotkeyNotAllowed, Keyboard, MockKeyboard, hotkey_risk, normalise_keys
from nova.computer.mouse import MockMouse, Mouse
from nova.logging.logger import get_logger
from nova.security.confirmation import ConfirmationRequest
from nova.security.risk_levels import RiskLevel
from nova.security.sandbox import CommandGuard, SandboxViolation
from nova.tools.base import Tool, ToolContext, ToolResult

log = get_logger(__name__)


# =========================================================================== desktop
DesktopAction = Literal["open", "close", "focus", "list"]


class DesktopInput(BaseModel):
    action: DesktopAction = Field(..., description="open, close, focus (switch to) or list windows")
    target: str | None = Field(None, description="Application or window name, e.g. 'VS Code'")


class DesktopTool(Tool):
    name = "desktop_control"
    description = "Open, close or switch to applications and list open windows."
    input_model = DesktopInput
    risk_level = RiskLevel.LOW
    examples = ("Open VS Code", "Close Chrome", "Switch to Spotify", "What windows are open?")

    def __init__(self, config: NovaConfig, controller: DesktopController | None = None) -> None:
        self._config = config
        self._controller = controller or DesktopController(AppCatalog(), dry_run=config.audio.backend == "mock")

    @property
    def controller(self) -> DesktopController:
        return self._controller

    def effective_risk(self, params: dict[str, Any]) -> RiskLevel:
        return RiskLevel.MEDIUM if params.get("action") == "close" else RiskLevel.LOW

    def confirmation_request(self, params: dict[str, Any]) -> ConfirmationRequest | None:
        if params.get("action") != "close":
            return None
        target = params.get("target") or "the application"
        return ConfirmationRequest(
            tool=self.name, risk=RiskLevel.MEDIUM, summary=f"This will close {target}. Unsaved work may be lost.",
            impact=[f"Close {target}"], params=params,
        )

    def run(self, params: DesktopInput | dict[str, Any], ctx: ToolContext) -> ToolResult:
        p = params if isinstance(params, DesktopInput) else DesktopInput(**params)
        if p.action == "list":
            res = self._controller.list_windows()
        elif not p.target or not p.target.strip():
            return ToolResult.fail(f"Which application should I {p.action}?")
        elif p.action == "open":
            res = self._controller.open_app(p.target)
        elif p.action == "close":
            res = self._controller.close_app(p.target)
        else:
            res = self._controller.focus_window(p.target)
        if not res.success:
            return ToolResult.fail(res.message, **res.data)
        return ToolResult.ok(res.message, action=p.action, **res.data)


# =========================================================================== keyboard / mouse
InputAction = Literal["type", "press", "hotkey", "click", "move", "scroll"]


class InputControlInput(BaseModel):
    action: InputAction
    text: str | None = Field(None, description="Text to type")
    key: str | None = Field(None, description="Single key to press, e.g. 'enter'")
    keys: list[str] = Field(default_factory=list, description="Hotkey combination, e.g. ['ctrl', 's']")
    x: int | None = None
    y: int | None = None
    button: Literal["left", "right", "middle"] = "left"
    amount: int = Field(0, description="Scroll amount: positive = up, negative = down")


class KeyboardMouseTool(Tool):
    name = "input_control"
    description = "Type text, press keys or hotkeys, click, move the mouse or scroll."
    input_model = InputControlInput
    risk_level = RiskLevel.MEDIUM
    examples = ("Type hello world", "Press enter", "Press control S", "Scroll down", "Click at 200, 300")

    def __init__(self, config: NovaConfig, keyboard: Keyboard | None = None, mouse: Mouse | None = None) -> None:
        self._config = config
        mock = config.audio.backend == "mock"
        self._keyboard = keyboard or (MockKeyboard() if mock else Keyboard())
        self._mouse = mouse or (MockMouse() if mock else Mouse())

    def effective_risk(self, params: dict[str, Any]) -> RiskLevel:
        if params.get("action") == "hotkey":
            risk = hotkey_risk(list(params.get("keys") or []))
            return risk if risk is not None else RiskLevel.HIGH
        return RiskLevel.MEDIUM

    def confirmation_request(self, params: dict[str, Any]) -> ConfirmationRequest | None:
        action = params.get("action")
        if action == "hotkey":
            combo = "+".join(normalise_keys(list(params.get("keys") or [])))
            return ConfirmationRequest(
                tool=self.name, risk=self.effective_risk(params), summary=f"This will press {combo}.",
                impact=[f"Send hotkey {combo} to the active window"], params=params,
            )
        if action == "type":
            text = str(params.get("text") or "")
            preview = text if len(text) <= 60 else text[:57] + "..."
            return ConfirmationRequest(
                tool=self.name, risk=RiskLevel.MEDIUM, summary=f"This will type '{preview}' into the active window.",
                impact=[f"Type {len(text)} characters"], params=params,
            )
        return None

    def run(self, params: InputControlInput | dict[str, Any], ctx: ToolContext) -> ToolResult:
        p = params if isinstance(params, InputControlInput) else InputControlInput(**params)
        try:
            if p.action == "type":
                if not p.text:
                    return ToolResult.fail("What should I type?")
                self._keyboard.type_text(p.text)
                return ToolResult.ok("Done, I typed that.", action="type", length=len(p.text))
            if p.action == "press":
                if not p.key:
                    return ToolResult.fail("Which key should I press?")
                self._keyboard.press(p.key)
                return ToolResult.ok(f"Pressed {p.key}.", action="press", key=p.key)
            if p.action == "hotkey":
                if not p.keys:
                    return ToolResult.fail("Which key combination should I press?")
                if hotkey_risk(p.keys) is None:
                    return ToolResult.fail(f"I won't press {'+'.join(p.keys)}; that combination isn't allowed.")
                self._keyboard.hotkey(*p.keys)
                return ToolResult.ok(f"Pressed {'+'.join(normalise_keys(p.keys))}.", action="hotkey", keys=list(p.keys))
            if p.action == "click":
                self._mouse.click(p.x, p.y, button=p.button)
                where = f" at {p.x}, {p.y}" if p.x is not None and p.y is not None else ""
                return ToolResult.ok(f"Clicked{where}.", action="click", x=p.x, y=p.y, button=p.button)
            if p.action == "move":
                if p.x is None or p.y is None:
                    return ToolResult.fail("Where should I move the mouse? I need x and y.")
                self._mouse.move(p.x, p.y)
                return ToolResult.ok(f"Moved the mouse to {p.x}, {p.y}.", action="move", x=p.x, y=p.y)
            if p.action == "scroll":
                if not p.amount:
                    return ToolResult.fail("How much should I scroll?")
                self._mouse.scroll(p.amount)
                return ToolResult.ok("Scrolled " + ("up." if p.amount > 0 else "down."), action="scroll", amount=p.amount)
        except HotkeyNotAllowed as e:
            return ToolResult.fail(str(e))
        except AutomationUnavailable as e:
            return ToolResult.fail(str(e))
        except ValueError as e:
            return ToolResult.fail(str(e))
        return ToolResult.fail(f"Unknown input action {p.action}.")


# =========================================================================== shell
ShellAction = Literal["run", "run_tests", "git_status"]
_PYTHON_CMD = "python"  # allowlisted name; resolved on PATH by subprocess (no shell)


class ShellInput(BaseModel):
    action: ShellAction = Field("run", description="run a command, run_tests (pytest) or git_status")
    command: str | None = Field(None, description="The command line to run (no pipes, redirects or chaining)")
    cwd: str | None = Field(None, description="Working directory (must be inside the allowed paths)")


def _command_for(p: ShellInput) -> str | None:
    if p.action == "run_tests":
        return f"{_PYTHON_CMD} -m pytest -q"
    if p.action == "git_status":
        return "git status --short"
    return (p.command or "").strip() or None


def _tail(text: str, max_lines: int = 25, max_chars: int = 2000) -> str:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    out = "\n".join(lines[-max_lines:])
    return out if len(out) <= max_chars else out[-max_chars:]


class ShellTool(Tool):
    name = "shell"
    description = "Run an allowlisted developer command (git, python, pytest, npm, ...) without a shell."
    input_model = ShellInput
    risk_level = RiskLevel.HIGH
    examples = ("Run the tests", "Show git status", "Run pip list")

    def __init__(self, config: NovaConfig) -> None:
        self._config = config
        self._guard = CommandGuard(config.security)

    def confirmation_request(self, params: dict[str, Any]) -> ConfirmationRequest | None:
        try:
            p = ShellInput(**params)
        except Exception:  # noqa: BLE001
            return None
        cmd = _command_for(p)
        if not cmd:
            return None
        check = self._guard.check(cmd)
        argv = check.argv or [cmd]
        cwd = p.cwd or os.getcwd()
        return ConfirmationRequest(
            tool=self.name, risk=RiskLevel.HIGH,
            summary=f"This will run the command: {' '.join(argv)}.",
            impact=[f"argv: {argv!r}", f"cwd: {cwd}", f"timeout: {self._config.security.max_shell_timeout:.0f}s"]
            + ([] if check.allowed else [f"blocked: {check.reason}"]),
            params=params,
        )

    def run(self, params: ShellInput | dict[str, Any], ctx: ToolContext) -> ToolResult:
        p = params if isinstance(params, ShellInput) else ShellInput(**params)
        cmd = _command_for(p)
        if not cmd:
            return ToolResult.fail("Which command should I run?")
        check = ctx.container.command_guard.check(cmd)
        if not check.allowed:
            return ToolResult.fail(f"I can't run that command. {check.reason}", command=cmd)
        try:
            cwd = ctx.container.path_guard.resolve(p.cwd or os.getcwd())
        except SandboxViolation as e:
            return ToolResult.fail(f"I can't run commands there: {e}")
        if not cwd.is_dir():
            return ToolResult.fail(f"The folder {cwd} doesn't exist.")
        timeout = float(ctx.container.config.security.max_shell_timeout)
        log.info("shell run argv=%s cwd=%s", check.argv, cwd)
        try:
            proc = subprocess.run(
                check.argv, shell=False, capture_output=True, text=True, timeout=timeout, cwd=str(cwd),
                encoding="utf-8", errors="replace",
            )
        except FileNotFoundError:
            return ToolResult.fail(f"{check.argv[0]} isn't installed or isn't on the PATH.", argv=check.argv)
        except subprocess.TimeoutExpired:
            return ToolResult.fail(f"The command took longer than {timeout:.0f} seconds and was stopped.", argv=check.argv)
        except OSError as e:
            return ToolResult.fail(f"The command failed to start: {e}", argv=check.argv)
        stdout, stderr = _tail(proc.stdout or ""), _tail(proc.stderr or "", max_lines=10, max_chars=800)
        data = {"argv": check.argv, "returncode": proc.returncode, "stdout": stdout, "stderr": stderr, "cwd": str(cwd)}
        if p.action == "run_tests":
            spoken = _describe_pytest(stdout + "\n" + stderr, proc.returncode)
        elif p.action == "git_status":
            spoken = _describe_git_status(stdout) if proc.returncode == 0 else f"Git status failed: {stderr or 'unknown error'}"
        elif proc.returncode == 0:
            spoken = f"Done. {stdout}" if stdout else "Done, the command finished with no output."
        else:
            spoken = f"The command exited with code {proc.returncode}. {stderr or stdout}".strip()
        return ToolResult(success=proc.returncode == 0, output=spoken, data=data,
                          error=None if proc.returncode == 0 else f"exit code {proc.returncode}")


def _describe_pytest(text: str, returncode: int) -> str:
    m = re.search(r"(\d+ passed[^\n]*)", text)
    summary = m.group(1).strip() if m else ""
    if returncode == 0:
        return f"All tests passed. {summary}".strip()
    fails = re.search(r"(\d+ failed[^\n]*)", text)
    return f"Some tests failed. {(fails.group(1) if fails else summary) or text[-300:]}".strip()


def _describe_git_status(stdout: str) -> str:
    lines = [ln for ln in stdout.splitlines() if ln.strip()]
    if not lines:
        return "The working tree is clean."
    modified = sum(1 for ln in lines if ln[:2].strip() in {"M", "MM", "AM"})
    untracked = sum(1 for ln in lines if ln.startswith("??"))
    parts = []
    if modified:
        parts.append(f"{modified} modified")
    if untracked:
        parts.append(f"{untracked} untracked")
    other = len(lines) - modified - untracked
    if other:
        parts.append(f"{other} other changes")
    return f"You have {len(lines)} changed files: {', '.join(parts)}."


# =========================================================================== browser
BrowserAction = Literal["open_url", "search", "navigate", "extract", "fill_form"]
_URL_RE = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}(?::\d+)?(?:/.*)?$", re.I)


class BrowserUnavailable(RuntimeError):
    pass


def validate_url(url: str) -> str:
    """Return a normalised http(s) URL or raise ``ValueError``."""
    raw = (url or "").strip()
    if not raw:
        raise ValueError("No URL given.")
    if "://" not in raw and _URL_RE.match(raw):
        raw = "https://" + raw
    parts = urlsplit(raw)
    if parts.scheme.lower() not in {"http", "https"}:
        raise ValueError(f"Only http and https links are allowed, not '{parts.scheme or raw}'.")
    if not parts.netloc or any(ch.isspace() for ch in raw):
        raise ValueError(f"'{url}' is not a valid web address.")
    return raw


def search_url(query: str) -> str:
    return f"https://duckduckgo.com/?q={quote_plus(query.strip())}"


class BrowserBackend(ABC):
    """What a browser integration must provide. No backend may bypass logins or CAPTCHAs."""

    name: ClassVar[str] = "base"

    @abstractmethod
    def open_url(self, url: str) -> None: ...

    def search(self, query: str) -> None:
        self.open_url(search_url(query))

    @abstractmethod
    def navigate(self, url: str) -> str:
        """Navigate in the automated browser and return the page title."""

    @abstractmethod
    def extract(self, selector: str | None = None, max_chars: int = 4000) -> str: ...

    @abstractmethod
    def fill_form(self, fields: dict[str, str], submit: bool = False) -> str: ...

    def close(self) -> None:
        return None


class SystemBrowserBackend(BrowserBackend):
    """Opens links in the user's default browser; automation is not available."""

    name = "system"

    def open_url(self, url: str) -> None:
        if not webbrowser.open(url, new=2):
            raise BrowserUnavailable("I couldn't open the default browser.")

    def navigate(self, url: str) -> str:
        raise BrowserUnavailable("Browser automation needs Playwright. Run: pip install playwright && playwright install chromium")

    def extract(self, selector: str | None = None, max_chars: int = 4000) -> str:
        raise BrowserUnavailable("Reading pages needs Playwright. Run: pip install playwright && playwright install chromium")

    def fill_form(self, fields: dict[str, str], submit: bool = False) -> str:
        raise BrowserUnavailable("Filling forms needs Playwright. Run: pip install playwright && playwright install chromium")


class PlaywrightBackend(BrowserBackend):
    """Headed, persistent Chromium profile under ``data/cache/browser`` (lazy import)."""

    name = "playwright"

    def __init__(self, profile_dir: Path, headless: bool = False) -> None:
        self.profile_dir = profile_dir
        self.headless = headless
        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None

    def _ensure(self) -> Any:
        if self._page is not None:
            return self._page
        try:
            from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
        except ImportError as e:
            raise BrowserUnavailable("Browser automation needs Playwright. Run: pip install playwright && playwright install chromium") from e
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._pw = sync_playwright().start()
            self._context = self._pw.chromium.launch_persistent_context(str(self.profile_dir), headless=self.headless)
            self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        except Exception as e:  # noqa: BLE001
            self.close()
            raise BrowserUnavailable(f"I couldn't start the browser: {e}") from e
        return self._page

    def open_url(self, url: str) -> None:
        self.navigate(url)

    def navigate(self, url: str) -> str:
        page = self._ensure()
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        return str(page.title() or url)

    def extract(self, selector: str | None = None, max_chars: int = 4000) -> str:
        page = self._ensure()
        text = page.inner_text(selector or "body", timeout=10000)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        return text if len(text) <= max_chars else text[:max_chars] + "..."

    def fill_form(self, fields: dict[str, str], submit: bool = False) -> str:
        page = self._ensure()
        filled: list[str] = []
        for label, value in fields.items():
            locator = page.get_by_label(label, exact=False)
            if locator.count() == 0:
                locator = page.locator(label)
            if locator.count() == 0:
                raise BrowserUnavailable(f"I couldn't find a field called '{label}' on this page.")
            locator.first.fill(value)
            filled.append(label)
        if submit:
            page.keyboard.press("Enter")
        return f"Filled {', '.join(filled)}" + (" and submitted." if submit else ".")

    def close(self) -> None:
        for obj in (self._context, self._pw):
            try:
                if obj is not None:
                    obj.close() if obj is self._context else obj.stop()
            except Exception:  # noqa: BLE001
                pass
        self._pw = self._context = self._page = None


class MockBrowserBackend(BrowserBackend):
    """Records calls; returns canned page content."""

    name = "mock"

    def __init__(self, page_text: str = "Mock page content", title: str = "Mock Page") -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.page_text = page_text
        self.title = title

    def open_url(self, url: str) -> None:
        self.calls.append(("open_url", url))

    def search(self, query: str) -> None:
        self.calls.append(("search", query))

    def navigate(self, url: str) -> str:
        self.calls.append(("navigate", url))
        return self.title

    def extract(self, selector: str | None = None, max_chars: int = 4000) -> str:
        self.calls.append(("extract", selector))
        return self.page_text[:max_chars]

    def fill_form(self, fields: dict[str, str], submit: bool = False) -> str:
        self.calls.append(("fill_form", dict(fields), submit))
        return f"Filled {', '.join(fields)}."


class BrowserInput(BaseModel):
    action: BrowserAction
    url: str | None = None
    query: str | None = None
    selector: str | None = Field(None, description="CSS selector to extract (default: whole page)")
    fields: dict[str, str] = Field(default_factory=dict, description="Form fields: label/selector -> value")
    submit: bool = False


_BROWSER_RISK = {
    "open_url": RiskLevel.LOW, "search": RiskLevel.LOW, "navigate": RiskLevel.MEDIUM,
    "extract": RiskLevel.MEDIUM, "fill_form": RiskLevel.HIGH,
}


class BrowserTool(Tool):
    name = "browser"
    description = "Open web pages, search the web, read page text or fill a form in the browser."
    input_model = BrowserInput
    risk_level = RiskLevel.MEDIUM
    examples = ("Open github.com", "Search for python asyncio tutorial", "Read this page", "Fill in the form")

    def __init__(self, config: NovaConfig, backend: BrowserBackend | None = None) -> None:
        self._config = config
        self._backend: BrowserBackend | None = backend
        if backend is None and config.audio.backend == "mock":
            self._backend = MockBrowserBackend()

    @property
    def backend(self) -> BrowserBackend:
        if self._backend is None:
            self._backend = PlaywrightBackend(self._config.paths.cache_dir / "browser")
        return self._backend

    def _fallback(self) -> SystemBrowserBackend:
        return SystemBrowserBackend()

    def effective_risk(self, params: dict[str, Any]) -> RiskLevel:
        return _BROWSER_RISK.get(str(params.get("action")), RiskLevel.MEDIUM)

    def confirmation_request(self, params: dict[str, Any]) -> ConfirmationRequest | None:
        action = params.get("action")
        if action == "fill_form":
            fields = params.get("fields") or {}
            impact = [f"{k}: {'***' if re.search(r'pass|secret|token|card|cvv', str(k), re.I) else v}" for k, v in fields.items()]
            if params.get("submit"):
                impact.append("Submit the form")
            return ConfirmationRequest(
                tool=self.name, risk=RiskLevel.HIGH, summary=f"This will fill {len(fields)} form fields in the browser.",
                impact=impact, params=params,
            )
        if action in {"navigate", "extract"}:
            return ConfirmationRequest(
                tool=self.name, risk=RiskLevel.MEDIUM,
                summary=f"This will {'open' if action == 'navigate' else 'read'} {params.get('url') or 'the current page'} in the automated browser.",
                params=params,
            )
        return None

    def run(self, params: BrowserInput | dict[str, Any], ctx: ToolContext) -> ToolResult:
        p = params if isinstance(params, BrowserInput) else BrowserInput(**params)
        try:
            if p.action == "open_url":
                url = validate_url(p.url or "")
                self._do(lambda b: b.open_url(url))
                return ToolResult.ok(f"Opening {urlsplit(url).netloc}.", url=url)
            if p.action == "search":
                if not p.query or not p.query.strip():
                    return ToolResult.fail("What should I search for?")
                self._do(lambda b: b.search(p.query.strip()))
                return ToolResult.ok(f"Searching the web for {p.query.strip()}.", query=p.query.strip(), url=search_url(p.query))
            if p.action == "navigate":
                url = validate_url(p.url or "")
                title = self.backend.navigate(url)
                return ToolResult.ok(f"Opened {title}.", url=url, title=title)
            if p.action == "extract":
                if p.url:
                    self.backend.navigate(validate_url(p.url))
                text = self.backend.extract(p.selector)
                if not text.strip():
                    return ToolResult.fail("The page doesn't have any readable text.")
                spoken = text if len(text) <= 400 else text[:400] + "..."
                return ToolResult.ok(spoken, text=text, selector=p.selector)
            if p.action == "fill_form":
                if not p.fields:
                    return ToolResult.fail("Which fields should I fill in?")
                if p.url:
                    self.backend.navigate(validate_url(p.url))
                message = self.backend.fill_form(p.fields, submit=p.submit)
                return ToolResult.ok(message, fields=list(p.fields), submitted=p.submit)
        except ValueError as e:
            return ToolResult.fail(str(e))
        except BrowserUnavailable as e:
            return ToolResult.fail(str(e))
        return ToolResult.fail(f"Unknown browser action {p.action}.")

    def _do(self, fn: Any) -> None:
        """Run a simple open/search: use the configured backend, fall back to the system browser."""
        try:
            fn(self.backend)
        except BrowserUnavailable:
            if isinstance(self._backend, (MockBrowserBackend, SystemBrowserBackend)):
                raise
            fn(self._fallback())


def computer_tools(config: NovaConfig) -> list[Tool]:
    return [DesktopTool(config), KeyboardMouseTool(config), ShellTool(config), BrowserTool(config)]


__all__ = [
    "BrowserBackend", "BrowserInput", "BrowserTool", "BrowserUnavailable", "DesktopInput", "DesktopTool",
    "InputControlInput", "KeyboardMouseTool", "MockBrowserBackend", "PlaywrightBackend", "ShellInput", "ShellTool",
    "SystemBrowserBackend", "computer_tools", "search_url", "validate_url",
]
