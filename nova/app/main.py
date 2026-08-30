"""High-level entry points shared by the CLI and the desktop UI."""
from __future__ import annotations

from typing import Any

from nova.app.config import NovaConfig, load_config
from nova.app.lifecycle import Application


def build_application(overrides: dict[str, Any] | None = None, config_file: str | None = None, mock: bool = False, in_memory_db: bool = False) -> Application:
    if mock:
        config = NovaConfig.mock(**(overrides or {}))
    else:
        config = load_config(config_file=config_file, overrides=overrides)
    return Application(config, in_memory_db=in_memory_db)
