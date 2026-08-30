"""Vision tools: look at the screen or at an image file.

Screenshots are only taken when the user asks (never in the background) and are kept in
memory unless ``vision.store_screenshots`` is on.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, ClassVar, Literal

from pydantic import BaseModel, Field

from nova.app.config import NovaConfig
from nova.computer.screen import ScreenCaptureUnavailable
from nova.security.risk_levels import RiskLevel
from nova.security.sandbox import SandboxViolation
from nova.tools.base import Tool, ToolContext, ToolResult
from nova.vision.image_analysis import AnalysisResult, ImageAnalyzer
from nova.vision.ocr import OCR
from nova.vision.screenshot import ScreenshotService
from nova.vision.vision_model import VisionModel, VisionUnavailable

ScreenAction = Literal["look", "describe", "explain_error", "read", "chart"]
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tiff", ".tif"}


def _run_analysis(analyzer: ImageAnalyzer, action: str, png: bytes, question: str | None) -> AnalysisResult:
    if action == "explain_error":
        return analyzer.explain_error(png)
    if action == "read":
        return analyzer.read_document(png)
    if action == "chart":
        return analyzer.describe_chart(png)
    return analyzer.analyze_screen(png, question)


def default_analyzer(ctx: ToolContext, config: NovaConfig) -> ImageAnalyzer:
    """Build (and cache on the container) an analyzer backed by the container's LLM router."""
    cached = ctx.container.__dict__.get("image_analyzer")
    if isinstance(cached, ImageAnalyzer):
        return cached
    analyzer = ImageAnalyzer(VisionModel(ctx.container.llm), OCR(config.vision.ocr_engine))
    ctx.container.__dict__["image_analyzer"] = analyzer
    return analyzer


class ScreenInput(BaseModel):
    action: ScreenAction = Field("look", description="look/describe the screen, explain_error, read (document), chart")
    question: str | None = Field(None, description="Optional specific question about the screen")


class ScreenTool(Tool):
    name = "screen"
    description = "Look at the user's screen: describe it, explain an error, read a document or a chart."
    input_model = ScreenInput
    risk_level = RiskLevel.LOW
    examples = (
        "What's on my screen?", "Explain this error", "Read this page for me", "What does this chart show?",
    )

    def __init__(
        self,
        config: NovaConfig,
        screenshot_service: ScreenshotService | None = None,
        analyzer_factory: Callable[[ToolContext], ImageAnalyzer] | None = None,
    ) -> None:
        self._config = config
        self._screens = screenshot_service or ScreenshotService(config.vision, config.paths)
        self._analyzer_factory = analyzer_factory or (lambda ctx: default_analyzer(ctx, config))

    def run(self, params: ScreenInput | dict[str, Any], ctx: ToolContext) -> ToolResult:
        p = params if isinstance(params, ScreenInput) else ScreenInput(**params)
        if not self._config.vision.enabled:
            return ToolResult.fail("Vision is turned off in settings, so I can't look at the screen.")
        try:
            shot = self._screens.capture()
        except ScreenCaptureUnavailable as e:
            return ToolResult.fail(f"I couldn't capture the screen. {e}")
        analyzer = self._analyzer_factory(ctx)
        try:
            result = _run_analysis(analyzer, p.action, shot.png_bytes, p.question)
        except VisionUnavailable as e:
            return ToolResult.fail(str(e), width=shot.width, height=shot.height)
        return ToolResult.ok(
            result.text, action=p.action, method=result.method, width=shot.width, height=shot.height,
            path=str(shot.path) if shot.path else None,
        )


class ImageInput(BaseModel):
    path: str = Field(..., description="Path to an image file")
    action: ScreenAction = Field("describe", description="describe, explain_error, read or chart")
    question: str | None = None


class ImageTool(Tool):
    name = "image"
    description = "Analyze an image file: describe it, read its text, explain an error or a chart."
    input_model = ImageInput
    risk_level = RiskLevel.LOW
    examples = ("Describe the image on my desktop", "What does this screenshot say?")

    def __init__(self, config: NovaConfig, analyzer_factory: Callable[[ToolContext], ImageAnalyzer] | None = None) -> None:
        self._config = config
        self._analyzer_factory = analyzer_factory or (lambda ctx: default_analyzer(ctx, config))

    def run(self, params: ImageInput | dict[str, Any], ctx: ToolContext) -> ToolResult:
        p = params if isinstance(params, ImageInput) else ImageInput(**params)
        try:
            path = ctx.container.path_guard.resolve(p.path)
        except SandboxViolation as e:
            return ToolResult.fail(f"I can't access that image: {e}")
        if not path.exists() or not path.is_file():
            return ToolResult.fail(f"I couldn't find an image at {Path(p.path).name}.")
        if path.suffix.lower() not in _IMAGE_SUFFIXES:
            return ToolResult.fail(f"{path.name} doesn't look like an image file.")
        try:
            data = path.read_bytes()
        except OSError as e:
            return ToolResult.fail(f"I couldn't read {path.name}: {e}")
        try:
            result = _run_analysis(self._analyzer_factory(ctx), p.action, data, p.question)
        except VisionUnavailable as e:
            return ToolResult.fail(str(e))
        return ToolResult.ok(result.text, action=p.action, method=result.method, path=str(path))


def vision_tools(config: NovaConfig) -> list[Tool]:
    return [ScreenTool(config), ImageTool(config)]


__all__ = ["ImageInput", "ImageTool", "ScreenInput", "ScreenTool", "default_analyzer", "vision_tools"]
