"""spotify_plugin: playback control via OS media keys.

Works with Spotify, VLC, YouTube in a browser, or whatever currently owns the media
session, because it only presses the keyboard's media keys. ``pyautogui`` is imported
lazily; when it is missing the tool returns a clear failure instead of crashing.
"""
from __future__ import annotations

import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from nova.plugins.base import NovaPlugin
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult

Action = Literal["play", "pause", "toggle", "next", "previous", "stop"]

# pyautogui key names for each action.
_KEYS: dict[str, str] = {
    "play": "playpause",
    "pause": "playpause",
    "toggle": "playpause",
    "next": "nexttrack",
    "previous": "prevtrack",
    "stop": "stop",
}


class SpotifyInput(BaseModel):
    action: Action = Field("toggle", description="play, pause, toggle, next, previous or stop")
    count: int = Field(1, ge=1, le=20, description="How many times to press next/previous")


class SpotifyTool(Tool):
    name = "spotify"
    description = "Control music playback: play/pause, next or previous track (uses media keys, works with any player)."
    input_model = SpotifyInput
    risk_level = RiskLevel.MEDIUM  # presses keys on the user's machine
    requires_online = False
    modes = ()
    examples = ("pause the music", "play spotify", "next song", "skip 2 tracks", "previous track")

    def __init__(self, key_delay_ms: int = 150, key_sender: Any | None = None) -> None:
        self._delay = max(0, int(key_delay_ms)) / 1000.0
        self._key_sender = key_sender  # injectable for tests; defaults to pyautogui.press

    def _sender(self) -> Any:
        if self._key_sender is not None:
            return self._key_sender
        try:
            import pyautogui  # noqa: WPS433 - lazy, optional dependency
        except ImportError:
            return None
        return pyautogui.press

    def run(self, params: SpotifyInput, ctx: ToolContext) -> ToolResult:
        press = self._sender()
        if press is None:
            return ToolResult.fail(
                "Media key control needs the 'pyautogui' package. Install it with: pip install pyautogui",
                output="I can't control playback yet because pyautogui isn't installed.",
                missing_dependency="pyautogui",
            )
        key = _KEYS[params.action]
        times = params.count if params.action in ("next", "previous") else 1
        for i in range(times):
            press(key)
            if i < times - 1 and self._delay:
                time.sleep(self._delay)
        spoken = {
            "play": "Playing.",
            "pause": "Paused.",
            "toggle": "Toggled playback.",
            "stop": "Stopped.",
            "next": "Next track." if times == 1 else f"Skipped {times} tracks.",
            "previous": "Previous track." if times == 1 else f"Went back {times} tracks.",
        }[params.action]
        return ToolResult.ok(spoken, action=params.action, key=key, presses=times)


class Plugin(NovaPlugin):
    def tools(self, config: dict[str, Any]) -> list[Tool]:
        return [SpotifyTool(key_delay_ms=int(config.get("key_delay_ms", 150)))]
