"""OPTIONAL ONLINE — headlines from configured RSS/Atom feeds."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from dataclasses import dataclass
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from nova.app.config import NovaConfig
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult
from nova.tools.web_search import OFFLINE_MESSAGE, USER_AGENT

_ATOM = "{http://www.w3.org/2005/Atom}"


@dataclass
class Headline:
    title: str
    url: str
    source: str
    summary: str = ""


def _strip_html(text: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", text or "").split())


def parse_feed(xml_text: str, source: str = "") -> list[Headline]:
    """Parse RSS 2.0 or Atom into headlines. Malformed feeds return an empty list."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    out: list[Headline] = []
    channel_title = root.findtext("channel/title") or root.findtext(f"{_ATOM}title") or source
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        if title:
            out.append(Headline(title, link, channel_title, _strip_html(item.findtext("description") or "")[:300]))
    for entry in root.iter(f"{_ATOM}entry"):
        title = (entry.findtext(f"{_ATOM}title") or "").strip()
        link_el = entry.find(f"{_ATOM}link")
        link = (link_el.get("href") if link_el is not None else "") or ""
        if title:
            out.append(Headline(title, link, channel_title, _strip_html(entry.findtext(f"{_ATOM}summary") or "")[:300]))
    return out


class NewsProvider(ABC):
    name = "base"

    @abstractmethod
    def headlines(self, feeds: list[str], limit: int = 5) -> list[Headline]: ...


class RSSProvider(NewsProvider):
    name = "rss"

    def __init__(self, timeout: float = 8.0) -> None:
        self.timeout = timeout

    def headlines(self, feeds: list[str], limit: int = 5) -> list[Headline]:
        import httpx

        out: list[Headline] = []
        errors = 0
        for url in feeds:
            try:
                r = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=self.timeout, follow_redirects=True)
                r.raise_for_status()
                out.extend(parse_feed(r.text, urlparse(url).netloc))
            except Exception:  # noqa: BLE001 - one bad feed must not break the rest
                errors += 1
        if not out and errors == len(feeds) and feeds:
            raise ConnectionError("no feed could be fetched")
        # interleave sources so one feed does not dominate
        by_source: dict[str, list[Headline]] = {}
        for h in out:
            by_source.setdefault(h.source, []).append(h)
        mixed: list[Headline] = []
        while any(by_source.values()):
            for items in by_source.values():
                if items:
                    mixed.append(items.pop(0))
        return mixed


class MockNewsProvider(NewsProvider):
    name = "mock"

    def __init__(self, items: list[Headline] | None = None) -> None:
        self.items = items or [
            Headline("AI assistants move fully on-device", "https://example.com/ai-1", "Mock Tech", "Local models are getting faster."),
            Headline("Python 3.14 adoption grows", "https://example.com/py", "Mock Tech", "Developers upgrade for free-threading."),
            Headline("Monsoon rains ease across the Deccan", "https://example.com/weather", "Mock News", "Relief for farmers."),
            Headline("New AI chip announced", "https://example.com/ai-2", "Mock Tech", "Efficient inference on laptops."),
        ]

    def headlines(self, feeds: list[str], limit: int = 5) -> list[Headline]:
        return list(self.items)


def make_news_provider(config: NovaConfig) -> NewsProvider:
    return MockNewsProvider() if config.online.search_provider == "mock" else RSSProvider()


_TOPIC_RE = re.compile(r"^(?:any\s+|latest\s+|today'?s\s+|the\s+)?(.*?)\s*(?:news|headlines)\s*(?:about|on|for)?\s*(.*)$", re.I)


def extract_topic(text: str) -> str:
    m = _TOPIC_RE.match((text or "").strip().rstrip("?.!"))
    if not m:
        return ""
    topic = (m.group(2) or m.group(1) or "").strip()
    topic = re.sub(r"^(?:what'?s|whats|what\s+is|tell\s+me|give\s+me|read\s+me|the)\s+(?:in\s+the\s+)?", "", topic, flags=re.I).strip()
    return "" if topic.lower() in ("", "latest", "today", "in", "the") else topic


class NewsInput(BaseModel):
    topic: str | None = Field(default=None, description="Optional keyword filter, e.g. 'AI'.")
    limit: int = Field(default=5, ge=1, le=15)


class NewsTool(Tool):
    name = "news"
    description = "Reads the latest headlines from your RSS feeds, optionally filtered by topic. Needs internet."
    input_model = NewsInput
    risk_level = RiskLevel.LOW
    requires_online = True
    examples = ("what's in the news today", "any AI news", "read me the top headlines", "latest technology news")

    def __init__(self, config: NovaConfig | None = None, provider: NewsProvider | None = None) -> None:
        self._provider = provider or (make_news_provider(config) if config else RSSProvider())

    def run(self, params: NewsInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        if not ctx.container.online.is_connected():
            return ToolResult(success=False, output=OFFLINE_MESSAGE, error="offline", source="online")
        feeds = list(ctx.container.config.online.news_feeds)
        try:
            items = self._provider.headlines(feeds, limit=params.limit * 4)
        except Exception as e:  # noqa: BLE001
            return ToolResult(success=False, output="I couldn't fetch the news right now.", error=f"{type(e).__name__}: {e}", source="online")
        topic = (params.topic or extract_topic(ctx.user_request)).strip()
        if topic:
            words = [w.lower() for w in re.findall(r"\w+", topic)]
            items = [h for h in items if any(w in f"{h.title} {h.summary}".lower() for w in words)]
        items = items[: params.limit]
        if not items:
            return ToolResult(success=True, output=f"I found no headlines{' about ' + topic if topic else ''} right now.",
                              data={"headlines": [], "topic": topic}, source="online")
        spoken = " ".join(f"{h.title}, from {h.source}." for h in items[:3])
        more = f" And {len(items) - 3} more." if len(items) > 3 else ""
        intro = f"Top {topic} news: " if topic else "Top headlines: "
        return ToolResult(success=True, output=intro + spoken + more, source="online", citations=[h.url for h in items if h.url],
                          data={"headlines": [h.__dict__ for h in items], "topic": topic, "provider": self._provider.name})


__all__ = ["NewsTool", "NewsProvider", "RSSProvider", "MockNewsProvider", "Headline", "parse_feed", "extract_topic"]
