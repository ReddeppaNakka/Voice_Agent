"""Screenshot service — privacy first.

Screenshots stay in memory unless ``VisionConfig.store_screenshots`` is enabled, in which
case they are written under ``data/cache/screenshots``.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from nova.app.config import PathsConfig, VisionConfig
from nova.computer.screen import Region, ScreenCaptureUnavailable, capture_to_png_bytes
from nova.logging.logger import get_logger

log = get_logger(__name__)

CaptureFn = Callable[[Region | None], tuple[bytes, int, int]]


@dataclass
class Screenshot:
    png_bytes: bytes
    width: int
    height: int
    path: Path | None = None
    taken_at: datetime | None = None

    @property
    def size_kb(self) -> float:
        return len(self.png_bytes) / 1024.0


class ScreenshotService:
    def __init__(self, config: VisionConfig, paths: PathsConfig, capture_fn: CaptureFn | None = None) -> None:
        self.config = config
        self.paths = paths
        self._capture: CaptureFn = capture_fn or capture_to_png_bytes

    @property
    def screenshots_dir(self) -> Path:
        return self.paths.cache_dir / "screenshots"

    def capture(self, region: Region | None = None) -> Screenshot:
        """Grab the screen. Raises :class:`ScreenCaptureUnavailable` if no backend works."""
        if not self.config.enabled:
            raise ScreenCaptureUnavailable("Vision is disabled in the configuration (vision.enabled = false).")
        png, width, height = self._capture(region)
        taken = datetime.now()
        path: Path | None = None
        if self.config.store_screenshots:
            self.screenshots_dir.mkdir(parents=True, exist_ok=True)
            path = self.screenshots_dir / f"screen_{taken.strftime('%Y%m%d_%H%M%S_%f')}.png"
            path.write_bytes(png)
            log.debug("screenshot stored at %s", path)
        return Screenshot(png_bytes=png, width=width, height=height, path=path, taken_at=taken)


__all__ = ["Screenshot", "ScreenshotService", "ScreenCaptureUnavailable"]
