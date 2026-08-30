"""Factory for the built-in tool set."""
from __future__ import annotations

from nova.app.config import PROJECT_ROOT, NovaConfig
from nova.logging.logger import get_logger
from nova.tools.base import Tool
from nova.tools.briefing import BriefingTool
from nova.tools.calculator import CalculatorTool
from nova.tools.calendar import CalendarTool
from nova.tools.email import EmailTool
from nova.tools.filesystem import FileSystemTool
from nova.tools.github import GitHubTool, GitTool
from nova.tools.job import JobTool
from nova.tools.memory_tool import MemoryTool
from nova.tools.news import NewsTool
from nova.tools.notes import NoteTool
from nova.tools.reminders import ReminderTool
from nova.tools.study import StudyTool
from nova.tools.system import SystemInfoTool, TimeTool
from nova.tools.tasks import TaskTool
from nova.tools.weather import WeatherTool
from nova.tools.web_search import WebSearchTool

log = get_logger(__name__)


def core_tools(config: NovaConfig) -> list[Tool]:
    """Instantiate every built-in tool (plus optional tool packs written by other subsystems)."""
    tools: list[Tool] = [
        CalculatorTool(), TimeTool(), SystemInfoTool(),
        TaskTool(), ReminderTool(), NoteTool(), MemoryTool(),
        FileSystemTool(config),
        WebSearchTool(config), WeatherTool(config), NewsTool(config),
        CalendarTool(), EmailTool(),
        GitTool(default_path=PROJECT_ROOT), GitHubTool(config),
        BriefingTool(), StudyTool(), JobTool(),
    ]
    for module, factory in (("nova.tools.computer_tools", "computer_tools"), ("nova.tools.meeting", "meeting_tools"), ("nova.tools.vision_tools", "vision_tools")):
        try:
            mod = __import__(module, fromlist=[factory])
            extra = getattr(mod, factory)(config)
        except ImportError:
            continue
        except Exception as e:  # noqa: BLE001 - an optional pack must never break startup
            log.warning("optional tool pack %s failed: %s", module, e)
            continue
        known = {t.name for t in tools}
        for t in extra:
            if t.name in known:
                log.warning("skipping duplicate tool '%s' from %s", t.name, module)
                continue
            tools.append(t)
            known.add(t.name)
    disabled = {n.lower() for n in config.security.disabled_tools}
    return [t for t in tools if t.name.lower() not in disabled]


__all__ = ["core_tools"]
