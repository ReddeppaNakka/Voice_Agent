"""OPTIONAL ONLINE — weather via Open-Meteo (free, no key)."""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field

from nova.app.config import NovaConfig
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult
from nova.tools.dates import parse_when
from nova.tools.web_search import OFFLINE_MESSAGE, USER_AGENT

_WMO = {
    0: "clear skies", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers",
    82: "heavy showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorms",
    96: "thunderstorms with hail", 99: "severe thunderstorms with hail",
}


def describe_code(code: int | None) -> str:
    return _WMO.get(int(code), "mixed conditions") if code is not None else "unknown conditions"


@dataclass
class DayForecast:
    day: date
    high_c: float
    low_c: float
    precipitation_chance: int
    condition: str


@dataclass
class WeatherReport:
    location: str
    current_c: float | None
    current_condition: str
    days: list[DayForecast] = field(default_factory=list)


class WeatherProvider(ABC):
    name = "base"

    @abstractmethod
    def forecast(self, location: str, days: int = 3) -> WeatherReport: ...


class OpenMeteoProvider(WeatherProvider):
    name = "open-meteo"
    geocode_url = "https://geocoding-api.open-meteo.com/v1/search"
    forecast_url = "https://api.open-meteo.com/v1/forecast"

    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout

    def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        import httpx

        r = httpx.get(url, params=params, headers={"User-Agent": USER_AGENT}, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def forecast(self, location: str, days: int = 3) -> WeatherReport:
        geo = self._get(self.geocode_url, {"name": location, "count": 1, "language": "en", "format": "json"})
        hits = geo.get("results") or []
        if not hits:
            raise LookupError(f"Unknown location: {location}")
        place = hits[0]
        data = self._get(self.forecast_url, {
            "latitude": place["latitude"], "longitude": place["longitude"], "timezone": "auto",
            "current": "temperature_2m,weather_code",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
            "forecast_days": max(1, min(days, 7)),
        })
        cur = data.get("current") or {}
        daily = data.get("daily") or {}
        out: list[DayForecast] = []
        for i, d in enumerate(daily.get("time") or []):
            out.append(DayForecast(
                day=date.fromisoformat(d), high_c=float(daily["temperature_2m_max"][i]), low_c=float(daily["temperature_2m_min"][i]),
                precipitation_chance=int((daily.get("precipitation_probability_max") or [0] * 10)[i] or 0),
                condition=describe_code((daily.get("weather_code") or [None] * 10)[i]),
            ))
        name = place.get("name", location)
        return WeatherReport(name, cur.get("temperature_2m"), describe_code(cur.get("weather_code")), out)


class MockWeatherProvider(WeatherProvider):
    name = "mock"

    def __init__(self, report: WeatherReport | None = None) -> None:
        self._report = report
        self.calls: list[str] = []

    def forecast(self, location: str, days: int = 3) -> WeatherReport:
        self.calls.append(location)
        if self._report:
            return self._report
        today = date.today()
        return WeatherReport(location or "Hyderabad", 29.0, "partly cloudy", [
            DayForecast(today, 32.0, 24.0, 20, "partly cloudy"),
            DayForecast(today + timedelta(days=1), 31.0, 23.0, 70, "light rain"),
            DayForecast(today + timedelta(days=2), 30.0, 23.0, 40, "showers"),
        ])


def make_weather_provider(config: NovaConfig) -> WeatherProvider:
    return MockWeatherProvider() if config.online.weather_provider == "mock" else OpenMeteoProvider()


_LOCATION_RE = re.compile(r"\b(?:in|at|for)\s+([A-Za-z][A-Za-z .'-]+?)(?:\s+(?:today|tomorrow|tonight|this|next|on)\b|[?.!,]|$)", re.I)


def extract_location(text: str) -> str | None:
    m = _LOCATION_RE.search(text or "")
    if not m:
        return None
    loc = m.group(1).strip()
    if loc.lower() in ("the morning", "the evening", "the afternoon", "the weekend", "the week"):
        return None
    return loc


class WeatherInput(BaseModel):
    location: str | None = Field(default=None, description="City name; defaults to the configured location.")
    when: str = Field(default="today", description="'today', 'tomorrow', a weekday or 'week'.")


class WeatherTool(Tool):
    name = "weather"
    description = "Current weather and the next few days' forecast for a city. Needs internet."
    input_model = WeatherInput
    risk_level = RiskLevel.LOW
    requires_online = True
    examples = ("what's the weather like today", "will it rain tomorrow in Hyderabad", "weather forecast for this week", "how hot is it in Delhi")

    def __init__(self, config: NovaConfig | None = None, provider: WeatherProvider | None = None) -> None:
        self._provider = provider or (make_weather_provider(config) if config else OpenMeteoProvider())

    def run(self, params: WeatherInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        if not ctx.container.online.is_connected():
            return ToolResult(success=False, output=OFFLINE_MESSAGE, error="offline", source="online")
        location = params.location or extract_location(ctx.user_request) or ctx.container.config.online.default_location
        if not location:
            return ToolResult(success=False, output="Which city should I check the weather for?", error="no location",
                              data={"needs_clarification": True}, source="online")
        when_text = f"{params.when} {ctx.user_request}".lower()
        wants_week = "week" in when_text
        try:
            report = self._provider.forecast(location, days=7 if wants_week else 3)
        except LookupError:
            return ToolResult(success=False, output=f"I couldn't find a place called {location}.", error="unknown location", source="online")
        except Exception as e:  # noqa: BLE001
            return ToolResult(success=False, output="I couldn't reach the weather service right now.", error=f"{type(e).__name__}: {e}", source="online")

        target_day = date.today()
        label = "Today"
        parsed = parse_when(params.when) if params.when and params.when != "today" else None
        if parsed:
            target_day = parsed.when.date()
            delta = (target_day - date.today()).days
            label = "Tomorrow" if delta == 1 else ("Today" if delta == 0 else parsed.when.strftime("On %A"))
        payload: dict[str, Any] = {
            "location": report.location, "current_c": report.current_c, "current_condition": report.current_condition,
            "days": [{"date": d.day.isoformat(), "high_c": d.high_c, "low_c": d.low_c, "rain_chance": d.precipitation_chance, "condition": d.condition} for d in report.days],
        }
        if wants_week and report.days:
            parts = [f"{d.day.strftime('%A')} {round(d.high_c)} degrees, {d.condition}" for d in report.days[:5]]
            return ToolResult(success=True, output=f"This week in {report.location}: " + "; ".join(parts) + ".", data=payload, source="online")
        day = next((d for d in report.days if d.day == target_day), None)
        if day is None:
            return ToolResult(success=False, output=f"I only have a forecast for the next {len(report.days)} days.", error="out of range", data=payload, source="online")
        rain = ""
        if day.precipitation_chance >= 60:
            rain = f", {day.condition} likely" if "rain" in day.condition or "shower" in day.condition or "drizzle" in day.condition else f", {day.condition}, {day.precipitation_chance} percent chance of rain"
        elif day.precipitation_chance >= 30:
            rain = f", {day.condition}, some chance of rain"
        else:
            rain = f", {day.condition}"
        if label == "Today" and report.current_c is not None:
            output = f"Right now in {report.location} it's {round(report.current_c)} degrees and {report.current_condition}. Today: high of {round(day.high_c)}, low of {round(day.low_c)}{rain}."
        else:
            output = f"{label} in {report.location}: {round(day.high_c)} degrees{rain}."
        return ToolResult(success=True, output=output, data=payload, source="online")


__all__ = ["WeatherTool", "WeatherProvider", "OpenMeteoProvider", "MockWeatherProvider", "WeatherReport", "DayForecast", "extract_location"]
