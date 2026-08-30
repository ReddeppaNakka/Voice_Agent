"""Catalog of launchable applications.

NOVA only ever launches things it knows about: either an entry from this catalog or a
*simple* executable name that resolves on ``PATH``. Arbitrary user-supplied paths are
never launched.
"""
from __future__ import annotations

import difflib
import re
import shutil
import sys
from dataclasses import dataclass, field

Platform = str  # "windows" | "darwin" | "linux"

_SIMPLE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def current_platform() -> Platform:
    """Normalised platform key used by the catalog."""
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "darwin"
    return "linux"


@dataclass(frozen=True)
class AppSpec:
    """How to launch (and close) one application on each platform.

    ``targets`` maps a platform key to what to launch: on Windows something ``start`` can
    open (an executable name, a ``ms-settings:`` URI, ...), on macOS an application name
    for ``open -a``, on Linux an executable name. ``processes`` maps a platform key to
    the process/executable name used to close the app.
    """

    name: str
    aliases: tuple[str, ...] = ()
    targets: dict[str, str] = field(default_factory=dict)
    processes: dict[str, str] = field(default_factory=dict)
    from_path: bool = False  # resolved via shutil.which rather than the catalog

    def target_for(self, platform: Platform | None = None) -> str | None:
        return self.targets.get(platform or current_platform())

    def process_for(self, platform: Platform | None = None) -> str | None:
        plat = platform or current_platform()
        proc = self.processes.get(plat)
        if proc:
            return proc
        target = self.targets.get(plat)
        if target and _SIMPLE_NAME.match(target):
            return target
        return None

    def all_names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


def _spec(
    name: str,
    aliases: tuple[str, ...] = (),
    windows: str | None = None,
    darwin: str | None = None,
    linux: str | None = None,
    win_process: str | None = None,
    mac_process: str | None = None,
    linux_process: str | None = None,
) -> AppSpec:
    targets = {k: v for k, v in (("windows", windows), ("darwin", darwin), ("linux", linux)) if v}
    processes = {
        k: v for k, v in (("windows", win_process), ("darwin", mac_process), ("linux", linux_process)) if v
    }
    return AppSpec(name=name, aliases=aliases, targets=targets, processes=processes)


DEFAULT_APPS: tuple[AppSpec, ...] = (
    _spec("vs code", ("vscode", "code", "visual studio code"), windows="code", darwin="Visual Studio Code", linux="code",
          win_process="Code.exe", mac_process="Code", linux_process="code"),
    _spec("cursor", (), windows="cursor", darwin="Cursor", linux="cursor", win_process="Cursor.exe"),
    _spec("chrome", ("google chrome",), windows="chrome", darwin="Google Chrome", linux="google-chrome",
          win_process="chrome.exe", mac_process="Google Chrome", linux_process="chrome"),
    _spec("edge", ("microsoft edge",), windows="msedge", darwin="Microsoft Edge", linux="microsoft-edge",
          win_process="msedge.exe", mac_process="Microsoft Edge"),
    _spec("firefox", ("mozilla firefox",), windows="firefox", darwin="Firefox", linux="firefox", win_process="firefox.exe"),
    _spec("notepad", (), windows="notepad", darwin="TextEdit", linux="gedit", win_process="notepad.exe"),
    _spec("file explorer", ("explorer", "files", "finder"), windows="explorer", darwin="Finder", linux="xdg-open",
          win_process="explorer.exe", mac_process="Finder", linux_process="nautilus"),
    _spec("terminal", ("powershell", "cmd", "command prompt", "shell", "console"), windows="wt", darwin="Terminal",
          linux="x-terminal-emulator", win_process="WindowsTerminal.exe", mac_process="Terminal"),
    _spec("calculator", ("calc",), windows="calc", darwin="Calculator", linux="gnome-calculator",
          win_process="CalculatorApp.exe", mac_process="Calculator"),
    _spec("spotify", (), windows="spotify", darwin="Spotify", linux="spotify", win_process="Spotify.exe"),
    _spec("word", ("microsoft word", "ms word", "winword"), windows="winword", darwin="Microsoft Word",
          linux="libreoffice", win_process="WINWORD.EXE", mac_process="Microsoft Word", linux_process="soffice"),
    _spec("excel", ("microsoft excel", "ms excel"), windows="excel", darwin="Microsoft Excel", linux="libreoffice",
          win_process="EXCEL.EXE", mac_process="Microsoft Excel", linux_process="soffice"),
    _spec("powerpoint", ("microsoft powerpoint", "ppt"), windows="powerpnt", darwin="Microsoft PowerPoint",
          linux="libreoffice", win_process="POWERPNT.EXE", mac_process="Microsoft PowerPoint", linux_process="soffice"),
    _spec("settings", ("windows settings", "system settings", "preferences"), windows="ms-settings:",
          darwin="System Settings", linux="gnome-control-center", win_process="SystemSettings.exe"),
    _spec("task manager", ("taskmgr", "activity monitor"), windows="taskmgr", darwin="Activity Monitor",
          linux="gnome-system-monitor", win_process="Taskmgr.exe", mac_process="Activity Monitor"),
    _spec("paint", ("mspaint",), windows="mspaint", linux="gimp", win_process="mspaint.exe"),
    _spec("outlook", ("mail", "email"), windows="outlook", darwin="Mail", linux="thunderbird", win_process="OUTLOOK.EXE"),
    _spec("teams", ("microsoft teams",), windows="ms-teams", darwin="Microsoft Teams", linux="teams", win_process="ms-teams.exe"),
    _spec("slack", (), windows="slack", darwin="Slack", linux="slack", win_process="slack.exe"),
    _spec("discord", (), windows="discord", darwin="Discord", linux="discord", win_process="Discord.exe"),
    _spec("vlc", ("vlc media player",), windows="vlc", darwin="VLC", linux="vlc", win_process="vlc.exe"),
    _spec("snipping tool", ("snip", "screenshot tool"), windows="ms-screenclip:", darwin="Screenshot", linux="gnome-screenshot",
          win_process="SnippingTool.exe"),
    _spec("control panel", (), windows="control", win_process="control.exe"),
)


class AppCatalog:
    """Friendly-name -> launch spec mapping with fuzzy resolution."""

    def __init__(self, specs: tuple[AppSpec, ...] | list[AppSpec] | None = None, allow_path_lookup: bool = True) -> None:
        self._specs: dict[str, AppSpec] = {}
        self._aliases: dict[str, str] = {}
        self._allow_path_lookup = allow_path_lookup
        for spec in (DEFAULT_APPS if specs is None else specs):
            self.add(spec)

    # ------------------------------------------------------------------ mutation
    def add(self, spec: AppSpec) -> None:
        self._specs[spec.name] = spec
        for alias in spec.all_names():
            self._aliases[_norm(alias)] = spec.name

    def register(
        self,
        name: str,
        command: str,
        aliases: tuple[str, ...] | list[str] = (),
        process: str | None = None,
        platform: Platform | None = None,
    ) -> AppSpec:
        """Add a user-defined application (e.g. from ``config.yaml``).

        ``command`` is what to launch on ``platform`` (default: the current one).
        """
        plat = platform or current_platform()
        spec = AppSpec(
            name=_norm(name), aliases=tuple(_norm(a) for a in aliases),
            targets={plat: command}, processes={plat: process} if process else {},
        )
        self.add(spec)
        return spec

    # ------------------------------------------------------------------ lookup
    def names(self) -> list[str]:
        return sorted(self._specs)

    def get(self, name: str) -> AppSpec | None:
        key = self._aliases.get(_norm(name))
        return self._specs.get(key) if key else None

    def resolve(self, name: str, cutoff: float = 0.72) -> AppSpec | None:
        """Find the best matching spec for ``name``.

        Order: exact alias -> alias contained in / containing the query -> difflib fuzzy
        match -> a simple executable name found on ``PATH``.
        """
        query = _norm(name)
        if not query:
            return None
        exact = self.get(query)
        if exact:
            return exact
        # substring containment ("open google chrome please" -> chrome)
        best: tuple[int, str] | None = None
        for alias, spec_name in self._aliases.items():
            if len(alias) >= 3 and (alias in query or query in alias):
                score = len(alias)
                if best is None or score > best[0]:
                    best = (score, spec_name)
        if best:
            return self._specs[best[1]]
        matches = difflib.get_close_matches(query, list(self._aliases), n=1, cutoff=cutoff)
        if matches:
            return self._specs[self._aliases[matches[0]]]
        if self._allow_path_lookup and _SIMPLE_NAME.match(query):
            found = shutil.which(query)
            if found:
                plat = current_platform()
                return AppSpec(name=query, targets={plat: found}, processes={plat: query}, from_path=True)
        return None


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


__all__ = ["AppCatalog", "AppSpec", "DEFAULT_APPS", "current_platform"]
