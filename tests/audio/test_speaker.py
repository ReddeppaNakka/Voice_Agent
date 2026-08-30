import threading
import time

from nova.agent.agent_state import AgentState, StateMachine
from nova.agent.events import EventBus, EventType
from nova.app.config import NovaConfig
from nova.audio.playback import MockPlayer
from nova.logging.diagnostics import Diagnostics
from nova.tts.engine import NullTTS, TTSEngine
from nova.tts.factory import create_tts
from nova.tts.mock import MockTTS
from nova.tts.speaker import VOICE_FAILED_MESSAGE, Speaker, create_speaker


def make_speaker(simulate=False, seconds_per_char=0.005, tts=None):
    events = EventBus()
    log = []
    events.subscribe(lambda e: log.append(e.type))
    state = StateMachine()
    spk = Speaker(tts or MockTTS(seconds_per_char=seconds_per_char), MockPlayer(simulate_duration=simulate),
                  events=events, state=state)
    return spk, log, state


def test_say_speaks_sentences_in_order():
    spk, log, state = make_speaker()
    spk.say("Hello there. How are you today? I am fine.")
    assert spk.wait(5)
    assert spk.tts.spoken == ["Hello there.", "How are you today?", "I am fine."]
    assert len(spk.player.played) == 3
    assert log[0] == EventType.SPEAKING and log[-1] == EventType.SPEAK_DONE
    assert state.state == AgentState.IDLE and not spk.is_speaking
    spk.close()


def test_stop_clears_queue_and_publishes_interrupted():
    spk, log, state = make_speaker(simulate=True, seconds_per_char=0.05)  # ~2s per sentence
    spk.say("First sentence is long enough. Second sentence is long enough. Third one is long enough.")
    deadline = time.time() + 2
    while not spk.player.played and time.time() < deadline:
        time.sleep(0.01)
    assert spk.is_speaking and state.state == AgentState.SPEAKING
    spk.stop()
    assert spk.wait(2)
    assert not spk.is_speaking
    assert EventType.INTERRUPTED in log
    assert state.cancel.is_set()
    assert state.state == AgentState.IDLE
    time.sleep(0.1)
    assert len(spk.player.played) < 3  # the remaining sentences were dropped
    spk.close()


def test_say_sentences_streams_before_input_finishes():
    spk, log, _ = make_speaker()
    gate = threading.Event()

    def sentences():
        yield "First sentence ready now."
        gate.wait(3)
        yield "Second sentence arrives later."

    t = threading.Thread(target=spk.say_sentences, args=(sentences(),))
    t.start()
    deadline = time.time() + 2
    while len(spk.player.played) < 1 and time.time() < deadline:
        time.sleep(0.01)
    assert len(spk.player.played) == 1  # first sentence played while second not yet produced
    gate.set()
    t.join(3)
    assert spk.wait(3)
    assert spk.tts.spoken == ["First sentence ready now.", "Second sentence arrives later."]
    spk.close()


def test_tts_failure_publishes_error_and_continues():
    spk, log, _ = make_speaker(tts=MockTTS(fail=True))
    errors = []
    spk.events.subscribe(lambda e: errors.append(e.payload["message"]), EventType.ERROR)
    spk.say("This will fail to speak.")
    assert spk.wait(3)
    assert errors == [VOICE_FAILED_MESSAGE]
    spk.close()


def test_create_tts_falls_back_to_mock_when_piper_missing(monkeypatch):
    import nova.tts.factory as factory

    monkeypatch.setattr(factory.sys, "platform", "linux")  # skip the SAPI fallback on Windows
    diag = Diagnostics()
    cfg = NovaConfig.mock(tts={"engine": "piper"})
    engine = create_tts(cfg, diag)
    assert isinstance(engine, TTSEngine)
    assert engine.local
    if not isinstance(engine, MockTTS):  # pyttsx3 happens to be installed
        assert engine.name == "pyttsx3"
    health = {h.name: h for h in diag.health()}
    assert "TTS" in health


def test_create_tts_none_and_mock():
    diag = Diagnostics()
    assert isinstance(create_tts(NovaConfig.mock(tts={"engine": "none"}), diag), NullTTS)
    assert isinstance(create_tts(NovaConfig.mock(), diag), MockTTS)
    assert {h.name: h.state for h in diag.health()}["TTS"] == "ready"


def test_create_speaker_from_container_style_factory():
    diag = Diagnostics()
    spk = create_speaker(NovaConfig.mock(tts={"speed": 1.5}), diag, EventBus(), StateMachine())
    assert isinstance(spk.player, MockPlayer)
    spk.say("Speed changes duration of this clip.")
    assert spk.wait(3)
    played = spk.player.played[0]
    expected = max(0.02, len("Speed changes duration of this clip.") * 0.005) / 1.5
    assert abs(played.duration_s - expected) < 0.01
    spk.close()
