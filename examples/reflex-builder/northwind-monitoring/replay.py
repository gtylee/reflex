"""Release actual held-back completed-order events through the local source adapter."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

from reflex.core import load_lens_package
from reflex.core.models.events import NativeEvent, ObservationEvent
from reflex.core.storage import EventStore, StateStore
from reflex.event_listener import EventListener
from reflex.registry import FunctionRegistry
from reflex.runtime import ReactionRuntime
from reflex.streaming import AppendOnlyJsonlSource, IncrementalEventPull, StreamCheckpointStore, event_schema

from lens import CANDIDATES, bind
from source import EVENT


def _json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def _append(path, events, *, terminate=True):
    with path.open("ab") as stream:
        for event in events:
            stream.write(event.model_dump_json().encode() + (b"\n" if terminate else b""))


def run_stream(package_path: Path, events, observations, root: Path):
    """Bounded local replay, not a real external feed or human approval exercise."""
    if len(events) < 12 or len(events) != len(observations):
        raise ValueError("need at least twelve held-back completed orders and their frozen decisions")
    root.mkdir(parents=True, exist_ok=False)
    group, topic, agent, source_id = "northwind-review", "shipped-orders", "northwind-demo", "northwind-completed"
    package = load_lens_package(package_path, CANDIDATES)
    registry = FunctionRegistry()
    reaction = bind(package, registry)
    approval = root/"demo-approval.json"
    _json(approval, {"approved": True, "review_only": True, "external_actions": False,
        "approved_by": "local-demo-harness", "scope": "historical Northwind teaching replay only; not human pilot approval",
        "reaction": reaction.model_dump(mode="json"), "runtime_artifact_sha256": registry.artifact_digest(reaction),
        "package_sha256": package.manifest["package_sha256"], "source_fingerprint": package.manifest["source_fingerprint"]})
    source_path = root/"arriving-completed-orders.jsonl"
    source_path.touch()
    broker_path, checkpoint_path = root/"topics.sqlite", root/"cursors.sqlite"
    broker, checkpoints = EventListener(broker_path), StreamCheckpointStore(checkpoint_path)
    broker.subscribe(group, (topic,))
    broker.bind_approved_reaction(group, topic, EVENT, approval, approved_by="local-demo-harness")
    event_path, state_path = root/"events.duckdb", root/"state.sqlite"
    initial = checkpoints.register(agent_id=agent, source_id=source_id, source_path=str(source_path.resolve()),
        config_path=str(approval.resolve()), sample_path=str(package_path.resolve()), profile="completed-order-delay",
        agent_version=package.version, config_sha256=sha256(approval.read_bytes()).hexdigest(),
        event_ledger_path=str(event_path), runtime_state_path=str(state_path), proposed_schema=event_schema(events[0]))
    checkpoints.approve_schema(agent, source_id, initial["pending_schema_sha256"],
        "Local historical demo schema checked against the source mapping and fitted model.")

    def make_handles():
        # Reload both code binding and exact saved fitted package after restart.
        fitted = load_lens_package(package_path, CANDIDATES)
        functions = FunctionRegistry()
        graph = bind(fitted, functions)
        assert graph == reaction and functions.artifact_digest(graph) == registry.artifact_digest(reaction)
        ledger, state = EventStore(event_path), StateStore(state_path)
        return ledger, state, ReactionRuntime(ledger, state, functions)

    ledger, state, runtime = make_handles()
    def dispatch(event):
        broker.publish(topic, event)
        result = broker.poll(group, {(reaction.reaction_id, reaction.version): runtime}, limit=1)
        decision = next((row["result"] for row in broker.decisions(group) if row["event_id"] == event.event_id), None)
        if decision is None or type(decision.get("review")) is not bool:
            raise RuntimeError(f"no committed boolean Reaction decision for {event.event_id}")
        return {"review": decision["review"], "external_actions": False}, bool(result["recovered_saved_runs"])

    def pull():
        return IncrementalEventPull(AppendOnlyJsonlSource(source_id, source_path, max_bytes=2_000_000),
            StreamCheckpointStore(checkpoint_path), agent, dispatch).poll(limit=1000)

    # Deliberately hold the first actual order until after later completions.
    # Pause a partial line, restart all handles, then append its newline.
    first_end = len(events)//3 + 1
    second_end = 2*len(events)//3 + 1
    batches, polls, timeline = [], [], []
    admitted_ids = set()

    def record(stage, poll, *, complete_rows):
        # Measure each stage from the committed broker and cursor receipts,
        # rather than deriving review counts from the release plan.
        decisions = broker.decisions(group)
        new = [row for row in decisions if row["event_id"] not in admitted_ids]
        admitted_ids.update(row["event_id"] for row in new)
        assert len(new) == poll["processed"]
        timeline.append({"stage": stage, "released_complete_rows": complete_rows,
            "new_review_event_ids": [row["event_id"] for row in new if row["result"]["review"]],
            "new_unique_scored": len(new), "cumulative_unique_scored": len(decisions),
            "cumulative_reviews": sum(row["result"]["review"] for row in decisions),
            "topic_offsets": broker.status(group)["offsets"], **poll})
    try:
        _append(source_path, events[1:first_end])
        _append(source_path, events[first_end:first_end+1], terminate=False)
        poll = pull(); polls.append(poll)
        assert poll["processed"] == first_end - 1 and poll["incomplete_tail_bytes"] > 0
        batches.append({"released_complete": first_end-1, "partial_pending": 1})
        record("first_batch", poll, complete_rows=first_end-1)
        ledger.close(); state.close()
        broker = EventListener(broker_path)
        ledger, state, runtime = make_handles()
        with source_path.open("ab") as stream:
            stream.write(b"\n")
        second = (*events[first_end+1:second_end], events[0], events[1])  # actual late record + unchanged duplicate
        _append(source_path, second)
        poll = pull(); polls.append(poll)
        assert poll["duplicates"] == 1 and poll["late_arrivals"] == 1
        batches.append({"released_complete": len(second)+1, "includes_duplicate": 1, "includes_late": 1})
        record("restart_and_second_batch", poll, complete_rows=len(second)+1)
        _append(source_path, events[second_end:])
        polls.append(pull())
        batches.append({"released_complete": len(events)-second_end})
        record("final_batch", polls[-1], complete_rows=len(events)-second_end)
        # A final synthetic shape-breaking candidate must never score.
        incompatible = NativeEvent(event_id="synthetic-northwind-schema-probe", event_type=EVENT,
            event_time=events[-1].event_time, entity_ids=events[-1].entity_ids,
            source=events[-1].source, attributes={**events[-1].attributes, "unexpected_new_field": "schema probe"},
            provenance={"synthetic_schema_probe": True})
        before = checkpoints.get(agent, source_id)
        _append(source_path, [incompatible])
        after = pull(); polls.append(after)
        assert after["cursor_line"] == before["line_number"] and after["pending_review"]
        record("synthetic_schema_probe", after, complete_rows=1)
        runtime_observations = {observation.event_id: observation for observation in ledger.events()
                                if isinstance(observation, ObservationEvent)}
        source_events = {event.event_id: event for event in ledger.events() if isinstance(event, NativeEvent)}
    finally:
        ledger.close(); state.close()

    baseline = {event.event_id: bool(observation.value["is_anomaly"])
                for event, observation in zip(events, observations, strict=True)}
    actual = {row["event_id"]: bool(row["result"]["review"]) for row in broker.decisions(group)}
    assert actual == baseline and len(runtime_observations) == len(observations)
    for event, offline in zip(events, observations, strict=True):
        live = runtime_observations[offline.observation_id]
        assert live.payload["value"] == offline.value and live.parent_event_ids == (event.event_id,)
        assert live.provenance["package_sha256"] == package.manifest["package_sha256"]
        assert source_events[event.event_id].provenance["order_header"] == event.provenance["order_header"]
    status = checkpoints.get(agent, source_id)
    topic_status = broker.status(group)
    summary = {"case_decisions_match": True, "full_scores_and_lineage_match": True,
        "source_events": len(events), "runtime_observations": len(runtime_observations),
        "review_flags": sum(actual.values()), "release_batches": batches, "polls": polls,
        "checkpoint_timeline": timeline, "late_event_id": events[0].event_id,
        "duplicate_event_id": events[1].event_id, "partial_event_id": events[first_end].event_id,
        "restart_after_first_batch": True, "runtime_llm_calls": 0, "external_actions": False,
        "source_checkpoint": {key: status[key] for key in ("line_number", "byte_offset", "processed_count",
            "duplicate_count", "late_count", "status", "pending_review")},
        "topic_offsets": topic_status["offsets"], "synthetic_breaking_schema_unscored": incompatible.event_id not in actual,
        "scope": "Held-back historical completion records, appends staged locally; approval is demonstration only."}
    _json(root/"stream-report.json", summary)
    return summary
