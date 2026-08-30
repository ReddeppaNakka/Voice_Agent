"""Dependency container: lazily builds and wires every subsystem.

Nothing heavy (Whisper, TTS, Ollama, embeddings) is loaded until first use, so the app
starts fast and one broken subsystem never prevents the others from working.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, Any

from nova.app.config import NovaConfig
from nova.app.online import OnlineStatus
from nova.logging.audit import AuditLog
from nova.logging.diagnostics import Diagnostics
from nova.logging.logger import get_logger, setup_logging
from nova.storage.database import Database
from nova.storage.repositories import (
    AuditRepository, CalendarRepository, ConversationRepository, DocumentRepository, JobRepository,
    MeetingRepository, MemoryRepository, NoteRepository, ReminderRepository, SettingsRepository,
    StudyRepository, TaskRepository, ToolExecutionRepository,
)
from nova.agent.events import EventBus, EventType
from nova.agent.agent_state import StateMachine
from nova.security.confirmation import ConfirmationBroker
from nova.security.permissions import PermissionManager
from nova.security.sandbox import CommandGuard, PathGuard
from nova.security.secrets import SecretStore
from nova.llm.model_router import ModelRouter
from nova.llm.prompt_manager import PromptManager
from nova.tools.registry import ToolRegistry

if TYPE_CHECKING:  # pragma: no cover
    from nova.agent.orchestrator import Orchestrator
    from nova.audio.recorder import Recorder
    from nova.audio.wake_word import WakeWordDetector
    from nova.memory.memory_store import MemoryStore
    from nova.memory.short_term import ShortTermMemory
    from nova.plugins.loader import PluginManager
    from nova.rag.service import RAGService
    from nova.speech.transcription import Transcriber
    from nova.tts.speaker import Speaker

log = get_logger(__name__)


@dataclass
class Repositories:
    conversations: ConversationRepository
    memories: MemoryRepository
    tasks: TaskRepository
    reminders: ReminderRepository
    notes: NoteRepository
    meetings: MeetingRepository
    documents: DocumentRepository
    tool_executions: ToolExecutionRepository
    audit: AuditRepository
    settings: SettingsRepository
    study: StudyRepository
    jobs: JobRepository
    calendar: CalendarRepository

    @classmethod
    def build(cls, db: Database) -> "Repositories":
        return cls(
            conversations=ConversationRepository(db), memories=MemoryRepository(db), tasks=TaskRepository(db),
            reminders=ReminderRepository(db), notes=NoteRepository(db), meetings=MeetingRepository(db),
            documents=DocumentRepository(db), tool_executions=ToolExecutionRepository(db),
            audit=AuditRepository(db), settings=SettingsRepository(db), study=StudyRepository(db),
            jobs=JobRepository(db), calendar=CalendarRepository(db),
        )


class Container:
    def __init__(self, config: NovaConfig, in_memory_db: bool = False) -> None:
        self.config = config
        self._in_memory_db = in_memory_db
        if not in_memory_db:
            config.paths.ensure()
        setup_logging(
            level=config.logging.level,
            logs_dir=None if in_memory_db else config.paths.logs_dir,
            json_logs=config.logging.json_logs,
            console=config.logging.console,
        )
        self.diagnostics = Diagnostics()
        self.events = EventBus()
        self.state = StateMachine()
        self._closed = False

    # ------------------------------------------------------------------ storage
    @cached_property
    def db(self) -> Database:
        db = Database(":memory:" if self._in_memory_db else self.config.paths.db_path)
        self.diagnostics.set_health("Database", "ready", f"schema v{db.version}")
        return db

    @cached_property
    def repos(self) -> Repositories:
        return Repositories.build(self.db)

    @cached_property
    def audit(self) -> AuditLog:
        return AuditLog(self.repos.audit)

    # ------------------------------------------------------------------ security
    @cached_property
    def secrets(self) -> SecretStore:
        return SecretStore()

    @cached_property
    def online(self) -> OnlineStatus:
        return OnlineStatus(self.config.online, self.diagnostics, self.events)

    @cached_property
    def permissions(self) -> PermissionManager:
        return PermissionManager(self.config.security, online_enabled=self.config.online.enabled)

    @cached_property
    def confirmations(self) -> ConfirmationBroker:
        return ConfirmationBroker()

    @cached_property
    def path_guard(self) -> PathGuard:
        extra = [self.config.paths.data_dir, self.config.paths.transcripts_dir]
        return PathGuard(self.config.security, extra_allowed=extra)

    @cached_property
    def command_guard(self) -> CommandGuard:
        return CommandGuard(self.config.security)

    # ------------------------------------------------------------------ llm
    @cached_property
    def llm(self) -> ModelRouter:
        router = ModelRouter.from_config(self.config.llm)
        return router

    @cached_property
    def prompts(self) -> PromptManager:
        return PromptManager(self.config.personality)

    # ------------------------------------------------------------------ speech / audio
    @cached_property
    def transcriber(self) -> "Transcriber":
        from nova.speech.transcription import create_transcriber

        return create_transcriber(self.config.whisper, self.diagnostics)

    @cached_property
    def speaker(self) -> "Speaker":
        from nova.tts.speaker import create_speaker

        return create_speaker(self.config, self.diagnostics, self.events, self.state)

    @cached_property
    def recorder(self) -> "Recorder":
        from nova.audio.recorder import create_recorder

        return create_recorder(self.config, self.diagnostics, self.events)

    @cached_property
    def wake_word(self) -> "WakeWordDetector":
        from nova.audio.wake_word import create_wake_word_detector

        return create_wake_word_detector(self.config, self)

    # ------------------------------------------------------------------ memory / rag
    @cached_property
    def memory(self) -> "MemoryStore":
        from nova.memory.memory_store import MemoryStore

        return MemoryStore(self.config.memory, self.repos.memories, self.llm)

    @cached_property
    def short_term(self) -> "ShortTermMemory":
        from nova.memory.short_term import ShortTermMemory

        return ShortTermMemory(max_messages=self.config.memory.max_short_term_messages)

    @cached_property
    def rag(self) -> "RAGService":
        from nova.rag.service import RAGService

        return RAGService(self.config, self.repos.documents, self.memory.embedder, self.path_guard)

    # ------------------------------------------------------------------ tools / plugins / agent
    @cached_property
    def tools(self) -> ToolRegistry:
        from nova.tools.builtin import core_tools

        registry = ToolRegistry()
        registry.register_many(core_tools(self.config), origin="core")
        try:
            loaded = self.plugins.load_all(registry)
            if loaded:
                log.info("plugins loaded: %s", ", ".join(loaded))
        except Exception as e:  # noqa: BLE001
            log.warning("plugin loading failed: %s", e)
        return registry

    @cached_property
    def plugins(self) -> "PluginManager":
        from nova.plugins.loader import PluginManager

        return PluginManager(self.config, self.permissions)

    @cached_property
    def orchestrator(self) -> "Orchestrator":
        from nova.agent.orchestrator import Orchestrator

        return Orchestrator(self)

    # ------------------------------------------------------------------ lifecycle helpers
    def is_loaded(self, name: str) -> bool:
        return name in self.__dict__

    def set_health(self, name: str, state: str, detail: str = "", local: bool = True) -> None:
        self.diagnostics.set_health(name, state, detail, local)  # type: ignore[arg-type]
        self.events.publish(EventType.HEALTH, name=name, state=state, detail=detail, local=local)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for name in ("speaker", "recorder", "wake_word"):
            obj: Any = self.__dict__.get(name)
            if obj is not None and hasattr(obj, "close"):
                try:
                    obj.close()
                except Exception as e:  # noqa: BLE001
                    log.debug("close %s failed: %s", name, e)
        llm: Any = self.__dict__.get("llm")
        if llm is not None and hasattr(llm.provider, "close"):
            try:
                llm.provider.close()
            except Exception:  # noqa: BLE001
                pass
        if "db" in self.__dict__:
            self.db.close()
        log.info("container closed")
