"""Meetings page: list meetings, view summary/transcript, export markdown."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton, QTextEdit, QWidget

from nova.ui.desktop.pages.common import BasePage, button_row


def meeting_markdown(meeting: dict[str, Any], segments: list[dict[str, Any]]) -> str:
    """Render a meeting row plus its segments as Markdown."""
    title = meeting.get("title") or f"Meeting {meeting.get('id', '')}"
    lines = [f"# {title}", "", f"- Started: {meeting.get('started_at', '')}", f"- Ended: {meeting.get('ended_at', '') or 'in progress'}"]
    participants = _as_list(meeting.get("participants"))
    if participants:
        lines.append(f"- Participants: {', '.join(participants)}")
    lines.append("")
    if meeting.get("summary"):
        lines += ["## Summary", "", str(meeting["summary"]), ""]
    decisions = _as_list(meeting.get("decisions"))
    if decisions:
        lines += ["## Decisions", ""] + [f"- {d}" for d in decisions] + [""]
    if meeting.get("action_items"):
        lines += ["## Action items", ""]
        for item in _as_list(meeting.get("action_items")):
            lines.append(f"- [ ] {item}")
        lines.append("")
    if segments:
        lines += ["## Transcript", ""]
        for s in segments:
            speaker = s.get("speaker") or "Speaker"
            start = s.get("start_s")
            stamp = f"[{int(start // 60):02d}:{int(start % 60):02d}] " if isinstance(start, (int, float)) else ""
            lines.append(f"{stamp}**{speaker}:** {s.get('text', '')}")
        lines.append("")
    return "\n".join(lines)


def _as_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    try:
        parsed = json.loads(value)
        if isinstance(parsed, list):
            return [str(v) for v in parsed]
    except (TypeError, ValueError):
        pass
    return [str(value)]


class MeetingsPage(BasePage):
    title = "Meetings"

    def __init__(self, container: Any, parent: QWidget | None = None) -> None:
        super().__init__(container, parent)
        self.header("Meetings", "Recorded meetings with local summaries, decisions and action items.")
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        self.export_btn = QPushButton("Export Markdown")
        self.export_btn.setProperty("kind", "primary")
        self.export_btn.clicked.connect(self._export)
        self.layout_.addLayout(button_row(refresh, self.export_btn))
        body = QHBoxLayout()
        self.list = QListWidget()
        self.list.setFixedWidth(300)
        self.list.currentItemChanged.connect(self._show)
        self.viewer = QTextEdit()
        self.viewer.setReadOnly(True)
        body.addWidget(self.list)
        body.addWidget(self.viewer, 1)
        self.layout_.addLayout(body, 1)
        self.layout_.addWidget(self._status)
        self._current: dict[str, Any] | None = None
        self._segments: list[dict[str, Any]] = []

    def refresh(self) -> None:
        self.list.clear()
        rows = self.guarded(lambda: self.container.repos.meetings.all(order="started_at DESC", limit=200), "Could not load meetings") or []
        for m in rows:
            item = QListWidgetItem(f"{str(m.get('started_at', ''))[:16]}  {m.get('title') or 'Untitled meeting'}")
            item.setData(256, int(m["id"]))
            self.list.addItem(item)
        if not rows:
            self.viewer.setPlainText("No meetings recorded yet. Switch to Meeting mode and say \"start a meeting\".")
        self.set_status(f"{len(rows)} meeting(s)")

    def _show(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None = None) -> None:
        if current is None:
            return
        mid = int(current.data(256))
        repo = self.container.repos.meetings
        self._current = self.guarded(lambda: repo.get(mid), "Could not load meeting") or {}
        self._segments = self.guarded(lambda: repo.segments(mid), "Could not load transcript") or []
        self.viewer.setMarkdown(meeting_markdown(self._current, self._segments))

    def _export(self) -> None:
        if not self._current:
            self.set_status("Select a meeting first.")
            return
        base = self.container.config.paths.meetings_dir
        safe = re.sub(r"[^A-Za-z0-9_-]+", "-", str(self._current.get("title") or f"meeting-{self._current.get('id')}")).strip("-")
        suggested = str(Path(base) / f"{safe or 'meeting'}.md")
        path, _ = QFileDialog.getSaveFileName(self, "Export meeting", suggested, "Markdown (*.md)")
        if not path:
            return
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(meeting_markdown(self._current, self._segments), encoding="utf-8")
            self.set_status(f"Exported to {path}")
        except OSError as e:
            self.set_status(f"Export failed: {e}", error=True)


__all__ = ["MeetingsPage", "meeting_markdown"]
