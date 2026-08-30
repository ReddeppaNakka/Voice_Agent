"""Tasks page: list, add, complete, set priority (``repos.tasks``)."""
from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QPushButton, QWidget

from nova.ui.desktop.pages.common import BasePage, button_row, fill_table, make_table

PRIORITIES = ("high", "medium", "low")


class TasksPage(BasePage):
    title = "Tasks"

    def __init__(self, container: Any, parent: QWidget | None = None) -> None:
        super().__init__(container, parent)
        self.header("Tasks", "Open tasks are sorted by priority, then due date.")
        add_row = QHBoxLayout()
        self.new_title = QLineEdit()
        self.new_title.setPlaceholderText("New task…")
        self.new_title.returnPressed.connect(self._add)
        self.new_priority = QComboBox()
        self.new_priority.addItems(PRIORITIES)
        self.new_priority.setCurrentText("medium")
        self.new_due = QLineEdit()
        self.new_due.setPlaceholderText("Due (YYYY-MM-DD, optional)")
        self.new_due.setFixedWidth(200)
        add = QPushButton("Add task")
        add.setProperty("kind", "primary")
        add.clicked.connect(self._add)
        add_row.addWidget(self.new_title, 1)
        add_row.addWidget(self.new_priority)
        add_row.addWidget(self.new_due)
        add_row.addWidget(add)
        self.layout_.addLayout(add_row)

        self.show_done = QCheckBox("Show completed")
        self.show_done.toggled.connect(lambda _checked: self.refresh())
        self.layout_.addWidget(self.show_done)

        self.table = make_table(["ID", "Status", "Priority", "Title", "Due", "Created"])
        self.layout_.addWidget(self.table, 1)

        complete = QPushButton("Mark complete")
        complete.setProperty("kind", "primary")
        complete.clicked.connect(self._complete)
        self.priority_box = QComboBox()
        self.priority_box.addItems(PRIORITIES)
        set_prio = QPushButton("Set priority")
        set_prio.clicked.connect(self._set_priority)
        delete = QPushButton("Delete")
        delete.setProperty("kind", "danger")
        delete.clicked.connect(self._delete)
        self.layout_.addLayout(button_row(complete, self.priority_box, set_prio, delete))
        self.layout_.addWidget(self._status)

    def refresh(self) -> None:
        repo = self.container.repos.tasks
        if self.show_done.isChecked():
            rows = self.guarded(lambda: repo.all(order="status ASC, id DESC", limit=500), "Could not load tasks")
        else:
            rows = self.guarded(lambda: repo.open_tasks(limit=500), "Could not load tasks")
        rows = rows or []
        fill_table(
            self.table,
            (
                (t["id"], t.get("status"), t.get("priority"), t.get("title"), t.get("due_date") or "", str(t.get("created_at", ""))[:10])
                for t in rows
            ),
        )
        self.set_status(f"{len(rows)} task(s)")

    def _selected_id(self) -> int | None:
        sel = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not sel:
            self.set_status("Select a task first.")
            return None
        return int(self.table.item(sel[0].row(), 0).text())

    def _add(self) -> None:
        title = self.new_title.text().strip()
        if not title:
            return
        due = self.new_due.text().strip() or None
        if self.guarded(
            lambda: self.container.repos.tasks.add(title, priority=self.new_priority.currentText(), due_date=due),
            "Could not add task",
        ) is not None:
            self.new_title.clear()
            self.new_due.clear()
            self.refresh()

    def _complete(self) -> None:
        tid = self._selected_id()
        if tid is not None and self.guarded(
            lambda: self.container.repos.tasks.update_fields(tid, status="done"), "Could not update task"
        ) is not None:
            self.refresh()

    def _set_priority(self) -> None:
        tid = self._selected_id()
        if tid is not None and self.guarded(
            lambda: self.container.repos.tasks.update_fields(tid, priority=self.priority_box.currentText()),
            "Could not update task",
        ) is not None:
            self.refresh()

    def _delete(self) -> None:
        tid = self._selected_id()
        if tid is not None and self.guarded(lambda: self.container.repos.tasks.delete(tid), "Could not delete task") is not None:
            self.refresh()


__all__ = ["TasksPage"]
