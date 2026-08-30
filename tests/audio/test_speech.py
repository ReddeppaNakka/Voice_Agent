import numpy as np
import pytest

from nova.app.config import MeetingConfig, NovaConfig, WhisperConfig
from nova.audio.audio_utils import AudioClip, concat
from nova.logging.diagnostics import Diagnostics
from nova.speech.language_detector import detect_language
from nova.speech.speaker_detection import (
    EnergyDiarizer, NoopDiarizer, apply_known_speakers, create_diarizer,
)
from nova.speech.transcription import (
    MockTranscriber, Segment, TranscriptionUnavailable, UnavailableTranscriber, create_transcriber,
)


def test_mock_transcriber_queue():
    t = MockTranscriber(["hello", "world"])
    clip = AudioClip.silence(0.5)
    assert t.transcribe(clip).text == "hello"
    t.push("again")
    assert t.transcribe(clip).text == "world"
    r = t.transcribe(clip)
    assert r.text == "again" and r.duration_s == 0.5 and r.segments[0].end == 0.5
    assert t.transcribe(clip).text == "" and t.transcribe(clip).is_empty
    assert t.is_ready()


def test_create_transcriber_mock_and_unavailable():
    diag = Diagnostics()
    assert isinstance(create_transcriber(WhisperConfig(engine="mock"), diag), MockTranscriber)
    for engine in ("openai", "faster"):
        t = create_transcriber(WhisperConfig(engine=engine), diag)
        if isinstance(t, UnavailableTranscriber):
            assert not t.is_ready()
            with pytest.raises(TranscriptionUnavailable, match="Speech recognition is unavailable"):
                t.transcribe(AudioClip.silence(0.1))
            assert any(h.name == "Whisper" and h.state == "unavailable" for h in diag.health())
        else:  # library happens to be installed
            assert any(h.name == "Whisper" and h.state == "loading" for h in diag.health())


@pytest.mark.parametrize(
    "text,code,mixed",
    [
        ("What time is it today?", "en", False),
        ("రేపు మీటింగ్ ఉంది", "te", False),
        ("कल मीटिंग है", "hi", False),
        ("repu meeting undi, remind cheyali", "te", True),
        ("kal meeting hai, remind karna", "hi", True),
        ("nenu repu office ki vellali", "te", False),
        ("enna time irukku?", "ta", True),
        ("", "en", False),
    ],
)
def test_detect_language(text, code, mixed):
    info = detect_language(text)
    assert info.code == code
    assert info.is_code_mixed is mixed
    if mixed:
        assert info.mixed_with == "en"


def test_energy_diarizer_two_tones():
    sr = 16000
    a = AudioClip.tone(1.0, 120.0, sr=sr, amplitude=0.3)
    b = AudioClip.tone(1.0, 300.0, sr=sr, amplitude=0.3)
    # make the timbres differ too: add a harmonic to b
    b = AudioClip(b.samples + 0.15 * np.sin(2 * np.pi * 2400.0 * np.arange(len(b)) / sr), sr)
    clip = concat([a, b, a, b])
    segs = [Segment(i * 1.0, (i + 1) * 1.0, f"seg {i}") for i in range(4)]
    out = EnergyDiarizer().diarize(clip, segs)
    labels = [s.speaker for s in out]
    assert labels[0] == "Speaker 1"
    assert labels == ["Speaker 1", "Speaker 2", "Speaker 1", "Speaker 2"]
    named = apply_known_speakers(out, {"Speaker 1": "Reddy"})
    assert named[0].speaker == "Reddy" and named[1].speaker == "Speaker 2"


def test_noop_and_factory():
    segs = [Segment(0, 1, "a"), Segment(1, 2, "b")]
    assert {s.speaker for s in NoopDiarizer().diarize(AudioClip.silence(2), segs)} == {"Speaker 1"}
    assert isinstance(create_diarizer(MeetingConfig(diarization="none")), NoopDiarizer)
    assert isinstance(create_diarizer(MeetingConfig(diarization="energy")), EnergyDiarizer)
    assert isinstance(create_diarizer(MeetingConfig(diarization="pyannote")), EnergyDiarizer)
