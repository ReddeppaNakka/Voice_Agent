"""Calculator: safe arithmetic, percentages, unit conversions and date arithmetic (LOCAL)."""
from __future__ import annotations

import ast
import math
import operator
import re
from datetime import datetime
from typing import Any, Callable

from pydantic import BaseModel, Field

from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult
from nova.tools.dates import parse_when

_BIN_OPS: dict[type, Callable[[Any, Any], Any]] = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
}
_UNARY_OPS: dict[type, Callable[[Any], Any]] = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS: dict[str, Callable[..., Any]] = {
    "sqrt": math.sqrt, "abs": abs, "round": round, "min": min, "max": max, "pow": pow,
    "log": math.log, "log10": math.log10, "log2": math.log2, "sin": math.sin, "cos": math.cos,
    "tan": math.tan, "floor": math.floor, "ceil": math.ceil,
}
_CONSTS = {"pi": math.pi, "e": math.e}
_MAX_POW = 10_000


class UnsafeExpression(ValueError):
    pass


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left, right = _eval_node(node.left), _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > _MAX_POW or abs(left) > 1e12 and right > 1):
            raise UnsafeExpression("Exponent too large.")
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise ZeroDivisionError("Division by zero.")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
        return _FUNCS[node.func.id](*[_eval_node(a) for a in node.args])
    raise UnsafeExpression(f"Unsupported expression element: {type(node).__name__}")


def safe_eval(expression: str) -> float:
    """Evaluate an arithmetic expression. Raises :class:`UnsafeExpression` for anything else."""
    if len(expression) > 500:
        raise UnsafeExpression("Expression too long.")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError as e:
        raise UnsafeExpression(f"Could not parse expression: {e.msg}") from e
    return _eval_node(tree)


def format_number(value: float) -> str:
    if isinstance(value, float) and (math.isinf(value) or math.isnan(value)):
        return str(value)
    if float(value).is_integer() and abs(value) < 1e15:
        return f"{int(value):,}"
    rounded = round(value, 4)
    text = f"{rounded:,.4f}".rstrip("0").rstrip(".")
    return text


# --------------------------------------------------------------------------- spoken forms
_WORD_NUMS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "hundred": 100, "thousand": 1000,
}
_SPOKEN = [
    (r"\bsquare\s+root\s+of\s+([\d.]+)", r"sqrt(\1)"),
    (r"\bto\s+the\s+power\s+of\b", "**"), (r"\braised\s+to\b", "**"), (r"\bpower\b", "**"),
    (r"\bsquared\b", "**2"), (r"\bcubed\b", "**3"),
    (r"\bmultiplied\s+by\b", "*"), (r"\btimes\b", "*"), (r"×", "*"), (r"(?<=[\d)\s])x(?=[\s\d(])", "*"),
    (r"\bdivided\s+by\b", "/"), (r"÷", "/"), (r"\bover\b", "/"),
    (r"\bplus\b", "+"), (r"\badd(?:ed)?\s+to\b", "+"), (r"\bminus\b", "-"), (r"\bsubtract(?:ed)?\b", "-"),
    (r"\bmod(?:ulo)?\b", "%"), (r"\bpercent\b", "%"), (r"\bpi\b", "pi"),
]
_PREFIX = re.compile(
    r"^(?:hey\s+nova[, ]*)?(?:can\s+you\s+)?(?:please\s+)?(?:what\s+is|what's|whats|calculate|compute|evaluate|"
    r"how\s+much\s+is|tell\s+me|solve|convert)?\s*", re.I,
)
_PERCENT_OF = re.compile(r"^([\d.]+)\s*%\s*(?:of)\s*([\d.,]+)$")
_PERCENT_OFF = re.compile(r"^([\d.]+)\s*%\s*(off|discount\s+on|on\s+top\s+of|more\s+than|increase\s+on|added\s+to)\s*([\d.,]+)$")
_WHAT_PERCENT = re.compile(r"^([\d.,]+)\s+(?:is\s+)?(?:what|which)\s*%\s*of\s+([\d.,]+)$")
_CONVERT = re.compile(r"^([\d.,]+)\s*([a-z°]+)\s+(?:to|in|into|as)\s+([a-z°]+)$")
_DAYS_UNTIL = re.compile(r"^(?:how\s+many\s+)?days\s+(?:until|till|to|before|left\s+until)\s+(.+)$")
_DAYS_BETWEEN = re.compile(r"^(?:how\s+many\s+)?days\s+between\s+(.+?)\s+and\s+(.+)$")
_ALLOWED_CHARS = re.compile(r"^[\d\s+\-*/%().,eE^a-z]*$")

# unit table: canonical unit -> factor to base; groups keep dimensions separate.
_UNITS: dict[str, tuple[str, float]] = {
    "km": ("length", 1000.0), "kilometer": ("length", 1000.0), "kilometre": ("length", 1000.0),
    "m": ("length", 1.0), "meter": ("length", 1.0), "metre": ("length", 1.0),
    "cm": ("length", 0.01), "centimeter": ("length", 0.01), "mm": ("length", 0.001),
    "mile": ("length", 1609.344), "mi": ("length", 1609.344),
    "ft": ("length", 0.3048), "foot": ("length", 0.3048), "feet": ("length", 0.3048),
    "inch": ("length", 0.0254), "in": ("length", 0.0254), "inches": ("length", 0.0254),
    "kg": ("mass", 1.0), "kilogram": ("mass", 1.0), "g": ("mass", 0.001), "gram": ("mass", 0.001),
    "lb": ("mass", 0.45359237), "lbs": ("mass", 0.45359237), "pound": ("mass", 0.45359237),
    "oz": ("mass", 0.028349523), "ounce": ("mass", 0.028349523),
    "l": ("volume", 1.0), "liter": ("volume", 1.0), "litre": ("volume", 1.0), "ml": ("volume", 0.001),
    "gallon": ("volume", 3.785411784), "gal": ("volume", 3.785411784),
    "mb": ("data", 1.0), "megabyte": ("data", 1.0), "gb": ("data", 1024.0), "gigabyte": ("data", 1024.0),
    "kb": ("data", 1 / 1024), "kilobyte": ("data", 1 / 1024), "tb": ("data", 1024.0 * 1024), "terabyte": ("data", 1024.0 * 1024),
    "hour": ("time", 3600.0), "hr": ("time", 3600.0), "h": ("time", 3600.0), "minute": ("time", 60.0), "min": ("time", 60.0),
    "second": ("time", 1.0), "sec": ("time", 1.0), "s": ("time", 1.0), "day": ("time", 86400.0), "week": ("time", 604800.0),
    "c": ("temp", 0.0), "celsius": ("temp", 0.0), "°c": ("temp", 0.0), "f": ("temp", 0.0), "fahrenheit": ("temp", 0.0), "°f": ("temp", 0.0),
}


def _unit(name: str) -> str | None:
    n = name.lower().rstrip(".")
    if n in _UNITS:
        return n
    if n.endswith("s") and n[:-1] in _UNITS:
        return n[:-1]
    return None


def convert_units(value: float, src: str, dst: str) -> float | None:
    a, b = _unit(src), _unit(dst)
    if a is None or b is None or _UNITS[a][0] != _UNITS[b][0]:
        return None
    if _UNITS[a][0] == "temp":
        to_c = value if a.lstrip("°") in ("c", "celsius") else (value - 32) * 5 / 9
        return to_c if b.lstrip("°") in ("c", "celsius") else to_c * 9 / 5 + 32
    return value * _UNITS[a][1] / _UNITS[b][1]


def _words_to_digits(text: str) -> str:
    return re.sub(r"\b(" + "|".join(_WORD_NUMS) + r")\b", lambda m: str(_WORD_NUMS[m.group(1)]), text)


def normalize(text: str) -> str:
    t = text.strip().lower().rstrip("?.! ")
    t = _PREFIX.sub("", t).strip()
    t = _words_to_digits(t)
    for pat, rep in _SPOKEN:
        t = re.sub(pat, rep, t)
    t = t.replace("^", "**").replace("equals", "").replace("=", "").strip()
    return re.sub(r"\s+", " ", t)


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def evaluate_expression(text: str, now: datetime | None = None) -> str | None:
    """Deterministic fast path: returns a spoken answer or ``None`` if ``text`` is not a calculation."""
    if not text or not text.strip():
        return None
    t = normalize(text)
    if not t:
        return None
    try:
        m = _DAYS_BETWEEN.match(t)
        if m:
            a, b = parse_when(m.group(1), now), parse_when(m.group(2), now)
            if a and b:
                return f"{abs((b.when.date() - a.when.date()).days)} days"
            return None
        m = _DAYS_UNTIL.match(t)
        if m:
            target = parse_when(m.group(1), now)
            if target is None:
                return None
            days = (target.when.date() - (now or datetime.now()).date()).days
            return f"{days} days" if days != 1 else "1 day"
        m = _PERCENT_OF.match(t)
        if m:
            return format_number(_num(m.group(2)) * _num(m.group(1)) / 100)
        m = _PERCENT_OFF.match(t)
        if m:
            pct, kind, base = _num(m.group(1)), m.group(2), _num(m.group(3))
            factor = 1 - pct / 100 if kind in ("off", "discount on") else 1 + pct / 100
            return format_number(base * factor)
        m = _WHAT_PERCENT.match(t)
        if m:
            base = _num(m.group(2))
            if base == 0:
                return None
            return f"{format_number(_num(m.group(1)) / base * 100)} percent"
        m = _CONVERT.match(t)
        if m:
            result = convert_units(_num(m.group(1)), m.group(2), m.group(3))
            if result is None:
                return None
            return f"{format_number(result)} {m.group(3)}"
        # plain arithmetic: only if it looks like math (has a digit and only allowed characters)
        expr = t.replace(",", "")
        if not re.search(r"\d", expr) or not _ALLOWED_CHARS.match(expr):
            return None
        if re.search(r"[a-z]", expr):
            words = set(re.findall(r"[a-z_]+", expr))
            if not words <= (set(_FUNCS) | set(_CONSTS)):
                return None
        if expr.endswith("%"):
            return format_number(safe_eval(expr[:-1]) / 100)
        return format_number(safe_eval(expr))
    except (UnsafeExpression, ZeroDivisionError, ValueError, OverflowError, TypeError):
        return None


class CalculatorInput(BaseModel):
    expression: str = Field(description="The calculation, conversion or percentage question, as spoken.")


class CalculatorTool(Tool):
    name = "calculator"
    description = "Arithmetic, percentages, unit conversions and day counts. Never executes code."
    input_model = CalculatorInput
    risk_level = RiskLevel.LOW
    examples = (
        "what is 25 percent of 80",
        "calculate 12 times 8 plus 3",
        "convert 5 kilometers to miles",
        "how many days until 2026-12-25",
        "square root of 144",
    )

    def run(self, params: CalculatorInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        text = params.expression
        try:
            answer = evaluate_expression(text)
        except Exception as e:  # noqa: BLE001
            return ToolResult.fail(f"I couldn't calculate that: {e}")
        if answer is None:
            try:
                normalize(text) and safe_eval(normalize(text))
            except UnsafeExpression as e:
                return ToolResult.fail(f"I can only do arithmetic, not that. {e}")
            except (ZeroDivisionError, ValueError, OverflowError) as e:
                return ToolResult.fail(f"That doesn't compute: {e}")
            return ToolResult.fail("I couldn't understand that calculation.")
        return ToolResult.ok(f"That's {answer}.", expression=normalize(text), result=answer)


__all__ = ["CalculatorTool", "evaluate_expression", "safe_eval", "convert_units", "UnsafeExpression"]
