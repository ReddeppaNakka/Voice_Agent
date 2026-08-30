"""pyttsx3 TTS (LOCAL): uses the OS voices (SAPI5 / NSSpeech / espeak) via a temp WAV."""
from __future__ import annotations

import os
import tempfile
import threading
from typing import Any

from nova.app.config import TTSConfig
from nova.audio.audio_utils import AudioClip
from nova.logging.logger import get_logger
from nova.tts.engine import TTSEngine, TTSUnavailable

log = get_logger(__name__)


class Pyttsx3TTS(TTSEngine):
    name = "pyttsx3"
    local = True

    def __init__(self, config: TTSConfig | None = None) -> None:
        try:
            import pyttsx3  # lazy: optional dependency
        except ImportError as e:
            raise TTSUnavailable("pyttsx3 is not installed (pip install pyttsx3)") from e
        try:
            self._engine: Any = pyttsx3.init()
        except Exception as e:  # noqa: BLE001
            raise TTSUnavailable(f"pyttsx3 could not initialise a voice driver: {e}") from e
        self._lock = threading.Lock()
        if config is not None and config.voice:
            self._select_voice(config.voice)

    def _select_voice(self, wanted: str) -> None:
        try:
            for v in self._engine.getProperty("voices"):
                if wanted.lower() in (getattr(v, "name", "") or "").lower() or wanted == getattr(v, "id", ""):
                    self._engine.setProperty("voice", v.id)
                    return
        except Exception as e:  # noqa: BLE001
            log.debug("pyttsx3 voice selection failed: %s", e)

    def synthesize(self, text: str) -> AudioClip | None:
        text = text.strip()
        if not text:
            return None
        fd, path = tempfile.mkstemp(suffix=".wav", prefix="nova_tts_")
        os.close(fd)
        try:
            with self._lock:
                self._engine.save_to_file(text, path)
                self._engine.runAndWait()
            if not os.path.exists(path) or os.path.getsize(path) < 64:
                raise TTSUnavailable("pyttsx3 produced no audio")
            return AudioClip.load_wav(path)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def close(self) -> None:
        try:
            self._engine.stop()
        except Exception:  # noqa: BLE001
            pass
