"""Command-line entry point for the portfolio news watcher."""

import argparse
import asyncio
from datetime import datetime, timezone
from pathlib import Path
import sys
import time

from .brief import write_brief
from .lens import Portfolio
from .source import PUBLISHERS, fetch_feeds


def positive(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return parsed


def main(argv: list[str] | None = None) -> int:
    command_args = sys.argv[1:] if argv is None else argv
    if command_args[:1] == ["builder"]:
        from .lifecycle_cli import main as builder_main
        return builder_main(command_args[1:])
    parser = argparse.ArgumentParser(prog="reflex news-watch", description="Write a rolling portfolio manager news brief.")
    parser.add_argument("--portfolio", type=Path, required=True, help="holdings and factor mappings in JSON")
    parser.add_argument("--mcp-dir", type=Path, default=Path(".reflex-news-mcp"), help="installed finance-news-mcp checkout")
    parser.add_argument("--out", type=Path, default=Path(".reflex-news-watch"), help="brief and ledger directory")
    parser.add_argument("--interval", type=positive, metavar="SECONDS", help="repeat until interrupted (default: one poll)")
    parser.add_argument("--lookback-hours", type=positive, default=48)
    parser.add_argument("--top", type=positive, default=8, help="maximum review items per brief")
    parser.add_argument("--source", choices=PUBLISHERS, action="append", help="publisher to poll (repeatable; default: all)")
    parser.add_argument("--limit", type=positive, default=50, help="maximum feed rows per publisher")
    args = parser.parse_args(argv)
    if not (args.mcp_dir / "main.py").is_file() or not (args.mcp_dir / ".venv/bin/python").exists():
        parser.error("finance-news MCP is missing. Follow the setup in docs/news-watch.md or pass --mcp-dir.")
    try:
        import mcp  # noqa: F401
    except ImportError:
        parser.error("install the MCP client with uv sync --extra news")
    sources = list(dict.fromkeys(args.source or PUBLISHERS))
    try:
        while True:
            portfolio = Portfolio.model_validate_json(args.portfolio.read_text())
            feeds = asyncio.run(fetch_feeds(args.mcp_dir, sources, args.limit))
            now = datetime.now(timezone.utc)
            target, current = write_brief(portfolio, feeds, args.out, now, args.lookback_hours, args.top)
            print(f"{now:%Y-%m-%d %H:%M UTC}  {target.with_suffix('.html')}  {target}  "
                  f"({'current feed data' if current else 'no current feed data'})", flush=True)
            if args.interval is None:
                return 0 if current else 1
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        print(f"news-watch: {error}", file=sys.stderr)
        return 1
