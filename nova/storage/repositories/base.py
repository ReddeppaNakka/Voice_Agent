from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any, Generic, TypeVar

from nova.storage.database import Database

T = TypeVar("T")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


class Repository(Generic[T]):
    table: str = ""

    def __init__(self, db: Database) -> None:
        self.db = db

    def get(self, row_id: int) -> dict[str, Any] | None:
        return row_to_dict(self.db.fetchone(f"SELECT * FROM {self.table} WHERE id = ?", (row_id,)))

    def delete(self, row_id: int) -> bool:
        cur = self.db.execute(f"DELETE FROM {self.table} WHERE id = ?", (row_id,))
        return cur.rowcount > 0

    def count(self, where: str = "1=1", params: tuple = ()) -> int:
        row = self.db.fetchone(f"SELECT COUNT(*) AS n FROM {self.table} WHERE {where}", params)
        return int(row["n"]) if row else 0

    def all(self, where: str = "1=1", params: tuple = (), order: str = "id DESC", limit: int = 200) -> list[dict[str, Any]]:
        rows = self.db.fetchall(
            f"SELECT * FROM {self.table} WHERE {where} ORDER BY {order} LIMIT ?", (*params, limit)
        )
        return [dict(r) for r in rows]
