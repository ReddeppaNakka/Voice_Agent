# Vision

NOVA can look at your screen or at an image file and answer questions about it using a local
vision-language model through Ollama. Nothing is uploaded.

## Setup

```bash
pip install -e ".[vision]"      # pillow + mss for capture
ollama pull llava               # or any VLM: bakllava, llava-phi3, minicpm-v, qwen2-vl
```

```yaml
llm:
  vision_model: llava
vision:
  enabled: true
  store_screenshots: false      # keep captures under data/cache (off by default)
  ocr_engine: none              # or tesseract
```

## Screen assistant

```
"What's on my screen?"
"Look at my screen and explain this error."
"What's wrong with this code?"
"Explain this UI."
"Read this document."
"What does this graph show?"
```

`screen` tool → `nova.vision.screenshot.capture()` (primary monitor, or a named window when you
say "the VS Code window") → `VisionModel.describe(image, prompt)` → concise spoken answer.

The prompt is specialised by task (`describe`, `error`, `code`, `document`, `chart`) so answers
stay focused — an error screenshot yields *what the error is and the likely fix*, not a
description of your wallpaper.

Capture is always user-initiated. NOVA never takes screenshots in the background, and the
timeline shows *"📸 Capturing screen"* every time it happens. Captured bytes are discarded after
the model call unless `vision.store_screenshots` is on.

## Image files

```
"Describe the image chart.png on my desktop."
"Read the text in receipt.jpg."
"Explain the error in screenshot.png."
```

`image` tool → path validated by `PathGuard` → same `VisionModel` pipeline. Supported formats
are whatever Pillow can open (PNG, JPEG, WebP, BMP, GIF first frame).

## OCR

For dense text (documents, tables, terminal output) a VLM can be slow or approximate. Install
Tesseract and set `vision.ocr_engine: tesseract`; `nova.vision.ocr` extracts the text first and
hands it to the language model together with the image, which is both faster and more accurate.

## Failure behaviour

| Situation | NOVA says |
|---|---|
| Ollama not running | "Local AI model is not running." |
| Vision model not pulled | "The vision model llava isn't installed. Run: ollama pull llava" |
| No capture library | "Screen capture needs pillow and mss." |
| Vision disabled in config | "Vision is turned off in settings." |

None of these crash the agent; the tool returns a failed `ToolResult` and the timeline shows it.

## Modes

Saying *"look at my screen"* or *"switch to vision mode"* puts the agent in `vision` mode, where
follow-up questions ("and what about the second tab?") default to a fresh capture.
