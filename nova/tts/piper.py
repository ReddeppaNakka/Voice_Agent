"""Piper TTS (LOCAL): Python package first, then the ``piper`` CLI on PATH."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from nova.app.config import PROJECT_ROOT, TTSConfig
from nova.audio.audio_utils import AudioClip
from nova.logging.logger import get_logger
from nova.tts.engine import TTSEngine, TTSUnavailable

log = get_logger(__name__)

DEFAULT_MODEL_DIR = PROJECT_ROOT / "data" / "models" / "piper"
DOWNLOAD_HINT = (
    "Download a voice from https://github.com/rhasspy/piper/blob/master/VOICES.md "
    "(both the .onnx and .onnx.json files) into {model_dir}, or set tts.piper_model_dir. "
    "Install with: pip install piper-tts"
)


def resolve_model_path(config: TTSConfig) -> Path:
    """Locate ``<voice>.onnx`` for the configured voice; raise :class:`TTSUnavailable` with instructions."""
    voice = config.voice
    candidates: list[Path] = []
    if Path(voice).suffix == ".onnx" and Path(voice).exists():
        return Path(voice)
    model_dir = Path(config.piper_model_dir) if config.piper_model_dir else DEFAULT_MODEL_DIR
    candidates.append(model_dir / f"{voice}.onnx")
    candidates.append(model_dir / voice / f"{voice}.onnx")
    for c in candidates:
        if c.exists():
            return c
    raise TTSUnavailable(
        f"Piper voice model '{voice}.onnx' not found in {model_dir}. " + DOWNLOAD_HINT.format(model_dir=model_dir)
    )


class PiperTTS(TTSEngine):
    """Offline neural TTS. Uses ``piper`` (python) if importable, else the ``piper`` executable."""

    name = "piper"
    local = True

    def __init__(self, config: TTSConfig) -> None:
        self.config = config
        self.model_path = resolve_model_path(config)
        self._voice: Any = None
        self._exe: str | None = None
        if importlib.util.find_spec("piper") is not None:
            try:
                from piper import PiperVoice  # lazy: optional dependency

                self._voice = PiperVoice.load(str(self.model_path))
            except Exception as e:  # noqa: BLE001
                log.warning("piper python package failed to load (%s); trying CLI", e)
        if self._voice is None:
            self._exe = shutil.which("piper")
            if not self._exe:
                raise TTSUnavailable(
                    "Neither the 'piper' python package nor a 'piper' executable is available. "
                    + DOWNLOAD_HINT.format(model_dir=self.model_path.parent)
                )

    def is_ready(self) -> bool:
        return self._voice is not None or self._exe is not None

    def _synthesize_python(self, text: str) -> AudioClip:
        voice = self._voice
        sr = int(getattr(getattr(voice, "config", None), "sample_rate", 22050))
        chunks: list[np.ndarray] = []
        if hasattr(voice, "synthesize_stream_raw"):
            for pcm in voice.synthesize_stream_raw(text):
                chunks.append(np.frombuffer(pcm, dtype=np.int16))
        elif hasattr(voice, "synthesize"):
            result = voice.synthesize(text)
            for item in result if not isinstance(result, (bytes, bytearray)) else [result]:
                data = getattr(item, "audio_int16_bytes", None) or getattr(item, "audio", None) or item
                if isinstance(data, np.ndarray):
                    chunks.append(data.astype(np.int16) if data.dtype != np.float32 else (data * 32767).astype(np.int16))
                else:
                    chunks.append(np.frombuffer(bytes(data), dtype=np.int16))
                sr = int(getattr(item, "sample_rate", sr))
        else:  # pragma: no cover - unknown API version
            raise TTSUnavailable("unsupported piper python API")
        pcm = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.int16)
        return AudioClip(pcm, sr)

    def _synthesize_cli(self, text: str) -> AudioClip:
        fd, path = tempfile.mkstemp(suffix=".wav", prefix="nova_piper_")
        os.close(fd)
        try:
            proc = subprocess.run(
                [self._exe or "piper", "--model", str(self.model_path), "--output_file", path],
                input=text.encode("utf-8"), capture_output=True, timeout=120, check=False,
            )
            if proc.returncode != 0:
                raise TTSUnavailable(f"piper exited with {proc.returncode}: {proc.stderr.decode(errors='ignore')[:200]}")
            return AudioClip.load_wav(path)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def synthesize(self, text: str) -> AudioClip | None:
        text = text.strip()
        if not text:
            return None
        return self._synthesize_python(text) if self._voice is not None else self._synthesize_cli(text)
