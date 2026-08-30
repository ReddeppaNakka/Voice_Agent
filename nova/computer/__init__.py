"""NOVA computer package: application launching, windows, keyboard/mouse, screen capture."""
from nova.computer.applications import AppCatalog, AppSpec
from nova.computer.desktop import ActionResult, DesktopController
from nova.computer.keyboard import AutomationUnavailable, HotkeyNotAllowed, Keyboard, MockKeyboard, hotkey_risk
from nova.computer.mouse import MockMouse, Mouse
from nova.computer.screen import ScreenCaptureUnavailable, capture_screen, capture_to_png_bytes

__all__ = [
    "ActionResult", "AppCatalog", "AppSpec", "AutomationUnavailable", "DesktopController", "HotkeyNotAllowed",
    "Keyboard", "MockKeyboard", "MockMouse", "Mouse", "ScreenCaptureUnavailable", "capture_screen",
    "capture_to_png_bytes", "hotkey_risk",
]
