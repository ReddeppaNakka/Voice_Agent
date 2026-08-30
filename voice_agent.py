"""Backward-compatible entry point.

The original proof of concept (mic -> Whisper -> Ollama -> gTTS -> speaker) now lives in
``legacy/``. This script keeps the historical CLI working while delegating to NOVA:

    python voice_agent.py
    python voice_agent.py --model llama3 --whisper small
    python voice_agent.py --duration 5 --once
    python voice_agent.py --no-tts

The same flags (and many more) are available via ``python -m nova`` / ``nova``.
"""
from __future__ import annotations

import sys

from nova.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
