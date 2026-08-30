import threading

import numpy as np

from nova.agent.events import EventBus, EventType
from nova.app.config import NovaConfig
from nova.audio.audio_utils import AudioClip, concat
from nova.audio.microphone import MockMicrophone
from nova.audio.recorder import MockRecorder, Recorder, create_recorder
from nova.audio.vad import EnergyVAD, create_vad
from nova.logging.diagnostics import Diagnostics

SR = 16000


def speech(seconds: float) -> AudioClip:
    return AudioClip.tone(seconds, 220.0, sr=SR, amplitude=0.3)


def make_recorder(*clips: AudioClip, **kw) -> Recorder:
    mic = MockMicrophone(list(clips), sample_rate=SR, max_silence_frames=200)
    params = dict(sample_rate=SR, chunk_ms=30, silence_timeout=0.3, max_recording_seconds=5.0,
                  min_speech_duration=0.3, pre_roll_ms=90)
    params.update(kw)
    return Recorder(mic, EnergyVAD(0.01), **params)


def test_energy_vad_threshold_and_noise_floor():
    vad = EnergyVAD(threshold=0.01)
    assert not vad.is_speech(np.zeros(480, dtype=np.float32))
    assert vad.is_speech(speech(0.03).samples)
    # a persistent hum below threshold is absorbed into the noise floor
    hum = AudioClip.tone(0.03, 50.0, sr=SR, amplitude=0.005).samples
    for _ in range(50):
        vad.is_speech(hum)
    assert vad.noise_floor > 0
    assert not vad.is_speech(hum)


def test_create_vad_falls_back_to_energy():
    cfg = NovaConfig.mock(vad={"engine": "webrtc"})
    vad = create_vad(cfg.vad)
    assert isinstance(vad, EnergyVAD)


def test_recorder_speech_then_silence_returns_clip():
    events = EventBus()
    seen = []
    events.subscribe(lambda e: seen.append(e.type), EventType.LISTENING)
    rec = make_recorder(concat([AudioClip.silence(0.2, SR), speech(1.0), AudioClip.silence(1.0, SR)]))
    rec.events = events
    clip = rec.record()
    assert clip is not None
    assert 1.0 <= clip.duration_s <= 1.6  # speech + pre-roll + silence tail
    assert clip.rms > 0.05
    assert seen == [EventType.LISTENING]


def test_recorder_pure_silence_returns_none():
    rec = make_recorder(AudioClip.silence(1.0, SR))
    assert rec.record() is None
    assert rec.diagnostics.summary()[0].name == "audio.record"


def test_recorder_short_blip_is_rejected():
    rec = make_recorder(concat([speech(0.1), AudioClip.silence(1.0, SR)]))
    assert rec.record() is None


def test_recorder_max_duration_cap():
    rec = make_recorder(speech(10.0), max_recording_seconds=2.0)
    clip = rec.record()
    assert clip is not None
    assert abs(clip.duration_s - 2.0) < 0.1


def test_recorder_cancel_event():
    cancel = threading.Event()
    cancel.set()
    rec = make_recorder(speech(1.0))
    assert rec.record(cancel) is None


def test_record_fixed_and_close():
    rec = make_recorder(speech(0.5))
    clip = rec.record_fixed(1.0)
    assert abs(clip.duration_s - 1.0) < 0.05
    rec.close()
    assert rec.microphone.closed


def test_mock_recorder_and_factory():
    diag = Diagnostics()
    rec = create_recorder(NovaConfig.mock(), diag, EventBus())
    assert isinstance(rec, MockRecorder)
    assert rec.record() is None
    rec.push(speech(0.5))
    assert rec.record() is not None
    assert any(h.name == "Microphone" and h.state == "ready" for h in diag.health())
