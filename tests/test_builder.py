import json

import pytest

from reflex.builder import BuilderSession, DeterministicChat
from reflex.core.models.events import NativeEvent
from reflex.core.storage import EventStore, StateStore
from reflex.runtime import ReactionRuntime


@pytest.fixture
def session(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in [
        {"event_id": "p1", "attributes": {"amount": 120, "status": "exception"}},
        {"event_id": "p2", "attributes": {"amount": 30, "status": "settled"}},
    ]))
    result = BuilderSession(DeterministicChat())
    assert result.load_jsonl(path) == 2
    return result


def test_same_flow_proposes_replays_refines_approves_and_scores(session, tmp_path):
    session.chat("Flag unusual payment amounts")
    proposal = session.propose(domain="payment-exception", goal="Review unusually large payments",
                               rationale="Large payment amounts need manual inspection",
                               source_field="amount", comparator="greater_than", threshold=100)
    assert proposal.function_ref == "payment.exception.review@1"
    assert session.replay["alert_count"] == 1
    assert len(session.replay["examples"]) == 2
    session.refine(threshold=150)
    assert session.replay["alert_count"] == 0
    with pytest.raises(ValueError, match="approval"):
        session.score_new({"event_id": "p3", "attributes": {"amount": 180}})
    path = session.approve(tmp_path / "saved.json")
    saved = json.loads(path.read_text())
    assert saved["approved"] and saved["safety"].startswith("review-only")
    assert session.score_new({"event_id": "p3", "attributes": {"amount": 180}})["action"] == "review"
    restored = BuilderSession.load_approved(path)
    assert restored.spec.version == proposal.version + 1
    assert restored.score_new({"event_id": "p5", "attributes": {"amount": 180}})["is_anomaly"]
    event_store = EventStore(tmp_path / "events.duckdb")
    state_store = StateStore(tmp_path / "state.sqlite")
    try:
        runtime = ReactionRuntime(event_store, state_store, session.function_registry())
        event = NativeEvent(event_id="p4", event_type="payment.review",
                            event_time="2026-12-01T12:00:00Z", entity_ids=("acct-1",),
                            attributes={"amount": 180})
        run = runtime.process(event, session.reaction())
        assert run.status == "succeeded"
        result = next(item for item in event_store.events() if item.event_type == "observation.builder_review")
        assert result.payload["value"]["is_anomaly"]
        assert result.payload["external_action_enabled"] is False
    finally:
        event_store.close()
        state_store.close()


def test_news_uses_allowlisted_review_function_and_rejects_unsupported_goal(session):
    session.events = [{"event_id": "n1", "attributes": {"companies": ["NORTHSTAR"],
                                                            "headline": "Northstar raises outlook"}}]
    session.propose(domain="portfolio-news", goal="Review relevant portfolio news",
                    rationale="Mentioned portfolio entities require review",
                    source_field="headline", comparator="contains", threshold="Northstar")
    with pytest.raises(ValueError, match="unsupported goal"):
        session.propose(domain="live-trading", goal="execute trades from news",
                        rationale="Trade automatically", source_field="status",
                        comparator="equals", threshold="exception")
