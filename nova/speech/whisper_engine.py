"""Whisper backends: ``openai-whisper`` and ``faster-whisper`` (both lazy-loaded)."""
from __future__ import annotations

import importlib.util
import threading
import time
from typing import Any

import numpy as np

from nova.app.config import WhisperConfig
from nova.audio.audio_utils import AudioClip, resample
from nova.logging.diagnostics import Diagnostics
from nova.logging.logger import get_logger
from nova.speech.transcription import Segment, Transcriber, TranscriptionResult

log = get_logger(__name__)

WHISPER_SAMPLE_RATE = 16000


def probe_engine(engine: str) -> str | None:
    """Return a human-readable reason if ``engine`` cannot be imported, else ``None``."""
    if engine == "faster":
        if importlib.util.find_spec("faster_whisper") is None:
            return "faster-whisper is not installed (pip install faster-whisper)"
        return None
    if engine == "openai":
        if importlib.util.find_spec("whisper") is None:
            return "openai-whisper is not installed (pip install openai-whisper) - also needs ffmpeg on PATH"
        return None
    return f"unknown speech engine '{engine}'"


def _resolve_device(config: WhisperConfig) -> str:
    if config.device != "auto":
        return config.device
    try:
        import torch  # lazy: optional

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:  # noqa: BLE001
        return "cpu"


class _BaseWhisper(Transcriber):
    """Shared lazy-loading, health and timing logic."""

    def __init__(self, config: WhisperConfig, diagnostics: Diagnostics) -> None:
        self.config = config
        self.diagnostics = diagnostics
        self._model: Any = None
        self._lock = threading.Lock()
        self.device = "cpu"

    def is_ready(self) -> bool:
        return self._model is not None

    def _language(self, override: str | None) -> str | None:
        lang = override or self.config.language
        return None if not lang or lang == "auto" else lang

    def _prepare(self, clip: AudioClip) -> np.ndarray:
        if clip.sample_rate != WHISPER_SAMPLE_RATE:
            clip = resample(clip, WHISPER_SAMPLE_RATE)
        return np.ascontiguousarray(clip.samples, dtype=np.float32)

    def load(self) -> None:
        with self._lock:
            if self._model is not None:
                return
            self.diagnostics.set_health("Whisper", "loading", f"{self.name}/{self.config.model}")
            t0 = time.perf_counter()
            try:
                self._model = self._load_model()
            except Exception as e:  # noqa: BLE001
                self.diagnostics.set_health("Whisper", "unavailable", str(e))
                raise
            self.device = self.device or "cpu"
            self.diagnostics.set_health("Whisper", "ready", f"{self.name}/{self.config.model} on {self.device}")
            log.info("whisper model loaded in %.1fs", time.perf_counter() - t0)

    def unload(self) -> None:
        with self._lock:
            self._model = None
        self.diagnostics.set_health("Whisper", "unknown", "unloaded")

    def _load_model(self) -> Any:  # pragma: no cover - requires the library
        raise NotImplementedError

    def _run(self, audio: np.ndarray, language: str | None) -> TranscriptionResult:  # pragma: no cover
        raise NotImplementedError

    def transcribe(self, clip: AudioClip, language: str | None = None) -> TranscriptionResult:
        if self._model is None:
            self.load()
        audio = self._prepare(clip)
        t0 = time.perf_counter()
        with self.diagnostics.timer("stt.transcribe"):
            result = self._run(audio, self._language(language))
        result.duration_s = clip.duration_s
        result.latency_ms = (time.perf_counter() - t0) * 1000
        return result


class OpenAIWhisperTranscriber(_BaseWhisper):
    """``openai-whisper`` backend. Audio is passed as a numpy array (no temp file)."""

    name = "openai-whisper"

    def _load_model(self) -> Any:
        import whisper  # lazy: heavy optional dependency

        self.device = _resolve_device(self.config)
        return whisper.load_model(self.config.model, device=self.device)

    def _run(self, audio: np.ndarray, language: str | None) -> TranscriptionResult:
        raw = self._model.transcribe(
            audio,
            language=language,
            fp16=self.device != "cpu",
            temperature=self.config.temperature,
            beam_size=self.config.beam_size if self.config.temperature == 0 else None,
            initial_prompt=self.config.initial_prompt,
        )
        segments = [
            Segment(float(s.get("start", 0.0)), float(s.get("end", 0.0)), str(s.get("text", "")).strip())
            for s in raw.get("segments", [])
        ]
        return TranscriptionResult(text=str(raw.get("text", "")).strip(), language=str(raw.get("language") or language or "en"), segments=segments)


class FasterWhisperTranscriber(_BaseWhisper):
    """``faster-whisper`` (CTranslate2) backend with word-level-capable segments."""

    name = "faster-whisper"

    def _load_model(self) -> Any:
        from faster_whisper import WhisperModel  # lazy: heavy optional dependency

        self.device = _resolve_device(self.config)
        return WhisperModel(self.config.model, device=self.device, compute_type=self.config.compute_type)

    def _run(self, audio: np.ndarray, language: str | None) -> TranscriptionResult:
        seg_iter, info = self._model.transcribe(
            audio,
            language=language,
            beam_size=self.config.beam_size,
            temperature=self.config.temperature,
            initial_prompt=self.config.initial_prompt,
            vad_filter=False,
        )
        segments = [Segment(float(s.start), float(s.end), str(s.text).strip()) for s in seg_iter]
        text = " ".join(s.text for s in segments if s.text).strip()
        return TranscriptionResult(text=text, language=str(getattr(info, "language", None) or language or "en"), segments=segments)
