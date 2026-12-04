"""Bounded, local, append-only JSONL event intake with durable checkpoints.

The source reader does not know a business domain. It validates normalized
REFLEX ``NativeEvent`` records and returns complete newline-terminated rows.
The runner is given an already-approved deterministic Reaction processor.
Each row is handled at least once at the file boundary; stable event IDs,
Reaction run IDs, and the SQLite decisions table make the visible outcome
idempotent across retries and process restarts.

This is a single-host pull adapter, not a broker or distributed consumer. Use
one poller per source. The SQLite cursor is advanced only after the Reaction
ledger/state and a decision record have been durably written. A crash between
those stores leaves the cursor behind; replay recovers the saved Reaction run
and completes the checkpoint without a second finding.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Any, Callable

from reflex.core.models.events import NativeEvent


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      default=lambda item: item.isoformat() if isinstance(item, datetime) else str(item))


def _shape(value: Any) -> Any:
    """Return a value-free field/type shape for fail-closed schema checks."""
    if value is None:
        return "unknown"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return {str(key): _shape(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        kinds = sorted({_canonical(_shape(item)) for item in value})
        return {"array": [json.loads(item) for item in kinds]}
    raise ValueError(f"unsupported JSON type in source event: {type(value).__name__}")


def event_schema(event: NativeEvent) -> dict[str, Any]:
    """A structural schema description that contains no observed values."""
    data = event.model_dump(mode="json", exclude={"event_id", "event_time", "provenance", "correlation_id",
                                                    "causation_id", "idempotency_key"})
    return {"event_type": event.event_type,
            "entity_ids": "array:string",
            "attributes": _shape(event.attributes),
            "payload": _shape(event.payload),
            "relationships": "array:string",
            "access_scope": "array:string",
            "schema_ref": "string|null" if event.schema_ref is None else "string"}


def schema_digest(schema: dict[str, Any]) -> str:
    return sha256(_canonical(schema).encode("utf-8")).hexdigest()


def _schema_compatible(expected: Any, observed: Any) -> bool:
    """Allow null observations and integer/float variation, but not field drift."""
    if observed == "unknown":
        return True
    if expected == "unknown":
        return True
    if isinstance(expected, dict) and isinstance(observed, dict) and "array" in expected and "array" in observed:
        return all(any(_schema_compatible(old, new) for old in expected["array"]) for new in observed["array"])
    if isinstance(expected, dict) and isinstance(observed, dict):
        return set(expected) == set(observed) and all(_schema_compatible(expected[k], observed[k]) for k in expected)
    if expected == observed:
        return True
    return False


@dataclass(frozen=True)
class FileRecord:
    """One complete normalized event and its exact source-file position."""

    event: NativeEvent | None
    line_number: int
    start_offset: int
    next_offset: int
    raw_sha256: str


@dataclass(frozen=True)
class FileBatch:
    records: tuple[FileRecord, ...]
    file_size: int
    incomplete_tail_bytes: int


class AppendOnlyJsonlSource:
    """Read a bounded JSONL source from a durable byte cursor.

    A committed prefix is hashed and rechecked on every poll. Truncation or
    edits to committed bytes fail closed. The final non-newline-terminated
    record remains pending until a later poll sees its newline.
    """

    def __init__(self, source_id: str, path: str | Path, *, max_bytes: int = 1_000_000_000,
                 max_record_bytes: int = 1_000_000):
        if not source_id or len(source_id) > 120 or not source_id.replace("-", "").replace("_", "").isalnum():
            raise ValueError("source ID must use letters, numbers, underscore, or hyphen")
        self.source_id = source_id
        self.path = Path(path).expanduser().resolve(strict=True)
        if not self.path.is_file():
            raise ValueError("JSONL source must be a regular local file")
        self.max_bytes = max_bytes
        self.max_record_bytes = max_record_bytes

    def read(self, *, byte_offset: int, line_number: int, prefix_sha256: str,
             limit: int = 100) -> FileBatch:
        if not 1 <= limit <= 10_000:
            raise ValueError("poll limit must be between 1 and 10000 events")
        size = self.path.stat().st_size
        if size > self.max_bytes:
            raise ValueError(f"source exceeds bounded size of {self.max_bytes} bytes")
        if size < byte_offset:
            raise ValueError("append-only source was truncated below the committed cursor")
        with self.path.open("rb") as stream:
            committed_prefix = stream.read(byte_offset)
            if sha256(committed_prefix).hexdigest() != prefix_sha256:
                raise ValueError("committed source prefix changed; refusing to move the cursor")
            stream.seek(byte_offset)
            unread = stream.read()
        records: list[FileRecord] = []
        cursor = 0
        current_line = line_number
        incomplete = 0
        while cursor < len(unread) and len(records) < limit:
            boundary = unread.find(b"\n", cursor)
            if boundary < 0:
                incomplete = len(unread) - cursor
                break
            raw = unread[cursor:boundary]
            next_cursor = boundary + 1
            current_line += 1
            if len(raw) > self.max_record_bytes:
                raise ValueError(f"source record at line {current_line} exceeds bounded record size")
            if not raw.strip():
                # Empty complete lines are part of the committed prefix too;
                # represent them as no event with a lightweight record skip.
                records.append(FileRecord(event=None, line_number=current_line,
                    start_offset=byte_offset + cursor, next_offset=byte_offset + next_cursor,
                    raw_sha256=sha256(raw).hexdigest()))
            else:
                try:
                    value = json.loads(raw)
                    if not isinstance(value, dict):
                        raise ValueError("JSONL row must be an object")
                    event = NativeEvent.model_validate(value)
                except Exception as error:
                    raise ValueError(f"invalid normalized event at line {current_line}: {error}") from error
                records.append(FileRecord(event=event, line_number=current_line,
                    start_offset=byte_offset + cursor, next_offset=byte_offset + next_cursor,
                    raw_sha256=sha256(raw).hexdigest()))
            cursor = next_cursor
        return FileBatch(tuple(records), size, incomplete)


class StreamCheckpointStore:
    """SQLite source identity, review state, decisions, and durable cursor."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS streams (
                    agent_id TEXT NOT NULL, source_id TEXT NOT NULL, source_path TEXT NOT NULL,
                    config_path TEXT NOT NULL, sample_path TEXT NOT NULL, profile TEXT NOT NULL,
                    agent_version TEXT NOT NULL, config_sha256 TEXT NOT NULL,
                    event_ledger_path TEXT NOT NULL, runtime_state_path TEXT NOT NULL,
                    accepted_schema_json TEXT, accepted_schema_sha256 TEXT,
                    pending_schema_json TEXT, pending_schema_sha256 TEXT, pending_review TEXT,
                    status TEXT NOT NULL, byte_offset INTEGER NOT NULL DEFAULT 0,
                    line_number INTEGER NOT NULL DEFAULT 0, prefix_sha256 TEXT NOT NULL,
                    processed_count INTEGER NOT NULL DEFAULT 0, duplicate_count INTEGER NOT NULL DEFAULT 0,
                    late_count INTEGER NOT NULL DEFAULT 0, max_event_time TEXT,
                    last_poll_at TEXT, last_error TEXT, updated_at TEXT NOT NULL,
                    PRIMARY KEY(agent_id, source_id)
                );
                CREATE TABLE IF NOT EXISTS stream_seen (
                    agent_id TEXT NOT NULL, source_id TEXT NOT NULL, agent_version TEXT NOT NULL,
                    event_id TEXT NOT NULL, payload_sha256 TEXT NOT NULL, decision_json TEXT NOT NULL,
                    first_line INTEGER NOT NULL, PRIMARY KEY(agent_id,source_id,agent_version,event_id)
                );
                CREATE TABLE IF NOT EXISTS stream_rows (
                    agent_id TEXT NOT NULL, source_id TEXT NOT NULL, line_number INTEGER NOT NULL,
                    raw_sha256 TEXT NOT NULL, event_id TEXT, outcome TEXT NOT NULL,
                    PRIMARY KEY(agent_id,source_id,line_number)
                );
            """)

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=20, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=20000")
        return db

    def register(self, *, agent_id: str, source_id: str, source_path: str, config_path: str,
                 sample_path: str, profile: str, agent_version: str, config_sha256: str,
                 event_ledger_path: str, runtime_state_path: str,
                 proposed_schema: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        digest = schema_digest(proposed_schema)
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                prior = db.execute("SELECT * FROM streams WHERE agent_id=? AND source_id=?",
                                   (agent_id, source_id)).fetchone()
                identity = (source_path, config_path, agent_version, config_sha256)
                if prior:
                    saved = (prior["source_path"], prior["config_path"], prior["agent_version"], prior["config_sha256"])
                    if saved != identity:
                        raise ValueError("source is already registered with a different file or approved agent version")
                    db.execute("COMMIT")
                    return dict(prior)
                db.execute("""INSERT INTO streams(agent_id,source_id,source_path,config_path,sample_path,
                    profile,agent_version,config_sha256,event_ledger_path,runtime_state_path,
                    pending_schema_json,pending_schema_sha256,pending_review,status,prefix_sha256,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (agent_id, source_id, source_path, config_path, sample_path, profile, agent_version,
                     config_sha256, event_ledger_path, runtime_state_path,
                     _canonical(proposed_schema), digest, "initial source schema approval required",
                     "pending_schema_review", sha256(b"").hexdigest(), now))
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        return self.get(agent_id, source_id)

    def get(self, agent_id: str, source_id: str) -> dict[str, Any]:
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM streams WHERE agent_id=? AND source_id=?", (agent_id, source_id)).fetchone()
        if row is None:
            raise ValueError("stream source is not registered")
        result = dict(row)
        for key in ("accepted_schema_json", "pending_schema_json"):
            result[key.removesuffix("_json")] = json.loads(result.pop(key)) if result[key] else None
        return result

    def list_agent(self, agent_id: str) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT source_id FROM streams WHERE agent_id=? ORDER BY source_id", (agent_id,)).fetchall()
        return [self.get(agent_id, row["source_id"]) for row in rows]

    def approve_schema(self, agent_id: str, source_id: str, digest: str, reason: str) -> dict[str, Any]:
        if len(reason.strip()) < 8:
            raise ValueError("schema approval needs a reviewer reason of at least 8 characters")
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute("SELECT * FROM streams WHERE agent_id=? AND source_id=?", (agent_id, source_id)).fetchone()
                if row is None or row["status"] != "pending_schema_review":
                    raise ValueError("no pending schema review exists for this source")
                if row["pending_schema_sha256"] != digest:
                    raise ValueError("schema digest does not match the staged review")
                db.execute("""UPDATE streams SET accepted_schema_json=pending_schema_json,
                    accepted_schema_sha256=pending_schema_sha256,pending_schema_json=NULL,
                    pending_schema_sha256=NULL,pending_review=NULL,status='ready',last_error=NULL,updated_at=?
                    WHERE agent_id=? AND source_id=?""", (datetime.now(timezone.utc).isoformat(), agent_id, source_id))
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction: db.execute("ROLLBACK")
                raise
        return self.get(agent_id, source_id)

    def hold_for_review(self, agent_id: str, source_id: str, reason: str) -> dict[str, Any]:
        if len(reason.strip()) < 8:
            raise ValueError("review reason must contain at least 8 characters")
        with closing(self.connect()) as db:
            db.execute("UPDATE streams SET status='pending_semantic_review',pending_review=?,updated_at=? WHERE agent_id=? AND source_id=?",
                       (reason.strip(), datetime.now(timezone.utc).isoformat(), agent_id, source_id))
        return self.get(agent_id, source_id)

    def clear_hold_after_review(self, agent_id: str, source_id: str, reason: str) -> dict[str, Any]:
        if len(reason.strip()) < 8:
            raise ValueError("review reason must contain at least 8 characters")
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute("SELECT status FROM streams WHERE agent_id=? AND source_id=?", (agent_id, source_id)).fetchone()
                if row is None or row["status"] != "pending_semantic_review":
                    raise ValueError("no semantic review is pending")
                db.execute("UPDATE streams SET status='ready',pending_review=NULL,last_error=NULL,updated_at=? WHERE agent_id=? AND source_id=?",
                           (datetime.now(timezone.utc).isoformat(), agent_id, source_id))
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction: db.execute("ROLLBACK")
                raise
        return self.get(agent_id, source_id)

    def stage_schema_change(self, agent_id: str, source_id: str, schema: dict[str, Any], line: int) -> None:
        digest = schema_digest(schema)
        with closing(self.connect()) as db:
            db.execute("UPDATE streams SET status='pending_schema_review',pending_schema_json=?,pending_schema_sha256=?,pending_review=?,updated_at=? WHERE agent_id=? AND source_id=?",
                       (_canonical(schema), digest, f"source structure changed at line {line}; cursor remains before this row",
                        datetime.now(timezone.utc).isoformat(), agent_id, source_id))

    def set_error(self, agent_id: str, source_id: str, error: str) -> None:
        with closing(self.connect()) as db:
            db.execute("UPDATE streams SET last_error=?,last_poll_at=?,updated_at=? WHERE agent_id=? AND source_id=?",
                       (error[:500], datetime.now(timezone.utc).isoformat(), datetime.now(timezone.utc).isoformat(), agent_id, source_id))

    def commit_record(self, *, state: dict[str, Any], record: FileRecord, event_time: str | None,
                      decision: dict[str, Any] | None, payload_sha256: str | None,
                      prefix_sha256: str, outcome: str, max_event_time: str | None,
                      late: bool) -> tuple[bool, str]:
        """Atomically persist decision/cursor after event and Reaction are durable."""
        agent_id, source_id, version = state["agent_id"], state["source_id"], state["agent_version"]
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                current = db.execute("SELECT byte_offset,line_number,status FROM streams WHERE agent_id=? AND source_id=?",
                                     (agent_id, source_id)).fetchone()
                existing_line = db.execute("SELECT raw_sha256 FROM stream_rows WHERE agent_id=? AND source_id=? AND line_number=?",
                                           (agent_id, source_id, record.line_number)).fetchone()
                if existing_line:
                    if existing_line["raw_sha256"] != record.raw_sha256:
                        raise ValueError("a previously consumed source line changed")
                    db.execute("COMMIT")
                    return False, "already_committed"
                if current["status"] != "ready" or current["byte_offset"] != record.start_offset or current["line_number"] + 1 != record.line_number:
                    raise ValueError("stream cursor changed concurrently; retry from the saved checkpoint")
                duplicate = False
                if record.event is not None:
                    prior = db.execute("SELECT payload_sha256 FROM stream_seen WHERE agent_id=? AND source_id=? AND agent_version=? AND event_id=?",
                                       (agent_id, source_id, version, record.event.event_id)).fetchone()
                    if prior:
                        if prior["payload_sha256"] != payload_sha256:
                            raise ValueError("source event ID was reused with different contents")
                        duplicate = True
                    else:
                        if decision is None or payload_sha256 is None:
                            raise ValueError("a new source event needs a durable deterministic decision")
                        db.execute("INSERT INTO stream_seen VALUES(?,?,?,?,?,?,?)",
                            (agent_id, source_id, version, record.event.event_id, payload_sha256,
                             _canonical(decision), record.line_number))
                db.execute("INSERT INTO stream_rows VALUES(?,?,?,?,?,?)", (
                    agent_id, source_id, record.line_number, record.raw_sha256,
                    record.event.event_id if record.event is not None else None,
                    "duplicate" if duplicate else outcome))
                db.execute("""UPDATE streams SET byte_offset=?,line_number=?,prefix_sha256=?,
                    processed_count=processed_count+?,duplicate_count=duplicate_count+?,
                    late_count=late_count+?,max_event_time=?,last_poll_at=?,last_error=NULL,updated_at=?
                    WHERE agent_id=? AND source_id=?""",
                    (record.next_offset, record.line_number, prefix_sha256,
                     int(record.event is not None and not duplicate), int(duplicate), int(late and not duplicate),
                     max_event_time, datetime.now(timezone.utc).isoformat(), datetime.now(timezone.utc).isoformat(),
                     agent_id, source_id))
                db.execute("COMMIT")
                return True, "duplicate" if duplicate else outcome
            except BaseException:
                if db.in_transaction: db.execute("ROLLBACK")
                raise


class IncrementalEventPull:
    """Poll a JSONL source through a supplied approved deterministic scorer."""

    def __init__(self, source: AppendOnlyJsonlSource, store: StreamCheckpointStore, agent_id: str,
                 process: Callable[[NativeEvent], tuple[dict[str, Any], bool]], *,
                 runtime_llm_calls: int = 0):
        if runtime_llm_calls != 0:
            raise ValueError("stream runtime must be deterministic and make zero model calls")
        self.source, self.store, self.agent_id, self.process = source, store, agent_id, process

    def poll(self, *, limit: int = 100) -> dict[str, Any]:
        state = self.store.get(self.agent_id, self.source.source_id)
        if state["status"] != "ready":
            return {"status": state["status"], "processed": 0, "duplicates": 0,
                    "cursor_line": state["line_number"], "pending_review": state["pending_review"],
                    "last_error": state["last_error"], "runtime_llm_calls": 0}
        try:
            batch = self.source.read(byte_offset=state["byte_offset"], line_number=state["line_number"],
                                     prefix_sha256=state["prefix_sha256"], limit=limit)
        except Exception as error:
            self.store.set_error(self.agent_id, self.source.source_id, str(error))
            fresh = self.store.get(self.agent_id, self.source.source_id)
            return {"status": fresh["status"], "processed": 0, "duplicates": 0,
                    "cursor_line": fresh["line_number"], "pending_review": fresh["pending_review"],
                    "last_error": fresh["last_error"], "runtime_llm_calls": 0,
                    "external_actions": False}
        processed = duplicates = late_count = 0
        last_offset, last_line = state["byte_offset"], state["line_number"]
        with self.source.path.open("rb") as source_file:
            for record in batch.records:
                if record.event is not None:
                    observed_schema = event_schema(record.event)
                    expected_schema = state["accepted_schema"]
                    if not _schema_compatible(expected_schema, observed_schema):
                        self.store.stage_schema_change(self.agent_id, self.source.source_id,
                            observed_schema, record.line_number)
                        break
                    payload = record.event.model_dump(mode="json")
                    payload_hash = sha256(_canonical(payload).encode()).hexdigest()
                    prior_time = state.get("max_event_time")
                    late = bool(prior_time and record.event.event_time.isoformat() < prior_time)
                    try:
                        decision, runtime_reused = self.process(record.event)
                    except Exception as error:
                        self.store.set_error(self.agent_id, self.source.source_id,
                                             f"Reaction failed at line {record.line_number}: {error}")
                        break
                    next_max = max(prior_time or "", record.event.event_time.isoformat()) or None
                    outcome = "recovered_saved_reaction_run" if runtime_reused else "processed"
                else:
                    decision, payload_hash, late, next_max, outcome = None, None, False, state.get("max_event_time"), "blank_line"
                with self.source.path.open("rb") as prefix_file:
                    prefix_hash = sha256(prefix_file.read(record.next_offset)).hexdigest()
                try:
                    committed, category = self.store.commit_record(state=state, record=record,
                        event_time=record.event.event_time.isoformat() if record.event else None,
                        decision=decision, payload_sha256=payload_hash, prefix_sha256=prefix_hash,
                        outcome=outcome, max_event_time=next_max, late=late)
                except Exception as error:
                    self.store.set_error(self.agent_id, self.source.source_id, str(error))
                    break
                if committed:
                    if category == "duplicate": duplicates += 1
                    elif record.event is not None: processed += 1
                    if late and category != "duplicate": late_count += 1
                    last_offset, last_line = record.next_offset, record.line_number
                    state.update(byte_offset=last_offset, line_number=last_line,
                        prefix_sha256=prefix_hash, max_event_time=next_max)
        fresh = self.store.get(self.agent_id, self.source.source_id)
        return {"status": fresh["status"], "processed": processed, "duplicates": duplicates,
                "late_arrivals": late_count, "cursor_line": fresh["line_number"],
                "cursor_byte": fresh["byte_offset"], "incomplete_tail_bytes": batch.incomplete_tail_bytes,
                "pending_review": fresh["pending_review"], "last_error": fresh["last_error"],
                "runtime_llm_calls": 0, "external_actions": False}


__all__ = ["AppendOnlyJsonlSource", "FileBatch", "FileRecord", "IncrementalEventPull",
           "StreamCheckpointStore", "event_schema", "schema_digest"]
