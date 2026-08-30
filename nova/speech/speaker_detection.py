"""Speaker diarization: label transcript segments with \"Speaker N\".

``EnergyDiarizer`` is numpy-only: each segment gets a feature vector of log band
energies (a coarse mel-like filterbank via FFT) plus an autocorrelation pitch estimate;
segments are then grouped by agglomerative (average-linkage) clustering.  It separates
clearly different voices (or test tones) but is not a substitute for a neural model.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import replace
from typing import Any, Mapping

import numpy as np

from nova.app.config import MeetingConfig
from nova.audio.audio_utils import AudioClip
from nova.logging.logger import get_logger
from nova.speech.transcription import Segment

log = get_logger(__name__)


def speaker_label(index: int) -> str:
    return f"Speaker {index + 1}"


class Diarizer(ABC):
    """Assigns speaker labels to transcript segments."""

    @abstractmethod
    def diarize(self, clip: AudioClip, segments: list[Segment]) -> list[Segment]:
        """Return new segments with ``speaker`` set to \"Speaker 1..N\"."""


class NoopDiarizer(Diarizer):
    """Everyone is \"Speaker 1\"."""

    def diarize(self, clip: AudioClip, segments: list[Segment]) -> list[Segment]:
        return [replace(s, speaker=speaker_label(0)) for s in segments]


# ------------------------------------------------------------------ features
def _band_edges(n_bands: int, sr: int, n_fft: int) -> list[tuple[int, int]]:
    """Mel-spaced FFT bin edges between 80 Hz and sr/2."""
    def hz_to_mel(f: float) -> float:
        return 2595.0 * np.log10(1.0 + f / 700.0)

    def mel_to_hz(m: float) -> float:
        return 700.0 * (10 ** (m / 2595.0) - 1.0)

    mels = np.linspace(hz_to_mel(80.0), hz_to_mel(sr / 2.0), n_bands + 1)
    bins = [int(mel_to_hz(m) * n_fft / sr) for m in mels]
    edges = []
    for a, b in zip(bins[:-1], bins[1:]):
        edges.append((a, max(a + 1, b)))
    return edges


def _pitch_hz(x: np.ndarray, sr: int, fmin: float = 60.0, fmax: float = 500.0) -> float:
    """Crude fundamental-frequency estimate via normalised autocorrelation."""
    if x.size < int(sr / fmin) * 2:
        return 0.0
    x = x - np.mean(x)
    if not np.any(x):
        return 0.0
    n = min(x.size, sr)  # at most one second
    seg = x[:n]
    spec = np.fft.rfft(seg, 2 * n)
    ac = np.fft.irfft(spec * np.conj(spec))[:n]
    ac = ac / (ac[0] + 1e-12)
    lo, hi = int(sr / fmax), int(sr / fmin)
    if hi >= ac.size:
        hi = ac.size - 1
    if lo >= hi:
        return 0.0
    window = ac[lo:hi]
    k = int(np.argmax(window)) + lo
    return float(sr / k) if window.max() > 0.3 else 0.0


def segment_features(clip: AudioClip, seg: Segment, n_bands: int = 12, n_fft: int = 512) -> np.ndarray:
    """Feature vector: normalised log band energies + log pitch."""
    audio = clip.slice(seg.start, seg.end).samples
    if audio.size < n_fft:
        audio = np.pad(audio, (0, n_fft - audio.size))
    hop = n_fft // 2
    frames = [audio[i : i + n_fft] for i in range(0, audio.size - n_fft + 1, hop)] or [audio[:n_fft]]
    win = np.hanning(n_fft).astype(np.float32)
    power = np.zeros(n_fft // 2 + 1, dtype=np.float64)
    for f in frames:
        power += np.abs(np.fft.rfft(f * win)) ** 2
    power /= max(1, len(frames))
    bands = np.array([power[a:b].sum() for a, b in _band_edges(n_bands, clip.sample_rate, n_fft)])
    log_bands = np.log(bands + 1e-9)
    log_bands = log_bands - log_bands.mean()  # remove loudness, keep spectral shape
    norm = np.linalg.norm(log_bands) or 1.0
    pitch = _pitch_hz(audio, clip.sample_rate)
    pitch_feat = np.log(pitch + 1.0) / np.log(501.0)  # 0..1
    return np.concatenate([log_bands / norm, [pitch_feat * 2.0]])


# ------------------------------------------------------------------ clustering
def agglomerative_cluster(features: np.ndarray, distance_threshold: float, max_clusters: int) -> list[int]:
    """Average-linkage agglomerative clustering on Euclidean distance; returns labels ordered by first appearance."""
    n = features.shape[0]
    if n == 0:
        return []
    clusters: list[list[int]] = [[i] for i in range(n)]

    def dist(a: list[int], b: list[int]) -> float:
        d = 0.0
        for i in a:
            for j in b:
                d += float(np.linalg.norm(features[i] - features[j]))
        return d / (len(a) * len(b))

    while len(clusters) > 1:
        best = (float("inf"), 0, 1)
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                d = dist(clusters[i], clusters[j])
                if d < best[0]:
                    best = (d, i, j)
        d, i, j = best
        if d > distance_threshold and len(clusters) <= max_clusters:
            break
        clusters[i] = clusters[i] + clusters[j]
        del clusters[j]
    # Order clusters by first segment so "Speaker 1" is whoever talks first.
    clusters.sort(key=lambda c: min(c))
    labels = [0] * n
    for label, members in enumerate(clusters):
        for idx in members:
            labels[idx] = label
    return labels


class EnergyDiarizer(Diarizer):
    """Numpy-only diarizer based on spectral shape and pitch (see module docstring)."""

    def __init__(self, distance_threshold: float = 0.6, max_speakers: int = 6, min_segment_s: float = 0.2) -> None:
        self.distance_threshold = float(distance_threshold)
        self.max_speakers = max(1, int(max_speakers))
        self.min_segment_s = float(min_segment_s)

    def diarize(self, clip: AudioClip, segments: list[Segment]) -> list[Segment]:
        if not segments:
            return []
        usable = [i for i, s in enumerate(segments) if s.duration >= self.min_segment_s]
        if len(usable) < 2:
            return [replace(s, speaker=speaker_label(0)) for s in segments]
        feats = np.stack([segment_features(clip, segments[i]) for i in usable])
        labels = agglomerative_cluster(feats, self.distance_threshold, self.max_speakers)
        by_index = dict(zip(usable, labels))
        out: list[Segment] = []
        last = 0
        for i, seg in enumerate(segments):
            label = by_index.get(i, last)  # tiny segments inherit the previous speaker
            last = label
            out.append(replace(seg, speaker=speaker_label(label)))
        return out


class PyannoteDiarizer(Diarizer):
    """Optional neural diarization via ``pyannote.audio`` (needs torch + a HF token)."""

    def __init__(self, model: str = "pyannote/speaker-diarization-3.1", auth_token: str | None = None) -> None:
        try:
            from pyannote.audio import Pipeline  # lazy: heavy optional dependency
        except ImportError as e:
            raise RuntimeError(
                "pyannote.audio is not installed (pip install pyannote.audio torch) and requires a Hugging Face token"
            ) from e
        self._pipeline: Any = Pipeline.from_pretrained(model, use_auth_token=auth_token)

    def diarize(self, clip: AudioClip, segments: list[Segment]) -> list[Segment]:  # pragma: no cover - needs model
        import torch

        waveform = torch.from_numpy(clip.samples).unsqueeze(0)
        annotation = self._pipeline({"waveform": waveform, "sample_rate": clip.sample_rate})
        turns = [(t.start, t.end, spk) for t, _, spk in annotation.itertracks(yield_label=True)]
        names: dict[str, str] = {}
        out: list[Segment] = []
        for seg in segments:
            best, best_overlap = None, 0.0
            for start, end, spk in turns:
                overlap = min(seg.end, end) - max(seg.start, start)
                if overlap > best_overlap:
                    best, best_overlap = spk, overlap
            key = best or "unknown"
            names.setdefault(key, speaker_label(len(names)))
            out.append(replace(seg, speaker=names[key]))
        return out


def create_diarizer(meeting_config: MeetingConfig) -> Diarizer:
    """Build the configured diarizer, degrading to energy/noop when a backend is missing."""
    if meeting_config.diarization == "none":
        return NoopDiarizer()
    if meeting_config.diarization == "pyannote":
        try:
            return PyannoteDiarizer()
        except Exception as e:  # noqa: BLE001
            log.warning("pyannote unavailable (%s); using energy diarizer", e)
    return EnergyDiarizer()


def apply_known_speakers(segments: list[Segment], mapping: Mapping[str, str]) -> list[Segment]:
    """Rename generic labels using ``{\"Speaker 1\": \"Reddy\"}``; unknown labels are kept."""
    if not mapping:
        return list(segments)
    return [replace(s, speaker=mapping.get(s.speaker or "", s.speaker)) for s in segments]
