"""Read the finance-news MCP's RSS tool and preserve attributable, dated evidence."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import json
from pathlib import Path
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from reflex.core.models.events import NativeEvent, stable_id

PUBLISHERS = {
    "bloomberg": "Bloomberg", "wsj": "The Wall Street Journal", "cnbc": "CNBC",
    "seekingalpha": "Seeking Alpha", "marketwatch": "MarketWatch", "ft": "Financial Times",
}


@dataclass
class Feed:
    source: str
    rows: list[dict] = field(default_factory=list)
    issue: str = ""


def decode_result(result) -> list[dict]:
    if result.isError:
        raise ValueError("MCP reported a tool error")
    if result.structuredContent is not None:
        rows = result.structuredContent.get("result")
    else:
        rows = []
        for block in result.content:
            if block.type != "text":
                raise ValueError("unexpected MCP content type")
            value = json.loads(block.text)
            rows.extend(value if isinstance(value, list) else [value])
    if not isinstance(rows, list) or any(not isinstance(row, dict) or "error" in row for row in rows):
        raise ValueError("unexpected finance-news response")
    return rows


async def fetch_feeds(server: Path, sources: list[str], limit: int) -> list[Feed]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    server = server.resolve()
    params = StdioServerParameters(command=str(server / ".venv/bin/python"), args=[str(server / "main.py")])
    timeout = timedelta(seconds=30)
    feeds = []
    try:
        async with stdio_client(params) as (reader, writer), ClientSession(reader, writer, timeout) as session:
            await session.initialize()
            for source in sources:
                try:
                    result = await session.call_tool("get_latest_finance_news", {"source": source, "limit": limit})
                    rows = decode_result(result)
                    feeds.append(Feed(source, rows, "" if rows else "empty feed or upstream error"))
                except Exception as error:
                    feeds.append(Feed(source, issue=f"tool call failed ({error})"))
    except Exception as error:
        for source in sources[len(feeds):]:
            feeds.append(Feed(source, issue=f"MCP connection failed ({error})"))
    return feeds


class _FeedText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def plain_text(value: str) -> str:
    parser = _FeedText()
    parser.feed(value)
    parser.close()
    return " ".join(" ".join(parser.parts).split())


def source_event(row: dict, source: str) -> NativeEvent:
    if row.get("source_name") != source:
        raise ValueError("publisher mismatch")
    if not all(isinstance(row.get(k), str) for k in ("title", "link", "published_date")):
        raise ValueError("missing title, link or publication time")
    title = plain_text(row["title"])
    url = urlsplit(row["link"].strip())
    if not title or title == "No title" or url.scheme not in {"http", "https"} or not url.hostname:
        raise ValueError("missing headline or HTTP source URL")
    # Keep publisher article IDs and their encoding. Remove only known tracking parameters.
    query = [part for part in url.query.split("&")
             if not unquote_plus(part.partition("=")[0]).lower().startswith("utm_")]
    link = urlunsplit((url.scheme, url.netloc.lower(), url.path, "&".join(query), ""))
    try:
        published = datetime.fromisoformat(row["published_date"])
    except ValueError:
        published = parsedate_to_datetime(row["published_date"])
    # The upstream formats feedparser's UTC tuple without an offset.
    published = (published if published.tzinfo else published.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    description = plain_text(row["description"]) if isinstance(row.get("description"), str) else ""
    article_id = stable_id("finance-news", source, link)
    version = stable_id("rss-edition", article_id, published.isoformat(), title, description)
    return NativeEvent(
        event_id=version, event_type="news.feed_article", event_time=published,
        source=source, correlation_id=article_id, idempotency_key=version,
        provenance={"source_url": link, "tool": "get_latest_finance_news"},
        payload={"headline": title, "description": description},
    )
