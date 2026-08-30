"""The state orb: a QPainter-drawn indicator with restrained motion per agent state."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from nova.ui.themes.tokens import DARK, Theme


class OrbWidget(QWidget):
    """A calm circular indicator.

    * idle - static ring
    * listening - softly pulsing ring (accent)
    * transcribing / thinking / executing - slow rotating arc
    * speaking - gentle vertical bars inside the ring (secondary colour)
    * error - static ring in the danger colour
    """

    def __init__(self, theme: Theme = DARK, diameter: int = 160, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._state = "idle"
        self._diameter = diameter
        self._t0 = time.monotonic()
        self.setFixedSize(diameter + 40, diameter + 40)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self.update)

    # ------------------------------------------------------------------ api
    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def set_state(self, state: str) -> None:
        self._state = state
        animated = state in {"listening", "transcribing", "thinking", "executing", "speaking", "confirming", "passive"}
        if animated and not self._timer.isActive():
            self._t0 = time.monotonic()
            self._timer.start()
        elif not animated and self._timer.isActive():
            self._timer.stop()
        self.update()

    @property
    def state(self) -> str:
        return self._state

    # ------------------------------------------------------------------ painting
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt naming
        th = self._theme
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2, h / 2
        r = self._diameter / 2
        elapsed = time.monotonic() - self._t0

        accent = QColor(th.accent)
        secondary = QColor(th.secondary)
        border = QColor(th.border)
        muted = QColor(th.text_muted)
        panel = QColor(th.panel_raised)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(panel)
        painter.drawEllipse(QRectF(cx - r, cy - r, 2 * r, 2 * r))

        state = self._state
        if state == "listening":
            pulse = 0.5 + 0.5 * math.sin(elapsed * 2.2)
            halo = QColor(accent)
            halo.setAlphaF(0.10 + 0.18 * pulse)
            painter.setBrush(halo)
            hr = r + 6 + 10 * pulse
            painter.drawEllipse(QRectF(cx - hr, cy - hr, 2 * hr, 2 * hr))
            self._ring(painter, cx, cy, r, accent, 3.0)
        elif state in {"transcribing", "thinking", "executing", "confirming"}:
            self._ring(painter, cx, cy, r, border, 2.0)
            colour = accent if state != "executing" else secondary
            start = int((-elapsed * 140) % 360) * 16
            pen = QPen(colour, 3.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawArc(QRectF(cx - r, cy - r, 2 * r, 2 * r), start, 80 * 16)
        elif state == "speaking":
            self._ring(painter, cx, cy, r, secondary, 2.5)
            bars = 5
            gap = 10
            bw = 6
            total = bars * bw + (bars - 1) * gap
            x = cx - total / 2
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(secondary)
            for i in range(bars):
                amp = 0.35 + 0.65 * abs(math.sin(elapsed * 3.0 + i * 0.9))
                bh = r * 0.9 * amp
                painter.drawRoundedRect(QRectF(x + i * (bw + gap), cy - bh / 2, bw, bh), 3, 3)
        elif state == "error":
            self._ring(painter, cx, cy, r, QColor(th.danger), 2.5)
        elif state == "passive":
            pulse = 0.5 + 0.5 * math.sin(elapsed * 0.8)
            colour = QColor(muted)
            colour.setAlphaF(0.4 + 0.5 * pulse)
            self._ring(painter, cx, cy, r, colour, 2.0)
        else:  # idle
            self._ring(painter, cx, cy, r, border, 2.0)
            dot = QColor(accent)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(dot)
            painter.drawEllipse(QRectF(cx - 5, cy - 5, 10, 10))
        painter.end()

    @staticmethod
    def _ring(painter: QPainter, cx: float, cy: float, r: float, colour: QColor, width: float) -> None:
        painter.setPen(QPen(colour, width))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QRectF(cx - r, cy - r, 2 * r, 2 * r))


__all__ = ["OrbWidget"]
