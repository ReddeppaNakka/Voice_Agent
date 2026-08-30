"""Time and system information tools (LOCAL)."""
from __future__ import annotations

import os
import platform
import sys
from datetime import datetime

from pydantic import BaseModel, Field

from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult


class TimeInput(BaseModel):
    what: str = Field(default="time", description="'time', 'date', 'day' or 'all'.")


def _spoken_time(dt: datetime) -> str:
    hour12 = dt.hour % 12 or 12
    suffix = "AM" if dt.hour < 12 else "PM"
    return f"{hour12}:{dt.minute:02d} {suffix}" if dt.minute else f"{hour12} {suffix}"


class TimeTool(Tool):
    name = "current_time"
    description = "Tells the current local time, date and day of the week."
    input_model = TimeInput
    risk_level = RiskLevel.LOW
    examples = ("what time is it", "what's the date today", "which day is it today", "current time")

    def run(self, params: TimeInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        now = datetime.now().astimezone()
        what = (params.what or "time").lower()
        if "date" in what:
            output = f"Today is {now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}."
        elif "day" in what:
            output = f"It's {now.strftime('%A')}."
        elif what == "all":
            output = f"It's {_spoken_time(now)} on {now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}."
        else:
            output = f"It's {_spoken_time(now)}."
        return ToolResult.ok(
            output, iso=now.isoformat(timespec="seconds"), weekday=now.strftime("%A"),
            timezone=now.tzname() or "", date=now.date().isoformat(), time=now.strftime("%H:%M"),
        )


class SystemInfoInput(BaseModel):
    detail: str = Field(default="summary", description="'summary' or 'full'.")


class SystemInfoTool(Tool):
    name = "system_info"
    description = "Reports the operating system, Python version, CPU count and memory usage."
    input_model = SystemInfoInput
    risk_level = RiskLevel.LOW
    examples = ("what system am I running", "how much memory is free", "system info", "which python version is this")

    def run(self, params: SystemInfoInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        info: dict = {
            "os": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count() or 0,
            "hostname": platform.node(),
            "executable": sys.executable,
        }
        memory_text = ""
        try:
            import psutil  # type: ignore[import-not-found]

            vm = psutil.virtual_memory()
            info["memory_total_gb"] = round(vm.total / 1024**3, 1)
            info["memory_available_gb"] = round(vm.available / 1024**3, 1)
            info["memory_percent"] = vm.percent
            info["cpu_percent"] = psutil.cpu_percent(interval=0.1)
            memory_text = f", {info['memory_available_gb']} of {info['memory_total_gb']} gigabytes of memory free"
        except Exception:  # noqa: BLE001 - psutil optional
            pass
        output = f"You're on {info['os']} with Python {info['python']}, {info['cpu_count']} CPU cores{memory_text}."
        return ToolResult.ok(output, **info)


__all__ = ["TimeTool", "SystemInfoTool"]
