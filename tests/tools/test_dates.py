from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from nova.tools.dates import describe_when, parse_when, split_when

NOW = datetime(2026, 8, 25, 10, 0)  # Tuesday


@pytest.mark.parametrize(
    "text, expected, has_time",
    [
        ("today", datetime(2026, 8, 25, 11, 0), False),
        ("tomorrow", datetime(2026, 8, 26, 9, 0), False),
        ("tonight", datetime(2026, 8, 25, 21, 0), True),
        ("this evening", datetime(2026, 8, 25, 18, 0), True),
        ("tomorrow morning", datetime(2026, 8, 26, 9, 0), True),
        ("tomorrow evening", datetime(2026, 8, 26, 18, 0), True),
        ("tomorrow night", datetime(2026, 8, 26, 21, 0), True),
        ("Friday", datetime(2026, 8, 28, 9, 0), False),
        ("next Monday", datetime(2026, 8, 31, 9, 0), False),
        ("in 30 minutes", datetime(2026, 8, 25, 10, 30), True),
        ("in two hours", datetime(2026, 8, 25, 12, 0), True),
        ("after 2 hours", datetime(2026, 8, 25, 12, 0), True),
        ("in half an hour", datetime(2026, 8, 25, 10, 30), True),
        ("end of week", datetime(2026, 8, 28, 17, 0), True),
        ("end of day", datetime(2026, 8, 25, 17, 0), True),
        ("at 5 pm", datetime(2026, 8, 25, 17, 0), True),
        ("5:30", datetime(2026, 8, 25, 17, 30), True),
        ("26 Aug", datetime(2026, 8, 26, 9, 0), False),
        ("2026-08-26", datetime(2026, 8, 26, 9, 0), False),
        ("Aug 26 at 10am", datetime(2026, 8, 26, 10, 0), True),
        ("repu", datetime(2026, 8, 26, 9, 0), False),
        ("rēpu sayantram", datetime(2026, 8, 26, 18, 0), True),
        ("ivala", datetime(2026, 8, 25, 11, 0), False),
        ("eeroju", datetime(2026, 8, 25, 11, 0), False),
        ("aaj shaam", datetime(2026, 8, 25, 18, 0), True),
        ("parso", datetime(2026, 8, 27, 9, 0), False),
        ("kal subah", datetime(2026, 8, 26, 9, 0), True),
        ("udayam", datetime(2026, 8, 26, 9, 0), True),  # 9 AM already passed -> tomorrow morning
    ],
)
def test_parse_when(text, expected, has_time):
    p = parse_when(text, NOW)
    assert p is not None, text
    assert p.when == expected
    assert p.has_time is has_time


def test_after_lunch_is_ambiguous():
    p = parse_when("after lunch", NOW)
    assert p and p.when == datetime(2026, 8, 25, 13, 30) and p.ambiguous


def test_kal_is_ambiguous_but_future():
    p = parse_when("kal", NOW)
    assert p and p.ambiguous and p.when.date() == (NOW + timedelta(days=1)).date()


def test_vague_dependency_returns_none():
    assert parse_when("before deployment", NOW) is None
    assert parse_when("after the meeting", NOW) is None


def test_non_time_text_returns_none():
    assert parse_when("buy 3 apples", NOW) is None
    assert parse_when("", NOW) is None


def test_past_time_rolls_to_tomorrow():
    p = parse_when("at 8 am", NOW)
    assert p and p.when == datetime(2026, 8, 26, 8, 0)


def test_day_name_same_day_evening_goes_next_week():
    p = parse_when("Tuesday", NOW.replace(hour=20))
    assert p and p.when.date() == datetime(2026, 9, 1).date()


def test_split_when():
    rest, p = split_when("remind me to apply tomorrow", NOW)
    assert rest == "apply" and p and p.when.date() == datetime(2026, 8, 26).date()
    rest, p = split_when("call the client on Friday at 9 am", NOW)
    assert rest == "call the client" and p.when == datetime(2026, 8, 28, 9, 0)
    rest, p = split_when("take medicine in 30 minutes", NOW)
    assert rest == "take medicine" and p.has_time
    rest, p = split_when("water the plants", NOW)
    assert rest == "water the plants" and p is None


def test_describe_when():
    assert describe_when(datetime(2026, 8, 26, 17, 0), NOW) == "tomorrow at 5 PM"
    assert describe_when(datetime(2026, 8, 28, 9, 0), NOW) == "Friday at 9 AM"
    assert describe_when(datetime(2026, 8, 25, 13, 30), NOW) == "today at 1:30 PM"
    assert describe_when(datetime(2026, 12, 25, 9, 0), NOW) == "25 December at 9 AM"
    assert describe_when(datetime(2026, 8, 28, 9, 0), NOW, include_time=False) == "Friday"
