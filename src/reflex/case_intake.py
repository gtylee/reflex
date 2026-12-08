"""Bounded case assembly on the local durable REFLEX topic log.

A case is closed by an explicitly configured input event type, never by
silence, a classifier, or a time heuristic. Open case evidence and the source
cursor are committed in the same SQLite transaction as each derived event.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
from hashlib import sha256
import sqlite3
from typing import Any

from reflex.case_intake_config import CaseIntakeConfig, CaseIntakePausedError, _now, _source_text
from reflex.case_intake_evidence import _SOURCE, completed_event, source_event
from reflex.core.models.events import NativeEvent, stable_id
from reflex.event_listener import EventListener, _json, _valid_name


def _approval_digest(config_sha256: str, approver: str) -> str:
    return sha256(_json({"config_sha256": config_sha256, "approved_by": approver}).encode()).hexdigest()


class CaseIntake:
    """A restartable, single-host activity-to-case topic consumer.

    Closed case buffers are deleted immediately. The deterministic completed
    event ID in the durable topic log is the tombstone, including after a
    restart. Late source events produce separate review evidence and cannot
    silently reopen or change a completed case.
    """

    def __init__(self, listener: EventListener, intake_id: str):
        self.listener = listener
        self.intake_id = _valid_name(intake_id, "intake ID")
        self._schema(listener)
        with closing(listener.connect()) as db:
            self.config = self._configured(db)

    @staticmethod
    def _schema(listener: EventListener) -> None:
        with closing(listener.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS case_intake_configs(
                    intake_id TEXT PRIMARY KEY, config_json TEXT NOT NULL,
                    config_sha256 TEXT NOT NULL, approved_by TEXT NOT NULL,
                    approval_sha256 TEXT NOT NULL,
                    approved_at TEXT NOT NULL, source_offset INTEGER NOT NULL DEFAULT 0,
                    processed INTEGER NOT NULL DEFAULT 0, completed INTEGER NOT NULL DEFAULT 0,
                    late INTEGER NOT NULL DEFAULT 0, out_of_order INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT, paused_event_id TEXT);
                CREATE TABLE IF NOT EXISTS case_intake_open_cases(
                    intake_id TEXT NOT NULL, case_id TEXT NOT NULL,
                    access_scope_json TEXT NOT NULL, earliest_time TEXT NOT NULL,
                    latest_time TEXT NOT NULL, activity_count INTEGER NOT NULL,
                    PRIMARY KEY(intake_id,case_id));
                CREATE TABLE IF NOT EXISTS case_intake_members(
                    intake_id TEXT NOT NULL, case_id TEXT NOT NULL, event_id TEXT NOT NULL,
                    event_time TEXT NOT NULL, activity TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL, PRIMARY KEY(intake_id,event_id));
                CREATE INDEX IF NOT EXISTS case_intake_members_case
                    ON case_intake_members(intake_id,case_id,event_time,event_id);
            """)

    @classmethod
    def approve(cls, listener: EventListener, config: CaseIntakeConfig, *, approved_by: str):
        """Register one immutable, explicitly review-approved intake config."""
        if not isinstance(config, CaseIntakeConfig):
            raise TypeError("typed CaseIntakeConfig required")
        approver = _source_text(approved_by, "approver", 120)
        cls._schema(listener)
        with closing(listener.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                prior = db.execute(
                    "SELECT config_sha256, config_json, approved_by, approval_sha256 FROM case_intake_configs WHERE intake_id=?",
                    (config.intake_id,)).fetchone()
                approval = _approval_digest(config.digest, approver)
                if prior and (prior["config_sha256"] != config.digest
                              or prior["config_json"] != _json(config)
                              or prior["approved_by"] != approver
                              or prior["approval_sha256"] != approval):
                    raise ValueError("intake approval differs; register a new intake ID for a new reviewed config")
                db.execute("""INSERT OR IGNORE INTO case_intake_configs
                    (intake_id,config_json,config_sha256,approved_by,approval_sha256,approved_at)
                    VALUES(?,?,?,?,?,?)""", (config.intake_id, _json(config),
                    config.digest, approver, approval, _now()))
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        return cls(listener, config.intake_id)

    def _configured(self, db: sqlite3.Connection) -> CaseIntakeConfig:
        row = db.execute("SELECT config_json,config_sha256,approved_by,approval_sha256 FROM case_intake_configs WHERE intake_id=?",
                         (self.intake_id,)).fetchone()
        if row is None:
            raise ValueError("case intake must be explicitly approved before polling")
        config = CaseIntakeConfig.model_validate_json(row["config_json"])
        if (config.intake_id != self.intake_id or config.digest != row["config_sha256"]
                or _json(config) != row["config_json"] or not row["approved_by"].strip()
                or row["approval_sha256"] != _approval_digest(config.digest,row["approved_by"])):
            raise CaseIntakePausedError("durable case intake config integrity check failed")
        return config

    def _completed_id(self, case_id: str) -> str:
        return stable_id("reflex-case-completed", self.config.digest, case_id)

    def _process(self, db: sqlite3.Connection, row: sqlite3.Row) -> str:
        event = source_event(db, row, self.config)
        case_id = _source_text(event.attributes.get(self.config.case_id_attribute), "case ID")
        activity = None
        if event.event_type == self.config.activity_event_type:
            activity = _source_text(event.attributes.get(self.config.activity_attribute), "activity")
        scope = _json(event.access_scope)
        completed = completed_event(db, case_id, self._completed_id(case_id), self.config)
        if completed is not None:
            if scope != _json(completed.access_scope):
                raise CaseIntakePausedError("late source access scope differs from the closed case")
            if completed.event_id == event.event_id:
                raise CaseIntakePausedError("derived case identity collides with source event")
            late = NativeEvent(
                event_id=stable_id("reflex-case-late", self.config.digest, event.event_id),
                event_type=self.config.late_event_type, event_time=event.event_time,
                entity_ids=(case_id,), source=_SOURCE, access_scope=event.access_scope,
                parent_event_ids=(completed.event_id, event.event_id), causation_id=event.event_id,
                attributes={"case_id": case_id, "late_event_id": event.event_id,
                            "completed_case_event_id": completed.event_id, "activity": activity,
                            "reason": "arrived after explicit case closure", "review_only": True},
                provenance={"case_intake_sha256": self.config.digest,
                            "source_topic": self.config.source_topic,
                            "source_payload_sha256": row["payload_sha256"]},
            )
            self.listener._publish_in_transaction(db, self.config.late_topic, late)
            return "late"

        current = db.execute("""SELECT * FROM case_intake_open_cases
            WHERE intake_id=? AND case_id=?""", (self.intake_id, case_id)).fetchone()
        if current is not None and current["access_scope_json"] != scope:
            raise CaseIntakePausedError("source events for one case must have identical access scopes")
        event_time = event.event_time
        stamp = event_time.isoformat()
        if activity is None:
            if current is None:
                raise CaseIntakePausedError("explicit closure has no buffered activities; review missing evidence")
            first = datetime.fromisoformat(current["earliest_time"])
            last = datetime.fromisoformat(current["latest_time"])
            duration = (event_time - first).total_seconds()
            if event_time < last:
                raise CaseIntakePausedError("explicit closure predates a buffered activity")
            if duration > self.config.max_case_duration_seconds:
                raise CaseIntakePausedError("case duration exceeds approved bound")
            members = db.execute("""SELECT event_id,event_time,activity,payload_sha256
                FROM case_intake_members WHERE intake_id=? AND case_id=? ORDER BY event_time,event_id""",
                (self.intake_id, case_id)).fetchall()
            if len(members) != current["activity_count"]:
                raise CaseIntakePausedError("open case state and source evidence count differ")
            evidence = [dict(member) for member in members]
            # The pending buffer references authentic raw topic facts. Detect
            # deleted/changed evidence before publishing a completed case.
            for member in evidence:
                originals = db.execute("SELECT * FROM topic_events WHERE event_id=?",
                                       (member["event_id"],)).fetchall()
                if len(originals) != 1 or originals[0]["topic"] != self.config.source_topic:
                    raise CaseIntakePausedError("buffered activity source identity is missing or ambiguous")
                original = source_event(db, originals[0], self.config)
                if (originals[0]["payload_sha256"] != member["payload_sha256"]
                        or original.event_time.isoformat() != member["event_time"]
                        or original.event_type != self.config.activity_event_type
                        or original.attributes.get(self.config.activity_attribute) != member["activity"]
                        or original.attributes.get(self.config.case_id_attribute) != case_id
                        or _json(original.access_scope) != scope):
                    raise CaseIntakePausedError("buffered activity no longer matches its source evidence")
            closed = NativeEvent(
                event_id=self._completed_id(case_id), event_type=self.config.completed_event_type,
                event_time=event_time, source=_SOURCE, entity_ids=(case_id,),
                access_scope=event.access_scope,
                parent_event_ids=tuple(member["event_id"] for member in evidence) + (event.event_id,),
                causation_id=event.event_id,
                attributes={"case_id": case_id, "event_count": len(evidence),
                            "activities": [member["activity"] for member in evidence],
                            "started_at": first.isoformat(), "closed_at": stamp,
                            "duration_seconds": duration, "closure_event_id": event.event_id,
                            "review_only": True},
                provenance={"case_intake_sha256": self.config.digest,
                            "source_topic": self.config.source_topic,
                            "source_identity": self.config.source_identity,
                            "activity_evidence": evidence,
                            "closure_payload_sha256": row["payload_sha256"]},
            )
            self.listener._publish_in_transaction(db, self.config.completed_topic, closed)
            db.execute("DELETE FROM case_intake_members WHERE intake_id=? AND case_id=?",
                       (self.intake_id, case_id))
            db.execute("DELETE FROM case_intake_open_cases WHERE intake_id=? AND case_id=?",
                       (self.intake_id, case_id))
            return "completed"

        if current is None:
            count = db.execute("SELECT COUNT(*) FROM case_intake_open_cases WHERE intake_id=?",
                               (self.intake_id,)).fetchone()[0]
            if count >= self.config.max_open_cases:
                raise CaseIntakePausedError("open case capacity reached; review source closure or approve a new intake")
            db.execute("INSERT INTO case_intake_open_cases VALUES(?,?,?,?,?,?)",
                       (self.intake_id, case_id, scope, stamp, stamp, 1))
            kind = "activity"
        else:
            if current["activity_count"] >= self.config.max_events_per_case:
                raise CaseIntakePausedError("case activity count exceeds the approved bound")
            first = datetime.fromisoformat(current["earliest_time"])
            last = datetime.fromisoformat(current["latest_time"])
            earliest, latest = min(first, event_time), max(last, event_time)
            if (latest - earliest).total_seconds() > self.config.max_case_duration_seconds:
                raise CaseIntakePausedError("case duration exceeds approved bound")
            kind = "out_of_order" if event_time < last else "activity"
            db.execute("""UPDATE case_intake_open_cases SET earliest_time=?,latest_time=?,
                activity_count=activity_count+1 WHERE intake_id=? AND case_id=?""",
                (earliest.isoformat(), latest.isoformat(), self.intake_id, case_id))
        db.execute("INSERT INTO case_intake_members VALUES(?,?,?,?,?,?)",
                   (self.intake_id, case_id, event.event_id, stamp, activity, row["payload_sha256"]))
        return kind

    def poll(self, *, limit: int = 100) -> dict[str, Any]:
        """Consume at most limit stable topic records, pausing before contract errors.

        One short write transaction per record includes case state, derived
        topic append and source offset. A crash rolls back the entire record;
        a restart resumes from the last committed sequence.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10_000:
            raise ValueError("poll limit must be between 1 and 10000")
        counts = {"activity": 0, "out_of_order": 0, "completed": 0, "late": 0}
        error = None
        for _ in range(limit):
            with closing(self.listener.connect()) as db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    if self._configured(db) != self.config:
                        raise CaseIntakePausedError("persisted approval changed; create a new intake")
                    state = db.execute("SELECT source_offset FROM case_intake_configs WHERE intake_id=?",
                                       (self.intake_id,)).fetchone()
                    offset = state["source_offset"]
                    row = db.execute("""SELECT * FROM topic_events WHERE topic=? AND sequence>?
                        ORDER BY sequence LIMIT 1""", (self.config.source_topic, offset)).fetchone()
                    if row is None:
                        db.execute("COMMIT")
                        break
                    # The savepoint lets us durably record an expected pause
                    # without retaining any of that record's attempted writes.
                    db.execute("SAVEPOINT case_record")
                    try:
                        kind = self._process(db, row)
                    except (CaseIntakePausedError, ValueError) as exc:
                        db.execute("ROLLBACK TO case_record")
                        db.execute("RELEASE case_record")
                        error = {"event_id": row["event_id"], "sequence": row["sequence"],
                                 "reason": str(exc)[:1000]}
                        db.execute("""UPDATE case_intake_configs SET last_error=?,paused_event_id=?
                            WHERE intake_id=?""", (error["reason"], error["event_id"], self.intake_id))
                        db.execute("COMMIT")
                        break
                    db.execute("RELEASE case_record")
                    db.execute("""UPDATE case_intake_configs SET source_offset=?,processed=processed+1,
                        completed=completed+?,late=late+?,out_of_order=out_of_order+?,
                        last_error=NULL,paused_event_id=NULL WHERE intake_id=?""",
                        (row["sequence"], int(kind == "completed"), int(kind == "late"),
                         int(kind == "out_of_order"), self.intake_id))
                    db.execute("COMMIT")
                    counts[kind] += 1
                except BaseException:
                    if db.in_transaction:
                        db.execute("ROLLBACK")
                    raise
        return {"intake_id": self.intake_id, "processed": sum(counts.values()),
                "counts": counts, "paused": error, "status": self.status()}

    def status(self) -> dict[str, Any]:
        with closing(self.listener.connect()) as db:
            db.execute("BEGIN")  # one consistent read snapshot
            self._configured(db)
            row = db.execute("""SELECT intake_id,config_sha256,approved_by,approval_sha256,approved_at,
                source_offset,processed,completed,late,out_of_order,last_error,paused_event_id
                FROM case_intake_configs WHERE intake_id=?""", (self.intake_id,)).fetchone()
            open_cases = db.execute("""SELECT COUNT(*),COALESCE(SUM(activity_count),0)
                FROM case_intake_open_cases WHERE intake_id=?""", (self.intake_id,)).fetchone()
            members = db.execute("SELECT COUNT(*) FROM case_intake_members WHERE intake_id=?",
                                 (self.intake_id,)).fetchone()[0]
            if int(open_cases[1]) != int(members):
                raise CaseIntakePausedError("open case member counts differ from durable state")
            return {**dict(row), "open_cases": int(open_cases[0]),
                    "buffered_activities": int(members), "source_topic": self.config.source_topic,
                    "completed_topic": self.config.completed_topic, "late_topic": self.config.late_topic,
                    "max_open_cases": self.config.max_open_cases,
                    "max_events_per_case": self.config.max_events_per_case,
                    "max_case_duration_seconds": self.config.max_case_duration_seconds,
                    "review_only": True, "external_actions": False, "runtime_model_calls": 0}
