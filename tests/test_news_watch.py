from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from reflex.cli import main
from reflex.core.storage import EventStore
from reflex.news_watch.brief import write_brief
from reflex.news_watch.lens import Portfolio
from reflex.news_watch.source import Feed, decode_result, source_event

NOW = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)


def portfolio():
    return Portfolio.model_validate({
        "name": "Test book", "holdings": [
            {"symbol": "A", "name": "Alpha Inc", "weight_pct": 20, "factors": ["Oil"]},
            {"symbol": "BBB", "name": "Beta Corp", "weight_pct": -10, "factors": ["Oil"]}],
        "factors": {"Oil": {"terms": ["OPEC", "OPEC+"], "why_it_matters": "Oil changes input costs.",
                            "review": "Have input costs changed?"}},
    })


def row(title, path="1", date="2026-11-29 10:00:00", source="ft"):
    return {"title": title, "link": "https://example.org/" + path, "published_date": date,
            "description": "", "source_name": source}


def test_time_link_and_response_contract():
    first = source_event(row("Alpha Inc &amp; partners", "one?item=abc&utm_medium=rss#top"), "ft")
    second = source_event(row("Alpha Inc &amp; partners", "one?item=abc", "Sun, 29 Nov 2026 11:00:00 +0100"), "ft")
    assert first == second
    assert first.payload["headline"] == "Alpha Inc & partners"
    assert first.event_time.hour == 10
    result = SimpleNamespace(isError=False, structuredContent={"result": [row("Item")]}, content=[])
    assert decode_result(result) == [row("Item")]
    result.structuredContent = None
    result.content = [SimpleNamespace(type="text", text='[{"title":"from text"}]')]
    assert decode_result(result) == [{"title": "from text"}]
    result.isError = True
    with pytest.raises(ValueError):
        decode_result(result)


def test_brief_replays_updates_and_reassesses_book(tmp_path):
    book = portfolio()
    initial = row("Alpha Inc cuts guidance after OPEC+ decision")
    feeds = [Feed("ft", [initial, initial, row("A day out in Alphabet", "2"), row("Alpha Inc artwork", "3"),
                         row("BBB defaults on bond", "4", "2020-10-10 00:00:00"),
                         row("Future", "5", "2027-04-01 00:00:00"), row("Bad date", "6", "Unknown")]),
             Feed("wsj", issue="empty feed or upstream error")]
    path, current = write_brief(book, feeds, tmp_path, NOW, 48, 8)
    assert current
    report = path.read_text()
    for fact in ("1 review item", "30% gross portfolio weight", "BBB (-10%)", "Earnings and guidance",
                 "via “OPEC+”", "Other issuer mentions", "Alpha Inc artwork", "1 older", "1 invalid",
                 "1 future-dated", "1/2 feeds", "3 newly recorded editions"):
        assert fact in report
    assert "A day out" not in report
    with closing(EventStore(tmp_path / "events.duckdb")) as ledger:
        assert ledger.count_events() == 5
        findings = [e for e in ledger.events() if e.event_kind == "observation" and e.payload["review"]]
        assert findings[0].parent_event_ids == (source_event(initial, "ft").event_id,)
    write_brief(book, feeds, tmp_path, NOW, 48, 8)
    assert "0 newly recorded editions" in path.read_text()

    # Same publisher, URL and publication timestamp but the correction removes the catalyst.
    write_brief(book, [Feed("ft", [row("Weekend listings")])], tmp_path, NOW, 48, 8)
    assert "cuts guidance" not in path.read_text()
    write_brief(book, [Feed("ft", [initial])], tmp_path, NOW, 48, 8)
    assert "cuts guidance" not in path.read_text()
    revised = portfolio()
    revised.holdings[0].weight_pct = 5
    feeds = [Feed("ft", [row("OPEC+ meets ministers", "7")])]
    write_brief(revised, feeds, tmp_path, NOW, 48, 8)
    assert "15% gross" in path.read_text()
    revised.holdings[0].weight_pct = 12
    _, current = write_brief(revised, [Feed("ft", issue="offline")], tmp_path, NOW, 48, 8)
    assert not current and "22% gross" in path.read_text() and "local ledger" in path.read_text()
    write_brief(revised, [Feed("ft", issue="offline")], tmp_path, NOW + timedelta(days=3), 48, 8)
    assert "OPEC+ meets" not in path.read_text()


def test_syndication_and_review_order(tmp_path):
    feeds = [Feed("ft", [row("OPEC+ changes quotas"), row("$A files for bankruptcy", "bankrupt")]),
             Feed("cnbc", [row("OPEC+ changes quotas", source="cnbc"),
                           row("OPEC meets again", "2", "2026-11-29 09:00:00", source="cnbc")])]
    path, _ = write_brief(portfolio(), feeds, tmp_path, NOW, 48, 2)
    text = path.read_text()
    assert "## 1. $A files for bankruptcy" in text
    assert "## 2. OPEC+ changes quotas" in text
    assert text.count("## 2.") == 1 and "OPEC meets again" in text
    assert "[CNBC]" in text and "[Financial Times]" in text
    assert "2 review items" in text and "30% gross portfolio weight" in text


def test_cli_dispatch_and_polling(tmp_path, monkeypatch):
    from reflex.news_watch import cli
    pytest.importorskip("mcp")
    server = tmp_path / "server"
    (server / ".venv/bin").mkdir(parents=True)
    (server / "main.py").touch()
    (server / ".venv/bin/python").touch()
    config = tmp_path / "portfolio.json"
    config.write_text(portfolio().model_dump_json())
    calls = []

    async def fetch(_server, sources, _limit):
        calls.append(sources)
        now = datetime.now(timezone.utc)
        return [Feed("ft", [row("OPEC+ meeting", date=now.isoformat())])] if len(calls) == 2 else [Feed("ft", issue="offline")]

    def stop(_interval):
        if len(calls) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(cli, "fetch_feeds", fetch)
    monkeypatch.setattr(cli.time, "sleep", stop)
    args = ["news-watch", "--portfolio", str(config), "--mcp-dir", str(server), "--out", str(tmp_path), "--source", "ft"]
    assert main([*args, "--interval", "10"]) == 0
    assert calls == [["ft"], ["ft"]] and "OPEC+ meeting" in (tmp_path / "brief.md").read_text()
    assert main(args) == 1
    assert "No feed supplied current articles" in (tmp_path / "brief.md").read_text()


def test_news_builder_stage_preview_approval_feedback_and_restart(tmp_path, monkeypatch):
    from reflex.core.storage import StateStore
    from reflex.news_watch import lifecycle

    class Chat:
        def __init__(self, reply):
            self.value = reply

        def reply(self, _messages):
            return self.value

    book = portfolio()
    config = tmp_path / "portfolio.json"
    config.write_text(book.model_dump_json())
    out = tmp_path / "watch"
    title = "Alpha Inc cuts guidance after OPEC+ decision"
    recent = datetime.now(timezone.utc)
    feeds = [Feed("ft", [row(title, "feedback", recent.isoformat())])]
    # Create a local replay fixture as the previous public-feed poll would.
    write_brief(book, feeds, out, recent, 48, 8)
    with pytest.raises(ValueError, match="unsupported goal"):
        lifecycle.propose(book, out, "Place trade orders automatically", chat=Chat("{}"))
    intent_chat = Chat(json.dumps({"function_ref": "watch-portfolio-exposure@1.3",
                                   "summary": "Review portfolio issuer and factor exposure.", "review_only": True}))
    candidate = lifecycle.propose(book, out, "Find portfolio relevant finance headlines", chat=intent_chat)
    assert candidate["status"] == "staged" and candidate["version"] == "v1"
    replay = lifecycle.preview(book, out, candidate["candidate_id"])
    assert replay["events_replayed"] == 1 and replay["review_findings"] == 1
    assert "does not establish precision" in replay["limitation"]
    lifecycle.approve(book, out, candidate["candidate_id"])

    correction_chat = Chat(json.dumps({"condition": "exact_headline", "exact_headline": title,
                                       "decision": "suppress_review", "summary": "Seasonal quarter-end filing."}))
    event = source_event(feeds[0].rows[0], "ft")
    feedback = lifecycle.propose_correction(out, candidate["candidate_id"], event.event_id,
                                            "This is a routine quarter-end seasonal filing.", chat=correction_chat)
    impact = lifecycle.correction_replay(book, out, feedback["feedback_id"])
    assert impact["replay"]["would_suppress_review_findings"] == 1
    lifecycle.approve_correction(book, out, feedback["feedback_id"])

    # The actual same CLI poll path can restart and replay identical editions.
    async def feed_once(_server, sources, limit):
        assert sources == ["ft"] and limit == 1
        return feeds

    monkeypatch.setattr(lifecycle, "fetch_feeds", feed_once)
    first = lifecycle.poll(book, out, candidate["candidate_id"], tmp_path, ["ft"], limit=1)
    second = lifecycle.poll(book, out, candidate["candidate_id"], tmp_path, ["ft"], limit=1)
    assert first["llm_calls"] == second["llm_calls"] == 0
    with closing(EventStore(out / "events.duckdb")) as ledger:
        assert ledger.count_native_events() == 1
        reviews = [e for e in ledger.events() if e.event_kind == "observation"]
    assert any(e.payload.get("reviewer_feedback_id") == feedback["feedback_id"]
               and e.payload["review"] is False for e in reviews)
    with closing(StateStore(out / "state.sqlite")) as state:
        assert state.get("knowledge", "news-watch-knowledge")["corrections"][0]["status"] == "approved"
        updated = state.get("knowledge", "news-reaction:" + candidate["candidate_id"])
        assert updated["version"] == "v2"
