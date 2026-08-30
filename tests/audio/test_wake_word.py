import threading

import pytest

from nova.app.config import NovaConfig
from nova.audio.wake_word import MockWakeWordDetector, match_wake_word, strip_wake_word

WORDS = ["hey nova", "nova", "jarvis"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Hey Nova, what time is it?", "hey nova"),
        ("hey nova", "hey nova"),
        ("Nova! open the file", "nova"),
        ("Hey Nover what's up", "hey nova"),
        ("Jarvis, lights on", "jarvis"),
        ("what time is it", None),
        ("", None),
        ("November rain", None),
    ],
)
def test_match_wake_word(text, expected):
    assert match_wake_word(text, WORDS) == expected


def test_strip_wake_word():
    assert strip_wake_word("Hey Nova, what time is it", WORDS) == "what time is it"
    assert strip_wake_word("nova what time is it?", WORDS) == "what time is it?"
    assert strip_wake_word("what time is it", WORDS) == "what time is it"
    assert strip_wake_word("Hey Nova", WORDS) == ""


def test_mock_detector():
    det = MockWakeWordDetector([None, "hey nova"], words=WORDS)
    cancel = threading.Event()
    assert det.listen(cancel) == "hey nova"
    assert det.matches("Hey nova!") == "hey nova"
    assert det.listen(cancel) is None
    cancel.set()
    assert det.listen(cancel) is None


def test_factory_returns_mock():
    from nova.audio.wake_word import create_wake_word_detector

    det = create_wake_word_detector(NovaConfig.mock(), container=None)
    assert isinstance(det, MockWakeWordDetector)
    assert det.words == ["hey nova", "nova"]
