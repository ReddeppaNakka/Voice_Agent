"""Mouse automation (pyautogui, optional)."""
from __future__ import annotations

from typing import Literal

from nova.computer.keyboard import AutomationUnavailable, _load_pyautogui

Button = Literal["left", "right", "middle"]


class Mouse:
    """Thin wrapper around pyautogui's mouse functions."""

    def screen_size(self) -> tuple[int, int]:
        w, h = _load_pyautogui().size()
        return int(w), int(h)

    def _check_point(self, x: int, y: int) -> None:
        w, h = self.screen_size()
        if not (0 <= x < w and 0 <= y < h):
            raise ValueError(f"({x}, {y}) is off screen; the screen is {w}x{h}.")

    def move(self, x: int, y: int, duration: float = 0.2) -> None:
        self._check_point(x, y)
        _load_pyautogui().moveTo(x, y, duration=duration)

    def click(self, x: int | None = None, y: int | None = None, button: Button = "left", clicks: int = 1) -> None:
        pag = _load_pyautogui()
        if x is not None and y is not None:
            self._check_point(x, y)
            pag.click(x, y, button=button, clicks=clicks)
        else:
            pag.click(button=button, clicks=clicks)

    def scroll(self, amount: int) -> None:
        _load_pyautogui().scroll(int(amount))


class MockMouse(Mouse):
    """Records calls instead of moving the pointer."""

    def __init__(self, size: tuple[int, int] = (1920, 1080)) -> None:
        self._size = size
        self.calls: list[tuple[object, ...]] = []

    def screen_size(self) -> tuple[int, int]:
        return self._size

    def move(self, x: int, y: int, duration: float = 0.2) -> None:
        self._check_point(x, y)
        self.calls.append(("move", x, y))

    def click(self, x: int | None = None, y: int | None = None, button: Button = "left", clicks: int = 1) -> None:
        if x is not None and y is not None:
            self._check_point(x, y)
        self.calls.append(("click", x, y, button, clicks))

    def scroll(self, amount: int) -> None:
        self.calls.append(("scroll", int(amount)))


__all__ = ["AutomationUnavailable", "Button", "Mouse", "MockMouse"]
