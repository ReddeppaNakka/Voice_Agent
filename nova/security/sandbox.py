"""Path and command sandboxing.

* :class:`PathGuard` — validates every filesystem path a tool wants to touch.
* :class:`CommandGuard` — validates shell commands against an allowlist and blocks
  dangerous patterns. The LLM never gets raw shell access; it can only request commands
  that pass this guard and then a permission/confirmation check.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import Path

from nova.app.config import SecurityConfig


class SandboxViolation(PermissionError):
    pass


class PathGuard:
    def __init__(self, config: SecurityConfig, extra_allowed: list[Path] | None = None) -> None:
        self._allowed = [self._norm(p) for p in (list(config.allowed_paths) + (extra_allowed or []))]
        self._denied = [self._norm(p) for p in config.denied_paths]

    @staticmethod
    def _norm(p: Path | str) -> Path:
        return Path(p).expanduser().resolve()

    def resolve(self, raw: str | Path) -> Path:
        """Resolve ``raw`` and raise :class:`SandboxViolation` if it is outside the sandbox."""
        text = str(raw)
        if "\x00" in text:
            raise SandboxViolation("Path contains a null byte.")
        path = self._norm(text)
        for denied in self._denied:
            if path == denied or denied in path.parents:
                raise SandboxViolation(f"Access to '{denied}' is denied by policy.")
        if not any(path == allowed or allowed in path.parents for allowed in self._allowed):
            raise SandboxViolation(f"'{path}' is outside the allowed directories.")
        return path

    def is_allowed(self, raw: str | Path) -> bool:
        try:
            self.resolve(raw)
            return True
        except SandboxViolation:
            return False


_DANGEROUS_PATTERNS = [
    re.compile(r"\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r)\b", re.I),  # rm -rf
    re.compile(r"\b(format|diskpart|mkfs(\.\w+)?|dd)\b", re.I),
    re.compile(r"\b(shutdown|reboot|halt|poweroff)\b", re.I),
    re.compile(r"\b(del|erase|rmdir|rd)\s+.*(/s|/q)", re.I),
    re.compile(r"remove-item.*-recurse", re.I),
    re.compile(r":\(\)\s*\{\s*:\|:&\s*\};:"),  # fork bomb
    re.compile(r"\b(curl|wget|invoke-webrequest|iwr)\b.*\|\s*(sh|bash|powershell|python)", re.I),
    re.compile(r"\b(chmod|chown|icacls|takeown)\b", re.I),
    re.compile(r">\s*/dev/sd", re.I),
    re.compile(r"\b(reg\s+delete|bcdedit|vssadmin)\b", re.I),
]
_SHELL_OPERATORS = re.compile(r"(\|\||&&|;|\||`|\$\(|>|<)")


@dataclass(frozen=True)
class CommandCheck:
    allowed: bool
    argv: list[str]
    reason: str = ""


class CommandGuard:
    def __init__(self, config: SecurityConfig) -> None:
        self._allowlist = {c.lower() for c in config.shell_allowlist}
        self.max_timeout = config.max_shell_timeout

    def check(self, command: str) -> CommandCheck:
        if not command or not command.strip():
            return CommandCheck(False, [], "Empty command.")
        for pat in _DANGEROUS_PATTERNS:
            if pat.search(command):
                return CommandCheck(False, [], "Command matches a blocked dangerous pattern.")
        if _SHELL_OPERATORS.search(command):
            return CommandCheck(False, [], "Shell operators (pipes, redirects, chaining) are not allowed.")
        try:
            argv = shlex.split(command, posix=True)
        except ValueError as e:
            return CommandCheck(False, [], f"Could not parse command: {e}")
        if not argv:
            return CommandCheck(False, [], "Empty command.")
        exe = Path(argv[0]).name.lower()
        exe = exe[:-4] if exe.endswith(".exe") else exe
        if exe not in self._allowlist:
            return CommandCheck(False, argv, f"'{exe}' is not in the shell allowlist.")
        return CommandCheck(True, argv)
