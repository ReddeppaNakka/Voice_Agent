"""Screen capture: ``mss`` if installed, otherwise ``PIL.ImageGrab``."""
from __future__ import annotations

import io
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from PIL.Image import Image

Region = tuple[int, int, int, int]  # left, top, width, height


class ScreenCaptureUnavailable(RuntimeError):
    """Raised when no screen-capture backend works on this machine."""


_HINT = "Screen capture is unavailable. Install pillow (pip install pillow) or mss (pip install mss)."


def _capture_mss(region: Region | None) -> "Image":
    import mss  # type: ignore[import-not-found]
    from PIL import Image

    with mss.mss() as sct:
        if region:
            left, top, width, height = region
            monitor: dict[str, Any] = {"left": left, "top": top, "width": width, "height": height}
        else:
            monitor = sct.monitors[0] if len(sct.monitors) == 1 else sct.monitors[1]
        shot = sct.grab(monitor)
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def _capture_pil(region: Region | None) -> "Image":
    from PIL import ImageGrab

    bbox = None
    if region:
        left, top, width, height = region
        bbox = (left, top, left + width, top + height)
    return ImageGrab.grab(bbox=bbox, all_screens=False)


def capture_screen(region: Region | None = None) -> "Image":
    """Return a PIL image of the primary screen (or ``region``)."""
    errors: list[str] = []
    for backend in (_capture_mss, _capture_pil):
        try:
            return backend(region).convert("RGB")
        except ImportError as e:
            errors.append(f"{backend.__name__}: {e}")
        except Exception as e:  # noqa: BLE001 - headless session, permission denied, ...
            errors.append(f"{backend.__name__}: {type(e).__name__}: {e}")
    raise ScreenCaptureUnavailable(f"{_HINT} ({'; '.join(errors)})")


def image_to_png_bytes(image: "Image") -> bytes:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def capture_to_png_bytes(region: Region | None = None) -> tuple[bytes, int, int]:
    """Capture the screen and return ``(png_bytes, width, height)``."""
    image = capture_screen(region)
    return image_to_png_bytes(image), image.width, image.height


__all__ = ["Region", "ScreenCaptureUnavailable", "capture_screen", "capture_to_png_bytes", "image_to_png_bytes"]
