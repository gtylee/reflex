"""Validate immutable topic identity and raw evidence before case publication."""
from __future__ import annotations

from hashlib import sha256
import sqlite3

from reflex.case_intake_config import CaseIntakeConfig, CaseIntakePausedError, _source_text
from reflex.core.models.events import NativeEvent

_SOURCE = "reflex.case_intake"


def source_event(db: sqlite3.Connection, row: sqlite3.Row, config: CaseIntakeConfig) -> NativeEvent:
    encoded = row["payload_json"]
    if len(encoded.encode()) > config.max_input_payload_bytes:
        raise CaseIntakePausedError("normalized source payload exceeds the approved byte limit")
    if sha256(encoded.encode()).hexdigest() != row["payload_sha256"]:
        raise CaseIntakePausedError("source topic payload digest differs from its ledger identity")
    if db.execute("SELECT COUNT(*) FROM topic_events WHERE event_id=?", (row["event_id"],)).fetchone()[0] != 1:
        raise CaseIntakePausedError("ambiguous global source event identity")
    event = NativeEvent.model_validate_json(encoded)
    if event.event_id != row["event_id"]:
        raise CaseIntakePausedError("normalized source event ID differs from its topic identity")
    _source_text(event.event_id, "event ID", 250)
    if event.source != config.source_identity:
        raise CaseIntakePausedError("source event identity differs from the approved case intake")
    if event.event_type not in {config.activity_event_type, config.closure_event_type}:
        raise CaseIntakePausedError("source event type is not an approved activity or closure")
    return event

def completed_event(db: sqlite3.Connection, case_id: str, completed_id: str, config: CaseIntakeConfig) -> NativeEvent | None:
    rows = db.execute("SELECT topic,payload_json,payload_sha256 FROM topic_events WHERE event_id=?",
                      (completed_id,)).fetchall()
    if not rows:
        return None
    if len(rows) != 1 or rows[0]["topic"] != config.completed_topic:
        raise CaseIntakePausedError("completed case identity collides with another topic record")
    row = rows[0]
    event = NativeEvent.model_validate_json(row["payload_json"])
    if (sha256(row["payload_json"].encode()).hexdigest() != row["payload_sha256"]
            or event.event_id != completed_id
            or event.event_type != config.completed_event_type or event.source != _SOURCE
            or event.attributes.get("case_id") != case_id
            or event.provenance.get("case_intake_sha256") != config.digest):
        raise CaseIntakePausedError("completed case tombstone has inconsistent source provenance")
    closure_id = event.attributes.get("closure_event_id")
    if (not closure_id or not event.parent_event_ids or event.parent_event_ids[-1] != closure_id
            or event.causation_id != closure_id or event.attributes.get("review_only") is not True):
        raise CaseIntakePausedError("completed case tombstone lacks closure evidence")
    source = db.execute("SELECT * FROM topic_events WHERE event_id=?", (closure_id,)).fetchall()
    if len(source) != 1 or source[0]["topic"] != config.source_topic:
        raise CaseIntakePausedError("completed case closure evidence is missing or ambiguous")
    closure = source_event(db, source[0], config)
    if (closure.event_type != config.closure_event_type
            or closure.attributes.get(config.case_id_attribute) != case_id
            or closure.event_time != event.event_time or closure.access_scope != event.access_scope
            or source[0]["payload_sha256"] != event.provenance.get("closure_payload_sha256")):
        raise CaseIntakePausedError("completed case closure source no longer matches its evidence")
    return event
