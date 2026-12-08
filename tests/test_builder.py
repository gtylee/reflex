import json
from datetime import datetime, timedelta, timezone

import pytest

from reflex.builder import BuilderSession, DeterministicChat
from reflex.builder_profiles import _chronological_partitions, feature_row
from reflex.core.models.events import NativeEvent
from reflex.core.storage import EventStore, StateStore
from reflex.runtime import ReactionRuntime


def sample_events(domain: str, count: int = 25):
    start = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
    events = []
    for index in range(count):
        event_id = f"{domain}-{index:03}"
        common = {"event_id": event_id,
                  "event_time": (start + timedelta(minutes=5 * index)).isoformat(),
                  "entity_ids": [f"subject-{index % 3}"]}
        if domain == "payment-exception":
            # The known extreme is in the later selection block, never a label.
            amount = 420 if index == 18 else 40 + (index * 7 % 28)
            attributes = {"amount": amount, "status": "exception" if index % 6 == 0 else "settled"}
        else:
            company = "NORTHSTAR" if index % 2 == 0 else "REDWOOD MINING"
            weight = .92 if index == 18 else .12 + (index % 5) * .03
            attributes = {"companies": [company], "headline": f"{company} update {index}",
                          "portfolio_holdings": {"NORTHSTAR": weight, "REDWOOD MINING": .18}}
        events.append({**common, "attributes": attributes})
    return events


@pytest.fixture(params=["payment-exception", "portfolio-news"])
def session(request, tmp_path):
    domain = request.param
    events = sample_events(domain)
    path = tmp_path / f"{domain}.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in events))
    result = BuilderSession(DeterministicChat())
    assert result.load_jsonl(path) == len(events)
    return result


def author(session):
    domain = "payment-exception" if "amount" in session.events[0]["attributes"] else "portfolio-news"
    field = "amount" if domain == "payment-exception" else "portfolio_overlap"
    proposal = session.propose(domain=domain,
                               goal="Review unusually high payment or portfolio exposure",
                               rationale="A rare high value may need a human to investigate",
                               source_field=field, review_rate=.2)
    return domain, proposal


def test_both_profiles_fit_candidates_calibrate_replay_and_persist(session, tmp_path):
    domain, proposal = author(session)
    assert proposal.function_ref in {"payment.exception.review@1", "portfolio.news.review@1"}
    calibration = session.replay["calibration"]
    assert calibration["requested_review_rate"] == .2
    assert calibration["calibration_rows"] == 5
    assert calibration["selected_candidate"] in {
        "builder.review-signal.median@1", "builder.review-signal.mean@1"}
    assert len(calibration["candidate_selection"]) == 2
    assert calibration["threshold"] == session.package.threshold
    assert len(calibration["source_fingerprint"]) == 64
    assert session.replay["event_count"] == 25
    assert session.replay["examples"]
    assert all(example["result"]["evidence"] for example in session.replay["examples"])
    # The same proposed review rate controls calibration for both domain adapters.
    assert session.package.manifest["calibration_rate"] == .2
    assert session.package.manifest["feature_metadata_complete"] is True
    assert session.package.manifest["feature_metadata"][0]["description"]
    assert session.package.manifest["feature_metadata"][0]["label"]
    assert session.package.manifest["fit_diagnostics"]["zero_spread_decision"] != ""
    assert session.package.manifest["calibration_group_diagnostics"][0]["row_count"] == 5
    assert session.replay["review_report"]["lens"]["package_sha256"] == session.package.manifest["package_sha256"]
    assert session.replay["review_report"]["replay"]["observation_count"] == len(session.events)
    assert session.package.manifest["fit_row_count"] + session.package.manifest["selection_row_count"] + session.package.manifest["calibration_row_count"] == 25

    with pytest.raises(ValueError, match="approval"):
        session.score_new(session.events[-1])
    saved_path = session.approve(tmp_path / f"{domain}.json")
    saved = json.loads(saved_path.read_text())
    assert saved["approved"] and saved["lens_package"]
    assert saved["spec"]["review_rate"] == .2
    restored = BuilderSession.load_approved(saved_path)
    assert restored.spec.version == proposal.version
    assert restored.package.manifest["package_sha256"] == session.package.manifest["package_sha256"]
    result = restored.score_new(session.events[18])
    assert result["review_only"] and result["action"] in {"review", "record"}
    assert result["evidence"] == [session.events[18]["event_id"]]
    assert result["feature_contributions"]["review_signal"] == result["score"]


def test_refinement_retrains_and_reapproval_is_explicit(session, tmp_path):
    domain, first = author(session)
    first_hash = session.package.manifest["package_sha256"]
    refined = session.refine(review_rate=.1, rationale="Review only the smallest high value tail")
    assert refined.version == first.version + 1
    assert refined.review_rate == .1
    assert session.package.manifest["package_sha256"] != first_hash
    with pytest.raises(ValueError, match="approval"):
        session.score_new(session.events[-1])
    saved_path = session.approve(tmp_path / f"{domain}.json")
    assert BuilderSession.load_approved(saved_path).approved


def test_builder_requires_an_explicit_zero_spread_choice():
    session = BuilderSession()
    events = sample_events("payment-exception")
    for event in events:
        event["attributes"]["amount"] = 100
    session.events = events
    args = {"domain": "payment-exception", "goal": "Review unusually high payments",
            "rationale": "Constant training values need a human scale decision",
            "source_field": "amount", "review_rate": .2}
    with pytest.raises(ValueError, match="zero training spread"):
        session.propose(**args)
    session.propose(**args, zero_spread_policy="unit_scale")
    assert session.spec.zero_spread_policy == "unit_scale"
    assert session.package.manifest["fit_diagnostics"]["zero_spread_decision"] == "explicit_unit_scale"


def test_unsupported_domains_and_bad_training_samples_are_rejected(session):
    domain = "payment-exception" if "amount" in session.events[0]["attributes"] else "portfolio-news"
    field = "amount" if domain == "payment-exception" else "portfolio_overlap"
    with pytest.raises(ValueError, match="unsupported goal domain"):
        session.propose(domain="live-trading", goal="execute trades from news",
                        rationale="Trade automatically", source_field="status")
    with pytest.raises(ValueError, match="review_rate"):
        session.propose(domain=domain, goal="Review unusually high event values",
                        rationale="Manual investigation is useful", source_field=field, review_rate=.8)


def test_payment_reaction_executes_only_allowlisted_review_function(tmp_path):
    session = BuilderSession()
    path = tmp_path / "events.jsonl"
    path.write_text("\n".join(json.dumps(event) for event in sample_events("payment-exception")))
    session.load_jsonl(path)
    session.propose(domain="payment-exception", goal="Review unusually high payments",
                    rationale="Large amounts deserve manual review", source_field="amount", review_rate=.2)
    session.approve(tmp_path / "approved.json")
    event_store = EventStore(tmp_path / "events.duckdb")
    state_store = StateStore(tmp_path / "state.sqlite")
    try:
        runtime = ReactionRuntime(event_store, state_store, session.function_registry())
        event = NativeEvent(event_id="new-payment", event_type="payment.review",
                            event_time="2026-12-01T12:00:00Z", entity_ids=("acct-1",),
                            attributes={"amount": 420})
        run = runtime.process(event, session.reaction())
        assert run.status == "succeeded"
        result = next(item for item in event_store.events() if item.event_type == "observation.builder_review")
        assert result.payload["external_action_enabled"] is False
    finally:
        event_store.close()
        state_store.close()


def test_simultaneous_events_stay_in_one_training_partition():
    events = sample_events("payment-exception")
    # Place two source records at the same boundary-adjacent instant.
    events[9]["event_time"] = events[8]["event_time"]
    events[10]["event_time"] = events[8]["event_time"]
    events.sort(key=lambda event: event["event_time"])
    rows = [feature_row("payment-exception", event, "amount") for event in events]
    partitions = _chronological_partitions(events, rows)
    event_to_partition = {
        event_id: partition_index
        for partition_index, partition in enumerate(partitions)
        for row in partition
        for event_id in row.supporting_event_ids
    }
    simultaneous = [event["event_id"] for event in events if event["event_time"] == events[8]["event_time"]]
    assert len({event_to_partition[event_id] for event_id in simultaneous}) == 1
