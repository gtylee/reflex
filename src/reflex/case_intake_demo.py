"""Synthetic held-back case activity acceptance exercise through the actual topic listener."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import inspect
import json
from pathlib import Path
import tempfile
from uuid import uuid4
from typing import Any

from reflex.case_intake import CaseIntake, CaseIntakeConfig
from reflex.contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from reflex.core.models.events import NativeEvent, ObservationEvent, stable_id
from reflex.core.storage import EventStore, StateStore
from reflex.event_listener import EventListener
from reflex.registry import FunctionRegistry
from reflex.runtime import ReactionRuntime


def _held_back() -> list[NativeEvent]:
    """BPI-like synthetic loan application activity, deliberately arrival-ordered."""
    start = datetime(2026, 1, 2, tzinfo=timezone.utc)
    rows = [
        ("A-01", "A", 0, "A_Create Application"),
        ("B-01", "B", 0, "A_Create Application"),
        ("A-03", "A", 3, "W_Validate application"),
        ("A-02", "A", 1, "A_Submitted"),  # valid out-of-order arrival before closure
        ("A-final", "A", 5, None),
        ("B-02", "B", 6, "A_Submitted"),
        ("C-01", "C", 2, "A_Create Application"),
        ("B-03", "B", 76, "W_Validate application"),
        ("B-final", "B", 90, None),
        ("C-02", "C", 8, "A_Submitted"),
        ("C-final", "C", 12, None),
        ("A-late", "A", 2, "W_Call incomplete files"),  # arrived after A closure
    ]
    events = []
    for event_id, case_id, hour, activity in rows:
        attributes: dict[str, Any] = {"application_id": case_id}
        if activity is not None:
            attributes["activity_name"] = activity
        events.append(NativeEvent(
            event_id=f"synthetic-bpi:{event_id}",
            event_type="application.activity" if activity is not None else "application.closed",
            event_time=start + timedelta(hours=hour),
            entity_ids=(case_id,), attributes=attributes, source="synthetic.bpi-like",
            provenance={"fixture": "case-intake-demo", "synthetic": True},
        ))
    return events


def _reaction():
    # Explicit synthetic review policy, not an estimated precision/recall claim.
    policy = {"duration_threshold_seconds": 48 * 3600, "comparison": "strictly_greater",
              "review_only": True, "external_actions": False}
    function = FunctionRef(function_id="reflex.demo.case-duration", kind="lens", version="1")
    reaction = ReactionDefinition(
        reaction_id="reflex.demo.case-duration-review", version="1",
        subscriptions=("application.completed",),
        nodes=(ReactionNode(node_id="duration-review", function=function,
                            accepts_event_types=("application.completed",)),),
    )

    def score(event: NativeEvent, _state: dict[str, Any]):
        duration = float(event.attributes["duration_seconds"])
        review = duration > policy["duration_threshold_seconds"]
        return [ObservationEvent(
            event_id=stable_id(function.ref, reaction.version, event.event_id),
            event_type="observation.application_case_review", event_time=event.event_time,
            entity_ids=event.entity_ids, source="reflex.case_intake_demo",
            parent_event_ids=(event.event_id,), causation_id=event.event_id,
            access_scope=event.access_scope, lens_id=function.function_id, lens_version=function.version,
            subject=event.event_id,
            payload={"review": review, "observed": duration,
                     "threshold": policy["duration_threshold_seconds"],
                     "action": "review" if review else "record",
                     "reason": "completed application elapsed time exceeds reviewed duration",
                     "external_action_enabled": False},
        )]

    registry = FunctionRegistry()
    registry.register(function, score, description="Synthetic case duration review",
                      provider="reflex.case_intake_demo", provider_version="1",
                      artifact_digest=sha256(
                          (json.dumps(policy, sort_keys=True) + inspect.getsource(score)).encode()
                      ).hexdigest())
    return reaction, registry, policy


def _batch_reference(events: list[NativeEvent], threshold: float):
    """Independent reference on arrival order and explicit immutable closure cut."""
    groups: dict[str, list[NativeEvent]] = {}
    completed: dict[str, dict[str, Any]] = {}
    late_ids = []
    for event in events:
        case = event.attributes["application_id"]
        if case in completed:
            late_ids.append(event.event_id)
            continue
        if event.event_type == "application.activity":
            groups.setdefault(case, []).append(event)
            continue
        sequence = sorted(groups.pop(case), key=lambda item: (item.event_time, item.event_id))
        seconds = (event.event_time - sequence[0].event_time).total_seconds()
        completed[case] = {
            "activities": [item.attributes["activity_name"] for item in sequence],
            "event_count": len(sequence), "duration_seconds": seconds,
            "parent_event_ids": [item.event_id for item in sequence] + [event.event_id],
            "review": seconds > threshold,
        }
    return completed, late_ids


def _topic_records(listener: EventListener, topic: str) -> list[NativeEvent]:
    with closing(listener.connect()) as db:
        rows = db.execute("SELECT payload_json FROM topic_events WHERE topic=? ORDER BY sequence",
                          (topic,)).fetchall()
    return [NativeEvent.model_validate_json(row["payload_json"]) for row in rows]


def run(workspace: str | Path | None = None) -> dict[str, Any]:
    output = Path(workspace or tempfile.mkdtemp(prefix="reflex-case-intake-")).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    root = output / f"run-{uuid4().hex[:10]}"
    root.mkdir()
    held = _held_back()
    (root / "held-back.jsonl").write_text("\n".join(e.model_dump_json() for e in held) + "\n")
    config = CaseIntakeConfig(
        intake_id="application-cases-v1", source_topic="application-activities",
        completed_topic="application-completed", late_topic="application-late",
        source_identity="synthetic.bpi-like", activity_event_type="application.activity",
        closure_event_type="application.closed", case_id_attribute="application_id",
        activity_attribute="activity_name", completed_event_type="application.completed",
        late_event_type="application.late-review", max_open_cases=3,
        max_events_per_case=4, max_case_duration_seconds=7 * 86400,
    )
    config_path = root / "approved-case-config.json"
    config_path.write_text(config.model_dump_json(indent=2) + "\n")
    db_path = root / "topics.sqlite"
    broker = EventListener(db_path)
    intake = CaseIntake.approve(broker, config, approved_by="synthetic-reviewer")
    reaction, registry, policy = _reaction()
    approval = root / "approved-reaction.json"
    approval.write_text(json.dumps({
        "approved": True, "review_only": True, "external_actions": False,
        "reaction": reaction.model_dump(mode="json"), "policy": policy,
        "runtime_artifact_sha256": registry.artifact_digest(reaction),
    }, indent=2) + "\n")
    broker.subscribe("application-review", [config.completed_topic])
    broker.bind_approved_reaction("application-review", config.completed_topic,
                                  config.completed_event_type, approval,
                                  approved_by="synthetic-reviewer")

    def runtime_handles():
        events = EventStore(root / "review-events.duckdb")
        state = StateStore(root / "review-state.sqlite")
        runtime = ReactionRuntime(events, state, registry)
        return events, state, {(reaction.reaction_id, reaction.version): runtime}

    event_store, state_store, runtimes = runtime_handles()
    polls = []
    reaction_polls = []
    released = []
    try:
        # No future records are published in advance of their release batch.
        for index, (begin, end) in enumerate(((0, 3), (3, 6), (6, 12)), 1):
            batch = held[begin:end]
            with (root / "arrived.jsonl").open("a") as stream:
                for item in batch:
                    stream.write(item.model_dump_json() + "\n")
                    broker.publish(config.source_topic, item)
            released.append({"batch": index, "source_records": len(batch)})
            polls.append(intake.poll(limit=20))
            reaction_polls.append(broker.poll("application-review", runtimes, limit=20))
            if index == 1:
                # Open cases remain across a complete reconstruction of handles.
                event_store.close()
                state_store.close()
                broker = EventListener(db_path)
                intake = CaseIntake(broker, config.intake_id)
                event_store, state_store, runtimes = runtime_handles()
        duplicate = broker.publish(config.source_topic, held[0])
        retry = intake.poll(limit=20)
        retry_reaction = broker.poll("application-review", runtimes, limit=20)
    finally:
        event_store.close()
        state_store.close()

    completed = _topic_records(broker, config.completed_topic)
    late = _topic_records(broker, config.late_topic)
    decisions = broker.decisions("application-review")
    decision_by_id = {row["event_id"]: row["result"]["review"] for row in decisions}
    actual = {e.attributes["case_id"]: {
        "activities": list(e.attributes["activities"]),
        "event_count": e.attributes["event_count"],
        "duration_seconds": e.attributes["duration_seconds"],
        "parent_event_ids": list(e.parent_event_ids),
        "review": decision_by_id[e.event_id],
    } for e in completed}
    batch, late_ids = _batch_reference(held, policy["duration_threshold_seconds"])
    status = intake.status()
    batch_match = actual == batch and [e.attributes["late_event_id"] for e in late] == late_ids
    result = {
        "status": "complete" if batch_match and not any(p["paused"] for p in polls) else "failed",
        "workspace": str(root), "config_sha256": config.digest, "release_batches": released,
        "case_polls": polls, "reaction_polls": reaction_polls, "restart_after_batch": 1,
        "duplicate_publish": duplicate, "replay_poll": retry, "replay_reaction_poll": retry_reaction,
        "case_intake_status": status, "topics": broker.status()["topics"],
        "completed_cases": len(completed), "case_decisions": actual,
        "late_review_records": [e.model_dump(mode="json") for e in late],
        "completed_evidence": [e.model_dump(mode="json") for e in completed],
        "batch_reference": batch, "batch_match": batch_match,
        "review_count": sum(item["review"] for item in actual.values()),
        "runtime_model_calls": 0, "external_actions": False,
        "limitations": "Synthetic BPI-like cases on a local SQLite topic log; no external feed or human-pilot accuracy claim.",
    }
    report = root / "case-intake-report.json"
    result["report"] = str(report)
    report.write_text(json.dumps(result, indent=2) + "\n")
    return result
