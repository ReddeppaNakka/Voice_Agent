"""Meeting tool: start/stop recording, status, summary and extracted tasks."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from nova.app.config import NovaConfig
from nova.meeting.service import MeetingService
from nova.meeting.summarizer import render_markdown, render_spoken
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult

MeetingAction = Literal["start", "stop", "status", "summarize", "tasks"]


class MeetingInput(BaseModel):
    action: MeetingAction
    title: str | None = Field(None, description="Optional meeting title when starting")


def get_meeting_service(ctx: ToolContext) -> MeetingService:
    """One :class:`MeetingService` per container (cached on the container instance)."""
    container = ctx.container
    service = container.__dict__.get("meeting_service")
    if not isinstance(service, MeetingService):
        service = MeetingService(container)
        container.__dict__["meeting_service"] = service
    return service


class MeetingTool(Tool):
    name = "meeting"
    description = "Record a meeting, transcribe it, and get a summary with decisions and action items."
    input_model = MeetingInput
    risk_level = RiskLevel.LOW
    examples = ("Start meeting", "Stop meeting", "Summarize my meeting", "What tasks came out of the meeting")

    def __init__(self, config: NovaConfig) -> None:
        self._config = config

    def run(self, params: MeetingInput | dict[str, Any], ctx: ToolContext) -> ToolResult:
        p = params if isinstance(params, MeetingInput) else MeetingInput(**params)
        try:
            service = get_meeting_service(ctx)
        except Exception as e:  # noqa: BLE001
            return ToolResult.fail(f"Meeting recording isn't available: {e}")
        if p.action == "start":
            try:
                message = service.start(p.title)
            except RuntimeError as e:
                return ToolResult.fail(f"I couldn't start recording: {e}")
            except ImportError as e:
                return ToolResult.fail(f"Meeting recording needs an audio backend: {e}")
            return ToolResult.ok(message, recording=service.is_recording, meeting_id=service.meeting_id)
        if p.action == "stop":
            if not service.is_recording:
                return ToolResult.fail("There's no meeting being recorded right now.")
            try:
                summary = service.stop()
            except RuntimeError as e:
                return ToolResult.fail(str(e))
            return ToolResult.ok(render_spoken(summary), summary=summary.model_dump(mode="json"), markdown=render_markdown(summary))
        if p.action == "status":
            return ToolResult.ok(service.status(), recording=service.is_recording)
        summary = service.latest_summary()
        if summary is None:
            return ToolResult.fail("I don't have a meeting summary yet. Say start meeting to record one.")
        if p.action == "summarize":
            return ToolResult.ok(render_spoken(summary), summary=summary.model_dump(mode="json"), markdown=render_markdown(summary))
        # tasks
        tasks = summary.tasks
        if not tasks:
            return ToolResult.ok("No action items came out of that meeting.", tasks=[])
        confirmed = [t for t in tasks if not t.needs_confirmation]
        unconfirmed = [t for t in tasks if t.needs_confirmation]
        spoken_items = "; ".join(t.spoken() for t in confirmed[:4])
        parts = []
        if confirmed:
            parts.append(f"{len(confirmed)} action item{'s' if len(confirmed) != 1 else ''}: {spoken_items}" + (" and more" if len(confirmed) > 4 else "") + ".")
        if unconfirmed:
            parts.append(f"{len(unconfirmed)} more need{'s' if len(unconfirmed) == 1 else ''} your confirmation.")
        return ToolResult.ok(" ".join(parts), tasks=[t.model_dump(mode="json") for t in tasks])


def meeting_tools(config: NovaConfig) -> list[Tool]:
    return [MeetingTool(config)]


__all__ = ["MeetingInput", "MeetingTool", "get_meeting_service", "meeting_tools"]
