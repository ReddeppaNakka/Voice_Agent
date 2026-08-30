"""Audio output: sounddevice (callback stream), OS-level file player fallback, and mock."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from typing import Any

import numpy as np

from nova.app.config import AudioConfig
from nova.audio.audio_utils import AudioClip
from nova.logging.logger import get_logger

log = get_logger(__name__)


class Player(ABC):
    """Non-blocking audio player with immediate stop."""

    @abstractmethod
    def play(self, clip: AudioClip) -> None:
        """Start playing ``clip`` without blocking (stops any current playback first)."""

    @abstractmethod
    def stop(self) -> None:
        """Stop immediately."""

    @abstractmethod
    def wait(self, timeout: float | None = None) -> bool:
        """Block until playback ends; return False on timeout."""

    @property
    @abstractmethod
    def is_playing(self) -> bool:
        """True while audio is being output."""

    def close(self) -> None:
        """Release resources."""
        self.stop()


class SoundDevicePlayer(Player):
    """Plays through ``sounddevice.OutputStream`` with a callback so ``stop()`` is instant."""

    def __init__(self, output_device: int | str | None = None) -> None:
        self.output_device = output_device
        self._stream: Any = None
        self._done = threading.Event()
        self._done.set()
        self._lock = threading.Lock()

    def play(self, clip: AudioClip) -> None:
        try:
            import sounddevice as sd  # lazy: optional dependency
        except ImportError as e:  # pragma: no cover - environment dependent
            raise RuntimeError("sounddevice is not installed (pip install sounddevice)") from e
        self.stop()
        data = clip.samples.reshape(-1, 1).astype(np.float32)
        pos = {"i": 0}
        done = threading.Event()

        def callback(outdata: np.ndarray, frames: int, _time: Any, status: Any) -> None:
            i = pos["i"]
            chunk = data[i : i + frames]
            n = chunk.shape[0]
            outdata[:n] = chunk
            if n < frames:
                outdata[n:] = 0
                pos["i"] = data.shape[0]
                raise sd.CallbackStop
            pos["i"] = i + n

        def finished() -> None:
            done.set()

        stream = sd.OutputStream(
            samplerate=clip.sample_rate, channels=1, dtype="float32", device=self.output_device,
            callback=callback, finished_callback=finished,
        )
        with self._lock:
            self._stream = stream
            self._done = done
        stream.start()

    def stop(self) -> None:
        with self._lock:
            stream, self._stream = self._stream, None
            done = self._done
        if stream is not None:
            try:
                stream.abort()
                stream.close()
            except Exception as e:  # noqa: BLE001
                log.debug("player stop failed: %s", e)
        done.set()

    def wait(self, timeout: float | None = None) -> bool:
        ok = self._done.wait(timeout)
        if ok:
            with self._lock:
                stream, self._stream = self._stream, None
            if stream is not None:
                try:
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass
        return ok

    @property
    def is_playing(self) -> bool:
        return not self._done.is_set()


class FilePlayer(Player):
    """Fallback that writes a temp WAV and plays it with an OS tool in a background thread.

    Windows uses ``winsound`` (stopped with ``SND_PURGE``); macOS ``afplay``; Linux
    ``aplay``/``paplay`` (the subprocess is killed on ``stop()``).
    """

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._done = threading.Event()
        self._done.set()
        self._lock = threading.Lock()

    def _run(self, path: str, done: threading.Event) -> None:
        try:
            if sys.platform == "win32":
                import winsound

                winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_NODEFAULT)
            else:
                cmds = [["afplay", path]] if sys.platform == "darwin" else [["aplay", "-q", path], ["paplay", path]]
                for cmd in cmds:
                    try:
                        with self._lock:
                            self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        self._proc.wait()
                        break
                    except FileNotFoundError:
                        continue
        except Exception as e:  # noqa: BLE001
            log.warning("file playback failed: %s", e)
        finally:
            with self._lock:
                self._proc = None
            try:
                os.remove(path)
            except OSError:
                pass
            done.set()

    def play(self, clip: AudioClip) -> None:
        self.stop()
        fd, path = tempfile.mkstemp(suffix=".wav", prefix="nova_")
        os.close(fd)
        clip.save_wav(path)
        done = threading.Event()
        with self._lock:
            self._done = done
        self._thread = threading.Thread(target=self._run, args=(path, done), daemon=True, name="nova-fileplayer")
        self._thread.start()

    def stop(self) -> None:
        if sys.platform == "win32":
            try:
                import winsound

                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:  # noqa: BLE001
                pass
        with self._lock:
            proc = self._proc
        if proc is not None:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._done.set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._done.wait(timeout)

    @property
    def is_playing(self) -> bool:
        return not self._done.is_set()


class MockPlayer(Player):
    """Records played clips; optionally simulates real-time playback duration."""

    def __init__(self, simulate_duration: bool = False, speed: float = 1.0) -> None:
        self.played: list[AudioClip] = []
        self.stopped = 0
        self.simulate_duration = simulate_duration
        self.speed = speed
        self._done = threading.Event()
        self._done.set()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    def play(self, clip: AudioClip) -> None:
        self.stop()
        self.played.append(clip)
        if not self.simulate_duration:
            return
        self._cancel.clear()
        self._done.clear()
        duration = clip.duration_s / max(self.speed, 1e-6)

        def _run() -> None:
            self._cancel.wait(duration)
            self._done.set()

        self._thread = threading.Thread(target=_run, daemon=True, name="nova-mockplayer")
        self._thread.start()

    def stop(self) -> None:
        if not self._done.is_set():
            self.stopped += 1
        self._cancel.set()
        self._done.set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._done.wait(timeout)

    @property
    def is_playing(self) -> bool:
        return not self._done.is_set()


def create_player(audio_config: AudioConfig) -> Player:
    """Mock for the mock backend, otherwise sounddevice with a file-player fallback."""
    if audio_config.backend == "mock":
        return MockPlayer()
    try:
        import sounddevice  # noqa: F401  lazy probe

        return SoundDevicePlayer(output_device=audio_config.output_device)
    except ImportError:
        log.info("sounddevice not installed; using OS file player for output")
        return FilePlayer()


def play_blocking(player: Player, clip: AudioClip, timeout: float | None = None) -> None:
    """Convenience: play and wait (at most ``clip.duration_s + 2`` seconds by default)."""
    player.play(clip)
    player.wait(timeout if timeout is not None else clip.duration_s + 2.0)
    if player.is_playing:
        time.sleep(0)
