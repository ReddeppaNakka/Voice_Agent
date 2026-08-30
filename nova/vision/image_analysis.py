"""High-level image analysis with tailored prompts and an OCR-only fallback."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from nova.vision.ocr import OCR, OCRUnavailable
from nova.vision.vision_model import VisionModel, VisionUnavailable

Method = Literal["vision", "ocr"]

_SYSTEM = (
    "You are NOVA, a helpful local assistant looking at the user's screen or an image. "
    "Answer in at most three short spoken sentences. Be concrete and never invent details you cannot see."
)

PROMPTS = {
    "screen": "Describe what is on this screen. Mention the application, the main content, and anything that needs attention.",
    "error": (
        "This screenshot contains an error or problem. Identify the error message, explain what it means in plain words, "
        "and suggest the most likely fix."
    ),
    "document": "Read this document or page and give a faithful, concise summary of its text and key points.",
    "chart": "This image contains a chart or graph. Explain what it shows: the axes or categories, the main trend, and the key takeaway.",
    "question": "Look at this image and answer the question: {question}",
}


@dataclass
class AnalysisResult:
    text: str
    method: Method
    prompt: str

    @property
    def spoken(self) -> str:
        return self.text


class ImageAnalyzer:
    def __init__(self, vision_model: VisionModel | None, ocr: OCR | None = None) -> None:
        self.vision = vision_model
        self.ocr = ocr

    def _run(self, png: bytes, prompt: str) -> AnalysisResult:
        vision_error: Exception | None = None
        if self.vision is not None:
            try:
                return AnalysisResult(self.vision.describe(png, prompt, system=_SYSTEM), "vision", prompt)
            except VisionUnavailable as e:
                vision_error = e
        else:
            vision_error = VisionUnavailable("No vision model is configured.")
        if self.ocr is not None and self.ocr.configured:
            try:
                text = self.ocr.extract_text(png)
            except OCRUnavailable:
                text = ""
            if text:
                snippet = text if len(text) <= 600 else text[:600] + "..."
                return AnalysisResult(
                    f"I couldn't use the vision model, but here is the text I can read: {snippet}", "ocr", prompt
                )
        raise vision_error

    def analyze_screen(self, png: bytes, question: str | None = None) -> AnalysisResult:
        prompt = PROMPTS["question"].format(question=question.strip()) if question and question.strip() else PROMPTS["screen"]
        return self._run(png, prompt)

    def explain_error(self, png: bytes) -> AnalysisResult:
        return self._run(png, PROMPTS["error"])

    def read_document(self, png: bytes) -> AnalysisResult:
        return self._run(png, PROMPTS["document"])

    def describe_chart(self, png: bytes) -> AnalysisResult:
        return self._run(png, PROMPTS["chart"])


__all__ = ["AnalysisResult", "ImageAnalyzer", "PROMPTS"]
