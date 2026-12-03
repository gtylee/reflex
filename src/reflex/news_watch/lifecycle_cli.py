"""CLI for authoring and operating a review-only news Reaction."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .lens import Portfolio
from . import lifecycle
from .source import PUBLISHERS


def _positive(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return parsed


def _portfolio(path: Path) -> Portfolio:
    return Portfolio.model_validate_json(path.read_text())


def _print(value) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="reflex news-watch builder",
        description="Stage, preview, explicitly approve and shadow-poll a local review-only Reaction.")
    sub = parser.add_subparsers(dest="command", required=True)
    propose = sub.add_parser("propose", help="ask Luna to map a goal to the registered news lens")
    propose.add_argument("--portfolio", type=Path, required=True)
    propose.add_argument("--out", type=Path, default=Path(".reflex-news-watch"))
    propose.add_argument("--goal", required=True)
    propose.add_argument("--provider", choices=("codex",), default="codex")

    preview = sub.add_parser("preview", help="replay saved articles with a staged Reaction")
    preview.add_argument("--portfolio", type=Path, required=True)
    preview.add_argument("--out", type=Path, default=Path(".reflex-news-watch"))
    preview.add_argument("--candidate", required=True)
    preview.add_argument("--limit", type=_positive, default=100)

    approve = sub.add_parser("approve", help="explicitly approve a staged Reaction for shadow mode")
    approve.add_argument("--portfolio", type=Path, required=True)
    approve.add_argument("--out", type=Path, default=Path(".reflex-news-watch"))
    approve.add_argument("--candidate", required=True)

    poll = sub.add_parser("poll", help="bounded feed poll; no model call or external action")
    poll.add_argument("--portfolio", type=Path, required=True)
    poll.add_argument("--out", type=Path, default=Path(".reflex-news-watch"))
    poll.add_argument("--candidate", required=True)
    poll.add_argument("--mcp-dir", type=Path, default=Path(".reflex-news-mcp"))
    poll.add_argument("--source", choices=PUBLISHERS, action="append")
    poll.add_argument("--limit", type=_positive, default=5)
    poll.add_argument("--lookback-hours", type=_positive, default=48)
    poll.add_argument("--top", type=_positive, default=8)

    correction = sub.add_parser("correction", help="stage and review an evidence-linked correction")
    csub = correction.add_subparsers(dest="correction_command", required=True)
    cp = csub.add_parser("propose", help="turn reviewer context into an exact-headline candidate")
    cp.add_argument("--out", type=Path, default=Path(".reflex-news-watch"))
    cp.add_argument("--candidate", required=True)
    cp.add_argument("--event-id", required=True)
    cp.add_argument("--context", required=True)
    cp.add_argument("--valid-from", default="")
    cp.add_argument("--valid-until", default="")
    cr = csub.add_parser("replay", help="show the historical impact of a correction candidate")
    cr.add_argument("--portfolio", type=Path, required=True)
    cr.add_argument("--out", type=Path, default=Path(".reflex-news-watch"))
    cr.add_argument("--feedback", required=True)
    ca = csub.add_parser("approve", help="approve a replayed correction into versioned local knowledge")
    ca.add_argument("--portfolio", type=Path, required=True)
    ca.add_argument("--out", type=Path, default=Path(".reflex-news-watch"))
    ca.add_argument("--feedback", required=True)
    cj = csub.add_parser("reject", help="reject a correction candidate")
    cj.add_argument("--out", type=Path, default=Path(".reflex-news-watch"))
    cj.add_argument("--feedback", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "propose":
            _print(lifecycle.propose(_portfolio(args.portfolio), args.out, args.goal, args.provider))
        elif args.command == "preview":
            _print(lifecycle.preview(_portfolio(args.portfolio), args.out, args.candidate, args.limit))
        elif args.command == "approve":
            _print(lifecycle.approve(_portfolio(args.portfolio), args.out, args.candidate))
        elif args.command == "poll":
            _print(lifecycle.poll(_portfolio(args.portfolio), args.out, args.candidate,
                                  args.mcp_dir, args.source or list(PUBLISHERS), args.limit,
                                  args.lookback_hours, args.top))
        elif args.command == "correction" and args.correction_command == "propose":
            _print(lifecycle.propose_correction(args.out, args.candidate, args.event_id,
                                                args.context, valid_from=args.valid_from,
                                                valid_until=args.valid_until))
        elif args.command == "correction" and args.correction_command == "replay":
            _print(lifecycle.correction_replay(_portfolio(args.portfolio), args.out, args.feedback))
        elif args.command == "correction" and args.correction_command == "approve":
            _print(lifecycle.approve_correction(_portfolio(args.portfolio), args.out, args.feedback))
        else:
            item = lifecycle._get_feedback(args.out, args.feedback)
            if item["status"] != "proposed":
                raise ValueError("only proposed feedback can be rejected")
            item["status"] = "rejected"
            lifecycle._set(args.out, "knowledge", lifecycle.FEEDBACK_PREFIX + args.feedback,
                           item, "human rejected reviewer correction")
            _print(item)
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        print(f"news-watch builder: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
