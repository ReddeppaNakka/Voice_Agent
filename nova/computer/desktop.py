"""Desktop control: open/close applications, list and focus windows, open paths.

Everything is routed through :class:`AppCatalog` so only known applications are launched.
``dry_run=True`` records what *would* happen in ``actions`` instead of touching the OS.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nova.computer.applications import AppCatalog, AppSpec, current_platform
from nova.logging.logger import get_logger

log = get_logger(__name__)


@dataclass
class ActionResult:
    success: bool
    message: str
    data: dict[str, Any] = field(default_factory=dict)


class DesktopController:
    def __init__(self, catalog: AppCatalog | None = None, dry_run: bool = False, platform: str | None = None) -> None:
        self.catalog = catalog or AppCatalog()
        self.dry_run = dry_run
        self.platform = platform or current_platform()
        self.actions: list[tuple[str, ...]] = []

    # ------------------------------------------------------------------ apps
    def open_app(self, name: str) -> ActionResult:
        spec = self.catalog.resolve(name)
        if spec is None:
            return ActionResult(False, f"I couldn't find an app called {name.strip()}.")
        target = spec.target_for(self.platform)
        if not target:
            return ActionResult(False, f"I don't know how to open {spec.name} on this system.")
        if self.dry_run:
            self.actions.append(("open", spec.name, target))
            return ActionResult(True, f"Opening {spec.name}.", {"app": spec.name, "target": target, "dry_run": True})
        try:
            self._launch(spec, target)
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("open_app %s failed: %s", spec.name, e)
            return ActionResult(False, f"I couldn't open {spec.name}. It may not be installed.", {"error": str(e)})
        return ActionResult(True, f"Opening {spec.name}.", {"app": spec.name, "target": target})

    def _launch(self, spec: AppSpec, target: str) -> None:
        if self.platform == "windows":
            if spec.from_path:
                subprocess.Popen([target], creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
            else:
                # ``start "" <target>`` resolves App Paths aliases (code, chrome, ms-settings:, ...).
                subprocess.Popen(["cmd", "/c", "start", "", target], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        elif self.platform == "darwin":
            if spec.from_path:
                subprocess.Popen([target])
            else:
                subprocess.Popen(["open", "-a", target])
        else:
            subprocess.Popen([target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def close_app(self, name: str) -> ActionResult:
        spec = self.catalog.resolve(name)
        if spec is None:
            return ActionResult(False, f"I couldn't find an app called {name.strip()}.")
        process = spec.process_for(self.platform)
        if not process:
            return ActionResult(False, f"I don't know the process name for {spec.name}, so I can't close it.")
        if self.platform == "windows":
            argv = ["taskkill", "/IM", process, "/F"]
        else:
            argv = ["pkill", "-f", process]
        if self.dry_run:
            self.actions.append(("close", spec.name, process))
            return ActionResult(True, f"Closing {spec.name}.", {"app": spec.name, "argv": argv, "dry_run": True})
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=15, check=False)
        except (OSError, subprocess.SubprocessError) as e:
            return ActionResult(False, f"I couldn't close {spec.name}.", {"error": str(e)})
        if proc.returncode != 0:
            return ActionResult(False, f"{spec.name} doesn't seem to be running.", {"stderr": proc.stderr[-300:]})
        return ActionResult(True, f"Closed {spec.name}.", {"app": spec.name})

    # ------------------------------------------------------------------ windows
    def _pygetwindow(self) -> Any | None:
        try:
            import pygetwindow  # type: ignore[import-not-found]
        except ImportError:
            return None
        return pygetwindow

    def list_windows(self) -> ActionResult:
        if self.dry_run:
            self.actions.append(("list_windows",))
            return ActionResult(True, "No windows in dry-run mode.", {"windows": []})
        gw = self._pygetwindow()
        if gw is None:
            return ActionResult(False, "Window management needs the pygetwindow package. Run: pip install pygetwindow")
        try:
            titles = [t for t in gw.getAllTitles() if t and t.strip()]
        except Exception as e:  # noqa: BLE001
            return ActionResult(False, "I couldn't list the open windows.", {"error": str(e)})
        titles = sorted(set(titles))
        spoken = ", ".join(titles[:6]) + (" and more" if len(titles) > 6 else "")
        return ActionResult(True, f"You have {len(titles)} windows open: {spoken}." if titles else "No windows are open.", {"windows": titles})

    def focus_window(self, title_substring: str) -> ActionResult:
        needle = title_substring.strip()
        if not needle:
            return ActionResult(False, "Which window should I switch to?")
        if self.dry_run:
            self.actions.append(("focus", needle))
            return ActionResult(True, f"Switching to {needle}.", {"dry_run": True})
        gw = self._pygetwindow()
        if gw is None:
            return ActionResult(False, "Switching windows needs the pygetwindow package. Run: pip install pygetwindow")
        try:
            matches = [w for w in gw.getAllWindows() if needle.lower() in (w.title or "").lower()]
            if not matches:
                # try the app catalog to map e.g. "spotify" -> a window title
                spec = self.catalog.resolve(needle)
                if spec:
                    matches = [w for w in gw.getAllWindows() if spec.name.lower() in (w.title or "").lower()]
            if not matches:
                return ActionResult(False, f"I couldn't find a window matching {needle}.")
            win = matches[0]
            if getattr(win, "isMinimized", False):
                win.restore()
            win.activate()
        except Exception as e:  # noqa: BLE001
            return ActionResult(False, f"I couldn't switch to {needle}.", {"error": str(e)})
        return ActionResult(True, f"Switched to {win.title}.", {"title": win.title})

    # ------------------------------------------------------------------ paths
    def open_path(self, path: str | Path) -> ActionResult:
        """Open a file/folder with the system default handler. Caller must path-guard first."""
        p = Path(path)
        if not p.exists():
            return ActionResult(False, f"{p.name} doesn't exist.")
        if self.dry_run:
            self.actions.append(("open_path", str(p)))
            return ActionResult(True, f"Opening {p.name}.", {"path": str(p), "dry_run": True})
        try:
            if self.platform == "windows":
                os.startfile(str(p))  # type: ignore[attr-defined]
            elif self.platform == "darwin":
                subprocess.Popen(["open", str(p)])
            else:
                subprocess.Popen(["xdg-open", str(p)])
        except OSError as e:
            return ActionResult(False, f"I couldn't open {p.name}.", {"error": str(e)})
        return ActionResult(True, f"Opening {p.name}.", {"path": str(p)})


__all__ = ["ActionResult", "DesktopController"]
