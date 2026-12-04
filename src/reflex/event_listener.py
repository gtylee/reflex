"""Local topic log and durable REFLEX consumer-group listener.

This provides Kafka-like topic routing and independent per-group offsets on a
single local SQLite database. It is a bounded demo/runtime adapter, not a
Kafka-compatible broker or distributed consumer.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Callable, Iterable

from reflex.core.models.events import NativeEvent


def _json(value: Any) -> str:
    if hasattr(value, "model_dump"):
        value=value.model_dump(mode="json")
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,default=str)


def _valid_name(value: str, label: str) -> str:
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}",value):
        raise ValueError(f"{label} must use 1-120 letters, numbers, dots, underscores, or hyphens")
    return value


class EventListener:
    """Publish normalized events to topics and consume with durable group offsets.

    Events are immutable per topic/event ID. A consumer callback must be
    deterministic and idempotent because a process crash can occur after its
    REFLEX ledger write but before this listener commits the group decision.
    Stable Reaction run IDs make that retry safe.
    """
    def __init__(self,path: str|Path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS topic_events(
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, topic TEXT NOT NULL,event_id TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL,payload_json TEXT NOT NULL,published_at TEXT NOT NULL,
                    publish_attempts INTEGER NOT NULL DEFAULT 1,
                    UNIQUE(topic,event_id));
                CREATE INDEX IF NOT EXISTS topic_events_lookup ON topic_events(topic,sequence);
                CREATE TABLE IF NOT EXISTS consumer_topics(
                    consumer_group TEXT NOT NULL,topic TEXT NOT NULL,created_at TEXT NOT NULL,
                    PRIMARY KEY(consumer_group,topic));
                CREATE TABLE IF NOT EXISTS consumer_offsets(
                    consumer_group TEXT NOT NULL,topic TEXT NOT NULL,sequence INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,PRIMARY KEY(consumer_group,topic));
                CREATE TABLE IF NOT EXISTS consumer_decisions(
                    consumer_group TEXT NOT NULL,topic TEXT NOT NULL,event_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,payload_sha256 TEXT NOT NULL,result_json TEXT NOT NULL,
                    processed_at TEXT NOT NULL,PRIMARY KEY(consumer_group,topic,event_id));
            """)

    def connect(self)->sqlite3.Connection:
        db=sqlite3.connect(self.path,timeout=20,isolation_level=None)
        db.row_factory=sqlite3.Row;db.execute("PRAGMA busy_timeout=20000")
        return db

    def publish(self,topic:str,event:NativeEvent)->dict[str,Any]:
        topic=_valid_name(topic,"topic")
        if not isinstance(event,NativeEvent): raise TypeError("only normalized NativeEvent records can be published")
        payload=event.model_dump(mode="json");encoded=_json(payload);digest=sha256(encoded.encode()).hexdigest()
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row=db.execute("SELECT sequence,payload_sha256,publish_attempts FROM topic_events WHERE topic=? AND event_id=?",(topic,event.event_id)).fetchone()
                if row:
                    if row["payload_sha256"]!=digest: raise ValueError("topic event ID reused with different content")
                    db.execute("UPDATE topic_events SET publish_attempts=publish_attempts+1 WHERE topic=? AND event_id=?",(topic,event.event_id))
                    db.execute("COMMIT")
                    return {"topic":topic,"event_id":event.event_id,"sequence":row["sequence"],"duplicate":True}
                cur=db.execute("INSERT INTO topic_events(topic,event_id,payload_sha256,payload_json,published_at) VALUES(?,?,?,?,?)",
                    (topic,event.event_id,digest,encoded,datetime.now(timezone.utc).isoformat()))
                sequence=int(cur.lastrowid);db.execute("COMMIT")
                return {"topic":topic,"event_id":event.event_id,"sequence":sequence,"duplicate":False}
            except BaseException:
                if db.in_transaction:db.execute("ROLLBACK")
                raise

    def subscribe(self,consumer_group:str,topics:Iterable[str],*,start_at:str="earliest")->dict[str,Any]:
        consumer_group=_valid_name(consumer_group,"consumer group")
        if start_at not in {"earliest","latest"}: raise ValueError("start_at must be earliest or latest")
        selected=sorted({_valid_name(topic,"topic") for topic in topics})
        if not selected:raise ValueError("subscribe to at least one topic")
        now=datetime.now(timezone.utc).isoformat()
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                for topic in selected:
                    row=db.execute("SELECT 1 FROM consumer_topics WHERE consumer_group=? AND topic=?",(consumer_group,topic)).fetchone()
                    if row: continue
                    latest=db.execute("SELECT COALESCE(MAX(sequence),0) AS sequence FROM topic_events WHERE topic=?",(topic,)).fetchone()["sequence"] if start_at=="latest" else 0
                    db.execute("INSERT INTO consumer_topics VALUES(?,?,?)",(consumer_group,topic,now))
                    db.execute("INSERT INTO consumer_offsets VALUES(?,?,?,?)",(consumer_group,topic,latest,now))
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:db.execute("ROLLBACK")
                raise
        return self.status(consumer_group)

    def poll(self,consumer_group:str,handler:Callable[[str,NativeEvent],dict[str,Any]],*,limit:int=100)->dict[str,Any]:
        """Handle up to ``limit`` records and commit decision plus topic offset.

        There should be one active poller per group. Distinct consumer groups
        have independent offsets and can process the same event separately.
        """
        consumer_group=_valid_name(consumer_group,"consumer group")
        if not 1<=limit<=10000:raise ValueError("poll limit must be between 1 and 10000")
        with closing(self.connect()) as db:
            subscriptions=db.execute("""SELECT t.topic,o.sequence FROM consumer_topics t JOIN consumer_offsets o
                USING(consumer_group,topic) WHERE t.consumer_group=?""",(consumer_group,)).fetchall()
            if not subscriptions:raise ValueError("consumer group has no topic subscriptions")
            rows=[]
            for subscription in subscriptions:
                rows.extend(db.execute("SELECT * FROM topic_events WHERE topic=? AND sequence>? ORDER BY sequence LIMIT ?",
                    (subscription["topic"],subscription["sequence"],limit)).fetchall())
        rows=sorted(rows,key=lambda row:row["sequence"])[:limit]
        handled=skipped=0;last_error=None
        for row in rows:
            payload=NativeEvent.model_validate_json(row["payload_json"])
            with closing(self.connect()) as db:
                saved=db.execute("SELECT payload_sha256,result_json FROM consumer_decisions WHERE consumer_group=? AND topic=? AND event_id=?",
                    (consumer_group,row["topic"],row["event_id"])).fetchone()
            if saved:
                if saved["payload_sha256"]!=row["payload_sha256"]:raise ValueError("saved consumer decision payload changed")
                result=json.loads(saved["result_json"]);skipped+=1
            else:
                try: result=handler(row["topic"],payload)
                except Exception as error:
                    last_error=f"{row['topic']}:{row['event_id']}: {error}"[:500];break
                if not isinstance(result,dict):raise TypeError("listener handler must return a JSON object")
            now=datetime.now(timezone.utc).isoformat()
            with closing(self.connect()) as db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    prior=db.execute("SELECT sequence FROM consumer_offsets WHERE consumer_group=? AND topic=?",(consumer_group,row["topic"])).fetchone()
                    if prior is None:raise ValueError("consumer group lost its topic offset")
                    if int(prior["sequence"])<int(row["sequence"]):
                        if not saved:
                            db.execute("INSERT INTO consumer_decisions VALUES(?,?,?,?,?,?,?)",(consumer_group,row["topic"],row["event_id"],row["sequence"],row["payload_sha256"],_json(result),now))
                            handled+=1
                        else:skipped+=0
                        db.execute("UPDATE consumer_offsets SET sequence=?,updated_at=? WHERE consumer_group=? AND topic=?",
                            (row["sequence"],now,consumer_group,row["topic"]))
                    db.execute("COMMIT")
                except BaseException:
                    if db.in_transaction:db.execute("ROLLBACK")
                    raise
            if last_error:break
        return {"consumer_group":consumer_group,"delivered":len(rows),"processed":handled,
            "recovered_decisions":skipped,"last_error":last_error,"offsets":self.status(consumer_group)["offsets"]}

    def status(self,consumer_group:str|None=None)->dict[str,Any]:
        with closing(self.connect()) as db:
            if consumer_group:
                rows=db.execute("""SELECT o.topic,o.sequence,o.updated_at,
                    (SELECT COUNT(*) FROM consumer_decisions d WHERE d.consumer_group=o.consumer_group AND d.topic=o.topic) AS processed
                    FROM consumer_offsets o WHERE o.consumer_group=? ORDER BY o.topic""",(consumer_group,)).fetchall()
                return {"consumer_group":consumer_group,"offsets":[dict(row) for row in rows]}
            topics=[dict(row) for row in db.execute("SELECT topic,COUNT(*) AS events,SUM(publish_attempts-1) AS duplicate_publishes FROM topic_events GROUP BY topic ORDER BY topic").fetchall()]
            groups=[row[0] for row in db.execute("SELECT DISTINCT consumer_group FROM consumer_offsets ORDER BY consumer_group").fetchall()]
        return {"topics":topics,"consumer_groups":[self.status(group) for group in groups]}

    def decisions(self,consumer_group:str,topic:str|None=None)->list[dict[str,Any]]:
        query="SELECT topic,event_id,sequence,result_json,processed_at FROM consumer_decisions WHERE consumer_group=?"
        args:list[Any]=[consumer_group]
        if topic is not None:query+=" AND topic=?";args.append(topic)
        query+=" ORDER BY sequence"
        with closing(self.connect()) as db:
            return [{**dict(row),"result":json.loads(row["result_json"])} for row in db.execute(query,args).fetchall()]


__all__=["EventListener"]
