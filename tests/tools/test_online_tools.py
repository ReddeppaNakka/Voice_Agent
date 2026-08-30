from __future__ import annotations

from datetime import date, timedelta

from nova.tools.base import ToolContext
from nova.tools.github import GitHubTool, MockGitHubProvider
from nova.tools.news import Headline, MockNewsProvider, NewsTool, extract_topic, parse_feed
from nova.tools.weather import DayForecast, MockWeatherProvider, WeatherReport, WeatherTool, extract_location
from nova.tools.web_search import OFFLINE_MESSAGE, MockSearchProvider, SearchResult, WebSearchTool, parse_duckduckgo_html
from tests.tools.conftest import go_online


def test_offline_failure_message(container):
    ctx = ToolContext(container, "weather")
    for tool in (WebSearchTool(container.config), WeatherTool(container.config), NewsTool(container.config), GitHubTool(container.config)):
        res = tool.execute({}, ctx) if tool.name != "web_search" else tool.execute({"query": "x"}, ctx)
        assert res.success is False and res.output == OFFLINE_MESSAGE and res.source == "online"
        assert tool.requires_online


def test_web_search_mock(container):
    go_online(container)
    provider = MockSearchProvider([SearchResult("Python 3.14 released", "https://python.org/3.14", "Free threading lands.")])
    tool = WebSearchTool(container.config, provider=provider)
    res = tool.execute({"query": "search for python 3.14"}, ToolContext(container, ""))
    assert res.success and res.source == "online" and "Python 3.14 released" in res.output
    assert res.citations == ["https://python.org/3.14"] and provider.queries == ["python 3.14"]
    assert WebSearchTool(container.config)._provider.name == "mock"


def test_duckduckgo_parser():
    html = '''<div class="result"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa&amp;rut=1">Example <b>A</b></a>
    <a class="result__snippet" href="x">Snippet  text here.</a></div>
    <div class="result"><a class="result__a" href="https://b.example.com">B</a></div>'''
    results = parse_duckduckgo_html(html)
    assert [r.url for r in results] == ["https://example.com/a", "https://b.example.com"]
    assert results[0].title == "Example A" and results[0].snippet == "Snippet text here."


def test_weather_mock_tomorrow(container):
    go_online(container)
    today = date.today()
    report = WeatherReport("Hyderabad", 29.0, "partly cloudy", [
        DayForecast(today, 33.0, 24.0, 10, "clear skies"), DayForecast(today + timedelta(days=1), 31.0, 23.0, 75, "light rain"),
    ])
    tool = WeatherTool(container.config, provider=MockWeatherProvider(report))
    res = tool.execute({"location": "Hyderabad", "when": "tomorrow"}, ToolContext(container, "will it rain tomorrow in Hyderabad"))
    assert res.success and res.output == "Tomorrow in Hyderabad: 31 degrees, light rain likely." and res.source == "online"
    today_res = tool.execute({"when": "today"}, ToolContext(container, "what's the weather in Hyderabad"))
    assert today_res.success and "Right now in Hyderabad it's 29 degrees" in today_res.output
    assert extract_location("weather in New Delhi tomorrow") == "New Delhi"
    no_loc = tool.execute({}, ToolContext(container, "weather"))
    assert no_loc.success is False and no_loc.data["needs_clarification"]
    container.config.online.default_location = "Pune"
    prov = MockWeatherProvider()
    assert WeatherTool(container.config, provider=prov).execute({}, ToolContext(container, "weather")).success and prov.calls == ["Pune"]


def test_news_mock_and_topic_filter(container):
    go_online(container)
    tool = NewsTool(container.config, provider=MockNewsProvider())
    res = tool.execute({"topic": "AI"}, ToolContext(container, "any AI news"))
    assert res.success and res.source == "online" and len(res.data["headlines"]) == 2 and all("AI" in h["title"] for h in res.data["headlines"])
    inferred = tool.execute({}, ToolContext(container, "any AI news"))
    assert inferred.data["topic"] == "AI"
    assert extract_topic("what's in the news today") == ""
    everything = tool.execute({}, ToolContext(container, "read me the headlines"))
    assert everything.data["topic"] == "" and len(everything.data["headlines"]) == 4


def test_parse_rss_and_atom():
    rss = "<rss><channel><title>Src</title><item><title>A</title><link>http://a</link><description>&lt;p&gt;hi&lt;/p&gt;</description></item></channel></rss>"
    atom = '<feed xmlns="http://www.w3.org/2005/Atom"><title>AtomSrc</title><entry><title>B</title><link href="http://b"/></entry></feed>'
    assert parse_feed(rss) == [Headline("A", "http://a", "Src", "hi")]
    assert parse_feed(atom)[0] == Headline("B", "http://b", "AtomSrc", "")
    assert parse_feed("<not xml") == []


def test_github_mock(container):
    go_online(container)
    tool = GitHubTool(container.config, provider=MockGitHubProvider())
    res = tool.execute({"user": "uday"}, ToolContext(container, ""))
    assert res.success and "nova" in res.output and res.source == "online"
    repo = tool.execute({"action": "repo", "repo": "python/cpython"}, ToolContext(container, ""))
    assert repo.success and "python/cpython" in repo.output
    assert GitHubTool(container.config)._get_provider(ToolContext(container, "")).name == "mock"
