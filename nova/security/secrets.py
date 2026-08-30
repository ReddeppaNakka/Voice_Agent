"""Secret access. Secrets come from environment variables / .env only — never from code or logs."""
from __future__ import annotations

import os
from pathlib import Path

from nova.app.config import PROJECT_ROOT


class SecretStore:
    """Read-only view of secrets. Values are never cached to disk or logged."""

    def __init__(self, env_file: Path | None = None) -> None:
        self._file_values: dict[str, str] = {}
        path = env_file or PROJECT_ROOT / ".env"
        if path.exists():
            try:
                from dotenv import dotenv_values

                self._file_values = {k: v for k, v in dotenv_values(path).items() if v}
            except ImportError:  # pragma: no cover
                pass

    def get(self, name: str) -> str | None:
        return os.environ.get(name) or self._file_values.get(name)

    def has(self, name: str) -> bool:
        return bool(self.get(name))

    def require(self, name: str) -> str:
        value = self.get(name)
        if not value:
            raise MissingSecretError(f"{name} is not set. Add it to .env or the environment (see .env.example).")
        return value


class MissingSecretError(RuntimeError):
    pass
