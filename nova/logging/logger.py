"""Structured logging for NOVA.

* Console handler (human readable) + rotating JSON-lines file in ``data/logs``.
* A redaction filter scrubs anything that looks like a secret before it is written.
* ``get_logger(name)`` is the only API other modules should use.
"""
from __future__ import annotations

import json
import logging
import logging.handlers
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|token|secret|password|passwd|authorization)(\s*[=:]\s*)(['\"]?)([^\s'\"]{4,})"),
    re.compile(r"(?i)bearer\s+[a-z0-9\-_\.]{8,}"),
    re.compile(r"sk-[A-Za-z0-9]{16,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
]

_configured = False


def redact(text: str) -> str:
    """Mask credential-looking substrings."""
    if not text:
        return text
    out = _SECRET_PATTERNS[0].sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}***", text)
    for pat in _SECRET_PATTERNS[1:]:
        out = pat.sub("***", out)
    return out


class RedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if record.args:
            try:
                record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
            except TypeError:  # mapping args
                pass
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key.startswith("nova_"):
                payload[key[5:]] = value
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


class ConsoleFormatter(logging.Formatter):
    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")


def setup_logging(
    level: str = "INFO",
    logs_dir: Path | None = None,
    json_logs: bool = True,
    console: bool = True,
) -> None:
    """Configure the root ``nova`` logger. Safe to call repeatedly."""
    global _configured
    root = logging.getLogger("nova")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    root.propagate = False
    for h in list(root.handlers):
        root.removeHandler(h)

    redaction = RedactionFilter()
    if console:
        ch = logging.StreamHandler(sys.stderr)
        ch.setFormatter(ConsoleFormatter())
        ch.addFilter(redaction)
        root.addHandler(ch)
    if logs_dir is not None:
        logs_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(
            logs_dir / "nova.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        fh.setFormatter(JsonFormatter() if json_logs else ConsoleFormatter())
        fh.addFilter(redaction)
        root.addHandler(fh)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    if not name.startswith("nova"):
        name = f"nova.{name}"
    logger = logging.getLogger(name)
    if not _configured and not logging.getLogger("nova").handlers:
        setup_logging(console=True)
    return logger
