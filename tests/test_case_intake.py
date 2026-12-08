from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest

from reflex.case_intake import CaseIntake, CaseIntakeConfig, CaseIntakePausedError
from reflex.case_intake_demo import run
from reflex.core.models.events import NativeEvent, stable_id
from reflex.event_listener import EventListener


START = datetime(2026, 1, 2, tzinfo=timezone.utc)


def config(**overrides):
    fields = dict(
        intake_id="cases-v1", source_topic="activity-log", completed_topic="completed-cases",
        late_topic="late-review", source_identity="test.process", activity_event_type="activity",
        closure_event_type="closure", case_id_attribute="application",
        activity_attribute="step", completed_event_type="completed", late_event_type="late",
        max_open_cases=4, max_events_per_case=4, max_case_duration_seconds=3600,
    )
    return CaseIntakeConfig(**{**fields, **overrides})


def event(event_id, case="A", minute=0, step="register", *, close=False,
          source="test.process", scope=(), extra=None):
    attributes = {"application": case}
    if not close:
        attributes["step"] = step
    attributes.update(extra or {})
    return NativeEvent(event_id=event_id, event_type="closure" if close else "activity",
                       event_time=START + timedelta(minutes=minute),
                       entity_ids=(case,), source=source, attributes=attributes, access_scope=scope)


def setup(tmp_path, **overrides):
    listener = EventListener(tmp_path / "topics.sqlite")
    cfg = config(**overrides)
    intake = CaseIntake.approve(listener, cfg, approved_by="test-reviewer")
    return listener, cfg, intake


def records(listener, topic):
    with closing(listener.connect()) as db:
        rows = db.execute("SELECT payload_json FROM topic_events WHERE topic=? ORDER BY sequence",
                          (topic,)).fetchall()
    return [NativeEvent.model_validate_json(row[0]) for row in rows]


def test_case_demo_runs_actual_approved_reaction_with_batch_equivalence(tmp_path):
    result = run(tmp_path)
    assert result["status"] == "complete" and result["batch_match"]
    assert result["release_batches"] == [
        {"batch": 1, "source_records": 3}, {"batch": 2, "source_records": 3},
        {"batch": 3, "source_records": 6},
    ]
    assert result["restart_after_batch"] == 1
    first = result["case_polls"][0]["status"]
    assert first["completed"] == 0 and first["open_cases"] == 2 and first["buffered_activities"] == 3
    assert result["reaction_polls"][0]["processed"] == 0
    final = result["case_intake_status"]
    assert final["processed"] == 12 and final["completed"] == 3
    assert final["open_cases"] == final["buffered_activities"] == 0
    assert final["late"] == final["out_of_order"] == 1
    assert result["duplicate_publish"]["duplicate"] is True
    assert result["replay_poll"]["processed"] == 0
    assert result["replay_reaction_poll"]["processed"] == 0
    assert result["case_decisions"]["A"]["activities"] == [
        "A_Create Application", "A_Submitted", "W_Validate application"]
    assert result["case_decisions"]["A"]["duration_seconds"] == 5 * 3600
    assert result["case_decisions"]["B"]["review"] is True
    assert result["review_count"] == 1
    assert len(result["late_review_records"]) == 1
    late = result["late_review_records"][0]
    assert late["attributes"]["late_event_id"] == "synthetic-bpi:A-late"
    closed_a = next(row for row in result["completed_evidence"] if row["attributes"]["case_id"] == "A")
    assert late["parent_event_ids"] == [closed_a["event_id"], "synthetic-bpi:A-late"]
    assert "synthetic-bpi:A-late" not in closed_a["parent_event_ids"]
    assert all(len(row["payload_sha256"]) == 64 for row in closed_a["provenance"]["activity_evidence"])
    assert result["runtime_model_calls"] == 0 and result["external_actions"] is False


def test_atomic_close_publication_and_offset_survive_interrupted_transaction(tmp_path, monkeypatch):
    listener, cfg, intake = setup(tmp_path)
    listener.publish(cfg.source_topic, event("a"))
    first = intake.poll()
    assert first["status"]["source_offset"] == 1
    assert first["status"]["buffered_activities"] == 1
    close = listener.publish(cfg.source_topic, event("c", minute=10, close=True))
    append = listener._publish_in_transaction

    def crash_after_append(db, topic, derived):
        result = append(db, topic, derived)
        if topic == cfg.completed_topic:
            raise RuntimeError("simulated exit before case checkpoint")
        return result

    monkeypatch.setattr(listener, "_publish_in_transaction", crash_after_append)
    with pytest.raises(RuntimeError, match="simulated exit"):
        intake.poll()
    assert not records(listener, cfg.completed_topic)
    assert intake.status()["source_offset"] == 1
    assert intake.status()["buffered_activities"] == 1
    # Fresh listener/aggregator handles retry the same closure exactly once.
    restarted = EventListener(listener.path)
    reopened = CaseIntake(restarted, cfg.intake_id)
    result = reopened.poll()
    assert result["counts"]["completed"] == 1
    assert result["status"]["source_offset"] == close["sequence"]
    assert result["status"]["buffered_activities"] == 0
    assert reopened.poll()["processed"] == 0
    assert len(records(restarted, cfg.completed_topic)) == 1


def test_completion_tombstone_prevents_reopening_without_closed_buffer(tmp_path):
    listener, cfg, intake = setup(tmp_path)
    a, c, late = event("a"), event("closed", minute=15, close=True), event("late", minute=5)
    for item in (a, c):
        listener.publish(cfg.source_topic, item)
    assert intake.poll()["counts"]["completed"] == 1
    completed = records(listener, cfg.completed_topic)[0]
    assert completed.parent_event_ids == ("a", "closed")
    with closing(listener.connect()) as db:
        assert db.execute("SELECT COUNT(*) FROM case_intake_open_cases").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM case_intake_members").fetchone()[0] == 0
    restarted = EventListener(listener.path)
    reopened = CaseIntake(restarted, cfg.intake_id)
    assert restarted.publish(cfg.source_topic, a)["duplicate"]
    assert restarted.publish(cfg.source_topic, c)["duplicate"]
    restarted.publish(cfg.source_topic, late)
    assert reopened.poll()["counts"]["late"] == 1
    assert restarted.publish(cfg.source_topic, late)["duplicate"]
    assert reopened.poll()["processed"] == 0
    assert records(restarted, cfg.completed_topic) == [completed]
    review = records(restarted, cfg.late_topic)[0]
    assert review.parent_event_ids == (completed.event_id, "late")
    assert review.attributes["review_only"] is True
    with pytest.raises(ValueError, match="different content"):
        restarted.publish(cfg.source_topic, late.model_copy(update={"attributes": {"application": "B", "step": "different"}}))


@pytest.mark.parametrize("overrides,first,invalid,reason", [
    ({"max_open_cases": 1}, event("a"), event("b", "B"), "open case capacity"),
    ({"max_events_per_case": 1}, event("a"), event("b", minute=1), "activity count"),
    ({"max_case_duration_seconds": 30}, event("a"), event("b", minute=1), "duration"),
    ({}, event("a", minute=4), event("c", close=True, minute=3), "predates"),
    ({}, event("a", scope=("owner-a",)), event("b", scope=("owner-b",)), "identical access scopes"),
    ({}, event("a"), event("b", source="wrong.source"), "source event identity"),
    ({}, event("a"), event("b", step=""), "activity must be"),
    ({}, event("a"), event("b", case=" "), "case ID must be"),
    ({"max_input_payload_bytes": 1000}, event("a"), event("b", extra={"irrelevant": "x" * 2000}), "byte limit"),
])
def test_invalid_source_or_resource_contract_pauses_before_row(tmp_path, overrides, first, invalid, reason):
    listener, cfg, intake = setup(tmp_path, **overrides)
    initial = listener.publish(cfg.source_topic, first)
    listener.publish(cfg.source_topic, invalid)
    result = intake.poll()
    assert result["processed"] == 1
    assert result["paused"]["event_id"] == invalid.event_id
    assert reason in result["paused"]["reason"]
    assert result["status"]["source_offset"] == initial["sequence"]
    assert result["status"]["buffered_activities"] == 1
    assert not records(listener, cfg.completed_topic)
    reopened = CaseIntake(EventListener(listener.path), cfg.intake_id)
    assert reason in reopened.status()["last_error"]
    assert reopened.poll()["processed"] == 0


def test_closure_without_activity_fails_closed(tmp_path):
    listener, cfg, intake = setup(tmp_path)
    listener.publish(cfg.source_topic, event("closure", close=True, minute=10))
    result = intake.poll()
    assert result["status"]["source_offset"] == 0
    assert "no buffered activities" in result["paused"]["reason"]
    assert not records(listener, cfg.completed_topic)


def test_buffered_source_digests_rechecked_at_completion(tmp_path):
    listener, cfg, intake = setup(tmp_path)
    listener.publish(cfg.source_topic, event("a"))
    assert intake.poll()["processed"] == 1
    with closing(listener.connect()) as db:
        source = db.execute("SELECT payload_json FROM topic_events WHERE event_id='a'").fetchone()[0]
        changed = json.loads(source)
        changed["attributes"]["step"] = "changed"
        encoded = json.dumps(changed, sort_keys=True, separators=(",", ":"))
        db.execute("UPDATE topic_events SET payload_json=?,payload_sha256=? WHERE event_id='a'",
                   (encoded, sha256(encoded.encode()).hexdigest()))
    listener.publish(cfg.source_topic, event("close", minute=2, close=True))
    result = intake.poll()
    assert result["processed"] == 0
    assert "no longer matches its source evidence" in result["paused"]["reason"]
    assert result["status"]["source_offset"] == 1
    assert not records(listener, cfg.completed_topic)


def test_false_completed_tombstone_does_not_consume_source_events(tmp_path):
    listener, cfg, intake = setup(tmp_path)
    fake = NativeEvent(event_id=stable_id("reflex-case-completed", cfg.digest, "A"),
                       event_type=cfg.completed_event_type, event_time=START, source="reflex.case_intake",
                       attributes={"case_id": "A"}, provenance={"case_intake_sha256": cfg.digest})
    listener.publish(cfg.completed_topic, fake)
    listener.publish(cfg.source_topic, event("a"))
    result = intake.poll()
    assert result["processed"] == 0
    assert "lacks closure evidence" in result["paused"]["reason"]
    assert not records(listener, cfg.late_topic)


def test_approval_is_immutable_and_tamper_detected(tmp_path):
    listener, cfg, intake = setup(tmp_path)
    with pytest.raises(ValueError, match="approval differs"):
        CaseIntake.approve(listener, config(max_open_cases=5), approved_by="test-reviewer")
    with pytest.raises(ValueError, match="approval differs"):
        CaseIntake.approve(listener, cfg, approved_by="other-reviewer")
    with pytest.raises(ValueError, match="must be explicitly approved"):
        CaseIntake(listener, "not-reviewed")
    assert CaseIntake.approve(listener, cfg, approved_by="test-reviewer").status() == intake.status()
    with closing(listener.connect()) as db:
        db.execute("UPDATE case_intake_configs SET approved_by='changed' WHERE intake_id=?", (cfg.intake_id,))
    with pytest.raises(CaseIntakePausedError, match="integrity"):
        intake.poll()


def test_distinct_topic_and_event_contracts_and_bounds():
    with pytest.raises(ValueError, match="topics must be distinct"):
        config(late_topic="completed-cases")
    with pytest.raises(ValueError, match="event types must be distinct"):
        config(closure_event_type="activity")
    with pytest.raises(ValueError):
        config(max_open_cases=True)


def test_real_process_exit_after_case_insert_before_commit(tmp_path):
    import subprocess
    import sys

    listener, cfg, intake = setup(tmp_path)
    listener.publish(cfg.source_topic, event("activity"))
    assert intake.poll()["processed"] == 1
    close = listener.publish(cfg.source_topic, event("close", minute=10, close=True))
    script = """
import os, sys
from reflex.case_intake import CaseIntake
from reflex.event_listener import EventListener
listener = EventListener(sys.argv[1])
intake = CaseIntake(listener, sys.argv[2])
append = listener._publish_in_transaction
def interrupt(db, topic, item):
    append(db, topic, item)
    if topic == intake.config.completed_topic:
        os._exit(73)
listener._publish_in_transaction = interrupt
intake.poll()
os._exit(74)
"""
    child = subprocess.run([sys.executable, "-c", script, str(listener.path), cfg.intake_id],
                           capture_output=True, timeout=15, check=False)
    assert child.returncode == 73, child.stderr.decode()
    reopened = CaseIntake(EventListener(listener.path), cfg.intake_id)
    assert reopened.status()["source_offset"] == 1
    assert reopened.status()["buffered_activities"] == 1
    assert not records(reopened.listener, cfg.completed_topic)
    result = reopened.poll()
    assert result["counts"]["completed"] == 1
    assert result["status"]["source_offset"] == close["sequence"]
    assert result["status"]["buffered_activities"] == 0
    assert len(records(reopened.listener, cfg.completed_topic)) == 1
