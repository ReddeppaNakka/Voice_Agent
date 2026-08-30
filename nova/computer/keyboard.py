"""Keyboard automation (pyautogui, optional) with a hotkey safety policy."""
from __future__ import annotations

from typing import Any

from nova.security.risk_levels import RiskLevel


class AutomationUnavailable(RuntimeError):
    """Raised when the automation backend (pyautogui) is not installed or cannot run."""


class HotkeyNotAllowed(ValueError):
    """Raised when a key combination is outside the allowlist."""


_INSTALL_HINT = "Keyboard and mouse control needs the pyautogui package. Run: pip install pyautogui"

MODIFIERS = {"ctrl", "alt", "shift", "win", "cmd", "command", "option"}
_PLAIN_KEYS = {
    "enter", "return", "tab", "esc", "escape", "space", "backspace", "delete", "del", "insert",
    "home", "end", "pageup", "pagedown", "up", "down", "left", "right", "capslock",
    "printscreen", "volumeup", "volumedown", "volumemute", "playpause", "nexttrack", "prevtrack",
}
_KEY_ALIASES = {"control": "ctrl", "escape": "esc", "return": "enter", "windows": "win", "super": "win", "delete": "del", "option": "alt", "command": "cmd"}

# Combinations that can close apps, lock/sign out, or launch arbitrary programs.
HIGH_RISK_HOTKEYS: frozenset[frozenset[str]] = frozenset(
    frozenset(c) for c in (
        ("alt", "f4"), ("ctrl", "alt", "del"), ("win", "r"), ("win", "l"), ("ctrl", "shift", "esc"),
        ("win", "x"), ("alt", "shift", "esc"), ("ctrl", "alt", "end"), ("cmd", "q"), ("cmd", "space"),
    )
)


def normalise_keys(keys: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    out: list[str] = []
    for k in keys:
        key = str(k).strip().lower()
        if not key:
            continue
        out.append(_KEY_ALIASES.get(key, key))
    return tuple(out)


def _is_known_key(key: str) -> bool:
    if key in MODIFIERS or key in _PLAIN_KEYS:
        return True
    if len(key) == 1 and (key.isalnum() or key in "-=[];',./\\`"):
        return True
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        return True
    return False


def hotkey_risk(keys: tuple[str, ...] | list[str]) -> RiskLevel | None:
    """Classify a hotkey: ``None`` => not allowed, else the risk level to run it at.

    Plain modifier combinations (ctrl/alt/shift + key) and function keys are MEDIUM;
    combinations that close applications or launch runners are HIGH.
    """
    norm = normalise_keys(keys)
    if not norm or len(norm) > 4:
        return None
    if not all(_is_known_key(k) for k in norm):
        return None
    if all(k in MODIFIERS for k in norm):
        return None
    combo = frozenset(norm)
    if combo in HIGH_RISK_HOTKEYS:
        return RiskLevel.HIGH
    # any Win/Cmd combination can launch things -> treat as HIGH too
    if ("win" in combo or "cmd" in combo) and len(combo) > 1:
        return RiskLevel.HIGH
    return RiskLevel.MEDIUM


def is_hotkey_allowed(keys: tuple[str, ...] | list[str]) -> bool:
    return hotkey_risk(keys) is not None


def _load_pyautogui() -> Any:
    try:
        import pyautogui  # type: ignore[import-not-found]
    except ImportError as e:
        raise AutomationUnavailable(_INSTALL_HINT) from e
    except Exception as e:  # noqa: BLE001 - e.g. no display
        raise AutomationUnavailable(f"Keyboard/mouse control is unavailable: {e}") from e
    return pyautogui


class Keyboard:
    """Thin wrapper around pyautogui's keyboard functions."""

    def __init__(self, type_interval: float = 0.01) -> None:
        self.type_interval = type_interval

    def type_text(self, text: str) -> None:
        if not text:
            return
        pag = _load_pyautogui()
        pag.typewrite(text, interval=self.type_interval) if text.isascii() else pag.write(text, interval=self.type_interval)

    def press(self, key: str) -> None:
        (norm,) = normalise_keys((key,)) or ("",)
        if not norm or not _is_known_key(norm):
            raise HotkeyNotAllowed(f"'{key}' is not a key I can press.")
        _load_pyautogui().press(norm)

    def hotkey(self, *keys: str) -> None:
        norm = normalise_keys(keys)
        if hotkey_risk(norm) is None:
            raise HotkeyNotAllowed(f"The combination {'+'.join(keys)} is not allowed.")
        _load_pyautogui().hotkey(*norm)


class MockKeyboard(Keyboard):
    """Records calls instead of sending input (tests / dry runs)."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, ...]] = []

    def type_text(self, text: str) -> None:
        self.calls.append(("type", text))

    def press(self, key: str) -> None:
        (norm,) = normalise_keys((key,)) or ("",)
        if not norm or not _is_known_key(norm):
            raise HotkeyNotAllowed(f"'{key}' is not a key I can press.")
        self.calls.append(("press", norm))

    def hotkey(self, *keys: str) -> None:
        norm = normalise_keys(keys)
        if hotkey_risk(norm) is None:
            raise HotkeyNotAllowed(f"The combination {'+'.join(keys)} is not allowed.")
        self.calls.append(("hotkey", *norm))


__all__ = [
    "AutomationUnavailable", "HotkeyNotAllowed", "Keyboard", "MockKeyboard", "HIGH_RISK_HOTKEYS",
    "hotkey_risk", "is_hotkey_allowed", "normalise_keys",
]
