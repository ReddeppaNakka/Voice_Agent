from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from nova.app.config import NovaConfig
from nova.app.dependency_container import Container
from nova.tools.base import ToolContext

NOW = datetime(2026, 8, 25, 10, 0)  # a Tuesday morning


def make_container(tmp_path: Path, **overrides) -> Container:
    paths = {"data_dir": str(tmp_path / "data"), "transcripts_dir": str(tmp_path / "t"), "plugins_dir": str(tmp_path / "p")}
    cfg = NovaConfig.mock(paths=paths, logging={"console": False}, **overrides)
    cfg.security.allowed_paths = [Path.home(), tmp_path]
    c = Container(cfg, in_memory_db=True)
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    return c


@pytest.fixture
def container(tmp_path: Path) -> Container:
    c = make_container(tmp_path)
    yield c
    c.close()


@pytest.fixture
def ctx(container: Container) -> ToolContext:
    return ToolContext(container=container, user_request="")


def go_online(container: Container) -> None:
    """Pretend the internet is reachable without touching the network."""
    container.config.online.enabled = True
    container.online.is_connected = lambda force=False: True  # type: ignore[method-assign]
