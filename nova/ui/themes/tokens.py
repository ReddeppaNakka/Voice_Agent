"""Design tokens for the NOVA desktop UI (pure Python, no Qt)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Theme:
    """Colour and spacing tokens. Instances are immutable and safe to share."""

    name: str
    background: str
    panel: str
    panel_raised: str
    border: str
    text: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_soft: str
    secondary: str
    success: str
    warning: str
    danger: str
    bubble_user: str
    bubble_assistant: str
    font_family: str = '"Segoe UI", "Inter", "SF Pro Text", "Helvetica Neue", Arial, sans-serif'
    mono_family: str = '"Cascadia Code", "JetBrains Mono", Consolas, monospace'
    radius: int = 10
    radius_small: int = 6

    def health_color(self, state: str) -> str:
        """Dot colour for a subsystem health state."""
        return {
            "ready": self.success,
            "loading": self.warning,
            "unavailable": self.danger,
            "disabled": self.text_muted,
        }.get(state, self.border)

    def risk_color(self, risk: str) -> str:
        """Badge colour for a :class:`~nova.security.risk_levels.RiskLevel` name."""
        return {
            "LOW": self.success,
            "MEDIUM": self.warning,
            "HIGH": self.danger,
            "CRITICAL": "#F43F5E",
        }.get(risk.upper(), self.text_muted)


DARK = Theme(
    name="dark",
    background="#0B0D12",
    panel="#12151C",
    panel_raised="#181C25",
    border="#1F2430",
    text="#E6E8EE",
    text_muted="#8A93A6",
    accent="#6366F1",
    accent_hover="#7C7FF5",
    accent_soft="#262A4A",
    secondary="#22D3EE",
    success="#34D399",
    warning="#FBBF24",
    danger="#F87171",
    bubble_user="#262A4A",
    bubble_assistant="#181C25",
)

LIGHT = Theme(
    name="light",
    background="#F6F7FA",
    panel="#FFFFFF",
    panel_raised="#F1F3F8",
    border="#E2E5EC",
    text="#171A21",
    text_muted="#5F6778",
    accent="#5457E5",
    accent_hover="#4346CC",
    accent_soft="#E4E5FB",
    secondary="#0891B2",
    success="#059669",
    warning="#D97706",
    danger="#DC2626",
    bubble_user="#E4E5FB",
    bubble_assistant="#F1F3F8",
)

THEMES: dict[str, Theme] = {"dark": DARK, "light": LIGHT}


def get_theme(name: str) -> Theme:
    """Return the theme for ``name`` (falls back to dark)."""
    return THEMES.get((name or "dark").lower(), DARK)


__all__ = ["Theme", "DARK", "LIGHT", "THEMES", "get_theme"]
