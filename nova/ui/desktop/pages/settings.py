"""Settings page: a form bound to the live ``NovaConfig``; Save writes ``config.yaml``."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QLabel, QLineEdit, QPushButton, QScrollArea, QWidget,
)

from nova.app.config import PROJECT_ROOT
from nova.ui.desktop.pages.common import BasePage, button_row

WHISPER_SIZES = ("tiny", "base", "small", "medium", "large", "large-v3")
TTS_ENGINES = ("piper", "pyttsx3", "sapi", "gtts", "mock", "none")


def save_config_yaml(config: Any, path: Path | None = None) -> Path:
    """Dump ``config.model_dump(mode="json")`` to ``config.yaml`` and return the path."""
    import yaml

    target = path or (PROJECT_ROOT / "config.yaml")
    data = config.model_dump(mode="json")
    target.write_text(yaml.safe_dump(data, sort_keys=False, default_flow_style=False), encoding="utf-8")
    return target


class SettingsPage(BasePage):
    """Emits nothing; the main window reads ``theme_changed`` via the callback passed in."""

    title = "Settings"

    def __init__(self, container: Any, on_theme: Callable[[str], None], on_online: Callable[[bool], None], parent: QWidget | None = None) -> None:
        super().__init__(container, parent)
        self._on_theme = on_theme
        self._on_online = on_online
        cfg = container.config
        self.header("Settings", "Changes are written to config.yaml. Model and audio changes need a restart to apply.")

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QFrame()
        form = QFormLayout(body)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)

        def section(title: str) -> None:
            lbl = QLabel(title.upper())
            lbl.setProperty("role", "section")
            form.addRow(lbl)

        section("Personality")
        self.persona_name = QLineEdit(cfg.personality.name)
        self.user_name = QLineEdit(cfg.personality.user_name)
        form.addRow("Assistant name", self.persona_name)
        form.addRow("Your name", self.user_name)

        section("Models")
        self.llm_model = QLineEdit(cfg.llm.model)
        self.vision_model = QLineEdit(cfg.llm.vision_model)
        self.embedding_model = QLineEdit(cfg.llm.embedding_model)
        self.llm_host = QLineEdit(cfg.llm.host)
        form.addRow("Chat model (Ollama)", self.llm_model)
        form.addRow("Vision model", self.vision_model)
        form.addRow("Embedding model", self.embedding_model)
        form.addRow("Ollama host", self.llm_host)

        section("Speech recognition")
        self.whisper_size = QComboBox()
        self.whisper_size.addItems(WHISPER_SIZES)
        self.whisper_size.setCurrentText(cfg.whisper.model)
        self.whisper_lang = QLineEdit(cfg.whisper.language)
        form.addRow("Whisper model size", self.whisper_size)
        form.addRow("Language (auto or ISO code)", self.whisper_lang)

        section("Text to speech")
        self.tts_engine = QComboBox()
        self.tts_engine.addItems(TTS_ENGINES)
        self.tts_engine.setCurrentText(cfg.tts.engine)
        self.tts_voice = QLineEdit(cfg.tts.voice)
        self.tts_speed = QDoubleSpinBox()
        self.tts_speed.setRange(0.5, 2.0)
        self.tts_speed.setSingleStep(0.05)
        self.tts_speed.setValue(cfg.tts.speed)
        form.addRow("Engine", self.tts_engine)
        form.addRow("Voice", self.tts_voice)
        form.addRow("Speed", self.tts_speed)

        section("Wake word")
        self.wake_enabled = QCheckBox("Enable wake word")
        self.wake_enabled.setChecked(cfg.wake_word.enabled)
        self.wake_words = QLineEdit(", ".join(cfg.wake_word.words))
        form.addRow(self.wake_enabled)
        form.addRow("Wake words (comma separated)", self.wake_words)

        section("Voice activity detection")
        self.vad_threshold = QDoubleSpinBox()
        self.vad_threshold.setDecimals(3)
        self.vad_threshold.setRange(0.0, 1.0)
        self.vad_threshold.setSingleStep(0.005)
        self.vad_threshold.setValue(cfg.vad.threshold)
        self.vad_silence = QDoubleSpinBox()
        self.vad_silence.setRange(0.2, 10.0)
        self.vad_silence.setSingleStep(0.1)
        self.vad_silence.setValue(cfg.vad.silence_timeout)
        self.vad_max = QDoubleSpinBox()
        self.vad_max.setRange(5.0, 300.0)
        self.vad_max.setValue(cfg.vad.max_recording_seconds)
        form.addRow("Energy threshold", self.vad_threshold)
        form.addRow("Silence timeout (s)", self.vad_silence)
        form.addRow("Max recording (s)", self.vad_max)

        section("Online tools")
        self.online_enabled = QCheckBox("Allow optional online tools (weather, search, news)")
        self.online_enabled.setChecked(cfg.online.enabled)
        form.addRow(self.online_enabled)
        self.default_location = QLineEdit(cfg.online.default_location)
        form.addRow("Default location", self.default_location)

        section("Appearance")
        self.theme = QComboBox()
        self.theme.addItems(["dark", "light"])
        self.theme.setCurrentText(cfg.ui.theme)
        self.show_timeline = QCheckBox("Show tool execution timeline")
        self.show_timeline.setChecked(cfg.ui.show_timeline)
        form.addRow("Theme", self.theme)
        form.addRow(self.show_timeline)

        scroll.setWidget(body)
        self.layout_.addWidget(scroll, 1)

        save = QPushButton("Save to config.yaml")
        save.setProperty("kind", "primary")
        save.clicked.connect(self.save)
        reload = QPushButton("Discard changes")
        reload.clicked.connect(self.refresh)
        self.layout_.addLayout(button_row(save, reload))
        self.restart_note = QLabel("")
        self.restart_note.setProperty("role", "muted")
        self.layout_.addWidget(self.restart_note)
        self.layout_.addWidget(self._status)

    # ------------------------------------------------------------------ data binding
    def refresh(self) -> None:
        cfg = self.container.config
        self.persona_name.setText(cfg.personality.name)
        self.user_name.setText(cfg.personality.user_name)
        self.llm_model.setText(cfg.llm.model)
        self.vision_model.setText(cfg.llm.vision_model)
        self.embedding_model.setText(cfg.llm.embedding_model)
        self.llm_host.setText(cfg.llm.host)
        self.whisper_size.setCurrentText(cfg.whisper.model)
        self.whisper_lang.setText(cfg.whisper.language)
        self.tts_engine.setCurrentText(cfg.tts.engine)
        self.tts_voice.setText(cfg.tts.voice)
        self.tts_speed.setValue(cfg.tts.speed)
        self.wake_enabled.setChecked(cfg.wake_word.enabled)
        self.wake_words.setText(", ".join(cfg.wake_word.words))
        self.vad_threshold.setValue(cfg.vad.threshold)
        self.vad_silence.setValue(cfg.vad.silence_timeout)
        self.vad_max.setValue(cfg.vad.max_recording_seconds)
        self.online_enabled.setChecked(cfg.online.enabled)
        self.default_location.setText(cfg.online.default_location)
        self.theme.setCurrentText(cfg.ui.theme)
        self.show_timeline.setChecked(cfg.ui.show_timeline)
        self.restart_note.setText("")

    def _apply_to_config(self) -> list[str]:
        """Write form values into ``container.config``; return the sections that need a restart."""
        cfg = self.container.config
        restart: list[str] = []
        cfg.personality.name = self.persona_name.text().strip() or "Nova"
        cfg.personality.user_name = self.user_name.text().strip()

        if (cfg.llm.model, cfg.llm.vision_model, cfg.llm.embedding_model, cfg.llm.host) != (
            self.llm_model.text().strip(), self.vision_model.text().strip(), self.embedding_model.text().strip(), self.llm_host.text().strip()
        ):
            restart.append("models")
        cfg.llm.model = self.llm_model.text().strip() or cfg.llm.model
        cfg.llm.vision_model = self.vision_model.text().strip() or cfg.llm.vision_model
        cfg.llm.embedding_model = self.embedding_model.text().strip() or cfg.llm.embedding_model
        cfg.llm.host = self.llm_host.text().strip() or cfg.llm.host

        if cfg.whisper.model != self.whisper_size.currentText() or cfg.whisper.language != self.whisper_lang.text().strip():
            restart.append("speech recognition")
        cfg.whisper.model = self.whisper_size.currentText()  # type: ignore[assignment]
        cfg.whisper.language = self.whisper_lang.text().strip() or "auto"

        if cfg.tts.engine != self.tts_engine.currentText() or cfg.tts.voice != self.tts_voice.text().strip():
            restart.append("text to speech")
        cfg.tts.engine = self.tts_engine.currentText()  # type: ignore[assignment]
        cfg.tts.voice = self.tts_voice.text().strip() or cfg.tts.voice
        cfg.tts.speed = float(self.tts_speed.value())

        words = [w.strip().lower() for w in self.wake_words.text().split(",") if w.strip()]
        if cfg.wake_word.enabled != self.wake_enabled.isChecked() or cfg.wake_word.words != words:
            restart.append("wake word")
        cfg.wake_word.enabled = self.wake_enabled.isChecked()
        cfg.wake_word.words = words or cfg.wake_word.words

        cfg.vad.threshold = float(self.vad_threshold.value())
        cfg.vad.silence_timeout = float(self.vad_silence.value())
        cfg.vad.max_recording_seconds = float(self.vad_max.value())

        cfg.online.enabled = self.online_enabled.isChecked()
        cfg.online.default_location = self.default_location.text().strip()
        cfg.ui.theme = self.theme.currentText()  # type: ignore[assignment]
        cfg.ui.show_timeline = self.show_timeline.isChecked()
        return restart

    def save(self) -> None:
        restart = self._apply_to_config()
        try:
            path = save_config_yaml(self.container.config)
        except Exception as e:  # noqa: BLE001
            self.set_status(f"Could not write config.yaml: {e}", error=True)
            return
        self._on_online(self.container.config.online.enabled)
        self._on_theme(self.container.config.ui.theme)
        self.set_status(f"Saved to {path}")
        if restart:
            self.restart_note.setText("Restart Nova to apply changes to: " + ", ".join(restart) + ".")
        else:
            self.restart_note.setText("")


__all__ = ["SettingsPage", "save_config_yaml"]
