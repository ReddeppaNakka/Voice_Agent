"""The Speaker: a background worker that synthesises and plays sentences in order.

Streaming: ``say_sentences`` accepts an iterator, so the first sentence starts playing
while the LLM is still producing later ones.  ``stop()`` is immediate (barge-in).
"""
from __future__ import annotations

import queue
import threading
from typing import Iterable

from nova.agent.agent_state import AgentState, StateMachine
from nova.agent.events import EventBus, EventType
from nova.app.config import NovaConfig
from nova.audio.audio_utils import AudioClip, stretch
from nova.audio.playback import MockPlayer, Player, create_player
from nova.llm.streaming import sentence_chunks
from nova.logging.diagnostics import Diagnostics
from nova.logging.logger import get_logger
from nova.tts.engine import TTSEngine
from nova.tts.factory import create_tts

log = get_logger(__name__)

VOICE_FAILED_MESSAGE = "Voice output failed. I can still show the response as text."

_END_OF_UTTERANCE = object()


class Speaker:
    """Queue-driven TTS playback with interruption support."""

    def __init__(
        self,
        tts: TTSEngine,
        player: Player,
        *,
        events: EventBus | None = None,
        state: StateMachine | None = None,
        diagnostics: Diagnostics | None = None,
        speed: float = 1.0,
    ) -> None:
        self.tts = tts
        self.player = player
        self.events = events or EventBus()
        self.state = state or StateMachine()
        self.diagnostics = diagnostics or Diagnostics()
        self.speed = float(speed)
        self._queue: "queue.Queue[object]" = queue.Queue()
        self._idle = threading.Event()
        self._idle.set()
        self._speaking = False
        self._stop_requested = threading.Event()
        self._closed = False
        self._generation = 0
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._worker, daemon=True, name="nova-speaker")
        self._thread.start()

    # ------------------------------------------------------------------ public api
    @property
    def is_speaking(self) -> bool:
        """True while an utterance is queued or being played."""
        return not self._idle.is_set()

    def say(self, text: str) -> None:
        """Speak ``text`` (split into sentences) after anything already queued."""
        if self._closed or not text or not text.strip():
            return
        self.say_sentences(sentence_chunks(iter([text])))

    def say_sentences(self, sentences: Iterable[str]) -> None:
        """Enqueue sentences as they arrive; playback of the first starts immediately."""
        if self._closed:
            return
        with self._lock:
            gen = self._generation
        for sentence in sentences:
            if self._generation != gen:
                return  # stopped while streaming: drop the rest
            if sentence and sentence.strip():
                self._idle.clear()
                self._queue.put((gen, sentence.strip()))
        self._queue.put((gen, _END_OF_UTTERANCE))

    def stop(self) -> None:
        """Interrupt immediately: clear the queue, stop audio, publish INTERRUPTED."""
        with self._lock:
            self._generation += 1
        self._stop_requested.set()
        drained = 0
        while True:
            try:
                self._queue.get_nowait()
                drained += 1
            except queue.Empty:
                break
        self.player.stop()
        was_speaking = self._speaking or drained > 0 or not self._idle.is_set()
        self._speaking = False
        self.state.request_cancel()
        if was_speaking:
            self.events.publish(EventType.INTERRUPTED)
        if self.state.state == AgentState.SPEAKING:
            self.state.set(AgentState.IDLE)
        self._idle.set()
        self._stop_requested.clear()

    def wait(self, timeout: float | None = None) -> bool:
        """Block until everything queued has been spoken; False on timeout."""
        return self._idle.wait(timeout)

    def close(self) -> None:
        """Stop and shut the worker down."""
        if self._closed:
            return
        self._closed = True
        self.stop()
        self._queue.put(None)
        self._thread.join(timeout=2.0)
        try:
            self.player.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.tts.close()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ worker
    def _synthesize(self, text: str) -> AudioClip | None:
        with self.diagnostics.timer("tts.synthesize"):
            clip = self.tts.synthesize(text)
        if clip is not None and abs(self.speed - 1.0) > 1e-3:
            clip = stretch(clip, self.speed)
        return clip

    def _worker(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            gen, payload = item  # type: ignore[misc]
            if gen != self._generation:
                continue  # stale (stopped) utterance
            if payload is _END_OF_UTTERANCE:
                if self._speaking:
                    self._speaking = False
                    self.events.publish(EventType.SPEAK_DONE)
                    if self.state.state == AgentState.SPEAKING:
                        self.state.set(AgentState.IDLE)
                if self._queue.empty():
                    self._idle.set()
                continue
            text = str(payload)
            try:
                clip = self._synthesize(text)
            except Exception as e:  # noqa: BLE001
                log.warning("TTS failed: %s", e)
                self.events.publish(EventType.ERROR, message=VOICE_FAILED_MESSAGE, detail=str(e), source="tts")
                continue
            if clip is None or gen != self._generation:
                continue
            if not self._speaking:
                self._speaking = True
                self.state.set(AgentState.SPEAKING)
                self.events.publish(EventType.SPEAKING, text=text)
            self.events.publish(EventType.RESPONSE_SENTENCE, text=text, spoken=True)
            try:
                self.player.play(clip)
                self.player.wait(clip.duration_s + 5.0)
            except Exception as e:  # noqa: BLE001
                log.warning("playback failed: %s", e)
                self.events.publish(EventType.ERROR, message=VOICE_FAILED_MESSAGE, detail=str(e), source="player")


def create_speaker(config: NovaConfig, diagnostics: Diagnostics, events: EventBus, state: StateMachine) -> Speaker:
    """Factory used by the dependency container."""
    tts = create_tts(config, diagnostics)
    player: Player = MockPlayer() if config.audio.backend == "mock" else create_player(config.audio)
    return Speaker(tts, player, events=events, state=state, diagnostics=diagnostics, speed=config.tts.speed)
