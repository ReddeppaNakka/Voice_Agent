"""Application lifecycle: startup preflight, background services, graceful shutdown."""
from __future__ import annotations

import signal
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from nova.agent.agent_state import AgentState
from nova.app.config import NovaConfig
from nova.app.dependency_container import Container
from nova.logging.logger import get_logger

log = get_logger(__name__)


@dataclass
class PreflightReport:
    issues: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues


class Application:
    """Owns the container and background services for one NOVA process."""

    def __init__(self, config: NovaConfig, in_memory_db: bool = False) -> None:
        self.config = config
        self.container = Container(config, in_memory_db=in_memory_db)
        self._services: list[Any] = []
        self._shutdown_hooks: list[Callable[[], None]] = []
        self._stopping = threading.Event()

    # ------------------------------------------------------------------ startup
    def preflight(self, check_models: bool = True) -> PreflightReport:
        """Cheap health checks; nothing heavy is loaded."""
        c = self.container
        report = PreflightReport()
        c.db  # opens the database & applies migrations
        cfg = self.config

        if cfg.llm.provider == "ollama":
            provider = c.llm.provider
            if provider.is_available():
                models = provider.list_models()
                has = any(m == cfg.llm.model or m.split(":")[0] == cfg.llm.model for m in models)
                c.set_health("Ollama", "ready", f"{cfg.llm.model}" + ("" if has else " (not pulled)"))
                if check_models and models and not has:
                    report.issues.append(f"Model '{cfg.llm.model}' is not pulled. Run: ollama pull {cfg.llm.model}")
            else:
                c.set_health("Ollama", "unavailable", "not running")
                report.issues.append("Local AI model is not running. Start Ollama (ollama serve).")
        else:
            c.set_health("Ollama", "ready", "mock provider")

        if cfg.whisper.engine == "mock":
            c.set_health("Whisper", "ready", "mock")
        else:
            mod = "whisper" if cfg.whisper.engine == "openai" else "faster_whisper"
            try:
                __import__(mod)
                c.set_health("Whisper", "loading", f"{cfg.whisper.model} (lazy)")
            except ImportError:
                c.set_health("Whisper", "unavailable", f"{mod} not installed")
                report.issues.append(f"Speech recognition is unavailable: pip install {'openai-whisper' if mod == 'whisper' else 'faster-whisper'}")

        if cfg.tts.engine in ("mock", "none"):
            c.set_health("TTS", "ready" if cfg.tts.engine == "mock" else "disabled", cfg.tts.engine)
        else:
            c.set_health("TTS", "loading", f"{cfg.tts.engine} (lazy)")

        if cfg.audio.backend == "mock":
            c.set_health("Microphone", "ready", "mock")
        else:
            try:
                __import__("sounddevice")
                c.set_health("Microphone", "loading", "lazy")
            except ImportError:
                c.set_health("Microphone", "unavailable", "sounddevice not installed")
                report.issues.append("Microphone support missing: pip install sounddevice")

        c.set_health("Wake Word", "ready" if cfg.wake_word.enabled else "disabled", ", ".join(cfg.wake_word.words))
        c.set_health("Vision", "ready" if cfg.vision.enabled else "disabled", cfg.llm.vision_model)
        c.set_health("Memory", "ready" if cfg.memory.enabled else "disabled", cfg.memory.embedding_provider)
        if cfg.online.enabled:
            c.online.is_connected(force=True)
            report.notes.append("Online tools are ENABLED — web search, weather and news may contact the internet.")
        else:
            report.notes.append("LOCAL MODE — no data leaves this machine.")
        return report

    def start_services(self) -> None:
        c = self.container
        try:
            from nova.agent.reminder_scheduler import ReminderScheduler

            scheduler = ReminderScheduler(c.repos.reminders, c.events)
            scheduler.start()
            self._services.append(scheduler)
        except Exception as e:  # noqa: BLE001
            log.warning("reminder scheduler not started: %s", e)
        c.tools  # register tools + plugins eagerly so the UI can list them
        c.orchestrator

    def install_signal_handlers(self) -> None:
        def _handler(signum, frame):  # noqa: ANN001
            log.info("signal %s received — shutting down", signum)
            self.shutdown()
            raise KeyboardInterrupt

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, _handler)
            except (ValueError, OSError):  # not main thread / unsupported
                pass

    def on_shutdown(self, hook: Callable[[], None]) -> None:
        self._shutdown_hooks.append(hook)

    # ------------------------------------------------------------------ shutdown
    def shutdown(self) -> None:
        if self._stopping.is_set():
            return
        self._stopping.set()
        c = self.container
        c.state.set(AgentState.SHUTTING_DOWN)
        c.state.request_cancel()
        for hook in self._shutdown_hooks:
            try:
                hook()
            except Exception as e:  # noqa: BLE001
                log.debug("shutdown hook failed: %s", e)
        for svc in self._services:
            try:
                svc.stop()
            except Exception as e:  # noqa: BLE001
                log.debug("service stop failed: %s", e)
        if c.is_loaded("orchestrator"):
            try:
                c.orchestrator.close()
            except Exception:  # noqa: BLE001
                pass
        c.close()
        log.info("NOVA stopped")

    def __enter__(self) -> "Application":
        return self

    def __exit__(self, *exc: object) -> None:
        self.shutdown()
