from __future__ import annotations

from datetime import datetime

import pytest

from nova.tools.calculator import CalculatorTool, UnsafeExpression, evaluate_expression, safe_eval

NOW = datetime(2026, 8, 25, 10, 0)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("2+2", "4"), ("what is 12 times 8 plus 3", "99"), ("5 x 4", "20"), ("5 × 4", "20"), ("10 divided by 4", "2.5"),
        ("3 squared", "9"), ("2 to the power of 10", "1,024"), ("square root of 144", "12"), ("sqrt(16) + abs(-2)", "6"),
        ("what's 7 plus 8", "15"), ("100 minus 45", "55"), ("(2 + 3) * 4", "20"), ("2 ** 8", "256"), ("pi * 2", "6.2832"),
        ("25% of 80", "20"), ("what is 15 percent of 200", "30"), ("10% off 50", "45"), ("20 is what % of 80", "25 percent"),
        ("5 km to miles", "3.1069 miles"), ("70 kg in lbs", "154.3236 lbs"), ("100 c to f", "212 f"), ("32 f to c", "0 c"),
        ("2 hours in minutes", "120 minutes"), ("1024 mb to gb", "1 gb"), ("10 cm to inches", "3.937 inches"), ("3 l to gallons", "0.7925 gallons"),
        ("days until 2026-12-25", "122 days"), ("how many days until 26 Aug", "1 day"), ("days between 2026-01-01 and 2026-12-31", "364 days"),
    ],
)
def test_evaluate_expression(text, expected):
    assert evaluate_expression(text, NOW) == expected


@pytest.mark.parametrize("text", ["hello there", "open notepad", "remind me at 5", "", "km to miles", "5 kg to miles"])
def test_non_math_returns_none(text):
    assert evaluate_expression(text, NOW) is None


@pytest.mark.parametrize("expr", ["__import__('os').system('dir')", "open('x')", "(1).__class__", "[1,2]", "a=1", "1 if 2 else 3", "lambda: 1", "2 ** 999999"])
def test_unsafe_rejected(expr):
    with pytest.raises(UnsafeExpression):
        safe_eval(expr)
    assert evaluate_expression(expr, NOW) is None


def test_division_by_zero():
    assert evaluate_expression("5 / 0", NOW) is None


def test_tool(ctx):
    tool = CalculatorTool()
    res = tool.execute({"expression": "what is 25 percent of 80"}, ctx)
    assert res.success and "20" in res.output and res.data["result"] == "20"
    bad = tool.execute({"expression": "__import__('os')"}, ctx)
    assert not bad.success
    assert tool.examples and tool.name == "calculator"
