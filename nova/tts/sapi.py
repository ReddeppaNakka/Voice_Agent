"""Windows SAPI fallback (LOCAL, no Python deps): PowerShell + System.Speech writes a WAV."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

from nova.app.config import TTSConfig
from nova.audio.audio_utils import AudioClip
from nova.logging.logger import get_logger
from nova.tts.engine import TTSEngine, TTSUnavailable

log = get_logger(__name__)


class SapiTTS(TTSEngine):
    name = "sapi"
    local = True

    def __init__(self, config: TTSConfig | None = None) -> None:
        if sys.platform != "win32":
            raise TTSUnavailable("SAPI text-to-speech is only available on Windows")
        self._powershell = shutil.which("powershell") or shutil.which("pwsh")
        if not self._powershell:
            raise TTSUnavailable("powershell.exe not found on PATH")
        self.voice = config.voice if config is not None else ""
        self.rate = 0

    def synthesize(self, text: str) -> AudioClip | None:
        text = text.strip()
        if not text:
            return None
        fd, path = tempfile.mkstemp(suffix=".wav", prefix="nova_sapi_")
        os.close(fd)
        fd2, txt_path = tempfile.mkstemp(suffix=".txt", prefix="nova_sapi_")
        os.close(fd2)
        try:
            with open(txt_path, "w", encoding="utf-8") as f:
                f.write(text)
            script = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                f"$s.Rate = {int(self.rate)}; "
                + (
                    f"try {{ $s.SelectVoice('{self.voice.replace(chr(39), '')}') }} catch {{}}; "
                    if self.voice and not self.voice.startswith("en_")
                    else ""
                )
                + f"$t = Get-Content -Raw -Encoding UTF8 '{txt_path}'; "
                f"$s.SetOutputToWaveFile('{path}'); $s.Speak($t); $s.Dispose()"
            )
            proc = subprocess.run(
                [self._powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, timeout=120, check=False,
            )
            if proc.returncode != 0 or not os.path.exists(path) or os.path.getsize(path) < 64:
                raise TTSUnavailable(f"SAPI synthesis failed: {proc.stderr.decode(errors='ignore')[:200]}")
            return AudioClip.load_wav(path)
        finally:
            for p in (path, txt_path):
                try:
                    os.remove(p)
                except OSError:
                    pass
