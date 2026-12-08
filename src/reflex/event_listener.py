"""Local durable topic log with approved REFLEX Reaction consumers.

SQLite provides topic records, explicit Reaction bindings, consumer-group
offsets, bounded failure state, quarantine, and single-poller leases. This is a
single-host Kafka-like adapter, not a Kafka protocol or distributed broker.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import fcntl
from pathlib import Path
import re
import sqlite3
from threading import Event, Thread
import time
from typing import Any, Iterator, Mapping
from uuid import uuid4

from reflex.contracts.reactions import ReactionDefinition
from reflex.core.models.base import FrozenModel
from reflex.core.models.events import Event as ReflexEvent, NativeEvent, ObservationEvent
from reflex.runtime import ReactionRuntime, ReactionRun


def _json(value: Any) -> str:
    if hasattr(value, "model_dump"):
        value=value.model_dump(mode="json")
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,default=str)


def _valid_name(value: str, label: str) -> str:
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}",value):
        raise ValueError(f"{label} must use 1-120 letters, numbers, dots, underscores, or hyphens")
    return value


class ApprovedReactionBinding(FrozenModel):
    """Persisted topic/type routing pinned to one approved config and Reaction."""
    consumer_group: str
    topic: str
    event_type: str
    reaction: ReactionDefinition
    config_path: str
    config_sha256: str
    runtime_artifact_sha256: str | None
    approval_digest: str
    approved_by: str
    approved_at: datetime


class ConsumerGroupBusyError(RuntimeError):
    """Another live process currently owns this consumer group's lease."""


class ListenerPausedError(RuntimeError):
    """An operational dependency is unavailable; the source cursor stays put."""


class EventListener:
    """Publish normalized events and poll them through approved Reaction runtimes.

    Input event IDs are globally unique across topics because REFLEX ledger/run
    identity is global. Topic plus global sequence are retained as transport
    lineage. A successful Reaction may be replayed safely if the process exits
    before its consumer offset commits.
    """
    def __init__(self,path: str|Path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS topic_events(
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, topic TEXT NOT NULL,event_id TEXT NOT NULL UNIQUE,
                    payload_sha256 TEXT NOT NULL,payload_json TEXT NOT NULL,published_at TEXT NOT NULL,
                    publish_attempts INTEGER NOT NULL DEFAULT 1);
                CREATE INDEX IF NOT EXISTS topic_events_lookup ON topic_events(topic,sequence);
                CREATE TABLE IF NOT EXISTS consumer_topics(
                    consumer_group TEXT NOT NULL,topic TEXT NOT NULL,created_at TEXT NOT NULL,
                    PRIMARY KEY(consumer_group,topic));
                CREATE TABLE IF NOT EXISTS consumer_offsets(
                    consumer_group TEXT NOT NULL,topic TEXT NOT NULL,sequence INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,PRIMARY KEY(consumer_group,topic));
                CREATE TABLE IF NOT EXISTS approved_bindings(
                    consumer_group TEXT NOT NULL,topic TEXT NOT NULL,event_type TEXT NOT NULL,
                    reaction_id TEXT NOT NULL,reaction_version TEXT NOT NULL,reaction_json TEXT NOT NULL,
                    config_path TEXT NOT NULL,config_sha256 TEXT NOT NULL,runtime_artifact_sha256 TEXT,
                    approval_digest TEXT NOT NULL,
                    approved_by TEXT NOT NULL,approved_at TEXT NOT NULL,
                    PRIMARY KEY(consumer_group,topic,event_type));
                CREATE TABLE IF NOT EXISTS consumer_decisions(
                    consumer_group TEXT NOT NULL,topic TEXT NOT NULL,event_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,payload_sha256 TEXT NOT NULL,binding_digest TEXT NOT NULL,
                    result_json TEXT NOT NULL,processed_at TEXT NOT NULL,
                    PRIMARY KEY(consumer_group,topic,event_id));
                CREATE TABLE IF NOT EXISTS consumer_failures(
                    consumer_group TEXT NOT NULL,topic TEXT NOT NULL,event_id TEXT NOT NULL,
                    attempts INTEGER NOT NULL,last_failure_kind TEXT NOT NULL,last_error TEXT NOT NULL,
                    updated_at TEXT NOT NULL,PRIMARY KEY(consumer_group,topic,event_id));
                CREATE TABLE IF NOT EXISTS consumer_quarantine(
                    consumer_group TEXT NOT NULL,topic TEXT NOT NULL,event_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,payload_sha256 TEXT NOT NULL,failure_kind TEXT NOT NULL,
                    attempts INTEGER NOT NULL,reason TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending_review',
                    quarantined_at TEXT NOT NULL,resolved_by TEXT,resolution TEXT,resolved_at TEXT,
                    PRIMARY KEY(consumer_group,topic,event_id));
                CREATE TABLE IF NOT EXISTS consumer_leases(
                    consumer_group TEXT PRIMARY KEY,owner_token TEXT NOT NULL,lease_until REAL NOT NULL,
                    heartbeat_at TEXT NOT NULL);
            """)
            # Keep legacy topic records intact. Old databases may contain the
            # same event ID on multiple topics, so identity conflicts must be
            # detected at use time instead of deleting or guessing lineage.
            db.execute("CREATE INDEX IF NOT EXISTS topic_events_global_id_lookup ON topic_events(event_id)")
            decision_columns={row[1] for row in db.execute("PRAGMA table_info(consumer_decisions)")}
            if "binding_digest" not in decision_columns:
                db.execute("ALTER TABLE consumer_decisions ADD COLUMN binding_digest TEXT")
            binding_columns={row[1] for row in db.execute("PRAGMA table_info(approved_bindings)")}
            if "runtime_artifact_sha256" not in binding_columns:
                db.execute("ALTER TABLE approved_bindings ADD COLUMN runtime_artifact_sha256 TEXT")

    def connect(self)->sqlite3.Connection:
        db=sqlite3.connect(self.path,timeout=20,isolation_level=None)
        db.row_factory=sqlite3.Row;db.execute("PRAGMA busy_timeout=20000")
        return db

    @staticmethod
    def _publish_in_transaction(db:sqlite3.Connection,topic:str,event:NativeEvent)->dict[str,Any]:
        """Append or deduplicate inside the caller's existing write transaction."""
        if not db.in_transaction:raise RuntimeError("topic append requires a write transaction")
        topic=_valid_name(topic,"topic")
        if not isinstance(event,NativeEvent):raise TypeError("only normalized NativeEvent records can be published")
        encoded=_json(event);digest=sha256(encoded.encode()).hexdigest()
        matches=db.execute("SELECT sequence,topic,payload_sha256 FROM topic_events WHERE event_id=? ORDER BY sequence",(event.event_id,)).fetchall()
        if len(matches)>1:
            raise ValueError(f"legacy event ID {event.event_id!r} is ambiguous across topics; preserve and review its lineage")
        prior=matches[0] if matches else None
        if prior:
            if prior["topic"]!=topic:
                raise ValueError(f"global event ID {event.event_id!r} is already assigned to topic {prior['topic']!r}")
            if prior["payload_sha256"]!=digest:raise ValueError("topic event ID reused with different content")
            db.execute("UPDATE topic_events SET publish_attempts=publish_attempts+1 WHERE event_id=?",(event.event_id,))
            return {"topic":topic,"event_id":event.event_id,"sequence":prior["sequence"],"duplicate":True}
        cur=db.execute("INSERT INTO topic_events(topic,event_id,payload_sha256,payload_json,published_at) VALUES(?,?,?,?,?)",
            (topic,event.event_id,digest,encoded,datetime.now(timezone.utc).isoformat()))
        return {"topic":topic,"event_id":event.event_id,"sequence":int(cur.lastrowid),"duplicate":False}

    def publish(self,topic:str,event:NativeEvent)->dict[str,Any]:
        topic=_valid_name(topic,"topic")
        if not isinstance(event,NativeEvent):raise TypeError("only normalized NativeEvent records can be published")
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                result=self._publish_in_transaction(db,topic,event)
                db.execute("COMMIT")
                return result
            except BaseException:
                if db.in_transaction:db.execute("ROLLBACK")
                raise

    def subscribe(self,consumer_group:str,topics,*,start_at:str="earliest")->dict[str,Any]:
        group=_valid_name(consumer_group,"consumer group")
        if start_at not in {"earliest","latest"}:raise ValueError("start_at must be earliest or latest")
        selected=sorted({_valid_name(topic,"topic") for topic in topics})
        if not selected:raise ValueError("subscribe to at least one topic")
        now=datetime.now(timezone.utc).isoformat()
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                for topic in selected:
                    if db.execute("SELECT 1 FROM consumer_topics WHERE consumer_group=? AND topic=?",(group,topic)).fetchone():continue
                    latest=db.execute("SELECT COALESCE(MAX(sequence),0) FROM topic_events WHERE topic=?",(topic,)).fetchone()[0] if start_at=="latest" else 0
                    db.execute("INSERT INTO consumer_topics VALUES(?,?,?)",(group,topic,now))
                    db.execute("INSERT INTO consumer_offsets VALUES(?,?,?,?)",(group,topic,latest,now))
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:db.execute("ROLLBACK")
                raise
        return self.status(group)

    def bind_approved_reaction(self,consumer_group:str,topic:str,event_type:str,config_path:str|Path,*,approved_by:str)->ApprovedReactionBinding:
        """Pin one typed Reaction to a group/topic/event type after explicit approval.

        The approval JSON is data only and must contain ``approved: true``,
        ``review_only: true``, ``external_actions: false``, and a typed
        ``reaction``. The host still supplies allowlisted FunctionRegistry
        implementations through the matching ReactionRuntime.
        """
        group=_valid_name(consumer_group,"consumer group");topic=_valid_name(topic,"topic")
        if not event_type or len(event_type)>200:raise ValueError("event type must be a non-empty pattern")
        if not approved_by.strip() or len(approved_by)>120:raise ValueError("an explicit approver identity is required")
        path=Path(config_path).expanduser().resolve(strict=True);raw=path.read_bytes();digest=sha256(raw).hexdigest()
        config=json.loads(raw)
        if config.get("approved") is not True or config.get("review_only") is not True or config.get("external_actions") is not False:
            raise PermissionError("reaction binding requires an explicitly approved review-only config with external actions disabled")
        reaction=ReactionDefinition.model_validate(config.get("reaction"))
        artifact_digest=config.get("runtime_artifact_sha256")
        if not isinstance(artifact_digest,str) or len(artifact_digest)!=64:
            raise ValueError("approved Reaction config must pin runtime_artifact_sha256")
        try:int(artifact_digest,16)
        except ValueError as error:raise ValueError("runtime_artifact_sha256 must be a SHA-256 hex digest") from error
        if not any(ReactionRuntime._matches((pattern,),event_type) for pattern in reaction.subscriptions):
            raise ValueError("approved Reaction does not subscribe to the bound event type")
        if reaction.permissions:raise PermissionError("topic listener does not bind Reactions with action permissions")
        approved_at=datetime.now(timezone.utc)
        fields={"consumer_group":group,"topic":topic,"event_type":event_type,
            "reaction_id":reaction.reaction_id,"reaction_version":reaction.version,
            "config_sha256":digest,"runtime_artifact_sha256":artifact_digest,"approved_by":approved_by.strip()}
        approval_digest=sha256(_json(fields).encode()).hexdigest()
        binding=ApprovedReactionBinding(consumer_group=group,topic=topic,event_type=event_type,
            reaction=reaction,config_path=str(path),config_sha256=digest,
            runtime_artifact_sha256=artifact_digest,
            approval_digest=approval_digest,approved_by=approved_by.strip(),approved_at=approved_at)
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                subscribed=db.execute("SELECT 1 FROM consumer_topics WHERE consumer_group=? AND topic=?",(group,topic)).fetchone()
                if not subscribed:raise ValueError("subscribe the consumer group to this topic before binding its Reaction")
                prior=db.execute("SELECT approval_digest FROM approved_bindings WHERE consumer_group=? AND topic=? AND event_type=?",(group,topic,event_type)).fetchone()
                if prior and prior["approval_digest"]!=approval_digest:
                    raise ValueError("a different Reaction is already bound; use a new consumer group for a separately approved version")
                db.execute("INSERT OR IGNORE INTO approved_bindings(consumer_group,topic,event_type,reaction_id,reaction_version,reaction_json,config_path,config_sha256,runtime_artifact_sha256,approval_digest,approved_by,approved_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (group,topic,event_type,reaction.reaction_id,reaction.version,_json(reaction),str(path),digest,artifact_digest,approval_digest,approved_by.strip(),approved_at.isoformat()))
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:db.execute("ROLLBACK")
                raise
        return binding

    def bindings(self,consumer_group:str)->list[ApprovedReactionBinding]:
        with closing(self.connect()) as db:
            rows=db.execute("SELECT * FROM approved_bindings WHERE consumer_group=? ORDER BY topic,event_type",(consumer_group,)).fetchall()
        return [ApprovedReactionBinding(consumer_group=row["consumer_group"],topic=row["topic"],event_type=row["event_type"],
            reaction=ReactionDefinition.model_validate_json(row["reaction_json"]),config_path=row["config_path"],
            config_sha256=row["config_sha256"],runtime_artifact_sha256=row["runtime_artifact_sha256"],
            approval_digest=row["approval_digest"],approved_by=row["approved_by"],
            approved_at=datetime.fromisoformat(row["approved_at"])) for row in rows]

    @contextmanager
    def _lease(self,group:str,lease_seconds:float)->Iterator[str]:
        if not .1<=lease_seconds<=3600:raise ValueError("lease_seconds must be between 0.1 and 3600")
        token=uuid4().hex;now=time.time()
        lock_name=sha256(group.encode()).hexdigest()[:24]
        lock_path=self.path.with_name(self.path.name+f".group-{lock_name}.lock")
        lock_file=lock_path.open("a+")
        try:
            fcntl.flock(lock_file.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as error:
            lock_file.close()
            raise ConsumerGroupBusyError(f"consumer group {group!r} already has a live poller") from error
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("INSERT INTO consumer_leases VALUES(?,?,?,?) ON CONFLICT(consumer_group) DO UPDATE SET owner_token=excluded.owner_token,lease_until=excluded.lease_until,heartbeat_at=excluded.heartbeat_at",
                    (group,token,now+lease_seconds,datetime.now(timezone.utc).isoformat()))
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:db.execute("ROLLBACK")
                fcntl.flock(lock_file.fileno(),fcntl.LOCK_UN);lock_file.close()
                raise
        stop=Event();lost=Event()
        def beat():
            while not stop.wait(max(.05,lease_seconds/3)):
                try:
                    with closing(self.connect()) as db:
                        cur=db.execute("UPDATE consumer_leases SET lease_until=?,heartbeat_at=? WHERE consumer_group=? AND owner_token=?",
                            (time.time()+lease_seconds,datetime.now(timezone.utc).isoformat(),group,token))
                    if cur.rowcount!=1:lost.set();return
                except Exception:lost.set();return
        thread=Thread(target=beat,name=f"reflex-listener-lease-{group}",daemon=True);thread.start()
        try:
            yield token
        finally:
            stop.set();thread.join(timeout=max(.1,lease_seconds))
            with closing(self.connect()) as db:db.execute("DELETE FROM consumer_leases WHERE consumer_group=? AND owner_token=?",(group,token))
            fcntl.flock(lock_file.fileno(),fcntl.LOCK_UN);lock_file.close()

    def poll(self,consumer_group:str,runtimes:Mapping[tuple[str,str],ReactionRuntime],*,limit:int=100,
             max_attempts:int=3,lease_seconds:float=30)->dict[str,Any]:
        """Dispatch through persisted approved bindings with durable bounded retry.

        Transient Reaction errors block only their topic while other topics in
        this group continue. A terminal error, or exhausted retry budget, is
        quarantined for reviewer attention and advances that topic cursor only
        after the original source record and quarantine metadata are durable.
        """
        group=_valid_name(consumer_group,"consumer group")
        if not 1<=limit<=10000:raise ValueError("poll limit must be between 1 and 10000")
        if not 1<=max_attempts<=20:raise ValueError("max_attempts must be between 1 and 20")
        attempted=processed=quarantined=deferred=0;errors=[];retried=0;recovered=0
        with self._lease(group,lease_seconds) as lease_token:
            with closing(self.connect()) as db:
                subscriptions=db.execute("SELECT t.topic,o.sequence FROM consumer_topics t JOIN consumer_offsets o USING(consumer_group,topic) WHERE t.consumer_group=?",(group,)).fetchall()
                if not subscriptions:raise ValueError("consumer group has no topic subscriptions")
                rows=[]
                for sub in subscriptions:
                    rows.extend(db.execute("SELECT * FROM topic_events WHERE topic=? AND sequence>? ORDER BY sequence LIMIT ?",
                        (sub["topic"],sub["sequence"],limit)).fetchall())
            rows=sorted(rows,key=lambda row:row["sequence"])[:limit]
            blocked_topics:set[str]=set()
            for row in rows:
                topic=row["topic"]
                if topic in blocked_topics:deferred+=1;continue
                attempted+=1
                if self._event_identity_is_ambiguous(row["event_id"]):
                    errors.append({"topic":topic,"event_id":row["event_id"],"failure_kind":"operational_pause",
                        "error":"legacy event ID exists on multiple topics; source lineage is ambiguous"})
                    blocked_topics.add(topic)
                    continue
                try:event=NativeEvent.model_validate_json(row["payload_json"])
                except Exception as error:
                    reason=f"invalid normalized event at topic sequence {row['sequence']}: {error}"
                    self._commit_quarantine(group,row,"terminal",reason,1,lease_token)
                    quarantined+=1
                    continue
                if event.event_id!=row["event_id"]:
                    reason=f"topic record ID {row['event_id']!r} differs from normalized payload ID {event.event_id!r}"
                    self._commit_quarantine(group,row,"terminal",reason,1,lease_token)
                    quarantined+=1
                    continue
                binding=None;terminal_reason=None;failure_kind="terminal";run:ReactionRun|None=None
                paused_reason=None
                try:binding=self._binding_for(group,topic,event.event_type)
                except Exception as error:paused_reason=f"approved binding is unavailable or invalid: {error}"
                if terminal_reason is None and binding is None:
                    if self._decision_exists(group,row):
                        paused_reason="saved legacy or unbound decision has no approved Reaction attribution; cursor remains paused"
                    else:
                        terminal_reason=f"no approved Reaction binding for event type {event.event_type!r}"
                elif terminal_reason is None and paused_reason is None:
                    config_path=Path(binding.config_path)
                    try:
                        if not config_path.is_file():raise ListenerPausedError("approved Reaction config file is unavailable")
                        try:raw_config=config_path.read_bytes()
                        except OSError as error:raise ListenerPausedError(f"approved Reaction config cannot be read: {error}") from error
                        if sha256(raw_config).hexdigest()!=binding.config_sha256:
                            raise ListenerPausedError("approved Reaction config digest changed; reapproval is required")
                        try:config=json.loads(raw_config)
                        except (UnicodeDecodeError,json.JSONDecodeError) as error:
                            raise ListenerPausedError(f"approved Reaction config is not readable JSON: {error}") from error
                        if config.get("approved") is not True or config.get("external_actions") is not False:
                            raise ListenerPausedError("pinned Reaction config is no longer explicitly approved review-only")
                        if ReactionDefinition.model_validate(config["reaction"])!=binding.reaction:
                            raise ListenerPausedError("pinned Reaction definition differs from approval")
                        runtime=runtimes.get((binding.reaction.reaction_id,binding.reaction.version))
                        if runtime is None:raise ListenerPausedError("no host-allowlisted runtime for the pinned Reaction version")
                        try:actual_artifact=runtime.functions.artifact_digest(binding.reaction)
                        except Exception as error:raise ListenerPausedError(f"approved executable artifact is unavailable: {error}") from error
                        if actual_artifact!=binding.runtime_artifact_sha256:
                            raise ListenerPausedError("runtime executable artifact digest differs from approval")
                        saved=self._saved_decision(group,row,binding)
                        if saved is not None:
                            result=saved
                            self._commit_decision(group,row,binding,result,lease_token)
                            processed+=1
                            continue
                        run_id=stable_id_for_run(binding.reaction,event.event_id)
                        prior_run=runtime.state.get("execution","run:"+run_id)
                        transport={"topic":topic,"sequence":row["sequence"],"consumer_group":group,
                            "binding_digest":binding.approval_digest,"config_sha256":binding.config_sha256,
                            "runtime_artifact_sha256":binding.runtime_artifact_sha256}
                        enriched=event.model_copy(update={"provenance":{**event.provenance,"reflex_topic_listener":transport}})
                        run=runtime.process(enriched,binding.reaction,retry_failed=True)
                        if run.status not in {"succeeded","skipped"}:
                            terminal_reason="; ".join(run.errors) or f"Reaction ended with {run.status}"
                            failure_kind=run.failure_kind if run.failure_kind in {"transient","terminal"} else "terminal"
                        else:
                            recovered+=int(bool(prior_run and prior_run.get("status") in {"succeeded","skipped"}))
                    except ListenerPausedError as error:paused_reason=str(error)
                    except (sqlite3.Error,OSError) as error:paused_reason=f"runtime dependency unavailable: {error}"
                    except Exception as error:
                        terminal_reason=str(error);failure_kind="terminal"
                if paused_reason is not None:
                    errors.append({"topic":topic,"event_id":row["event_id"],"failure_kind":"operational_pause","error":paused_reason})
                    blocked_topics.add(topic)
                    continue
                if terminal_reason is not None:
                    retried_attempts,exhausted=self._record_failure(group,row,failure_kind,terminal_reason,max_attempts)
                    retried+=int(retried_attempts>1)
                    if failure_kind=="terminal" or exhausted:
                        self._commit_quarantine(group,row,failure_kind,terminal_reason,retried_attempts,lease_token)
                        quarantined+=1
                    else:
                        errors.append({"topic":topic,"event_id":row["event_id"],"failure_kind":failure_kind,
                            "attempt":retried_attempts,"error":terminal_reason})
                        blocked_topics.add(topic)
                    continue
                assert binding is not None and run is not None
                result=self._run_result(runtime,run)
                retried_failed_run=bool(prior_run and prior_run.get("status")=="failed")
                result.update({"topic":topic,"topic_sequence":row["sequence"],"event_id":event.event_id,
                    "reaction_id":binding.reaction.reaction_id,"reaction_version":binding.reaction.version,
                    "config_sha256":binding.config_sha256,"runtime_artifact_sha256":binding.runtime_artifact_sha256,
                    "binding_digest":binding.approval_digest,
                    "consumer_group":group,"runtime_run_reused":bool(prior_run and prior_run.get("status") in {"succeeded","skipped"}),
                    "runtime_failed_run_retried":retried_failed_run})
                self._commit_decision(group,row,binding,result,lease_token)
                processed+=1
        return {"consumer_group":group,"records_examined":len(rows),"attempted":attempted,
            "processed":processed,"quarantined":quarantined,"deferred_after_topic_failure":deferred,
            "retry_attempts":retried,"recovered_saved_runs":recovered,"errors":errors,
            "offsets":self.status(group)["offsets"]}

    def _saved_decision(self,group:str,row:sqlite3.Row,binding:ApprovedReactionBinding)->dict[str,Any]|None:
        with closing(self.connect()) as db:
            saved=db.execute("SELECT payload_sha256,binding_digest,result_json FROM consumer_decisions WHERE consumer_group=? AND topic=? AND event_id=?",
                (group,row["topic"],row["event_id"])).fetchone()
        if saved is None:return None
        if saved["payload_sha256"]!=row["payload_sha256"]:
            raise ListenerPausedError("saved decision source hash differs from the topic event")
        if not saved["binding_digest"]:
            raise ListenerPausedError("legacy decision has no approved Reaction provenance; cursor remains paused for review")
        if saved["binding_digest"]!=binding.approval_digest:
            raise ListenerPausedError("saved decision belongs to a different approved Reaction binding")
        return json.loads(saved["result_json"])

    def _decision_exists(self,group:str,row:sqlite3.Row)->bool:
        with closing(self.connect()) as db:
            return db.execute("SELECT 1 FROM consumer_decisions WHERE consumer_group=? AND topic=? AND event_id=?",
                (group,row["topic"],row["event_id"])).fetchone() is not None

    def _event_identity_is_ambiguous(self,event_id:str)->bool:
        with closing(self.connect()) as db:
            row=db.execute("SELECT COUNT(DISTINCT topic) FROM topic_events WHERE event_id=?",(event_id,)).fetchone()
        return int(row[0])>1

    def _group_lock_is_held(self,group:str)->bool:
        lock_name=sha256(group.encode()).hexdigest()[:24]
        lock_path=self.path.with_name(self.path.name+f".group-{lock_name}.lock")
        with lock_path.open("a+") as lock_file:
            try:fcntl.flock(lock_file.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return True
            fcntl.flock(lock_file.fileno(),fcntl.LOCK_UN)
            return False

    def _binding_for(self,group:str,topic:str,event_type:str)->ApprovedReactionBinding|None:
        with closing(self.connect()) as db:
            row=db.execute("SELECT * FROM approved_bindings WHERE consumer_group=? AND topic=? AND event_type=?",(group,topic,event_type)).fetchone()
        if row is None:return None
        binding=ApprovedReactionBinding(consumer_group=row["consumer_group"],topic=row["topic"],event_type=row["event_type"],
            reaction=ReactionDefinition.model_validate_json(row["reaction_json"]),config_path=row["config_path"],
            config_sha256=row["config_sha256"],runtime_artifact_sha256=row["runtime_artifact_sha256"],
            approval_digest=row["approval_digest"],approved_by=row["approved_by"],
            approved_at=datetime.fromisoformat(row["approved_at"]))
        fields={"consumer_group":group,"topic":topic,"event_type":event_type,
            "reaction_id":binding.reaction.reaction_id,"reaction_version":binding.reaction.version,
            "config_sha256":binding.config_sha256,"runtime_artifact_sha256":binding.runtime_artifact_sha256,
            "approved_by":binding.approved_by}
        if sha256(_json(fields).encode()).hexdigest()!=binding.approval_digest:
            raise ValueError("persisted Reaction binding approval digest failed integrity verification")
        return binding

    @staticmethod
    def _run_result(runtime:ReactionRuntime,run:ReactionRun)->dict[str,Any]:
        ids=list(run.emitted_event_ids);observations=[]
        if ids:
            placeholders=",".join("?" for _ in ids)
            rows=runtime.event_store.connection.execute(f"SELECT event_id,event_type,payload FROM events WHERE event_id IN ({placeholders}) AND event_kind='observation'",ids).fetchall()
            observations=[{"event_id":row[0],"event_type":row[1],"payload":json.loads(str(row[2]))} for row in rows]
        reviews=[]
        for item in observations:
            payload=item["payload"]
            if isinstance(payload.get("review"),bool):reviews.append(payload["review"])
            elif isinstance(payload.get("value"),dict) and isinstance(payload["value"].get("is_anomaly"),bool):reviews.append(payload["value"]["is_anomaly"])
            elif payload.get("action") in {"review","record"}:reviews.append(payload["action"]=="review")
        return {"status":run.status,"reaction_run_id":run.run_id,"failure_kind":run.failure_kind,
            "observation_event_ids":[item["event_id"] for item in observations],"observations":observations,
            "review":any(reviews) if reviews else None,"source_event_id":run.trigger_event_id}

    def _record_failure(self,group:str,row:sqlite3.Row,kind:str,error:str,max_attempts:int)->tuple[int,bool]:
        now=datetime.now(timezone.utc).isoformat()
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                prior=db.execute("SELECT attempts FROM consumer_failures WHERE consumer_group=? AND topic=? AND event_id=?",(group,row["topic"],row["event_id"])).fetchone()
                attempts=(prior["attempts"] if prior else 0)+1
                db.execute("INSERT INTO consumer_failures VALUES(?,?,?,?,?,?,?) ON CONFLICT(consumer_group,topic,event_id) DO UPDATE SET attempts=excluded.attempts,last_failure_kind=excluded.last_failure_kind,last_error=excluded.last_error,updated_at=excluded.updated_at",
                    (group,row["topic"],row["event_id"],attempts,kind,error[:1000],now))
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:db.execute("ROLLBACK")
                raise
        return attempts,attempts>=max_attempts

    def _commit_decision(self,group:str,row:sqlite3.Row,binding:ApprovedReactionBinding,result:dict[str,Any],lease_token:str)->None:
        now=datetime.now(timezone.utc).isoformat()
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                self._assert_lease(db,group,lease_token)
                offset=db.execute("SELECT sequence FROM consumer_offsets WHERE consumer_group=? AND topic=?",(group,row["topic"])).fetchone()
                if offset is None or int(offset["sequence"])>=int(row["sequence"]):raise ValueError("consumer offset changed while a record was being processed")
                db.execute("INSERT INTO consumer_decisions(consumer_group,topic,event_id,sequence,payload_sha256,binding_digest,result_json,processed_at) VALUES(?,?,?,?,?,?,?,?)",
                    (group,row["topic"],row["event_id"],row["sequence"],row["payload_sha256"],binding.approval_digest,_json(result),now))
                db.execute("UPDATE consumer_offsets SET sequence=?,updated_at=? WHERE consumer_group=? AND topic=?",(row["sequence"],now,group,row["topic"]))
                db.execute("DELETE FROM consumer_failures WHERE consumer_group=? AND topic=? AND event_id=?",(group,row["topic"],row["event_id"]))
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:db.execute("ROLLBACK")
                raise

    def _commit_quarantine(self,group:str,row:sqlite3.Row,kind:str,error:str,attempts:int,lease_token:str)->None:
        now=datetime.now(timezone.utc).isoformat()
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                self._assert_lease(db,group,lease_token)
                db.execute("INSERT OR IGNORE INTO consumer_quarantine(consumer_group,topic,event_id,sequence,payload_sha256,failure_kind,attempts,reason,quarantined_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (group,row["topic"],row["event_id"],row["sequence"],row["payload_sha256"],kind,attempts,error[:1000],now))
                db.execute("UPDATE consumer_offsets SET sequence=?,updated_at=? WHERE consumer_group=? AND topic=? AND sequence<?",
                    (row["sequence"],now,group,row["topic"],row["sequence"]))
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:db.execute("ROLLBACK")
                raise

    @staticmethod
    def _assert_lease(db:sqlite3.Connection,group:str,token:str)->None:
        row=db.execute("SELECT owner_token,lease_until FROM consumer_leases WHERE consumer_group=?",(group,)).fetchone()
        if row is None or row["owner_token"]!=token:
            raise ConsumerGroupBusyError("consumer group lease was lost before checkpoint commit")

    def status(self,consumer_group:str|None=None)->dict[str,Any]:
        with closing(self.connect()) as db:
            if consumer_group:
                rows=db.execute("""SELECT o.topic,o.sequence,o.updated_at,
                    (SELECT COUNT(*) FROM consumer_decisions d WHERE d.consumer_group=o.consumer_group AND d.topic=o.topic) AS processed,
                    (SELECT COUNT(*) FROM consumer_quarantine q WHERE q.consumer_group=o.consumer_group AND q.topic=o.topic AND q.status='pending_review') AS quarantined
                    FROM consumer_offsets o WHERE o.consumer_group=? ORDER BY o.topic""",(consumer_group,)).fetchall()
                lease=db.execute("SELECT lease_until>?,lease_until FROM consumer_leases WHERE consumer_group=?",(time.time(),consumer_group)).fetchone()
                return {"consumer_group":consumer_group,"offsets":[dict(row) for row in rows],
                    "active_poller":self._group_lock_is_held(consumer_group),"lease_until":lease[1] if lease else None}
            topics=[dict(row) for row in db.execute("SELECT topic,COUNT(*) AS events,SUM(publish_attempts-1) AS duplicate_publishes FROM topic_events GROUP BY topic ORDER BY topic").fetchall()]
            groups=[row[0] for row in db.execute("SELECT DISTINCT consumer_group FROM consumer_offsets ORDER BY consumer_group").fetchall()]
        return {"topics":topics,"consumer_groups":[self.status(group) for group in groups]}

    def decisions(self,consumer_group:str,topic:str|None=None)->list[dict[str,Any]]:
        query="SELECT topic,event_id,sequence,binding_digest,result_json,processed_at FROM consumer_decisions WHERE consumer_group=?"
        args:list[Any]=[consumer_group]
        if topic is not None:query+=" AND topic=?";args.append(topic)
        query+=" ORDER BY sequence"
        with closing(self.connect()) as db:
            rows=db.execute(query,args).fetchall()
            return [{**dict(row),"result":json.loads(row["result_json"]),
                "provenance_status":"verified" if row["binding_digest"] else "legacy_unverified"} for row in rows]

    def quarantined(self,consumer_group:str|None=None)->list[dict[str,Any]]:
        query="SELECT * FROM consumer_quarantine";args=[]
        if consumer_group:query+=" WHERE consumer_group=?";args=[consumer_group]
        query+=" ORDER BY sequence"
        with closing(self.connect()) as db:return [dict(row) for row in db.execute(query,args).fetchall()]

    def resolve_quarantine(self,consumer_group:str,topic:str,event_id:str,*,reviewer:str,resolution:str)->None:
        if not reviewer.strip() or len(resolution.strip())<8:raise ValueError("quarantine resolution requires reviewer and reason")
        with closing(self.connect()) as db:
            cur=db.execute("UPDATE consumer_quarantine SET status='reviewed',resolved_by=?,resolution=?,resolved_at=? WHERE consumer_group=? AND topic=? AND event_id=? AND status='pending_review'",
                (reviewer.strip(),resolution.strip(),datetime.now(timezone.utc).isoformat(),consumer_group,topic,event_id))
        if cur.rowcount!=1:raise ValueError("pending quarantine record not found")


def stable_id_for_run(reaction:ReactionDefinition,event_id:str)->str:
    from reflex.core.models.events import stable_id
    return stable_id("reflex-run",reaction.reaction_id,reaction.version,event_id,"live")


__all__=["ApprovedReactionBinding","ConsumerGroupBusyError","EventListener","ListenerPausedError"]
