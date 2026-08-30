"""Risk classification shared by tools, permissions and the audit log."""
from __future__ import annotations

from enum import IntEnum


class RiskLevel(IntEnum):
    LOW = 0        # calculator, search, open an app
    MEDIUM = 1     # create/modify a file, browser automation
    HIGH = 2       # delete files, shell commands, send messages/email
    CRITICAL = 3   # irreversible / destructive operations

    @classmethod
    def parse(cls, value: "str | int | RiskLevel") -> "RiskLevel":
        if isinstance(value, RiskLevel):
            return value
        if isinstance(value, int):
            return cls(value)
        return cls[value.strip().upper()]

    def __str__(self) -> str:
        return self.name
