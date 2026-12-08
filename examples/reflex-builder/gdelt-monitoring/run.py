"""Replay one real GKG release through approved local REFLEX file/topic intake."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

from reflex.core.storage import EventStore, StateStore
from reflex.event_listener import EventListener
from reflex.runtime import ReactionRuntime
from reflex.streaming import AppendOnlyJsonlSource, IncrementalEventPull, StreamCheckpointStore, event_schema

from dashboard import add_dashboard_sections
from ontology import source_ontology
from lens import POLICY, bind, observation_id, policy_digest, score_payload, register_schema
from report import make_report
from source import EVENT_TYPE, aggregate_batch

TOPIC = "gdelt-economic-coverage"
GROUP = "gdelt-demo-review"
AGENT = "gdelt-bounded-demo"
SOURCE_ID = "one-complete-gkg-release"


def _write(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _line(event) -> bytes:
    return event.model_dump_json().encode() + b"\n"


def replay(events, out: Path, input_archive: Path) -> tuple[list[dict], dict]:
    reaction, registry = bind()
    config = out / "reaction-approval.json"
    _write(config, {"approved": True, "approved_by": "demo-policy-test",
        "human_approval": False, "review_only": True, "external_actions": False,
        "reaction": reaction.model_dump(mode="json"),
        "runtime_artifact_sha256": registry.artifact_digest(reaction),
        "policy_sha256": policy_digest(), "policy": POLICY})
    file = out / "released-aggregates.jsonl"
    file.touch(exist_ok=False)
    listener_path, checkpoints_path = out / "topics.sqlite", out / "stream.sqlite"
    ledger_path, state_path = out / "events.duckdb", out / "state.sqlite"
    broker = EventListener(listener_path)
    broker.subscribe(GROUP, [TOPIC])
    broker.bind_approved_reaction(GROUP, TOPIC, EVENT_TYPE, config, approved_by="demo-policy-test")
    checkpoints = StreamCheckpointStore(checkpoints_path)
    checkpoints.register(agent_id=AGENT,source_id=SOURCE_ID, source_path=str(file.resolve()),
        config_path=str(config.resolve()), sample_path=str(input_archive.resolve()),
        profile="gdelt-gkg-aggregate-rule", agent_version=reaction.version,
        config_sha256=sha256(config.read_bytes()).hexdigest(),
        event_ledger_path=str(ledger_path.resolve()), runtime_state_path=str(state_path.resolve()),
        proposed_schema=event_schema(events[0]))
    checkpoint = checkpoints.get(AGENT,SOURCE_ID)
    checkpoints.approve_schema(AGENT,SOURCE_ID,checkpoint["pending_schema_sha256"],
                               "Demonstration-only approval of aggregate record schema")
    event_store, state = EventStore(ledger_path), StateStore(state_path)
    runtime = ReactionRuntime(event_store,state,registry)
    register_schema(runtime.schemas)
    key=(reaction.reaction_id,reaction.version)
    def dispatch(event):
        published = broker.publish(TOPIC,event)
        result = broker.poll(GROUP,{key:runtime},limit=1)
        if result["errors"] or result["quarantined"]:
            raise RuntimeError("topic dispatch failed: "+json.dumps(result))
        row = event_store.connection.execute(
            "SELECT payload FROM events WHERE event_id=? AND event_kind='observation'",
            [observation_id(event)]).fetchone()
        if row is None:
            raise RuntimeError("observation was not written")
        payload=json.loads(str(row[0]))
        return {"review":payload["review"],"abstained":payload["abstained"],
                "observation_id":observation_id(event)}, bool(published["duplicate"])
    def pull():
        return IncrementalEventPull(AppendOnlyJsonlSource(SOURCE_ID,file),
            StreamCheckpointStore(checkpoints_path),AGENT,dispatch).poll(limit=100)
    reports, released = [], []
    start=perf_counter()
    try:
        # A complete contemporaneous release is held back and delivered in
        # batches. This is arrival order, NOT a fabricated historical split.
        batch_size=70
        first_count=min(batch_size,len(events))
        with file.open("ab") as stream:
            for event in events[:first_count]:
                stream.write(_line(event))
            if len(events)>first_count:
                pending=_line(events[first_count])
                cut=len(pending)//2
                stream.write(pending[:cut])
        report=pull()
        _require(report["processed"]==first_count and report["cursor_line"]==first_count,
                 f"first batch did not complete: {report}")
        if len(events)>first_count:
            _require(report["incomplete_tail_bytes"]>0,"partial row did not wait")
        reports.append(report); released.append(first_count)
        # Re-open all runtime and topic handles at the incomplete-row boundary.
        event_store.close();state.close()
        broker=EventListener(listener_path)
        event_store,state=EventStore(ledger_path),StateStore(state_path)
        _,registry=bind()
        runtime=ReactionRuntime(event_store,state,registry)
        register_schema(runtime.schemas)
        if len(events)>first_count:
            with file.open("ab") as stream:
                stream.write(pending[cut:])
            reports.append(pull())
            _require(reports[-1]["processed"]==1,"completed partial row did not advance")
            released.append(1)
        for start_at in range(first_count+1,len(events),batch_size):
            batch=events[start_at:start_at+batch_size]
            with file.open("ab") as stream:
                for event in batch:
                    stream.write(_line(event))
            reports.append(pull());released.append(len(batch))
            _require(reports[-1]["processed"]==len(batch),"released batch did not complete")
        with file.open("ab") as stream:
            stream.write(_line(events[0]))
        reports.append(pull())
        _require(reports[-1]["duplicates"]==1,"duplicate did not deduplicate")
        duplicate_checkpoint=checkpoints.get(AGENT,SOURCE_ID)
        # Explicitly synthetic schema-control record. It is not an observed
        # publisher and must pause before scoring or entering the topic.
        invalid=events[0].model_copy(update={"event_id":"synthetic-schema-change-control",
            "attributes":{**events[0].attributes,"schema_control_field":"new"}})
        with file.open("ab") as stream:
            stream.write(_line(invalid))
        pause=pull()
        _require(pause["status"]=="pending_schema_review"
                 and pause["cursor_line"]==len(events)+1 and pause["processed"]==0,
                 "schema control did not pause before the changed row")
        decisions=broker.decisions(GROUP)
        _require(len(decisions)==len(events) and not broker.quarantined(GROUP),
                 "topic decisions differ from the real source cardinality")
        observation_by_source = {}
        for decision in decisions:
            result=decision["result"]
            _require(decision["provenance_status"]=="verified","unbound decision")
            obs,=result["observations"]
            observation_by_source[decision["event_id"]]=obs
        observed=[observation_by_source[item.event_id] for item in events]
        baseline={item.event_id:score_payload(item) for item in events}
        _require(all(obs["payload"]==baseline[event.event_id] and
                     obs["event_id"]==observation_id(event)
                     for event,obs in zip(events,observed,strict=True)),
                 "stream and independent batch observations differ")
        topic=broker.status(GROUP)["offsets"][0]["sequence"]
        _require(topic==len(events),"topic cursor does not cover complete release")
        evidence={"released_batches":released,"polls":reports,
            "restart_after_first_batch":True,"partial_row_waited":len(events)>first_count,
            "real_events":len(events),"topic_decisions":len(decisions),"topic_offset":topic,
            "source_checkpoint":{k:duplicate_checkpoint[k] for k in
                                  ("line_number","byte_offset","processed_count","duplicate_count","status")},
            "synthetic_schema_control":pause,"baseline_exact_payload_match":True,
            "elapsed_seconds":perf_counter()-start,"runtime_llm_calls":0,"external_actions":False,
            "late_real_events":0,"late_event_limit":"One release; no genuine late event-time observations.",
            "approval":"demonstration-only test fixture, not human/live approval"}
        _write(out/"stream-replay.json",evidence)
        _write(out/"observations.json",observed)
        return observed,evidence
    finally:
        event_store.close();state.close()


def run(archive: Path, out: Path, discovery_summary: Path | None = None) -> dict:
    out=out.resolve()
    out.mkdir(parents=True)
    events,profile=aggregate_batch(archive)
    _write(out/"source-profile.json",profile)
    ontology=source_ontology(profile,discovery_summary)
    _write(out/"ontology-result.json",ontology)
    observations,evidence=replay(events,out,archive)
    report,html=make_report(events,observations,profile,evidence)
    report["ontology"]=ontology
    _write(out/"review.json",report)
    (out/"review.html").write_text(add_dashboard_sections(html,ontology,evidence),encoding="utf-8")
    return {"source":profile,"review":{k:report["replay"][k] for k in
            ("observation_count","alert_count","observed_alert_rate","all_publisher_observations","abstentions")},
            "stream":{"baseline_exact_payload_match":evidence["baseline_exact_payload_match"],
                      "topic_decisions":evidence["topic_decisions"],
                      "elapsed_seconds":evidence["elapsed_seconds"],"runtime_llm_calls":0,
                      "external_actions":False},"report":str(out/"review.html")}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive",type=Path,required=True,help="complete GKG release zip (not profile sample)")
    parser.add_argument("--output",type=Path,required=True,help="new local output directory")
    parser.add_argument("--discovery-summary",type=Path,
                        help="optional source-bound prior staged ontology interpretation summary")
    args=parser.parse_args()
    print(json.dumps(run(args.archive,args.output,args.discovery_summary),indent=2,ensure_ascii=False))
