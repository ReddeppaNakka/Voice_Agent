"""Meeting summaries: a deterministic baseline, optionally enriched by the LLM."""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from typing import Any, Iterable

from pydantic import BaseModel, Field

from nova.logging.logger import get_logger
from nova.meeting.decisions import extract_decisions, extract_risks
from nova.meeting.task_extractor import ExtractedTask, extract_tasks, refine_with_llm
from nova.meeting.transcription import MeetingTranscript

log = get_logger(__name__)

_STOPWORDS = set("""
a about above after again all also am an and any are as at be because been before being below between both but by can
could did do does doing don down during each few for from further had has have having he her here hers him his how i if
in into is it its itself just let like me more most my no nor not now of off on once only or other our out over own
same she should so some such than that the their them then there these they this those through to too under until up
very was we were what when where which while who whom why will with would you your yours yeah okay ok right think know
going get got gonna thing things something someone need needs want wants really actually maybe kind sort well one two
lets let's us guys everyone today tomorrow week yes sure fine good great done said say says make made take much many
still already please thanks thank next last first
""".split())


class MeetingSummary(BaseModel):
    meeting_id: int | None = None
    title: str | None = None
    executive_summary: str = ""
    participants: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)
    tasks: list[ExtractedTask] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    follow_ups: list[str] = Field(default_factory=list)
    duration_s: float = 0.0
    created_at: datetime | None = None
    enriched_by_llm: bool = False

    @property
    def confirmed_tasks(self) -> list[ExtractedTask]:
        return [t for t in self.tasks if not t.needs_confirmation]

    @property
    def unconfirmed_tasks(self) -> list[ExtractedTask]:
        return [t for t in self.tasks if t.needs_confirmation]


class _LLMEnrichment(BaseModel):
    executive_summary: str = ""
    topics: list[str] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    follow_ups: list[str] = Field(default_factory=list)


def _topics(text: str, top_k: int = 5) -> list[str]:
    words = [w for w in re.findall(r"[a-zA-Z][a-zA-Z\-]{3,}", text.lower()) if w not in _STOPWORDS]
    counts = Counter(words)
    keep = [w for w, n in counts.most_common(top_k * 2) if n >= 2][:top_k]
    if not keep:
        keep = [w for w, _ in counts.most_common(top_k)]
    return keep


def _baseline_summary(participants: list[str], topics: list[str], decisions: list[str], tasks: list[ExtractedTask], risks: list[str], duration_s: float) -> str:
    parts: list[str] = []
    who = ", ".join(participants[:4]) if participants else "the team"
    mins = int(round(duration_s / 60)) if duration_s else 0
    length = f" over about {mins} minute{'s' if mins != 1 else ''}" if mins else ""
    parts.append(f"{who} discussed {', '.join(topics[:3]) if topics else 'several topics'}{length}.")
    if decisions:
        parts.append(f"{len(decisions)} decision{'s were' if len(decisions) != 1 else ' was'} made, including: {decisions[0]}")
    if tasks:
        owners = sorted({t.assignee for t in tasks if t.assignee})
        parts.append(f"{len(tasks)} action item{'s' if len(tasks) != 1 else ''} came out of it" + (f" for {', '.join(owners)}." if owners else "."))
    if risks:
        parts.append(f"{len(risks)} risk{'s' if len(risks) != 1 else ''} or blocker{'s' if len(risks) != 1 else ''} were raised.")
    return " ".join(parts)


def summarize(
    transcript: MeetingTranscript,
    provider: Any | None = None,
    known_names: Iterable[str] | None = None,
    now: datetime | None = None,
    model: str | None = None,
) -> MeetingSummary:
    """Rule-based summary first; if ``provider`` is available, enrich it via structured output."""
    now = now or datetime.now()
    segments = transcript.segments
    participants = transcript.speakers
    names = list(dict.fromkeys([*(known_names or []), *participants]))
    decisions = [d.text for d in extract_decisions(segments)]
    risk_items = extract_risks(segments)
    risks = [r.text for r in risk_items if not r.is_blocker]
    blockers = [r.text for r in risk_items if r.is_blocker]
    tasks = extract_tasks(segments, names, now)
    topics = _topics(transcript.plain_text())
    summary = MeetingSummary(
        meeting_id=transcript.meeting_id, title=transcript.title, participants=participants, topics=topics,
        decisions=decisions, tasks=tasks, risks=risks, blockers=blockers, duration_s=transcript.duration_s,
        created_at=now,
        follow_ups=[t.title for t in tasks if t.needs_confirmation],
    )
    summary.executive_summary = _baseline_summary(participants, topics, decisions, tasks, risks + blockers, transcript.duration_s)

    if provider is None:
        return summary
    try:
        if hasattr(provider, "is_available") and not provider.is_available():
            return summary
        from nova.llm.base import ChatMessage, GenerationOptions
        from nova.llm.structured_output import generate_structured

        text = transcript.to_text()
        messages = [
            ChatMessage("system", "You summarise meetings for a busy professional. Be factual and concise; never invent details."),
            ChatMessage("user", f"Meeting transcript:\n{text[:8000]}\n\nWrite a 2-3 sentence executive summary, the main topics, "
                                "explicit decisions, risks or blockers, and follow-up questions that remain open."),
        ]
        enrichment = generate_structured(provider, messages, _LLMEnrichment, GenerationOptions(model=model), retries=1)
        if enrichment.executive_summary.strip():
            summary.executive_summary = enrichment.executive_summary.strip()
            summary.enriched_by_llm = True
        if enrichment.topics:
            summary.topics = list(dict.fromkeys([*enrichment.topics, *summary.topics]))[:8]
            summary.enriched_by_llm = True
        if enrichment.decisions:
            summary.decisions = list(dict.fromkeys([*summary.decisions, *enrichment.decisions]))
            summary.enriched_by_llm = True
        if enrichment.risks:
            summary.risks = list(dict.fromkeys([*summary.risks, *enrichment.risks]))
            summary.enriched_by_llm = True
        if enrichment.follow_ups:
            summary.follow_ups = list(dict.fromkeys([*summary.follow_ups, *enrichment.follow_ups]))
            summary.enriched_by_llm = True
        summary.tasks = refine_with_llm(summary.tasks, text, provider, model=model)
    except Exception as e:  # noqa: BLE001
        log.debug("LLM summary enrichment skipped: %s", e)
    return summary


def render_spoken(summary: MeetingSummary) -> str:
    """At most three short sentences suitable for TTS."""
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", summary.executive_summary.strip()) if s]
    out = sentences[:2] if sentences else ["The meeting is summarised."]
    confirmed = summary.confirmed_tasks
    if confirmed:
        first = confirmed[0]
        who = f" for {first.assignee}" if first.assignee else ""
        more = f" and {len(confirmed) - 1} more" if len(confirmed) > 1 else ""
        out.append(f"Key action: {first.title}{who}{more}.")
    elif summary.unconfirmed_tasks:
        out.append(f"There are {len(summary.unconfirmed_tasks)} possible tasks that need your confirmation.")
    return " ".join(out[:3])


def render_markdown(summary: MeetingSummary) -> str:
    lines: list[str] = [f"# {summary.title or 'Meeting summary'}", ""]
    if summary.created_at:
        lines.append(f"_{summary.created_at.strftime('%Y-%m-%d %H:%M')}_ ")
    lines += ["", "## Summary", summary.executive_summary or "_(none)_", ""]
    if summary.participants:
        lines += ["## Participants", *[f"- {p}" for p in summary.participants], ""]
    if summary.topics:
        lines += ["## Topics", *[f"- {t}" for t in summary.topics], ""]
    if summary.decisions:
        lines += ["## Decisions", *[f"- {d}" for d in summary.decisions], ""]
    if summary.tasks:
        lines.append("## Action items")
        for t in summary.tasks:
            who = f" — **{t.assignee}**" if t.assignee else " — _unassigned_"
            when = f" (by {t.deadline_text})" if t.deadline_text else ""
            flag = " ⚠ needs confirmation" if t.needs_confirmation else ""
            lines.append(f"- [ ] {t.title}{who}{when} [{t.priority}, {t.confidence}]{flag}")
        lines.append("")
    if summary.blockers:
        lines += ["## Blockers", *[f"- {b}" for b in summary.blockers], ""]
    if summary.risks:
        lines += ["## Risks", *[f"- {r}" for r in summary.risks], ""]
    if summary.follow_ups:
        lines += ["## Follow-ups", *[f"- {f}" for f in summary.follow_ups], ""]
    return "\n".join(lines).rstrip() + "\n"


__all__ = ["MeetingSummary", "render_markdown", "render_spoken", "summarize"]
