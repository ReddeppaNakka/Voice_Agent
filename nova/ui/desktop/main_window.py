"""The NOVA main window: sidebar + top bar + stacked pages, wired to the view model and worker."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QMainWindow, QStackedWidget, QVBoxLayout, QWidget

from nova.agent.events import EventType
from nova.logging.logger import get_logger
from nova.security.confirmation import ConfirmationRequest
from nova.ui.components.confirmation_dialog import ConfirmationDialog
from nova.ui.components.sidebar import PAGES, Sidebar
from nova.ui.components.topbar import TopBar
from nova.ui.desktop.bridge import ConfirmationGate, UiBridge, WorkerThread, make_confirmation_handler
from nova.ui.desktop.pages.conversations import ConversationsPage
from nova.ui.desktop.pages.dashboard import DashboardPage
from nova.ui.desktop.pages.diagnostics import DiagnosticsPage
from nova.ui.desktop.pages.documents import DocumentsPage
from nova.ui.desktop.pages.meetings import MeetingsPage
from nova.ui.desktop.pages.memory import MemoryPage
from nova.ui.desktop.pages.plugins import PluginsPage
from nova.ui.desktop.pages.settings import SettingsPage
from nova.ui.desktop.pages.tasks import TasksPage
from nova.ui.state.view_model import ChatMessage, HealthEntry, TimelineEntry, UiViewModel
from nova.ui.themes import get_theme, qss_for

log = get_logger(__name__)

HEALTH_POLL_MS = 5000
ONLINE_POLL_MS = 30000


class MainWindow(QMainWindow):
    """Owns the view model, the Qt bridge and the worker thread."""

    def __init__(self, container: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.container = container
        self.theme = get_theme(container.config.ui.theme)
        self.setWindowTitle("NOVA")
        self.resize(1380, 860)
        self.setMinimumSize(1080, 680)

        # ----------------------------------------------------------- state + threading
        self.vm = UiViewModel(
            container.events,
            mode=container.config.mode,
            online_label="LOCAL MODE" if not container.config.online.enabled else "ONLINE TOOLS AVAILABLE",
            model_name=container.config.llm.model,
            initial_health=container.diagnostics.health(),
        )
        self.bridge = UiBridge(self)
        self.vm.on_change.append(self.bridge.forward_change)
        self.bridge.event.connect(self._on_vm_change)
        self.bridge.response.connect(self._on_response)
        self.bridge.error.connect(self._on_worker_error)
        self.bridge.confirmation.connect(self._on_confirmation_gate)
        self.bridge.busy.connect(self._on_busy)
        self.worker = WorkerThread(lambda: container.orchestrator, self.bridge, self)
        self._always_allowed: set[str] = set()
        container.confirmations.set_handler(
            make_confirmation_handler(self.bridge, self._ask_confirmation, self._always_allowed)
        )

        # ----------------------------------------------------------- chrome
        central = QWidget()
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.sidebar = Sidebar()
        outer.addWidget(self.sidebar)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.topbar = TopBar(self.theme)
        column.addWidget(self.topbar)
        self.stack = QStackedWidget()
        column.addWidget(self.stack, 1)
        outer.addLayout(column, 1)
        self.setCentralWidget(central)

        # ----------------------------------------------------------- pages
        self.dashboard = DashboardPage(container, self.theme)
        self.pages: dict[str, QWidget] = {
            "dashboard": self.dashboard,
            "conversations": ConversationsPage(container),
            "memory": MemoryPage(container),
            "tasks": TasksPage(container),
            "meetings": MeetingsPage(container),
            "documents": DocumentsPage(container),
            "plugins": PluginsPage(container),
            "settings": SettingsPage(container, on_theme=self.apply_theme, on_online=self._set_online_enabled),
            "diagnostics": DiagnosticsPage(container),
        }
        for key, _title in PAGES:
            self.stack.addWidget(self.pages[key])
        self._titles = dict(PAGES)

        # ----------------------------------------------------------- wiring
        self.sidebar.page_selected.connect(self.show_page)
        self.sidebar.mode_selected.connect(self.set_mode)
        self.topbar.theme_toggled.connect(self._toggle_theme)
        self.dashboard.send_text.connect(self.send_text)
        self.dashboard.talk_requested.connect(self.start_voice_turn)
        self.dashboard.stop_requested.connect(self.interrupt)
        self.dashboard.task_completed.connect(self._complete_task)

        self.dashboard.apply_state(self.vm.state)
        self.topbar.set_mode(self.vm.state.mode)
        self.topbar.set_online_label(self.vm.state.online_label)
        self.topbar.set_model_name(self.vm.state.model_name)
        self.sidebar.set_mode(self.vm.state.mode)
        self.apply_theme(self.theme.name)
        self.show_page("dashboard")

        self._health_timer = QTimer(self)
        self._health_timer.setInterval(HEALTH_POLL_MS)
        self._health_timer.timeout.connect(self._poll_health)
        self._health_timer.start()
        self._online_timer = QTimer(self)
        self._online_timer.setInterval(ONLINE_POLL_MS)
        self._online_timer.timeout.connect(self._poll_online)
        self._online_timer.start()

        self.worker.start()
        self._poll_online()

    # ------------------------------------------------------------------ navigation / theme
    def show_page(self, key: str) -> None:
        page = self.pages.get(key)
        if page is None:
            return
        self.stack.setCurrentWidget(page)
        self.sidebar.set_active_page(key)
        self.topbar.set_title(self._titles.get(key, key.title()))
        refresh = getattr(page, "refresh", None)
        if callable(refresh):
            refresh()

    def apply_theme(self, name: str) -> None:
        self.theme = get_theme(name)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(qss_for(self.theme.name))
        self.topbar.set_theme(self.theme)
        self.dashboard.set_theme(self.theme)
        self.container.config.ui.theme = self.theme.name

    def _toggle_theme(self) -> None:
        self.apply_theme("light" if self.theme.name == "dark" else "dark")

    # ------------------------------------------------------------------ agent actions
    def send_text(self, text: str) -> None:
        """Typed input: record the user bubble and hand the text to the orchestrator."""
        self.vm.add_user_message(text)
        self.worker.submit_text(text)

    def start_voice_turn(self) -> None:
        """Push-to-talk: one listen -> respond cycle on the worker."""
        self.worker.submit_voice_turn()

    def interrupt(self) -> None:
        """Barge-in: stop speaking / cancel the current turn."""
        try:
            if self.container.is_loaded("orchestrator"):
                self.container.orchestrator.interrupt()
            else:
                self.container.state.request_cancel()
        except Exception as e:  # noqa: BLE001
            log.warning("interrupt failed: %s", e)

    def set_mode(self, mode: str) -> None:
        self.vm.set_mode(mode)

        def _apply() -> None:
            self.container.orchestrator.set_mode(mode)

        self.worker.submit_call(_apply)

    def _set_online_enabled(self, enabled: bool) -> None:
        try:
            self.container.online.set_enabled(enabled)
        except Exception as e:  # noqa: BLE001
            log.warning("online toggle failed: %s", e)
        self._poll_online()

    def _complete_task(self, task_id: int) -> None:
        try:
            self.container.repos.tasks.update_fields(task_id, status="done")
        except Exception as e:  # noqa: BLE001
            log.warning("could not complete task %s: %s", task_id, e)
        self.dashboard.refresh()

    # ------------------------------------------------------------------ polling
    def _poll_health(self) -> None:
        for h in self.container.diagnostics.health():
            current = self.vm.state.health.get(h.name)
            if current is None or (current.state, current.detail) != (h.state, h.detail):
                self.vm.set_health(h.name, h.state, h.detail, h.local)

    def _poll_online(self) -> None:
        self.worker.submit_call(self.container.online.mode_label, on_result="online_label_result")

    # ------------------------------------------------------------------ slots (UI thread)
    def _on_vm_change(self, change: dict) -> None:
        key = change.get("key")
        value = change.get("value")
        state = self.vm.state
        if key == "agent_state":
            self.dashboard.set_agent_state(str(value), state.state_text)
            if str(value) == "listening":
                self.dashboard.talk_button.setChecked(True)
            else:
                self.dashboard.talk_button.setChecked(False)
        elif key == "turn_started":
            self.dashboard.clear_timeline()
            self.dashboard.discard_streaming()
        elif key == "timeline" and isinstance(value, TimelineEntry):
            self.dashboard.add_timeline(value)
        elif key == "transcript":
            self.dashboard.set_transcript(str(value))
        elif key == "message" and isinstance(value, ChatMessage):
            self.dashboard.add_message(value)
        elif key == "message_updated" and isinstance(value, ChatMessage):
            self.dashboard.chat.update_last_citations(value.citations)
        elif key == "response_token":
            self.dashboard.update_streaming(str(value))
        elif key == "health" and isinstance(value, HealthEntry):
            self.dashboard.update_health(value)
        elif key == "mode":
            self.topbar.set_mode(str(value))
            self.sidebar.set_mode(str(value))
        elif key == "online_label":
            self.topbar.set_online_label(str(value))
        elif key == "online_label_result":
            if isinstance(value, str) and value:
                self.vm.set_online_label(value)
        elif key == "model_name":
            self.topbar.set_model_name(str(value))
        elif key == "error":
            if value:
                self.dashboard.discard_streaming()
                self.vm.add_system_message(f"Error: {value}")
        elif key == "reminder":
            self.vm.add_system_message(f"Reminder: {value}")
            self.dashboard.refresh()
        elif key == "event" and getattr(value, "type", None) in {EventType.INTERRUPTED, EventType.TOOL_DONE}:
            if value.type == EventType.INTERRUPTED:
                self.dashboard.discard_streaming()
            else:
                self.dashboard.refresh()

    def _on_response(self, data: dict) -> None:
        self.vm.apply_response(data)
        if self.vm.state.agent_state not in {"speaking", "listening"}:
            self.vm._set_state("idle")  # noqa: SLF001 - the window is the view model's owner

    def _on_worker_error(self, message: str) -> None:
        self.vm.add_system_message(f"Error: {message}")
        self.vm._set_state("idle")  # noqa: SLF001
        self.dashboard.set_busy(False)

    def _on_busy(self, busy: bool) -> None:
        self.dashboard.set_busy(busy)

    def _ask_confirmation(self, request: ConfirmationRequest):
        return ConfirmationDialog.ask(request, self.theme, self)

    def _on_confirmation_gate(self, gate: ConfirmationGate) -> None:
        gate.resolve(self._ask_confirmation(gate.request))

    # ------------------------------------------------------------------ lifecycle
    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self._health_timer.stop()
        self._online_timer.stop()
        self.interrupt()
        self.worker.stop()
        if not self.worker.wait(3000):
            self.worker.terminate()
        self.vm.close()
        super().closeEvent(event)


__all__ = ["MainWindow"]
