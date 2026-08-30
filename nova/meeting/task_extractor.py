"""Action-item extraction from meeting segments.

Deterministic rules run first (they must work without any LLM) and cover:

* direct assignment      "Reddy, finish the API by Friday" / "Munidhar please deploy this"
* self commitment        "I'll finish the API" / "I can take care of testing"
* implicit / unclear     "someone should fix this" / "we need to update the docs"
* code-mixed forms       "Reddy, repu deployment ki ready undali" / "Kal API complete karna hai"

Deadlines go through :func:`nova.tools.dates.parse_when` when available with a small
built-in fallback. An optional LLM pass (:func:`refine_with_llm`) can enrich the result.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any, Iterable, Literal

from pydantic import BaseModel, Field

from nova.logging.logger import get_logger
from nova.meeting.transcription import MeetingSegment

log = get_logger(__name__)

Priority = Literal["high", "medium", "low"]
Confidence = Literal["high", "medium", "low"]
TaskKind = Literal["direct", "self", "implicit"]


class ExtractedTask(BaseModel):
    title: str
    assignee: str | None = None
    assigned_by: str | None = None
    deadline: datetime | None = None
    deadline_text: str | None = None
    priority: Priority = "medium"
    confidence: Confidence = "medium"
    quote: str = ""
    needs_confirmation: bool = False
    kind: TaskKind = "direct"

    def spoken(self) -> str:
        who = f" for {self.assignee}" if self.assignee else ""
        when = f" by {self.deadline_text}" if self.deadline_text else ""
        return f"{self.title}{who}{when}"


class TaskList(BaseModel):
    tasks: list[ExtractedTask] = Field(default_factory=list)


# --------------------------------------------------------------------------- vocab
_ACTION_VERBS = {
    "finish", "complete", "deploy", "fix", "write", "update", "send", "review", "test", "create", "prepare",
    "check", "set", "schedule", "handle", "look", "make", "build", "push", "merge", "add", "remove", "implement",
    "investigate", "document", "share", "call", "email", "book", "get", "migrate", "refactor", "run", "ship",
    "draft", "design", "plan", "organize", "organise", "clean", "verify", "validate", "follow", "take", "do",
    "coordinate", "talk", "reach", "sync", "upload", "download", "install", "configure", "setup", "release",
    "publish", "debug", "resolve", "close", "open", "start", "kick", "wrap", "submit", "file", "order", "buy",
    "research", "explore", "confirm", "ask", "remind", "ping", "notify", "present", "demo", "record", "collect",
    "gather", "analyze", "analyse", "measure", "track", "monitor", "optimize", "optimise", "improve", "rewrite",
    "move", "pick", "own", "drive", "lead", "cover", "read", "learn", "study", "try", "help", "support", "work",
}
_NOT_NAMES = {
    "i", "we", "the", "let", "lets", "okay", "ok", "yes", "no", "so", "also", "and", "but", "then", "thanks",
    "sure", "well", "right", "now", "next", "first", "second", "finally", "please", "hey", "hi", "hello", "alright",
    "great", "good", "fine", "actually", "maybe", "today", "tomorrow", "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday", "this", "that", "it", "he", "she", "they", "you", "everyone", "everybody",
    "someone", "somebody", "anyone", "team", "guys", "folks", "all", "just", "if", "when", "can", "could", "would",
}
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_WEEKDAY_ALT = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"

_HIGH_PRIORITY = re.compile(r"\b(urgent(?:ly)?|asap|as soon as possible|critical|immediately|right away|top priority|high priority|jaldi|tondaraga|ventane|blocker)\b", re.I)
_LOW_PRIORITY = re.compile(r"\b(when(?:ever)? you (?:get|have) (?:a |the )?(?:chance|time|moment)|no rush|no hurry|low priority|nice to have|not urgent|eventually|at some point)\b", re.I)

_TIME_PHRASE = (
    r"(?:end of (?:the |this )?(?:day|week|month|sprint)|eod|eow|eom|today|tonight|tomorrow|day after tomorrow|"
    r"(?:next|this) (?:week|month|sprint|" + _WEEKDAY_ALT + r")|" + _WEEKDAY_ALT + r"(?: (?:morning|afternoon|evening|night))?|"
    r"\d{1,2}(?:st|nd|rd|th)?(?: of)? (?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]* \d{1,2}(?:st|nd|rd|th)?|"
    r"\d{1,2}(?::\d{2})? ?(?:am|pm)|noon|midnight|in (?:a |an |\d+ |two |three |four |five )?(?:hour|day|week|month)s?)"
)
_DEADLINE_RE = re.compile(r"\b(?P<prep>by|before|until|till|due|on|for)\s+(?:the\s+)?(?P<when>" + _TIME_PHRASE + r")\b", re.I)
_BARE_TIME_RE = re.compile(r"\b(?P<when>today|tonight|tomorrow|tmrw|eod|eow|end of (?:the )?(?:day|week)|next week|this week)\b", re.I)
_CODE_MIXED_TIME = {
    "repu": "tomorrow", "rēpu": "tomorrow", "kal": "tomorrow", "kaal": "tomorrow", "aaj": "today", "ivala": "today",
    "ivaala": "today", "eeroju": "today", "ee roju": "today", "ee vaaram": "this week", "is hafte": "this week",
    "vachche vaaram": "next week", "agle hafte": "next week", "ellundi": "day after tomorrow", "parso": "day after tomorrow",
}
_CODE_MIXED_TIME_RE = re.compile(r"\b(" + "|".join(sorted((re.escape(k) for k in _CODE_MIXED_TIME), key=len, reverse=True)) + r")\b", re.I)

# Telugu / Hindi verb endings that turn "<object> <verb> karna hai" into "<verb> <object>".
_CM_VERB_SUFFIX = r"(?:karna hai|karna hoga|karna padega|kar do|kar dena|karo|karlo|karna|cheyali|cheyyali|cheyandi|cheyyandi|chey|cheyyi|cheyy|cheyali ga|cheyyalsi undi|avvali|undali)"
_CM_READY_RE = re.compile(r"^(?P<obj>.+?)\s+(?:ki|ku|ke liye|kosam)?\s*ready\s+(?:undali|avvali|cheyali|cheyyali|karo|rakho|hona chahiye|karna hai)\b", re.I)
_CM_VERB_RE = re.compile(r"^(?P<obj>.+?)\s+(?P<verb>[a-z]+)\s+" + _CM_VERB_SUFFIX + r"\b", re.I)
_CM_MARKER_RE = re.compile(_CM_VERB_SUFFIX + r"|\b(?:undali|avvali|cheyali|cheyyali|karna|karo)\b", re.I)

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_LEAD_POLITE = re.compile(r"^(?:please\s+|kindly\s+|can you\s+|could you\s+|would you\s+|will you\s+|can you please\s+|could you please\s+|please can you\s+|just\s+|go ahead and\s+|make sure (?:to|you)\s+|try to\s+|also\s+)+", re.I)
_TRAIL_POLITE = re.compile(r"[,\s]*(?:please|okay|ok|thanks|thank you|alright|for me|if you can|if possible)[\s?.!]*$", re.I)
_MODAL_NEG = re.compile(r"\b(?:won't|will not|can't|cannot|not going to|don't|do not|didn't|never)\b", re.I)

_SELF_RE = re.compile(r"\bI(?:'ll|\s+will|\s+can|\s+am going to|'m going to|\s+shall|'m gonna|\s+am gonna|\s+plan to|\s+am planning to|\s+intend to)\s+(?P<task>.+)$", re.I)
_SELF_TAKE_RE = re.compile(r"\b(?:I(?:'ll|\s+will|\s+can)\s+)?(?:I\s+)?(?:take|own|handle|cover)\s+(?:care of\s+)?(?P<task>.+)$", re.I)
_IMPLICIT_SOMEONE_RE = re.compile(r"\b(?:someone|somebody|anyone|anybody|one of us)\s+(?:should|needs? to|has to|must|could|will have to|ought to)\s+(?P<task>.+)$", re.I)
_IMPLICIT_WE_RE = re.compile(r"\bwe\s+(?:need to|should|have to|must|ought to|will need to|still need to|got to|gotta)\s+(?P<task>.+)$", re.I)
_IMPLICIT_PASSIVE_RE = re.compile(r"^(?:the\s+)?(?P<obj>.+?)\s+(?:needs|has|should|must)\s+(?:to\s+)?be\s+(?P<verb>\w+)(?P<rest>.*)$", re.I)
_THIRD_PERSON_RE = re.compile(r"^(?P<name>[A-Za-z][\w'-]*)\s+(?:will|should|needs to|has to|is going to|can|must|could|is gonna|would)\s+(?P<task>.+)$", re.I)
_ASSIGN_RE = re.compile(r"\b(?:assign(?:ed|ing)?|give|hand)\s+(?P<task>.+?)\s+to\s+(?P<name>[A-Za-z][\w'-]*)\b", re.I)
_LEADING_NAME_RE = re.compile(r"^(?:hey\s+|hi\s+|okay\s+|ok\s+|so\s+|and\s+|also\s+)?(?P<name>[A-Za-z][\w'-]*)\s*[,:\-]\s*(?P<task>.+)$", re.I)
_LEADING_NAME_NOCOMMA_RE = re.compile(r"^(?P<name>[A-Za-z][\w'-]*)\s+(?P<task>(?:please|can you|could you|would you|kindly|pls)\b.+)$", re.I)
_TRAILING_NAME_RE = re.compile(r"^(?P<task>.+?)[,\s]+(?P<name>[A-Za-z][\w'-]*)\s*[?.!]*$", re.I)


# --------------------------------------------------------------------------- helpers
def _clean_title(text: str) -> str:
    title = text.strip()
    title = _DEADLINE_RE.sub("", title)
    title = _BARE_TIME_RE.sub("", title)
    title = _CODE_MIXED_TIME_RE.sub("", title)
    title = _HIGH_PRIORITY.sub("", title)
    title = _LOW_PRIORITY.sub("", title)
    title = _LEAD_POLITE.sub("", title)
    title = _TRAIL_POLITE.sub("", title)
    title = re.sub(r"\s+", " ", title).strip(" ,.;:!?-")
    title = re.sub(r"\s+,", ",", title)
    return title


def _looks_like_action(text: str) -> bool:
    words = re.findall(r"[a-z]+", text.lower())
    if not words:
        return False
    return words[0] in _ACTION_VERBS


def _infer_priority(sentence: str) -> Priority:
    if _HIGH_PRIORITY.search(sentence):
        return "high"
    if _LOW_PRIORITY.search(sentence):
        return "low"
    return "medium"


def _next_weekday(now: datetime, weekday: int, allow_today: bool = True) -> datetime:
    days = (weekday - now.weekday()) % 7
    if days == 0 and not allow_today:
        days = 7
    target = now + timedelta(days=days)
    return target.replace(hour=18, minute=0, second=0, microsecond=0)


def _fallback_when(phrase: str, now: datetime) -> datetime | None:
    p = phrase.strip().lower()
    p = _CODE_MIXED_TIME.get(p, p)
    eod = lambda d: d.replace(hour=18, minute=0, second=0, microsecond=0)  # noqa: E731
    if p in {"today", "tonight", "eod", "end of day", "end of the day", "end of this day"}:
        return eod(now)
    if p in {"tomorrow", "tmrw"}:
        return eod(now + timedelta(days=1))
    if p == "day after tomorrow":
        return eod(now + timedelta(days=2))
    if p in {"this week", "eow", "end of week", "end of the week", "end of this week"}:
        return _next_weekday(now, 4)
    if p in {"next week"}:
        return _next_weekday(now + timedelta(days=7 - now.weekday()), 0)
    if p in {"end of month", "eom", "end of the month", "end of this month"}:
        first_next = (now.replace(day=1) + timedelta(days=32)).replace(day=1)
        return eod(first_next - timedelta(days=1))
    if p in {"end of sprint", "end of the sprint", "next sprint", "this sprint"}:
        return _next_weekday(now, 4)
    m = re.match(r"^(?:(next|this)\s+)?(" + _WEEKDAY_ALT + r")(?:\s+\w+)?$", p)
    if m:
        wd = next((i for i, name in enumerate(_WEEKDAYS) if name.startswith(m.group(2)[:3])), None)
        if wd is not None:
            if m.group(1) == "next":
                return _next_weekday(now + timedelta(days=7), wd, allow_today=True)
            return _next_weekday(now, wd)
    m = re.match(r"^in (a |an |\d+ |two |three |four |five )?(hour|day|week|month)s?$", p)
    if m:
        words = {"a ": 1, "an ": 1, "two ": 2, "three ": 3, "four ": 4, "five ": 5}
        raw = (m.group(1) or "1 ").strip()
        n = words.get(m.group(1) or "", None) or (int(raw) if raw.isdigit() else 1)
        unit = m.group(2)
        delta = {"hour": timedelta(hours=n), "day": timedelta(days=n), "week": timedelta(weeks=n), "month": timedelta(days=30 * n)}[unit]
        return now + delta
    return None


def parse_deadline(text: str, now: datetime) -> tuple[datetime | None, str | None]:
    """Find a deadline phrase in ``text``. Returns ``(datetime | None, phrase | None)``."""
    phrase: str | None = None
    m = _DEADLINE_RE.search(text)
    if m:
        phrase = m.group("when")
    else:
        m2 = _BARE_TIME_RE.search(text)
        if m2:
            phrase = m2.group("when")
        else:
            m3 = _CODE_MIXED_TIME_RE.search(text)
            if m3:
                phrase = _CODE_MIXED_TIME[m3.group(1).lower()]
    if not phrase:
        return None, None
    when = _fallback_when(phrase, now)
    if when is None:
        try:
            from nova.tools.dates import parse_when  # type: ignore[import-not-found]

            parsed = parse_when(phrase, now)
            if parsed is not None and getattr(parsed, "when", None) is not None:
                when = parsed.when
        except ImportError:
            pass
        except Exception as e:  # noqa: BLE001
            log.debug("parse_when failed for %r: %s", phrase, e)
    return when, phrase


def _translate_code_mixed(text: str) -> str | None:
    """Turn a Telugu/Hindi-English mixed action into an English title, or ``None``."""
    body = _CODE_MIXED_TIME_RE.sub("", text).strip(" ,.;:!?")
    body = re.sub(r"\s+", " ", body)
    if not _CM_MARKER_RE.search(body):
        return None
    m = _CM_READY_RE.match(body)
    if m:
        return f"get {m.group('obj').strip()} ready"
    m = _CM_VERB_RE.match(body)
    if m:
        verb, obj = m.group("verb").lower(), m.group("obj").strip()
        obj = re.sub(r"^(?:ee|aa|yeh|woh|is|us|ye|vo)\s+", "", obj, flags=re.I)
        if verb in {"ready", "set"}:
            return f"get {obj} ready"
        return f"{verb} {obj}"
    # "<object> cheyali" without an explicit verb -> "do <object>"
    m = re.match(r"^(?P<obj>.+?)\s+(?:cheyali|cheyyali|cheyandi|cheyyandi|karo|karna hai)\b", body, re.I)
    if m:
        return f"do {m.group('obj').strip()}"
    return None


def _match_name(candidate: str, known: dict[str, str]) -> tuple[str | None, bool]:
    """Return ``(canonical_name, is_known)`` or ``(None, False)`` if it cannot be a person."""
    token = candidate.strip(" ,:")
    low = token.lower()
    if not token or low in _NOT_NAMES or not re.match(r"^[A-Za-z][\w'-]*$", token):
        return None, False
    if low in known:
        return known[low], True
    if token[0].isupper() and len(token) >= 2:
        return token, False
    return None, False


def _sentences(seg: MeetingSegment) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(seg.text.strip()) if s.strip()]


# --------------------------------------------------------------------------- main
def extract_tasks(
    segments: Iterable[MeetingSegment],
    known_names: Iterable[str] | None = None,
    now: datetime | None = None,
) -> list[ExtractedTask]:
    """Rule-based action-item extraction. Works fully offline."""
    now = now or datetime.now()
    known = {n.strip().lower(): n.strip() for n in (known_names or []) if n and n.strip()}
    tasks: list[ExtractedTask] = []
    seen: set[tuple[str, str | None]] = set()
    for seg in segments:
        speaker = seg.speaker
        for sentence in _sentences(seg):
            task = _extract_from_sentence(sentence, speaker, known, now)
            if task is None:
                continue
            key = (task.title.lower(), (task.assignee or "").lower() or None)
            if key in seen or len(task.title) < 3:
                continue
            seen.add(key)
            tasks.append(task)
    return tasks


def _build(
    title_text: str, sentence: str, kind: TaskKind, now: datetime, *, assignee: str | None, assigned_by: str | None,
    confidence: Confidence, needs_confirmation: bool, code_mixed_title: str | None = None,
) -> ExtractedTask | None:
    deadline, deadline_text = parse_deadline(sentence, now)
    title = code_mixed_title if code_mixed_title else _clean_title(title_text)
    if code_mixed_title:
        title = _clean_title(title) or title
    if not title:
        return None
    if len(title) > 120:
        title = title[:117].rstrip() + "..."
    return ExtractedTask(
        title=title, assignee=assignee, assigned_by=assigned_by, deadline=deadline, deadline_text=deadline_text,
        priority=_infer_priority(sentence), confidence=confidence, quote=sentence.strip(),
        needs_confirmation=needs_confirmation, kind=kind,
    )


def _extract_from_sentence(sentence: str, speaker: str | None, known: dict[str, str], now: datetime) -> ExtractedTask | None:
    s = sentence.strip()
    if not s or _MODAL_NEG.search(s) and not re.search(r"\bdon't forget\b", s, re.I):
        return None
    s = re.sub(r"\bdon't forget to\s+", "", s, flags=re.I)

    # --- direct: "Reddy, finish the API by Friday" / "Munidhar please deploy this"
    for pattern in (_LEADING_NAME_RE, _LEADING_NAME_NOCOMMA_RE):
        m = pattern.match(s)
        if m:
            name, is_known = _match_name(m.group("name"), known)
            if name:
                raw = m.group("task").strip()
                cm_title = _translate_code_mixed(raw)
                stripped = _clean_title(raw)
                if cm_title or _looks_like_action(stripped) or re.match(r"^(?:please|can you|could you|would you|kindly)\b", raw, re.I):
                    return _build(
                        raw, s, "direct", now, assignee=name, assigned_by=speaker,
                        confidence="high" if is_known else "medium", needs_confirmation=not is_known and not cm_title,
                        code_mixed_title=cm_title,
                    )
    # --- direct: "assign the docs to Priya"
    m = _ASSIGN_RE.search(s)
    if m:
        name, is_known = _match_name(m.group("name"), known)
        if name:
            return _build(m.group("task"), s, "direct", now, assignee=name, assigned_by=speaker,
                          confidence="high" if is_known else "medium", needs_confirmation=not is_known)
    # --- direct: "Reddy will handle the deployment"
    m = _THIRD_PERSON_RE.match(s)
    if m and m.group("name").lower() not in {"i", "we", "you", "it", "this", "that", "someone", "somebody"}:
        name, is_known = _match_name(m.group("name"), known)
        if name:
            raw = m.group("task").strip()
            if _looks_like_action(_clean_title(raw)):
                return _build(raw, s, "direct", now, assignee=name, assigned_by=speaker,
                              confidence="high" if is_known else "medium", needs_confirmation=not is_known)
    # --- direct: "Can you deploy this, Munidhar?"
    m = _TRAILING_NAME_RE.match(s)
    if m and re.match(r"^(?:please|can you|could you|would you|kindly|pls)\b", s, re.I):
        name, is_known = _match_name(m.group("name"), known)
        if name:
            return _build(m.group("task"), s, "direct", now, assignee=name, assigned_by=speaker,
                          confidence="high" if is_known else "medium", needs_confirmation=not is_known)

    # --- self commitment: "I'll finish the API" / "I can take care of testing"
    m = _SELF_RE.search(s)
    if m:
        raw = m.group("task").strip()
        if not re.match(r"^(?:be|have|need|try|see|let|think|say|tell you|get back)\b", raw, re.I) or re.match(r"^(?:try to|get back to)\b", raw, re.I):
            return _build(
                raw, s, "self", now, assignee=speaker, assigned_by=speaker,
                confidence="high" if speaker else "medium", needs_confirmation=speaker is None,
            )

    # --- implicit: "someone should fix this" (low) / "we need to update the docs" (medium)
    m = _IMPLICIT_SOMEONE_RE.search(s)
    if m:
        return _build(m.group("task"), s, "implicit", now, assignee=None, assigned_by=speaker,
                      confidence="low", needs_confirmation=True)
    m = _IMPLICIT_WE_RE.search(s)
    if m:
        return _build(m.group("task"), s, "implicit", now, assignee=None, assigned_by=speaker,
                      confidence="medium", needs_confirmation=True)
    m = _IMPLICIT_PASSIVE_RE.match(s)
    if m and m.group("verb").lower().rstrip("d") in _ACTION_VERBS | {"fixe", "update", "complete", "done", "do", "teste", "deploye", "reviewe"}:
        verb = m.group("verb").lower()
        verb = {"done": "do", "fixed": "fix", "updated": "update", "completed": "complete", "tested": "test",
                "deployed": "deploy", "reviewed": "review", "written": "write", "sent": "send"}.get(verb, verb.rstrip("d"))
        return _build(f"{verb} {m.group('obj')}{m.group('rest')}", s, "implicit", now, assignee=None, assigned_by=speaker,
                      confidence="low", needs_confirmation=True)

    # --- code-mixed implicit: "Kal API complete karna hai"
    cm_title = _translate_code_mixed(s)
    if cm_title:
        return _build(s, s, "implicit", now, assignee=None, assigned_by=speaker, confidence="medium",
                      needs_confirmation=True, code_mixed_title=cm_title)
    return None


# --------------------------------------------------------------------------- LLM refinement
_REFINE_SYSTEM = (
    "You extract action items from meeting transcripts. Only include tasks that are clearly stated. "
    "Keep titles short (imperative, under 12 words). Use the participant names exactly as they appear. "
    "Set needs_confirmation to true whenever the assignee or the task itself is unclear."
)


def refine_with_llm(tasks: list[ExtractedTask], transcript: str, provider: Any, model: str | None = None) -> list[ExtractedTask]:
    """Optionally enrich rule-based tasks with an LLM. Falls back to ``tasks`` on any failure."""
    if provider is None:
        return tasks
    try:
        from nova.llm.base import ChatMessage, GenerationOptions
        from nova.llm.structured_output import generate_structured

        if hasattr(provider, "is_available") and not provider.is_available():
            return tasks
        current = json.dumps([t.model_dump(mode="json") for t in tasks], ensure_ascii=False)
        messages = [
            ChatMessage("system", _REFINE_SYSTEM),
            ChatMessage("user", f"Transcript:\n{transcript[:6000]}\n\nTasks found so far:\n{current}\n\n"
                                "Return the complete, corrected list of tasks."),
        ]
        result = generate_structured(provider, messages, TaskList, GenerationOptions(model=model), retries=1)
    except Exception as e:  # noqa: BLE001
        log.debug("LLM task refinement skipped: %s", e)
        return tasks
    return merge_tasks(tasks, result.tasks)


def merge_tasks(base: list[ExtractedTask], extra: list[ExtractedTask]) -> list[ExtractedTask]:
    """Keep rule-based tasks; fill gaps from ``extra``; new LLM-only tasks need confirmation."""
    merged = [t.model_copy() for t in base]
    for cand in extra:
        title = cand.title.strip()
        if not title:
            continue
        match = next((t for t in merged if _similar(t.title, title)), None)
        if match is not None:
            if not match.assignee and cand.assignee:
                match.assignee = cand.assignee
            if not match.deadline_text and cand.deadline_text:
                match.deadline_text, match.deadline = cand.deadline_text, cand.deadline
            continue
        merged.append(cand.model_copy(update={
            "needs_confirmation": True, "confidence": "medium" if cand.confidence == "high" else cand.confidence,
        }))
    return merged


def _similar(a: str, b: str) -> bool:
    wa = set(re.findall(r"[a-z]+", a.lower())) - {"the", "a", "an", "to", "of", "this", "that"}
    wb = set(re.findall(r"[a-z]+", b.lower())) - {"the", "a", "an", "to", "of", "this", "that"}
    if not wa or not wb:
        return a.lower() == b.lower()
    return len(wa & wb) / len(wa | wb) >= 0.5


__all__ = ["ExtractedTask", "TaskList", "extract_tasks", "merge_tasks", "parse_deadline", "refine_with_llm"]
