"""OPTIONAL ONLINE — web search through DuckDuckGo's HTML endpoint (no API key)."""
from __future__ import annotations

import html
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlparse

from pydantic import BaseModel, Field

from nova.app.config import NovaConfig
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult

OFFLINE_MESSAGE = "Online tools are unavailable, but local features still work."
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) NOVA-voice-agent/1.0"


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str = ""


class SearchProvider(ABC):
    name: str = "base"

    @abstractmethod
    def search(self, query: str, limit: int = 5) -> list[SearchResult]: ...


class _DDGParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.results: list[SearchResult] = []
        self._in_title = False
        self._in_snippet = False
        self._href = ""
        self._title: list[str] = []
        self._snippet: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        cls = a.get("class") or ""
        if tag == "a" and "result__a" in cls:
            self._in_title, self._href, self._title = True, a.get("href") or "", []
        elif tag == "a" and "result__snippet" in cls or tag == "div" and "result__snippet" in cls:
            self._in_snippet, self._snippet = True, []

    def handle_endtag(self, tag: str) -> None:
        if self._in_title and tag == "a":
            self._in_title = False
            self.results.append(SearchResult(" ".join("".join(self._title).split()), _clean_url(self._href)))
        elif self._in_snippet and tag in ("a", "div"):
            self._in_snippet = False
            if self.results:
                self.results[-1].snippet = " ".join("".join(self._snippet).split())

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title.append(data)
        elif self._in_snippet:
            self._snippet.append(data)


def _clean_url(href: str) -> str:
    href = html.unescape(href)
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg", [""])[0]
        return unquote(target) if target else href
    return href


def parse_duckduckgo_html(page: str) -> list[SearchResult]:
    parser = _DDGParser()
    parser.feed(page)
    return [r for r in parser.results if r.title and r.url]


class DuckDuckGoProvider(SearchProvider):
    name = "duckduckgo"
    endpoint = "https://html.duckduckgo.com/html/"

    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout

    def search(self, query: str, limit: int = 5) -> list[SearchResult]:
        import httpx

        r = httpx.get(self.endpoint, params={"q": query}, headers={"User-Agent": USER_AGENT}, timeout=self.timeout, follow_redirects=True)
        r.raise_for_status()
        return parse_duckduckgo_html(r.text)[:limit]


class MockSearchProvider(SearchProvider):
    name = "mock"

    def __init__(self, results: list[SearchResult] | None = None) -> None:
        self.results = results
        self.queries: list[str] = []

    def search(self, query: str, limit: int = 5) -> list[SearchResult]:
        self.queries.append(query)
        if self.results is not None:
            return self.results[:limit]
        return [
            SearchResult(f"Result {i + 1} for {query}", f"https://example.com/{i + 1}", f"Mock snippet {i + 1} about {query}.")
            for i in range(min(limit, 3))
        ]


def make_search_provider(config: NovaConfig) -> SearchProvider:
    return MockSearchProvider() if config.online.search_provider == "mock" else DuckDuckGoProvider()


_QUERY_PREFIX = re.compile(r"^(?:search|google|look\s+up|find|search\s+the\s+web|search\s+online)\s+(?:for\s+|about\s+)?", re.I)


class WebSearchInput(BaseModel):
    query: str = Field(description="What to search for.")
    limit: int = Field(default=5, ge=1, le=10)


class WebSearchTool(Tool):
    name = "web_search"
    description = "Searches the web (DuckDuckGo) and reads back the top results. Needs internet."
    input_model = WebSearchInput
    risk_level = RiskLevel.LOW
    requires_online = True
    examples = ("search the web for python 3.14 release notes", "look up the best laptops under 60000 rupees", "google open source voice assistants")

    def __init__(self, config: NovaConfig | None = None, provider: SearchProvider | None = None) -> None:
        self._provider = provider or (make_search_provider(config) if config else DuckDuckGoProvider())

    def run(self, params: WebSearchInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        if not ctx.container.online.is_connected():
            return ToolResult(success=False, output=OFFLINE_MESSAGE, error="offline", source="online")
        query = _QUERY_PREFIX.sub("", params.query.strip())
        try:
            results = self._provider.search(query, params.limit)
        except Exception as e:  # noqa: BLE001
            return ToolResult(success=False, output="The web search didn't go through. Please try again later.",
                              error=f"{type(e).__name__}: {e}", source="online")
        if not results:
            return ToolResult(success=True, output=f"I found nothing for {query}.", data={"results": [], "query": query}, source="online")
        top = results[0]
        spoken = f"Top result for {query}: {top.title}." + (f" {top.snippet[:160]}" if top.snippet else "")
        if len(results) > 1:
            spoken += f" I have {len(results) - 1} more."
        return ToolResult(
            success=True, output=spoken, source="online", citations=[r.url for r in results],
            data={"query": query, "results": [r.__dict__ for r in results], "provider": self._provider.name},
        )


__all__ = ["WebSearchTool", "SearchProvider", "SearchResult", "DuckDuckGoProvider", "MockSearchProvider", "parse_duckduckgo_html", "OFFLINE_MESSAGE"]
