"""Generic durable JSONL intake. Dataset interpretation belongs to a Lens."""
from __future__ import annotations

import hashlib
import inspect
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from reflex.contracts import ReactionDefinition, SchemaRegistry
from reflex.core.models.events import NativeEvent, stable_id
from reflex.core.models.lenses import LensVersion, Observation
from reflex.core.models.policy import PolicyAction, PolicyDecision


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class SchemaChange(ValueError):
    """A source structure no longer matches the approved mapping."""


class InvalidEvent(ValueError):
    """An individual malformed record; safe to quarantine."""


class Lens(Protocol):
    name: str
    def event(self, row: dict) -> NativeEvent: ...
    def observe(self, event: NativeEvent, model: dict, state: dict) -> Observation: ...


@dataclass(frozen=True)
class Limits:
    records: int = 100_000
    state_bytes: int = 256_000
    line_bytes: int = 64_000
    output_bytes: int = 64_000
    feedback: int = 10_000
    feedback_text_bytes: int = 4096
    batch: int = 1_000

    def __post_init__(self):
        if any(type(value) is not int or value <= 0 for value in vars(self).values()):
            raise ValueError("limits must be positive integers")


def verified_reflex_bundle() -> dict:
    """Check every pinned canonical file; bind the wrapper root too."""
    vendored_root = Path(__file__).resolve().parent.parent / "reflex"
    sources = {str(p.relative_to(vendored_root)): digest(p.read_bytes())
               for p in sorted(vendored_root.rglob("*.py"))}
    manifest = json.loads((vendored_root / "_vendor_manifest.json").read_bytes())
    if {k:v for k,v in sources.items() if k != "__init__.py"} != manifest["files"]:
        raise ValueError("vendored canonical source diverges from pinned manifest")
    return {"reflex_source_bundle": digest(canonical(sources)),
            "vendor_manifest": digest((vendored_root / "_vendor_manifest.json").read_bytes())}


def implementation(lens: Lens) -> dict:
    # Bind the reviewed runtime and Lens module, not merely a friendly version label.
    return {"runtime": digest(Path(__file__).read_bytes()),
            **verified_reflex_bundle(),
            "lens_module": digest(Path(inspect.getfile(type(lens))).read_bytes())}


def artifact(path: Path, approval: Path, lens: Lens) -> tuple[str, dict]:
    raw = path.read_bytes()
    identity = digest(raw)
    if approval.read_text().strip() != identity:
        raise ValueError("artifact digest is not approved")
    spec = json.loads(raw)
    if spec["lens"] != lens.name or spec["version"] != 1:
        raise ValueError("unrecognized lens/version")
    if spec.get("implementation") != implementation(lens):
        raise ValueError("implementation digest mismatch")
    if not isinstance(spec["model"], dict):
        raise ValueError("invalid model")
    # Also verifies finiteness and JSON serializability.
    canonical(spec)
    if "definition" in spec:
        definition = LensVersion.model_validate(spec["definition"])
        if definition.lens_id != lens.name or not definition.version:
            raise ValueError("canonical LensVersion does not match artifact")
        lens_version = definition.version
    else:
        from reflex.core import PACKAGE_FORMAT
        package = spec["model"]
        if package.get("format") != PACKAGE_FORMAT or package.get("lens_id") != lens.name:
            raise ValueError("canonical fitted package does not match artifact")
        lens_version = package["lens_version"]
        if spec["threshold"] != package["threshold"] or spec.get("comparator") != package["comparator"]:
            raise ValueError("canonical package threshold/comparator mismatch")
    reaction = ReactionDefinition.model_validate(spec["reaction"])
    if reaction.permissions or len(reaction.nodes) != 1 or reaction.nodes[0].function.kind != "lens":
        raise ValueError("standalone adapter allows one local Lens node and no external permissions")
    if reaction.nodes[0].function.function_id != lens.name or reaction.nodes[0].function.version != lens_version:
        raise ValueError("Reaction node does not reference approved LensVersion")
    if spec.get("comparator", ">=") not in {">", ">="}:
        raise ValueError("unsupported comparator")
    if type(spec["threshold"]) not in (int, float):
        raise ValueError("numeric threshold required")
    return identity, spec


def evaluate(lens: Lens, event: NativeEvent, spec: dict, state: dict, limits: Limits):
    observation = lens.observe(event, spec["model"], state)
    if not isinstance(observation, Observation):
        raise TypeError("canonical Observation required")
    if (observation.lens_id, observation.lens_version) != (lens.name, spec["definition"]["version"] if "definition" in spec else spec["model"]["lens_version"]):
        raise ValueError("Observation Lens version mismatch")
    if event.event_id not in observation.supporting_event_ids or observation.window_end > event.event_time:
        raise ValueError("observation evidence/cutoff mismatch")
    SchemaRegistry().validate("reflex.observation@1.0", observation.as_event().payload)
    if not isinstance(observation.value, dict):
        raise TypeError("observation value must hold score and details")
    score = observation.value["score"]
    details = observation.value.get("details", observation.value)
    if not isinstance(details, dict):
        raise TypeError("details must be object")
    state_raw = canonical(observation.state_snapshot)
    if len(state_raw) > limits.state_bytes:
        raise OverflowError("state limit exceeded")
    if score is not None and type(score) not in (int, float):
        raise TypeError("score must be numeric or None")
    comparator = spec.get("comparator", ">=")
    crossed = score is not None and (score > spec["threshold"] if comparator == ">" else score >= spec["threshold"])
    if "is_anomaly" in observation.value and bool(observation.value["is_anomaly"]) != crossed:
        raise ValueError("canonical score policy and approved comparator disagree")
    outcome = "abstain" if score is None else "review" if crossed else "normal"
    reaction = ReactionDefinition.model_validate(spec["reaction"])
    decision = PolicyDecision(
        decision_id=stable_id(observation.observation_id, reaction.reaction_id, reaction.version),
        observation_id=observation.observation_id,
        action={"review": PolicyAction.INVESTIGATE, "normal": PolicyAction.RECORD,
                "abstain": PolicyAction.DEFER}[outcome],
        reason=f"threshold {comparator}" if score is not None else "abstained",
        policy_id=reaction.reaction_id, policy_version=reaction.version,
        created_at=event.event_time)
    receipt = canonical({"score": score, "details": details, "outcome": outcome,
                         "observation": observation.model_dump(mode="json"),
                         "decision": decision.model_dump(mode="json")})
    if len(receipt) > limits.output_bytes:
        raise OverflowError("receipt limit exceeded")
    return outcome, receipt.decode(), state_raw.decode()


class Monitor:
    """One append-only file, one frozen lens, one transaction per complete record.

    A new source/version requires a new DB and explicit migration/review.
    Exact dedup is retained until capacity is reached; never silently evicted.
    """
    def __init__(self, db: Path, source: Path, spec_path: Path, approval: Path,
                 lens: Lens, limits: Limits = Limits()):
        self.identity, self.spec = artifact(spec_path, approval, lens)
        self.spec_path, self.approval = spec_path, approval
        self.source, self.lens, self.limits = source.resolve(), lens, limits
        self.db = sqlite3.connect(db, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS cursor(id INTEGER PRIMARY KEY CHECK(id=1),
            source TEXT NOT NULL, file_id TEXT NOT NULL, artifact TEXT NOT NULL,
            limits TEXT NOT NULL, offset INTEGER NOT NULL, last_ts INTEGER,
            prev_start INTEGER NOT NULL, prev_digest TEXT,
            state TEXT NOT NULL, paused TEXT);
        CREATE TABLE IF NOT EXISTS receipts(offset INTEGER PRIMARY KEY,
            next_offset INTEGER NOT NULL, artifact TEXT NOT NULL, event_id TEXT,
            event_ts INTEGER, kind TEXT NOT NULL, payload TEXT NOT NULL, raw_digest TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS identities(event_id TEXT PRIMARY KEY, digest TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS feedback(id INTEGER PRIMARY KEY, receipt_offset INTEGER NOT NULL,
            artifact TEXT NOT NULL, revision INTEGER NOT NULL, disposition TEXT NOT NULL,
            receipt_digest TEXT NOT NULL, reason TEXT NOT NULL, reviewer_context TEXT NOT NULL,
            recorded_utc TEXT NOT NULL,
            UNIQUE(receipt_offset, revision));
        """)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO cursor VALUES(1,?,?,?,?,0,NULL,0,NULL,'{}',NULL)",
                            (str(self.source), self.file_id(self.source.stat()), self.identity,
                             canonical(vars(limits)).decode()))
        c = self.cursor()
        if (c["source"], c["artifact"], c["limits"]) != (
                str(self.source), self.identity, canonical(vars(limits)).decode()):
            self.close()
            raise ValueError("source, artifact or limits changed; explicit migration required")

    @staticmethod
    def file_id(stat) -> str:
        return f"{stat.st_dev}:{stat.st_ino}"

    def close(self):
        self.db.close()

    def cursor(self):
        return self.db.execute("SELECT * FROM cursor WHERE id=1").fetchone()

    def pause(self, reason: str):
        self.db.execute("UPDATE cursor SET paused=? WHERE id=1", (reason,))
        return "paused: " + reason

    def consume(self, max_records: int | None = None, *, fault=None):
        """Read a bounded release. Unexpected faults roll back the whole record."""
        if max_records is None:
            max_records = self.limits.batch
        if type(max_records) is not int or not 0 < max_records <= self.limits.batch:
            raise ValueError("invalid batch size")
        for _ in range(max_records):
            self.db.execute("BEGIN IMMEDIATE")
            try:
                status = self._step(fault)
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise
            if status != "advanced":
                return status
        return "batch complete"

    def _step(self, fault):
        c = self.cursor()
        if c["paused"]:
            return "paused: " + c["paused"]
        try:
            identity, _ = artifact(self.spec_path, self.approval, self.lens)
        except (OSError, ValueError, KeyError, TypeError):
            return self.pause("artifact or approval invalid")
        if identity != self.identity:
            return self.pause("artifact changed")
        if self.db.execute("SELECT count(*) FROM receipts").fetchone()[0] >= self.limits.records:
            return self.pause("receipt capacity reached; archive/migrate explicitly")
        with self.source.open("rb") as stream:
            import os
            stat = os.fstat(stream.fileno())
            if c["file_id"] != self.file_id(stat) or stat.st_size < c["offset"]:
                return self.pause("source replaced or truncated")
            if c["prev_digest"]:
                stream.seek(c["prev_start"])
                if digest(stream.read(c["offset"] - c["prev_start"])) != c["prev_digest"]:
                    return self.pause("last committed source record changed")
            stream.seek(c["offset"])
            raw = stream.readline(self.limits.line_bytes + 1)
            if len(raw) > self.limits.line_bytes:
                return self.pause("source line exceeds limit")
            if not raw or not raw.endswith(b"\n"):
                return "waiting for complete record"
        event = None
        try:
            row = json.loads(raw)
            if not isinstance(row, dict):
                raise SchemaChange("expected JSON object")
            event = self.lens.event(row)
            if not isinstance(event, NativeEvent) or not event.event_id:
                raise InvalidEvent("invalid identity or timestamp")
            try:
                signature = digest(canonical(row))
            except ValueError as exc:
                raise InvalidEvent("non-finite value") from exc
        except SchemaChange:
            return self.pause("schema change")
        except (json.JSONDecodeError, UnicodeError, InvalidEvent):
            return self._advance(c, raw, None, "quarantine", '{"reason":"invalid event"}')
        # Compare normalized source content without depending on JSON key order.
        prior = self.db.execute("SELECT digest FROM identities WHERE event_id=?",
                                (event.event_id,)).fetchone()
        if prior:
            if prior["digest"] != signature:
                return self.pause("conflicting duplicate identity")
            return self._advance(c, raw, event, "duplicate", '{}')
        if c["last_ts"] is not None and int(event.event_time.timestamp()) < c["last_ts"]:
            self.db.execute("INSERT INTO identities VALUES(?,?)", (event.event_id, signature))
            return self._advance(c, raw, event, "quarantine", '{"reason":"late event"}')
        try:
            kind, receipt, state = evaluate(self.lens, event, self.spec, json.loads(c["state"]), self.limits)
        except OverflowError as exc:
            return self.pause(str(exc))
        for evidence_id in json.loads(receipt)["observation"]["supporting_event_ids"]:
            if evidence_id != event.event_id and not self.db.execute(
                    "SELECT 1 FROM receipts WHERE event_id=? AND kind IN ('normal','review','abstain')",
                    (evidence_id,)).fetchone():
                return self.pause("observation refers to unavailable evidence")
        self.db.execute("INSERT INTO identities VALUES(?,?)", (event.event_id, signature))
        status = self._advance(c, raw, event, kind, receipt)
        self.db.execute("UPDATE cursor SET state=?, last_ts=? WHERE id=1", (state, int(event.event_time.timestamp())))
        if fault:
            fault()  # test hook; all writes roll back on exception
        return status

    def _advance(self, c, raw, event, kind, payload):
        current = c["offset"]
        next_offset = current + len(raw)
        self.db.execute("INSERT INTO receipts VALUES(?,?,?,?,?,?,?,?)",
                        (current, next_offset, self.identity, event.event_id if event else None,
                         int(event.event_time.timestamp()) if event else None, kind, payload, digest(raw)))
        self.db.execute("UPDATE cursor SET offset=?, prev_start=?, prev_digest=? WHERE id=1",
                        (next_offset, current, digest(raw)))
        return "advanced"

    def review(self, receipt_offset: int, disposition: str, *, reason: str = '', reviewer_context: str = ''):
        if disposition not in {"confirmed", "dismissed", "uncertain"}:
            raise ValueError("unknown disposition")
        if any(not isinstance(v, str) or len(v.encode()) > self.limits.feedback_text_bytes
               for v in (reason, reviewer_context)):
            raise ValueError("feedback text exceeds byte limit or is not text")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT * FROM receipts WHERE offset=? AND kind='review'",
                                  (receipt_offset,)).fetchone()
            if not row or row["artifact"] != self.identity:
                raise ValueError("unknown review receipt")
            if self.db.execute("SELECT count(*) FROM feedback").fetchone()[0] >= self.limits.feedback:
                raise OverflowError("feedback capacity reached")
            revision = self.db.execute("SELECT count(*) FROM feedback WHERE receipt_offset=?",
                                       (receipt_offset,)).fetchone()[0] + 1
            self.db.execute("""INSERT INTO feedback(receipt_offset,artifact,revision,disposition,
                            receipt_digest,reason,reviewer_context,recorded_utc) VALUES(?,?,?,?,?,?,?,?)""",
                            (receipt_offset, self.identity, revision, disposition, digest(canonical(dict(row))),
                             reason, reviewer_context, datetime.now(timezone.utc).isoformat()))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
