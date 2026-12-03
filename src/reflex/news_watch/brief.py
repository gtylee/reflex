"""Build a rolling PM review queue from the REFLEX ledger."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import quote

from reflex.contracts.reactions import ReactionDefinition
from reflex.core.models.events import NativeEvent, ObservationEvent
from reflex.core.storage import EventStore, StateStore
from reflex.registry import FunctionRegistry
from reflex.runtime import ReactionRuntime

from .lens import Portfolio, definition, news_functions
from .page import render_page
from .source import Feed, PUBLISHERS, source_event
from .summary import portfolio_overview


def _escape(text: str) -> str:
    return re.sub(r"([\\`*_{}\[\]<>|#])", r"\\\1", " ".join(text.split()))


def _link(event: NativeEvent) -> str:
    url = quote(event.provenance["source_url"], safe=":/?&=%!$'+,;@~-._")
    return f"[{_escape(PUBLISHERS.get(event.source, event.source))}](<{url}>)"


def _latest_articles(ledger, start, end, sources) -> list[NativeEvent]:
    # An edited headline can retain its RSS publication time. The last newly seen
    # edition breaks that tie; replaying a known edition never moves it forward.
    ids = {row[0] for row in ledger.connection.execute("""
        SELECT event_id FROM events
        WHERE event_type = 'news.feed_article' AND event_time BETWEEN ? AND ? AND source IN (SELECT unnest(?))
        QUALIFY row_number() OVER (
            PARTITION BY correlation_id ORDER BY event_time DESC, rowid DESC
        ) = 1
    """, [start, end, sources]).fetchall()}
    return [e for e in ledger.native_events(start, end + timedelta(microseconds=1)) if e.event_id in ids]


def write_brief(portfolio: Portfolio, feeds: list[Feed], out: Path, now: datetime,
                hours: int, top: int, reaction_override: ReactionDefinition | None = None) -> tuple[Path, bool]:
    out.mkdir(parents=True, exist_ok=True)
    start = now - timedelta(hours=hours)
    coverage, admitted = [], []
    feeds_with_data = 0
    for feed in feeds:
        valid, stale, future, invalid = [], 0, 0, 0
        for row in feed.rows:
            try:
                event = source_event(row, feed.source)
            except (TypeError, ValueError, OverflowError):
                invalid += 1
                continue
            if event.event_time < start:
                stale += 1
            elif event.event_time > now:
                future += 1
            else:
                valid.append(event)
        admitted.extend(valid)
        feeds_with_data += bool(valid)
        coverage.append({"name": PUBLISHERS.get(feed.source, feed.source), "current": len(valid),
                         "older": stale, "future-dated": future, "invalid": invalid, "issue": feed.issue})

    with closing(EventStore(out / "events.duckdb")) as ledger, closing(StateStore(out / "state.sqlite")) as state:
        new_count = ledger.add_events(admitted)
        articles = _latest_articles(ledger, start, now, [f.source for f in feeds])
        functions = FunctionRegistry()
        functions.register_many(news_functions())
        reaction = reaction_override or definition(portfolio)
        if state.get("operational", "watch_portfolio") != portfolio.model_dump():
            state.set("operational", "watch_portfolio", portfolio.model_dump(), "load supplied holdings and factors")
        if state.get("knowledge", "news-watch-knowledge") is None:
            state.set("knowledge", "news-watch-knowledge", {"corrections": []}, "initialize reviewer knowledge")
        runtime = ReactionRuntime(ledger, state, functions)
        review_ids = {}
        for article in articles:
            run = runtime.process(article, reaction)
            if run.status != "succeeded":
                raise RuntimeError(f"reaction for {article.event_id} ended with {run.status}: {run.errors}")
            for event_id in run.emitted_event_ids:
                review_ids[event_id] = article
        reviews = [(review_ids[e.event_id], e) for e in ledger.events(start, now + timedelta(microseconds=1))
                   if e.event_id in review_ids]
        cases, mentions = _group_reviews(reviews)
        args = (portfolio, now, hours, top, cases, mentions, len(articles), new_count, coverage, feeds_with_data)
        report = render(*args)
        page = render_page(*args)
        target = out / "brief.md"
        for path, contents in ((target, report), (out / "brief.html", page)):
            with NamedTemporaryFile("w", dir=out, encoding="utf-8", delete=False) as temp:
                temp.write(contents)
            Path(temp.name).replace(path)
    return target, bool(feeds_with_data)


def _rank(pair: tuple[NativeEvent, ObservationEvent]) -> tuple:
    article, finding = pair
    positions = finding.payload["positions"]
    return (-finding.payload["priority"], -any(p["direct_term"] for p in positions),
            -finding.payload["gross_weight_pct"], -article.event_time.timestamp(), article.event_id)


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else "s")


def _group_reviews(reviews):
    groups = {}
    mentions = []
    for article, finding in sorted(reviews, key=_rank):
        if not finding.payload["review"]:
            mentions.append((article, finding))
            continue
        positions = finding.payload["positions"]
        # A shared factor can generate several reports and only one PM question.
        # Keep distinct issuer headlines separate even when the positions agree.
        subject = ("headline", article.payload["headline"].casefold())
        if not any(p["direct_term"] for p in positions):
            subject = ("factor",)
        key = (subject, tuple((p["symbol"], bool(p["direct_term"]), tuple(p["factors"])) for p in positions))
        groups.setdefault(key, []).append((article, finding))
    return list(groups.values()), mentions


def render(portfolio, now, hours, top, cases, mentions, article_count, new_count, coverage, feeds_with_data) -> str:
    overview = portfolio_overview(cases)
    lines = [
        f"# PM news brief · {_escape(portfolio.name)}", "",
        f"{now:%Y-%m-%d %H:%M UTC} · trailing {hours} hours · {feeds_with_data}/{len(coverage)} feeds with current items", "",
    ]
    if feeds_with_data == 0:
        lines += ["**No feed supplied current articles on this poll.** Any items below come from the local ledger.", ""]
    if cases:
        lead = overview["lead"]
        priority_mix = " · ".join(f"tier {tier}: {count}" for tier, count in
                                   sorted(overview["priorities"].items(), key=lambda item: int(item[0]), reverse=True))
        lines += ["## Overall portfolio brief", "",
                  f"**Lead review:** {_escape(lead['title'])} — {_escape(lead['category'])}, "
                  f"queue tier {lead['priority']}/3, mapped to {', '.join(map(_escape, lead['symbols']))}.", "",
                  f"**Queue:** {_count(overview['reviewItems'], 'review item')} across "
                  f"{_count(overview['positionCount'], 'unique position')} representing "
                  f"**{overview['grossWeightPct']:g}% gross position weight**. Priority mix: {priority_mix}.", ""]
        if overview["topFactors"]:
            lines += ["**Largest mapped themes:**", ""]
            for theme in overview["topFactors"]:
                lines.append(f"- {_escape(theme['name'])}: {', '.join(map(_escape, theme['symbols']))}, "
                             f"{theme['grossWeightPct']:g}% gross across {theme['reviewItems']} review items.")
            lines.append("")
        lines += ["**Manager's first moves:**", "",
                  "- Verify the lead report against a primary company, regulator or government source."]
        if overview["topFactors"]:
            theme = overview["topFactors"][0]
            lines.append(f"- Test the {_escape(theme['name'])} transmission across "
                         f"{', '.join(map(_escape, theme['symbols']))} against the investment cases.")
        lines += ["- Size a scenario with current inputs and the approved risk model; do not infer P&L from gross weight.",
                  "- Record a watchpoint, owner and review date if the evidence changes a thesis assumption.", ""]
    else:
        lines += ["## Overall portfolio brief", "",
                  "No configured factor or issuer catalyst matched the available articles in this window.", ""]
    for idx, group in enumerate(cases[:top], 1):
        article, finding = group[0]
        p = finding.payload
        lines += [f"## {idx}. {_escape(article.payload['headline'])}", "",
                  f"**{p['category']}** · {p['gross_weight_pct']:g}% gross portfolio weight", ""]
        description = article.payload["description"]
        if description and description != article.payload["headline"]:
            words = re.split(r"(?<=[.!?])\s+", description, maxsplit=1)[0].split()
            excerpt = " ".join(words[:24]) + ("…" if len(words) > 24 else "")
            lines += [f"Feed excerpt · “{_escape(excerpt)}”", ""]
        by_reason = {}
        for pos in p["positions"]:
            reasons = []
            if pos["direct_term"]:
                reasons.append(f"issuer mention “{_escape(pos['direct_term'])}”")
            for factor, term in pos["factors"].items():
                reasons.append(f"{_escape(factor)} via “{_escape(term)}”")
            by_reason.setdefault(", ".join(reasons), []).append(
                f"{_escape(pos['symbol'])} ({pos['weight_pct']:+g}%)")
        lines += [f"- {', '.join(positions)} — {reason}" for reason, positions in by_reason.items()]
        lines += ["", *[_escape(context) + "\n" for context in p["factor_context"]]]
        lines += [f"**Review** · {_escape(q)}\n" for q in p["questions"]]
        plan = p.get("review_plan") or {}
        if plan.get("steps"):
            lines += ["**REFLEX agent plan · awaiting manager**", "",
                      f"Queue tier {p['priority']}/3 reflects configured ranking, not a probability of loss.", ""]
            lines += [f"- [ ] **{_escape(step['title'])}** — {_escape(step['detail'])}"
                      for step in plan["steps"]]
            lines += ["", _escape(plan["boundary"]), ""]
        lines += [f"{article.event_time:%d %b %H:%M UTC} {_link(article)}", ""]
        additional = group[1:]
        if additional:
            lines += ["Other reporting on this exposure", ""]
            for a, _ in additional[:3]:
                label = "" if a.payload["headline"] == article.payload["headline"] else _escape(a.payload["headline"]) + " · "
                lines.append(f"- {label}{a.event_time:%d %b %H:%M UTC} {_link(a)}")
            if len(additional) > 3:
                lines.append(f"- {_count(len(additional) - 3, 'additional source article')} in the ledger.")
            lines.append("")
    if len(cases) > top:
        lines += [f"Showing the first {top} of {len(cases)} ranked items.", ""]
    if mentions:
        lines += ["## Other issuer mentions", "",
                  f"{_count(len(mentions), 'article')} mentioned a holding without a recognised catalyst. "
                  f"Showing {min(3, len(mentions))}.", ""]
        for article, finding in mentions[:3]:
            lines.append(f"- {', '.join(map(_escape, finding.entity_ids))} · "
                         f"{_escape(article.payload['headline'])} · {_link(article)}")
        lines.append("")
    lines += ["## Feed coverage", "",
              f"{_count(article_count, 'distinct publisher article')} in the window. "
              f"{_count(new_count, 'newly recorded edition')} this poll.", ""]
    for feed in coverage:
        status = [f"{feed['current']} in window"]
        status += [f"{feed[k]} {k}" for k in ("older", "future-dated", "invalid") if feed[k]]
        if feed["issue"]:
            status.append(_escape(feed["issue"]))
        lines.append(f"- {feed['name']} — {', '.join(status)}")
    lines.append("")
    return "\n".join(lines)
