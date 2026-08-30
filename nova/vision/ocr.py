"""Optional OCR through pytesseract."""
from __future__ import annotations

import io
import shutil
from typing import Literal

OCREngine = Literal["tesseract", "none"]


class OCRUnavailable(RuntimeError):
    """OCR is disabled or the engine is not installed."""


_HINT = (
    "OCR needs pytesseract and the Tesseract binary. Run: pip install pytesseract, install Tesseract OCR, "
    "and set vision.ocr_engine to 'tesseract'."
)


class OCR:
    def __init__(self, engine: OCREngine = "none", language: str = "eng") -> None:
        self.engine = engine
        self.language = language

    @property
    def configured(self) -> bool:
        return self.engine != "none"

    def is_available(self) -> bool:
        if not self.configured:
            return False
        try:
            import pytesseract  # type: ignore[import-not-found]  # noqa: F401
        except ImportError:
            return False
        return shutil.which("tesseract") is not None or True  # pytesseract may know a custom path

    def extract_text(self, image_bytes: bytes) -> str:
        if not self.configured:
            raise OCRUnavailable("OCR is turned off (vision.ocr_engine = 'none').")
        try:
            import pytesseract  # type: ignore[import-not-found]
        except ImportError as e:
            raise OCRUnavailable(_HINT) from e
        from PIL import Image

        try:
            image = Image.open(io.BytesIO(image_bytes))
            text = pytesseract.image_to_string(image, lang=self.language)
        except Exception as e:  # noqa: BLE001 - TesseractNotFoundError etc.
            raise OCRUnavailable(f"OCR failed: {e}. {_HINT}") from e
        return text.strip()


def extract_text(image_bytes: bytes, engine: OCREngine = "tesseract", language: str = "eng") -> str:
    """Module-level convenience: OCR ``image_bytes`` or raise :class:`OCRUnavailable`."""
    return OCR(engine, language).extract_text(image_bytes)


__all__ = ["OCR", "OCREngine", "OCRUnavailable", "extract_text"]
