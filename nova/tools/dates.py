"""Natural-language date/time parsing for spoken requests (LOCAL, deterministic).

Custom rules run first (fast, predictable, multilingual: English plus common Telugu/Hindi
time words). ``dateparser`` is only a fallback for phrases the rules do not know.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

DEFAULT_HOUR = 9  # when only a day is given ("tomorrow") we pick a sensible morning hour

_NUM_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "ninety": 90, "half": 0.5, "couple": 2,
}
_NUM_WORD_RE = r"(?:\d+(?:\.\d+)?|" + "|".join(_NUM_WORDS) + r")"

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
    "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))

_DAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}
_DAY_RE = "|".join(sorted(_DAYS, key=len, reverse=True))

# day-offset keywords (English + Telugu/Hindi transliterations). value: (offset_days, ambiguous)
_DAY_WORDS: list[tuple[str, int, bool]] = [
    (r"day after tomorrow", 2, False), (r"parso", 2, False), (r"ellundi", 2, False),
    (r"tomorrow", 1, False), (r"tmrw", 1, False), (r"r[eē]pu", 1, False), (r"kal", 1, True),
    (r"today", 0, False), (r"tonight", 0, False), (r"ivaala", 0, False), (r"ivala", 0, False),
    (r"eeroju", 0, False), (r"aaj", 0, False),
]
# period-of-day words: (regex, hour, minute, ambiguous)
_PERIODS: list[tuple[str, int, int, bool]] = [
    (r"after lunch", 13, 30, True), (r"lunch ?time", 13, 0, True),
    (r"tonight", 21, 0, False), (r"night", 21, 0, False), (r"raat(?:ri)?", 21, 0, False),
    (r"evening", 18, 0, False), (r"sayantram", 18, 0, False), (r"shaam", 18, 0, False),
    (r"afternoon", 15, 0, False), (r"madhyahnam", 15, 0, False), (r"dopahar", 15, 0, False),
    (r"morning", 9, 0, False), (r"udayam", 9, 0, False), (r"subah", 9, 0, False),
    (r"noon", 12, 0, False), (r"midnight", 0, 0, False),
]
_UNIT_SECONDS = {
    "second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600,
    "day": 86400, "week": 604800,
}

_TIME_RE = re.compile(
    r"(?<![\d:])(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.|o'?clock)?(?![\d:])", re.I
)
_RELATIVE_RE = re.compile(
    rf"\b(?:in|after|within)\s+(?:about\s+|around\s+)?(?:(?:a|an)\s+)?(?:(couple)\s+of\s+|(half)\s+(?:an\s+|a\s+)?)?"
    rf"({_NUM_WORD_RE})?\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)\b(?:\s+from\s+now)?",
    re.I,
)
_FROM_NOW_RE = re.compile(
    rf"\b({_NUM_WORD_RE})\s+(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)\s+from\s+now\b", re.I
)
_ISO_RE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_DMY_RE = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_RE})\b(?:\s*,?\s*(\d{{4}}))?", re.I)
_MDY_RE = re.compile(rf"\b({_MONTH_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:\s*,?\s*(\d{{4}}))?", re.I)
_SLASH_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")
_DAYNAME_RE = re.compile(rf"\b(next|this|coming|on)?\s*({_DAY_RE})\b", re.I)
_NEXT_WEEK_RE = re.compile(r"\bnext\s+week\b", re.I)
_END_OF_RE = re.compile(r"\b(?:by\s+|at\s+)?(?:the\s+)?end\s+of\s+(?:the\s+)?(day|week|month|today)\b", re.I)
_VAGUE_RE = re.compile(r"\b(before|after|once|when)\s+(?:the\s+|my\s+)?([a-z]+)\b", re.I)


@dataclass
class ParsedWhen:
    when: datetime
    confidence: float
    ambiguous: bool
    matched: str
    has_time: bool


def _num(token: str | None) -> float | None:
    if not token:
        return None
    token = token.lower()
    if token in _NUM_WORDS:
        return float(_NUM_WORDS[token])
    try:
        return float(token)
    except ValueError:
        return None


def _unit_seconds(unit: str) -> int:
    u = unit.lower().rstrip("s")
    return _UNIT_SECONDS.get(u, 60)


def _next_weekday(base: datetime, weekday: int, force_next_week: bool = False) -> datetime:
    days = (weekday - base.weekday()) % 7
    if days == 0 and not force_next_week:
        days = 7 if base.hour >= 18 else 0
    if force_next_week and days == 0:
        days = 7
    return base + timedelta(days=days)


def _strip_matches(text: str, spans: list[tuple[int, int]]) -> str:
    out = list(text)
    for a, b in spans:
        for i in range(a, b):
            out[i] = " "
    return "".join(out)


def parse_when(text: str, now: datetime | None = None) -> ParsedWhen | None:  # noqa: C901 - rule table
    """Parse a spoken date/time phrase. Returns ``None`` when nothing usable was found."""
    now = now or datetime.now()
    if not text or not text.strip():
        return None
    src = " " + text.strip().lower() + " "
    matched: list[str] = []
    confidence = 0.0
    ambiguous = False
    has_time = False
    day: datetime | None = None
    hour: int | None = None
    minute = 0
    working = src

    # 1. relative durations: "in 30 minutes", "after two hours", "2 hours from now"
    m = _RELATIVE_RE.search(working) or _FROM_NOW_RE.search(working)
    if m:
        if m.re is _RELATIVE_RE:
            couple, half, num, unit = m.group(1), m.group(2), m.group(3), m.group(4)
            qty = 2.0 if couple else (0.5 if half else (_num(num) if num else 1.0))
        else:
            qty, unit = _num(m.group(1)), m.group(2)
        if qty is not None:
            when = now + timedelta(seconds=qty * _unit_seconds(unit))
            return ParsedWhen(when.replace(microsecond=0), 0.9, False, m.group(0).strip(), True)

    # 2. explicit dates
    m = _ISO_RE.search(working)
    if m:
        try:
            day = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            matched.append(m.group(0))
            confidence = 0.95
            working = _strip_matches(working, [m.span()])
        except ValueError:
            day = None
    if day is None:
        m = _DMY_RE.search(working) or _MDY_RE.search(working)
        if m:
            if m.re is _DMY_RE:
                d, mon, year = int(m.group(1)), _MONTHS[m.group(2).lower()], m.group(3)
            else:
                mon, d, year = _MONTHS[m.group(1).lower()], int(m.group(2)), m.group(3)
            try:
                y = int(year) if year else now.year
                day = datetime(y, mon, d)
                if not year and day.date() < now.date():
                    day = datetime(y + 1, mon, d)
                matched.append(m.group(0))
                confidence = 0.9
                working = _strip_matches(working, [m.span()])
            except ValueError:
                day = None
    if day is None:
        m = _SLASH_RE.search(working)
        if m:
            d, mon, year = int(m.group(1)), int(m.group(2)), m.group(3)
            try:
                y = int(year) if year else now.year
                y = y + 2000 if y < 100 else y
                day = datetime(y, mon, d)
                if not year and day.date() < now.date():
                    day = datetime(y + 1, mon, d)
                matched.append(m.group(0))
                confidence = 0.8
                working = _strip_matches(working, [m.span()])
            except ValueError:
                day = None

    # 3. end of day/week/month
    if day is None:
        m = _END_OF_RE.search(working)
        if m:
            what = m.group(1).lower()
            if what in ("day", "today"):
                day = now
            elif what == "week":
                day = _next_weekday(now.replace(hour=0), 4, force_next_week=False)
                if day.date() < now.date():
                    day = now
            else:
                nxt = (now.replace(day=1) + timedelta(days=32)).replace(day=1)
                day = nxt - timedelta(days=1)
            hour, minute, has_time = 17, 0, True
            confidence = 0.8
            matched.append(m.group(0))
            working = _strip_matches(working, [m.span()])

    # 4. day keywords (today / tomorrow / kal / repu ...)
    if day is None:
        for pat, offset, amb in _DAY_WORDS:
            m = re.search(rf"\b{pat}\b", working)
            if m:
                day = now + timedelta(days=offset)
                ambiguous = ambiguous or amb
                confidence = 0.6 if amb else 0.85
                if pat != "tonight":  # tonight also carries a time, handled in periods
                    matched.append(m.group(0))
                    working = _strip_matches(working, [m.span()])
                break

    # 5. day names / next week
    if day is None:
        m = _DAYNAME_RE.search(working)
        if m:
            prefix = (m.group(1) or "").lower()
            weekday = _DAYS[m.group(2).lower()]
            day = _next_weekday(now, weekday, force_next_week=(prefix == "next"))
            confidence = 0.85
            matched.append(m.group(0).strip())
            working = _strip_matches(working, [m.span()])
        else:
            m = _NEXT_WEEK_RE.search(working)
            if m:
                day = _next_weekday(now, 0, force_next_week=True)
                confidence = 0.7
                matched.append(m.group(0))
                working = _strip_matches(working, [m.span()])

    # 6. explicit clock time
    m = _TIME_RE.search(working)
    while m:
        h, mi, suffix = int(m.group(1)), m.group(2), (m.group(3) or "").lower().replace(".", "")
        bare = not suffix and not mi
        # A bare number without "at"/":"/am/pm is probably not a time ("buy 3 apples").
        if bare and not m.group(0).strip().startswith("at"):
            m = _TIME_RE.search(working, m.end())
            continue
        if 0 <= h <= 24 and (mi is None or 0 <= int(mi) < 60):
            if suffix.startswith("p") and h < 12:
                h += 12
            elif suffix.startswith("a") and h == 12:
                h = 0
            elif not suffix and 1 <= h <= 6:
                h += 12  # "at 5" almost always means afternoon/evening
            hour, minute, has_time = h % 24, int(mi or 0), True
            confidence = max(confidence, 0.9 if suffix or mi else 0.7)
            matched.append(m.group(0).strip())
            working = _strip_matches(working, [m.span()])
        break

    # 7. period-of-day words
    if hour is None:
        for pat, h, mi, amb in _PERIODS:
            m = re.search(rf"\b{pat}\b", working)
            if m:
                hour, minute, has_time = h, mi, True
                ambiguous = ambiguous or amb
                confidence = max(confidence, 0.65 if amb else 0.75)
                matched.append(m.group(0))
                working = _strip_matches(working, [m.span()])
                break
    elif re.search(r"\b(morning|udayam|subah)\b", working):
        m = re.search(r"\b(morning|udayam|subah)\b", working)
        if hour >= 12 and not any("pm" in x for x in matched):
            hour -= 12
        matched.append(m.group(0))  # type: ignore[union-attr]
        working = _strip_matches(working, [m.span()])  # type: ignore[union-attr]

    if day is None and hour is None:
        # "before deployment", "after the meeting" — a real dependency, not a time.
        if _VAGUE_RE.search(src):
            return None
        return _dateparser_fallback(text, now)

    base = day or now
    if hour is None:
        if day is not None and day.date() == now.date() and confidence >= 0.85 and "today" not in matched:
            pass
        hour, minute = DEFAULT_HOUR, 0
        has_time = False
        if day is not None and day.date() == now.date():
            # "today" with no time: later today (next full hour) rather than 9 AM in the past.
            if now.hour >= DEFAULT_HOUR:
                hour, minute = (now.hour + 1) % 24, 0
    when = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if day is None and when <= now:
        when += timedelta(days=1)
    return ParsedWhen(when, round(confidence, 2), ambiguous, " ".join(matched).strip(), has_time)


def _dateparser_fallback(text: str, now: datetime) -> ParsedWhen | None:
    try:
        from dateparser.search import search_dates
    except Exception:  # noqa: BLE001 - optional dependency
        return None
    try:
        found = search_dates(
            text,
            languages=["en"],
            settings={"PREFER_DATES_FROM": "future", "RELATIVE_BASE": now, "RETURN_AS_TIMEZONE_AWARE": False},
        )
    except Exception:  # noqa: BLE001
        return None
    if not found:
        return None
    for phrase, dt in found:
        # Only accept matches that look like dates (avoid "may", "sat", "apply"...).
        if re.search(r"\d", phrase) or re.search(rf"\b({_MONTH_RE}|{_DAY_RE})\b", phrase, re.I):
            return ParsedWhen(dt.replace(microsecond=0), 0.5, True, phrase, bool(dt.hour or dt.minute))
    return None


def _spoken_time(dt: datetime) -> str:
    hour12 = dt.hour % 12 or 12
    suffix = "AM" if dt.hour < 12 else "PM"
    return f"{hour12}:{dt.minute:02d} {suffix}" if dt.minute else f"{hour12} {suffix}"


def describe_when(dt: datetime, now: datetime | None = None, include_time: bool = True) -> str:
    """Spoken description: 'tomorrow at 5 PM', 'Friday at 9 AM', '26 August at 10 AM'."""
    now = now or datetime.now()
    delta_days = (dt.date() - now.date()).days
    if delta_days == 0:
        day = "today"
    elif delta_days == 1:
        day = "tomorrow"
    elif delta_days == -1:
        day = "yesterday"
    elif 1 < delta_days < 7:
        day = dt.strftime("%A")
    elif dt.year == now.year:
        day = f"{dt.day} {dt.strftime('%B')}"
    else:
        day = f"{dt.day} {dt.strftime('%B %Y')}"
    return f"{day} at {_spoken_time(dt)}" if include_time else day


_LEADING = re.compile(
    r"^(?:please\s+)?(?:remind\s+me\s+(?:to|that|about)?|remind\s+me|set\s+(?:a\s+)?reminder\s+(?:to|for)?|"
    r"add\s+(?:a\s+)?(?:task|todo)\s+(?:to|for)?|create\s+(?:a\s+)?task\s+(?:to|for)?|"
    r"i\s+need\s+to|i\s+have\s+to|to)\s+",
    re.I,
)
_DANGLING = re.compile(r"\s+(at|on|by|for|in|the|a|an|to|of|and)\s*$", re.I)


def split_when(text: str, now: datetime | None = None) -> tuple[str, ParsedWhen | None]:
    """Separate the time phrase from the rest of the sentence.

    "remind me to apply tomorrow" -> ("apply", ParsedWhen(tomorrow))
    """
    parsed = parse_when(text, now)
    rest = text.strip()
    if parsed and parsed.matched:
        for phrase in parsed.matched.split(" "):
            if not phrase:
                continue
            rest = re.sub(rf"(?<!\w){re.escape(phrase)}(?!\w)", " ", rest, count=1, flags=re.I)
        # remove multi-word matched phrases that were joined by spaces above but also whole
        rest = re.sub(rf"(?<!\w){re.escape(parsed.matched)}(?!\w)", " ", rest, flags=re.I)
    rest = re.sub(r"\s+", " ", rest).strip(" ,.!?")
    rest = _LEADING.sub("", rest)
    for _ in range(3):
        rest = _DANGLING.sub("", rest)
    rest = re.sub(r"\s+", " ", rest).strip(" ,.!?")
    return rest, parsed


__all__ = ["ParsedWhen", "parse_when", "describe_when", "split_when", "DEFAULT_HOUR"]
