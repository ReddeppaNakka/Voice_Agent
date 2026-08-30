"""Concrete repositories for every NOVA table."""
from __future__ import annotations

import json
from typing import Any

from nova.storage.repositories.base import Repository, now_iso, row_to_dict


class ConversationRepository(Repository):
    table = "conversations"

    def start(self, session_id: str, mode: str = "general", title: str | None = None) -> int:
        return self.db.insert(
            self.table,
            {"session_id": session_id, "title": title, "mode": mode, "started_at": now_iso()},
        )

    def by_session(self, session_id: str) -> dict[str, Any] | None:
        return row_to_dict(self.db.fetchone("SELECT * FROM conversations WHERE session_id = ?", (session_id,)))

    def end(self, conversation_id: int, summary: str | None = None) -> None:
        self.db.update(self.table, conversation_id, {"ended_at": now_iso(), "summary": summary})

    def add_message(
        self, conversation_id: int, role: str, content: str, language: str | None = None, intent: str | None = None
    ) -> int:
        return self.db.insert(
            "messages",
            {
                "conversation_id": conversation_id, "role": role, "content": content,
                "language": language, "intent": intent, "created_at": now_iso(),
            },
        )

    def messages(self, conversation_id: int, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT * FROM (SELECT * FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
            (conversation_id, limit),
        )
        return [dict(r) for r in rows]

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.all(order="started_at DESC", limit=limit)


class MemoryRepository(Repository):
    table = "memories"

    def add(
        self, content: str, category: str = "fact", importance: float = 0.5,
        embedding: bytes | None = None, source: str | None = None,
    ) -> int:
        ts = now_iso()
        return self.db.insert(
            self.table,
            {
                "content": content, "category": category, "importance": importance,
                "embedding": embedding, "source": source, "created_at": ts, "updated_at": ts,
            },
        )

    def active(self, limit: int = 500) -> list[dict[str, Any]]:
        return self.all("deleted_at IS NULL", order="importance DESC, id DESC", limit=limit)

    def update_content(self, row_id: int, content: str, embedding: bytes | None = None, importance: float | None = None) -> None:
        fields: dict[str, Any] = {"content": content, "updated_at": now_iso()}
        if embedding is not None:
            fields["embedding"] = embedding
        if importance is not None:
            fields["importance"] = importance
        self.db.update(self.table, row_id, fields)

    def soft_delete(self, row_id: int) -> bool:
        cur = self.db.execute("UPDATE memories SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL", (now_iso(), row_id))
        return cur.rowcount > 0

    def search_text(self, needle: str, limit: int = 20) -> list[dict[str, Any]]:
        return self.all("deleted_at IS NULL AND content LIKE ?", (f"%{needle}%",), limit=limit)


class TaskRepository(Repository):
    table = "tasks"

    def add(self, title: str, **fields: Any) -> int:
        ts = now_iso()
        row = {"title": title, "priority": "medium", "status": "open", "created_at": ts, "updated_at": ts}
        row.update({k: v for k, v in fields.items() if v is not None})
        return self.db.insert(self.table, row)

    def update_fields(self, row_id: int, **fields: Any) -> None:
        fields["updated_at"] = now_iso()
        self.db.update(self.table, row_id, fields)

    def open_tasks(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.all(
            "status != 'done'", order="CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, due_date ASC, id ASC",
            limit=limit,
        )

    def due_between(self, start_iso: str, end_iso: str) -> list[dict[str, Any]]:
        return self.all("status != 'done' AND due_date >= ? AND due_date <= ?", (start_iso, end_iso), order="due_date ASC")

    def find_by_title(self, needle: str) -> list[dict[str, Any]]:
        return self.all("title LIKE ?", (f"%{needle}%",), limit=20)


class ReminderRepository(Repository):
    table = "reminders"

    def add(self, text: str, due_at: str, recurrence: str | None = None) -> int:
        return self.db.insert(self.table, {"text": text, "due_at": due_at, "recurrence": recurrence, "created_at": now_iso()})

    def pending(self) -> list[dict[str, Any]]:
        return self.all("fired_at IS NULL", order="due_at ASC")

    def due(self, now_iso_str: str) -> list[dict[str, Any]]:
        return self.all("fired_at IS NULL AND due_at <= ?", (now_iso_str,), order="due_at ASC")

    def mark_fired(self, row_id: int) -> None:
        self.db.update(self.table, row_id, {"fired_at": now_iso()})


class NoteRepository(Repository):
    table = "notes"

    def add(self, content: str, title: str | None = None, tags: list[str] | None = None) -> int:
        ts = now_iso()
        return self.db.insert(
            self.table,
            {"title": title, "content": content, "tags": json.dumps(tags or []), "created_at": ts, "updated_at": ts},
        )

    def search(self, needle: str, limit: int = 20) -> list[dict[str, Any]]:
        return self.all("content LIKE ? OR title LIKE ?", (f"%{needle}%", f"%{needle}%"), limit=limit)

    def since(self, iso: str) -> list[dict[str, Any]]:
        return self.all("created_at >= ?", (iso,), order="created_at DESC")


class MeetingRepository(Repository):
    table = "meetings"

    def start(self, title: str | None = None) -> int:
        return self.db.insert(self.table, {"title": title, "started_at": now_iso()})

    def finish(self, meeting_id: int, **fields: Any) -> None:
        fields.setdefault("ended_at", now_iso())
        for key in ("decisions", "participants"):
            if isinstance(fields.get(key), (list, dict)):
                fields[key] = json.dumps(fields[key])
        self.db.update(self.table, meeting_id, fields)

    def add_segment(self, meeting_id: int, text: str, speaker: str | None, start_s: float | None, end_s: float | None) -> int:
        return self.db.insert(
            "meeting_segments",
            {"meeting_id": meeting_id, "speaker": speaker, "start_s": start_s, "end_s": end_s, "text": text},
        )

    def segments(self, meeting_id: int) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.fetchall("SELECT * FROM meeting_segments WHERE meeting_id = ? ORDER BY id", (meeting_id,))]

    def latest(self) -> dict[str, Any] | None:
        rows = self.all(order="started_at DESC", limit=1)
        return rows[0] if rows else None


class DocumentRepository(Repository):
    table = "documents"

    def by_path(self, path: str) -> dict[str, Any] | None:
        return row_to_dict(self.db.fetchone("SELECT * FROM documents WHERE path = ?", (path,)))

    def upsert(self, path: str, title: str, content_hash: str, mime: str, size_bytes: int) -> int:
        existing = self.by_path(path)
        if existing:
            self.db.update(self.table, existing["id"], {"title": title, "content_hash": content_hash, "mime": mime, "size_bytes": size_bytes, "indexed_at": now_iso()})
            self.db.execute("DELETE FROM document_chunks WHERE document_id = ?", (existing["id"],))
            return int(existing["id"])
        return self.db.insert(
            self.table,
            {"path": path, "title": title, "content_hash": content_hash, "mime": mime, "size_bytes": size_bytes, "indexed_at": now_iso()},
        )

    def add_chunks(self, document_id: int, chunks: list[tuple[int, str, bytes | None]]) -> None:
        self.db.executemany(
            "INSERT INTO document_chunks(document_id, chunk_index, content, embedding) VALUES (?, ?, ?, ?)",
            [(document_id, i, c, e) for i, c, e in chunks],
        )

    def all_chunks(self) -> list[dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT c.id, c.document_id, c.chunk_index, c.content, c.embedding, d.path, d.title "
            "FROM document_chunks c JOIN documents d ON d.id = c.document_id"
        )
        return [dict(r) for r in rows]

    def remove_by_path(self, path: str) -> bool:
        cur = self.db.execute("DELETE FROM documents WHERE path = ?", (path,))
        return cur.rowcount > 0


class ToolExecutionRepository(Repository):
    table = "tool_executions"

    def record(self, tool: str, params: dict[str, Any], success: bool, output: str, error: str | None, latency_ms: float) -> int:
        return self.db.insert(
            self.table,
            {
                "tool": tool, "params": json.dumps(params, default=str)[:4000], "success": int(success),
                "output": (output or "")[:4000], "error": error, "latency_ms": latency_ms, "created_at": now_iso(),
            },
        )


class AuditRepository(Repository):
    table = "audit_logs"

    def record(
        self, tool: str, risk_level: str, approval: str, result: str,
        request: str | None = None, action: str | None = None, detail: str | None = None,
    ) -> int:
        return self.db.insert(
            self.table,
            {
                "created_at": now_iso(), "request": request, "tool": tool, "action": action,
                "risk_level": risk_level, "approval": approval, "result": result, "detail": detail,
            },
        )

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.all(limit=limit)


class SettingsRepository(Repository):
    table = "settings"

    def get_value(self, key: str, default: Any = None) -> Any:
        row = self.db.fetchone("SELECT value FROM settings WHERE key = ?", (key,))
        return json.loads(row["value"]) if row else default

    def set_value(self, key: str, value: Any) -> None:
        self.db.execute(
            "INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, json.dumps(value), now_iso()),
        )

    def all_values(self) -> dict[str, Any]:
        return {r["key"]: json.loads(r["value"]) for r in self.db.fetchall("SELECT key, value FROM settings")}


class StudyRepository(Repository):
    table = "study_progress"

    def record(self, topic: str, score: float, notes: str | None = None) -> int:
        return self.db.insert(self.table, {"topic": topic, "score": score, "notes": notes, "created_at": now_iso()})

    def weak_topics(self, threshold: float = 0.6) -> list[dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT topic, AVG(score) AS avg_score, COUNT(*) AS attempts FROM study_progress "
            "GROUP BY topic HAVING avg_score < ? ORDER BY avg_score ASC", (threshold,)
        )
        return [dict(r) for r in rows]


class JobRepository(Repository):
    table = "job_applications"

    def add(self, company: str, role: str, status: str = "interested", notes: str | None = None) -> int:
        ts = now_iso()
        return self.db.insert(self.table, {"company": company, "role": role, "status": status, "notes": notes, "created_at": ts, "updated_at": ts})

    def set_status(self, row_id: int, status: str) -> None:
        self.db.update(self.table, row_id, {"status": status, "updated_at": now_iso()})


class CalendarRepository(Repository):
    table = "calendar_events"

    def add(self, title: str, start_at: str, end_at: str | None = None, location: str | None = None, notes: str | None = None) -> int:
        return self.db.insert(self.table, {"title": title, "start_at": start_at, "end_at": end_at, "location": location, "notes": notes, "created_at": now_iso()})

    def between(self, start_iso: str, end_iso: str) -> list[dict[str, Any]]:
        return self.all("start_at >= ? AND start_at <= ?", (start_iso, end_iso), order="start_at ASC")
