"""Run the actual fitted BPI package over controlled held-back archive arrivals."""

from __future__ import annotations

from collections import Counter
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import inspect
import json
import math
from pathlib import Path
from uuid import uuid4

from reflex.case_intake import CaseIntake, CaseIntakeConfig
from reflex.case_intake_evidence import source_event
from reflex.contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from reflex.core import load_lens_package
from reflex.core.models.events import NativeEvent
from reflex.core.models.features import EventWindowFeatures
from reflex.core.storage import EventStore, StateStore
from reflex.event_listener import EventListener
from reflex.registry import FunctionRegistry
from reflex.runtime import ReactionRuntime

from bau_source import SOURCE, arrivals, batch_reference
from lens import CANDIDATES, FEATURE_METADATA


def feature_row_for_completion(completed, listener, config):
    """Use the immutable completion and checked raw evidence, not the unreleased archive."""
    case_id = completed.attributes["case_id"]
    evidence = completed.provenance["activity_evidence"]
    if not evidence or tuple(completed.parent_event_ids[:-1]) != tuple(item["event_id"] for item in evidence):
        raise ValueError("completed case activity evidence is inconsistent")
    with closing(listener.connect()) as db:
        raw = []
        for member in evidence:
            record = db.execute("SELECT * FROM topic_events WHERE event_id=?",
                                (member["event_id"],)).fetchone()
            if record is None or record["topic"] != config.source_topic:
                raise ValueError("case feature evidence is missing")
            original = source_event(db, record, config)
            if (record["payload_sha256"] != member["payload_sha256"]
                    or original.event_type != config.activity_event_type
                    or original.attributes["application_id"] != case_id):
                raise ValueError("case feature evidence no longer matches its recorded identity")
            raw.append(original)
        closure_record = db.execute("SELECT * FROM topic_events WHERE event_id=?",
                                    (completed.parent_event_ids[-1],)).fetchone()
        if closure_record is None or closure_record["topic"] != config.source_topic:
            raise ValueError("case closure evidence is missing")
        closure = source_event(db, closure_record, config)
        if (closure.event_type != config.closure_event_type or closure.attributes["application_id"] != case_id
                or closure_record["payload_sha256"] != completed.provenance["closure_payload_sha256"]):
            raise ValueError("closure provenance does not match")
    times = [item.event_time for item in raw]
    if len(raw) != completed.attributes["event_count"]:
        raise ValueError("raw activity count differs from completed record")
    source_start = datetime.fromisoformat(closure.attributes["source_first_time"])
    if source_start > min(times) or completed.event_time < max(times):
        raise ValueError("archive closure times conflict with activity evidence")
    activity_counts = Counter(item.attributes["activity_name"] for item in raw)
    resources = {str(item.attributes["resource_id"]) for item in raw
                 if item.attributes["resource_id"] not in (None, "")}
    features = {
        "event_count": float(len(raw)),
        "duration_hours": (max(times) - min(times)).total_seconds() / 3600,
        "activity_count": float(len(activity_counts)),
        "resource_count": float(len(resources)),
        "offer_count": float(activity_counts["O_Create Offer"]),
        "rework_count": float(sum(max(0, count - 1) for count in activity_counts.values())),
    }
    return EventWindowFeatures(
        subject=f"{config.intake_id}:{case_id}", window_start=source_start,
        window_end=completed.event_time, feature_values=features,
        supporting_event_ids=(completed.event_id,), event_count=1,
        cohort="completed-application")


def _reaction(package, listener, config):
    function = FunctionRef(function_id="bpi2017.archived-case-scoring", kind="lens", version=package.version)
    reaction = ReactionDefinition(
        reaction_id="bpi2017.completed-case-review", version=package.version,
        subscriptions=(config.completed_event_type,),
        nodes=(ReactionNode(node_id="score-frozen-case", function=function,
                            accepts_event_types=(config.completed_event_type,)),))
    registry = FunctionRegistry()

    def score(event, _state):
        row = feature_row_for_completion(event, listener, config)
        observation = package.score([row])[0]
        return [observation.as_event()]

    # Bind the candidate implementation, feature mapping, config and exact
    # fitted package separately from the source ledger's live receipts.
    digest = sha256((
        package.manifest["package_sha256"] + config.digest
        + inspect.getsource(score) + inspect.getsource(feature_row_for_completion)
        + inspect.getsource(type(package.candidate))
    ).encode()).hexdigest()
    registry.register(function, score, provider="bpi2017.archive-bau-demo",
                      provider_version="1", artifact_digest=digest,
                      description="Frozen BPI case-process lens over approved completed events")
    return reaction, registry


def _topic_records(listener, topic):
    with closing(listener.connect()) as db:
        rows = db.execute("SELECT payload_json FROM topic_events WHERE topic=? ORDER BY sequence", (topic,)).fetchall()
    return [NativeEvent.model_validate_json(row["payload_json"]) for row in rows]


def _decision_rows(listener, config):
    cases = {item.event_id: item.attributes["case_id"]
             for item in _topic_records(listener, config.completed_topic)}
    decisions = []
    for item in listener.decisions("application-review", config.completed_topic):
        result = item["result"]
        if len(result["observations"]) != 1 or result["review"] is None:
            raise ValueError("a completed case lacks an exact review decision")
        observation = result["observations"][0]
        value = observation["payload"]["value"]
        contributions = value.get("feature_contributions", {})
        driver = max(contributions, key=contributions.get) if contributions else None
        decisions.append({
            "case_id": cases[item["event_id"]], "completed_event_id": item["event_id"],
            "observation_id": observation["event_id"], "review": result["review"],
            "score": value["score"], "threshold": value["threshold"], "cluster": value.get("cluster"),
            "features": value.get("features"), "references": value.get("feature_references"),
            "driver": driver,
            "reaction_run_id": result["reaction_run_id"], "binding_digest": item["binding_digest"],
        })
    return decisions


def run(traces, fitted_package_path: Path, archived_report, workspace: Path):
    """Replay three real held-back traces with transport fault injections."""
    workspace.mkdir(parents=True, exist_ok=True)
    root = workspace / f"run-{uuid4().hex[:10]}"
    root.mkdir()
    package = load_lens_package(fitted_package_path, CANDIDATES)
    if package.manifest["package_sha256"] != archived_report["lens"]["package_sha256"]:
        raise ValueError("fitted BPI package does not match the replay report")
    archived = {item["subject"]: item for key in ("flagged_examples_by_driver", "flagged_examples", "unflagged_examples",
                                                  "comparable_unflagged_examples")
                for item in archived_report.get(key, [])}
    expected = {}
    for case_id, trace in traces.items():
        row = batch_reference(trace)
        observation = package.score([row])[0]
        stored = archived[case_id]
        if (dict(row.feature_values) != stored["feature_values"]
                or not math.isclose(observation.value["score"], stored["score"], rel_tol=1e-12, abs_tol=1e-12)):
            raise ValueError(f"independent batch reference does not match archived case {case_id}")
        expected[case_id] = {
            "features": dict(row.feature_values), "score": observation.value["score"],
            "review": observation.value["is_anomaly"], "cluster": observation.value["cluster"],
            "raw_ids": list(row.supporting_event_ids)}
    batches = arrivals(traces)
    config = CaseIntakeConfig(
        intake_id="bpi-archive-cases-v1", source_topic="application-activities",
        completed_topic="application-completed", late_topic="application-late",
        source_identity=SOURCE, activity_event_type="application.activity",
        closure_event_type="application.closed", case_id_attribute="application_id",
        activity_attribute="activity_name", completed_event_type="application.completed",
        late_event_type="application.late-review", max_open_cases=3, max_events_per_case=1000,
        max_case_duration_seconds=366 * 86400)
    (root / "approved-case-config.json").write_text(config.model_dump_json(indent=2))
    package.save(root / "lens.json")
    db = root / "topics.sqlite"
    listener = EventListener(db)
    intake = CaseIntake.approve(listener, config, approved_by="archive-demo-review-only")
    reaction, registry = _reaction(package, listener, config)
    approval = root / "approved-reaction.json"
    approval.write_text(json.dumps({"approved": True, "review_only": True, "external_actions": False,
        "reaction": reaction.model_dump(mode="json"),
        "runtime_artifact_sha256": registry.artifact_digest(reaction)}, indent=2))
    listener.subscribe("application-review", [config.completed_topic])
    listener.bind_approved_reaction("application-review", config.completed_topic,
                                    config.completed_event_type, approval, approved_by="archive-demo-review-only")

    def handles():
        events = EventStore(root / "review-events.duckdb")
        state = StateStore(root / "review-state.sqlite")
        runtime = ReactionRuntime(events, state, registry)
        return events, state, {(reaction.reaction_id, reaction.version): runtime}

    events, state, runtimes = handles()
    receipts, prior = [], set()
    try:
        for i, batch in enumerate(batches, 1):
            published = [listener.publish(config.source_topic, event) for event in batch]
            intake_poll = intake.poll(limit=1000)
            reaction_poll = listener.poll("application-review", runtimes, limit=10)
            if intake_poll["paused"] or reaction_poll["errors"] or reaction_poll["quarantined"]:
                raise ValueError(f"BAU replay paused: {intake_poll['paused'] or reaction_poll['errors']}")
            summary = intake_poll["status"]
            decisions = _decision_rows(listener, config)
            new = [item for item in decisions if item["case_id"] not in prior]
            prior.update(item["case_id"] for item in new)
            offsets = reaction_poll["offsets"]
            metadata = {row["name"]: row for row in FEATURE_METADATA}
            new_reviews = []
            for item in new:
                if not item["review"]:
                    continue
                feature = item["driver"]
                info = metadata.get(feature, {})
                observed = (item.get("features") or {}).get(feature)
                reference = (item.get("references") or {}).get(feature)
                if feature == "duration_hours":
                    comparison = f"{observed / 24:.1f} days versus {reference / 24:.1f} days"
                elif observed is not None and reference is not None:
                    comparison = f"{observed:.1f} versus {reference:.1f} {info.get('unit', '')}"
                else:
                    comparison = "no native-unit comparison recorded"
                new_reviews.append({"label": item["case_id"],
                                    "reason": f"{info.get('label', feature)}: {comparison} for the peer reference; "
                                              f"score {item['score']:.3f} > {item['threshold']:.3f}"})
            notes = [
                "All three real traces are opened, with one intentional reordering of two archived records. No closure released yet.",
                "Two synthetic end-of-archive closure receipts are released. A repeated identical activity is suppressed.",
                "The last real trace is completed. A synthetic late copy is routed separately without reopening or rescoring its case.",
            ]
            row = {"label": f"Batch {i}", "source_records": len(batch),
                   "real_activity_records": sum(bool(item.provenance.get("archived_public_record"))
                                                 and not receipt["duplicate"]
                                                 for item, receipt in zip(batch, published, strict=True)),
                   "completed_cases": summary["completed"], "open_cases": summary["open_cases"],
                   "reviews": sum(item["review"] for item in decisions), "cursor": summary["source_offset"],
                   "decision_cursor": offsets[0]["sequence"],
                   "note": notes[i - 1], "new_reviews": new_reviews,
                   "buffered_activities": summary["buffered_activities"],
                   "new_decisions": new, "publish_receipts": published,
                   "case_poll": intake_poll, "reaction_poll": reaction_poll}
            receipts.append(row)
            if i == 1:
                before = intake.status()
                events.close()
                state.close()
                listener = EventListener(db)
                intake = CaseIntake(listener, config.intake_id)
                after = intake.status()
                if before != after:
                    raise ValueError("durable open case checkpoint changed across restart")
                reaction, registry = _reaction(package, listener, config)
                events, state, runtimes = handles()
                row["restart_verified"] = True
                row["note"] += " Runtime handles were then closed and reopened; the saved cursor and open cases matched exactly."
        no_more = intake.poll(limit=1000)
        no_more_reaction = listener.poll("application-review", runtimes, limit=10)
    finally:
        events.close()
        state.close()

    decisions = _decision_rows(listener, config)
    completed = _topic_records(listener, config.completed_topic)
    late = _topic_records(listener, config.late_topic)
    actual = {item["case_id"]: item for item in decisions}
    batch_match = set(actual) == set(expected) and len(decisions) == len(expected)
    for case_id, item in actual.items():
        reference = expected[case_id]
        completion = next(event for event in completed if event.attributes["case_id"] == case_id)
        batch_match &= (item["features"] == reference["features"] and item["review"] == reference["review"]
                        and item["cluster"] == reference["cluster"]
                        and math.isclose(item["score"], reference["score"], rel_tol=1e-12, abs_tol=1e-12)
                        and set(completion.parent_event_ids[:-1]) == set(reference["raw_ids"]))
    status = intake.status()
    duplicates = sum(receipt["duplicate"] for row in receipts for receipt in row["publish_receipts"])
    if (not batch_match or duplicates != 1 or len(late) != 1
            or late[0].attributes["late_event_id"] != batches[-1][-1].event_id
            or status["open_cases"]
            or not status["out_of_order"] or no_more["processed"] or no_more_reaction["processed"]):
        raise ValueError("BAU demo failed independent batch/fault-recovery invariants")
    return {
        "description": "Three selected real, held-back BPI application traces released in three controlled batches through the approved local listener, explicit archive-closure adapter and exact fitted Lens. Illustrative case selection, not a prevalence estimate.",
        "batches": receipts, "batch_match": bool(batch_match), "runtime_model_calls": 0,
        "external_actions": False, "completed_label": "Completed applications",
        "limitations": "Recorded local execution, not a live feed or production broker. All ordinary activities are from the real archive; closure receipts, deliberate reordering, duplicate delivery and the late copy are synthetic delivery controls. No model authoring call runs in BAU. No independent anomaly truth labels.",
        "case_intake_status": status, "duplicate_receipts": duplicates, "late_records": len(late),
        "cursor_note": "Checkpoints are durable SQLite topic sequence positions, not activity counts. Derived records can leave gaps in source sequences.",
        "batch_reference": expected, "final_decisions": decisions,
        "no_more_source": no_more, "no_more_reactions": no_more_reaction,
        "run_id": root.name, "package_sha256": package.manifest["package_sha256"],
        "runtime_artifact_sha256": registry.artifact_digest(reaction),
        "case_intake_config": config.model_dump(mode="json"),
    }
