"""gTTS engine - OPTIONAL ONLINE.

Sends the text to Google's TTS service over the internet.  It is never selected
automatically; only ``tts.engine: gtts`` in the configuration enables it.
"""
from __future__ import annotations

import os
import subprocess
import shutil
import tempfile

from nova.audio.audio_utils import AudioClip
from nova.logging.logger import get_logger
from nova.tts.engine import TTSEngine, TTSUnavailable

log = get_logger(__name__)


class GTTSEngine(TTSEngine):
    name = "gtts (online)"
    local = False

    def __init__(self, lang: str = "en") -> None:
        try:
            import gtts  # noqa: F401  lazy: optional dependency
        except ImportError as e:
            raise TTSUnavailable("gTTS is not installed (pip install gTTS)") from e
        self.lang = lang
        self._ffmpeg = shutil.which("ffmpeg")
        if not self._ffmpeg:
            raise TTSUnavailable("gTTS produces MP3 and needs ffmpeg on PATH to convert to WAV")

    def synthesize(self, text: str) -> AudioClip | None:
        text = text.strip()
        if not text:
            return None
        from gtts import gTTS

        fd, mp3 = tempfile.mkstemp(suffix=".mp3", prefix="nova_gtts_")
        os.close(fd)
        wav = mp3[:-4] + ".wav"
        try:
            gTTS(text=text, lang=self.lang).save(mp3)
            proc = subprocess.run(
                [self._ffmpeg or "ffmpeg", "-y", "-loglevel", "error", "-i", mp3, "-ac", "1", "-ar", "22050", wav],
                capture_output=True, timeout=120, check=False,
            )
            if proc.returncode != 0:
                raise TTSUnavailable(f"ffmpeg failed: {proc.stderr.decode(errors='ignore')[:200]}")
            return AudioClip.load_wav(wav)
        except TTSUnavailable:
            raise
        except Exception as e:  # noqa: BLE001 - network errors etc.
            raise TTSUnavailable(f"gTTS failed (needs internet): {e}") from e
        finally:
            for p in (mp3, wav):
                try:
                    os.remove(p)
                except OSError:
                    pass
