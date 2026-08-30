import numpy as np

from nova.audio.audio_utils import AudioClip, concat, resample, rms, stretch


def test_wav_round_trip(tmp_path):
    clip = AudioClip.tone(0.5, 440.0, sr=16000, amplitude=0.5)
    path = clip.save_wav(tmp_path / "sub" / "tone.wav")
    loaded = AudioClip.load_wav(path)
    assert loaded.sample_rate == 16000
    assert len(loaded) == len(clip)
    assert np.max(np.abs(loaded.samples - clip.samples)) < 1e-3
    assert abs(loaded.duration_s - 0.5) < 1e-6


def test_int16_conversion_clips():
    clip = AudioClip(np.array([2.0, -2.0, 0.0], dtype=np.float32), 8000)
    pcm = clip.to_int16()
    assert pcm.dtype == np.int16
    assert pcm[0] == 32767 and pcm[1] == -32767 and pcm[2] == 0


def test_int16_input_is_normalised():
    clip = AudioClip(np.array([32767, 0], dtype=np.int16), 8000)
    assert clip.samples.dtype == np.float32
    assert abs(clip.samples[0] - 1.0) < 1e-4


def test_rms_and_silence():
    assert rms(np.zeros(10, dtype=np.float32)) == 0.0
    assert AudioClip.silence(1.0, 8000).rms == 0.0
    assert abs(AudioClip.tone(1.0, 100.0, sr=8000, amplitude=1.0).rms - 0.7071) < 0.01


def test_resample_and_concat_and_stretch():
    clip = AudioClip.tone(1.0, 200.0, sr=16000)
    down = resample(clip, 8000)
    assert down.sample_rate == 8000 and abs(down.duration_s - 1.0) < 1e-3
    joined = concat([clip, down])
    assert joined.sample_rate == 16000 and abs(joined.duration_s - 2.0) < 1e-3
    faster = stretch(clip, 2.0)
    assert abs(faster.duration_s - 0.5) < 1e-3
