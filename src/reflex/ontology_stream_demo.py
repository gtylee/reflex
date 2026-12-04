"""Synthetic unfamiliar-dataset acceptance run for ontology plus event intake.

This is an experiment fixture. It deliberately uses a scripted authoring test
double so the acceptance run is reproducible offline and makes no model calls.
All feature extraction, ontology validation, Reaction scoring, evidence writes,
and durable source checkpoints use the same reusable REFLEX components as the
regular ontology and stream commands.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
from typing import Any
from uuid import uuid4

from reflex.core.models.events import NativeEvent, stable_id
from reflex.core.storage import EventStore, StateStore
from reflex.ontology_cli import (_build_event_rows, _fit_signal, _reaction, approve, prepare)
from reflex.ontology_discovery import OntologyProposal, canonical_digest
from reflex.ontology_sources import profile_sources
from reflex.streaming import AppendOnlyJsonlSource, IncrementalEventPull, StreamCheckpointStore, event_schema


GOAL = "Review shipments with unusually large delivery delays and show their carrier service context."
CLARIFICATION = ("delay_amount is measured in hours; positive values mean delivery occurred after the promise. "
    "carrier_code identifies a carrier. The carrier file has one row per carrier and each carrier can have many shipments. "
    "Please use the measured shipment-to-carrier overlap only as evidence for this human-confirmed meaning.")


class LogisticsAuthoringDouble:
    """Offline authoring fixture that surfaces a question until clarified."""
    def __init__(self):
        self.calls = 0
        self.questions = ["The profile has no unit evidence for delay_amount. Is it hours or days?",
            "carrier_code overlaps with carriers.carrier_code; does this mean many shipments per carrier?"]

    def provider_metadata(self):
        return {"provider": "scripted-deterministic-test-double", "model": "logistics-fixture-v1",
                "calls_used": self.calls, "total_tokens": None, "external_calls": 0}

    def reply(self, messages):
        self.calls += 1
        prompt = messages[-1]["content"]
        if "Human clarification, if provided: (none)" in prompt:
            return json.dumps({"ontology_id":"logistics-shipment-review","ontology_version":"1",
                "entities":[],"derived_measures":[],"relationships":[],"open_questions":self.questions})
        catalog = json.loads(prompt.split("Source catalog and sampled statistics (no raw record values; compact and focus fields only): ",1)[1])
        hypothesis = next(item for item in catalog["relationship_hypotheses"]
            if item["from_table"] == "shipments" and item["from_field"] == "carrier_code"
            and item["to_table"] == "carriers" and item["to_field"] == "carrier_code")
        return json.dumps({"ontology_id":"logistics-shipment-review","ontology_version":"1",
            "entities":[
                {"entity_id":"shipment","label":"Shipment","source_table":"shipments",
                 "table_evidence":"Source table name and shipment-level identifiers and delivery fields.",
                 "fields":{
                    "id":{"source_field":"shipment_id","meaning":"shipment identity","evidence":"unique shipment_id field in the source profile"},
                    "carrier_key":{"source_field":"carrier_code","meaning":"carrier reference","evidence":"sample overlap with unique carrier rows; business meaning confirmed in operator clarification"},
                    "delay":{"source_field":"delay_amount","meaning":"hours late against promised delivery","evidence":"operator clarification supplies hours and positive means late"},
                    "promised_at":{"source_field":"promised_delivery_at","meaning":"promised delivery timestamp","evidence":"ISO timestamp parsing evidence and field name"}}},
                {"entity_id":"carrier","label":"Carrier","source_table":"carriers",
                 "table_evidence":"Source table name and unique carrier_code profile.",
                 "fields":{
                    "id":{"source_field":"carrier_code","meaning":"carrier identity","evidence":"unique carrier_code in carrier rows and operator clarification"},
                    "service_band":{"source_field":"service_band","meaning":"carrier service band","evidence":"physical categorical field in carrier profile"}}}],
            "derived_measures":[],"relationships":[{"relationship_id":"shipment-carrier",
                "from_entity":"shipment","from_semantic_field":"carrier_key","to_entity":"carrier",
                "to_semantic_field":"id","hypothesis_id":hypothesis["hypothesis_id"],
                "meaning":"Shipment references a carrier; one carrier may serve many shipments.",
                "evidence":"measured overlap and target uniqueness support the cardinality hypothesis; operator clarified semantics"}],
            "open_questions":[]})


def _write_csv(path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader(); writer.writerows(rows)


def _source_rows(root: Path) -> tuple[Path, Path, Path, Path, Path]:
    source = root / "source"; arrivals = root / "arrivals"; labels = root / "evaluator-only"
    source.mkdir(parents=True, exist_ok=True); arrivals.mkdir(exist_ok=True); labels.mkdir(exist_ok=True)
    carriers = [{"carrier_code":f"C{i:02}","service_band":["standard","express"][i%2]} for i in range(1,5)]
    _write_csv(source/"carriers.csv",["carrier_code","service_band"],carriers)
    train = []
    base_time=datetime(2026,8,1,9,tzinfo=timezone.utc)
    for i in range(80):
        delay = [10,12,14,16][(i//10)%4] if i%10==9 else [0,1,2,3,4][i%5]
        promised=base_time+timedelta(hours=i*3)
        train.append({"shipment_id":f"S{i+1:04}","carrier_code":f"C{i%4+1:02}",
            "delay_amount":delay,"promised_delivery_at":promised.isoformat().replace("+00:00","Z")})
    _write_csv(source/"shipments.csv",["shipment_id","carrier_code","delay_amount","promised_delivery_at"],train)
    delay_values=[0,1,2,3,4,5,6,7,8,9,10,12,14,16,2,3,5,8,11,13,0,4,9,15]
    hold=[]; truth=[]
    for i,delay in enumerate(delay_values,1):
        promised=base_time+timedelta(days=40,hours=i*2)
        row={"shipment_id":f"H{i:04}","carrier_code":f"C{i%4+1:02}","delay_amount":delay,
            "promised_delivery_at":promised.isoformat().replace("+00:00","Z")}
        hold.append(row); truth.append({"shipment_id":row["shipment_id"],"severe_delay":delay>=10})
    hold_file=arrivals/"shipments.csv"
    _write_csv(hold_file,["shipment_id","carrier_code","delay_amount","promised_delivery_at"],hold)
    labels_file=labels/"holdback-labels.csv"; _write_csv(labels_file,["shipment_id","severe_delay"],truth)
    return source/"shipments.csv",source/"carriers.csv",hold_file,labels_file,source/"carriers.csv"


def _mapping(bundle, proposal):
    return _build_event_rows(bundle, proposal, relationship_id=proposal.relationships[0].relationship_id,
        signal_entity="shipment", signal_semantic="delay", time_semantic="promised_at", id_semantic="id")


def run(workspace: str | Path | None = None) -> dict[str, Any]:
    output_root=Path(workspace or tempfile.mkdtemp(prefix="reflex-logistics-stream-")).expanduser().resolve()
    output_root.mkdir(parents=True,exist_ok=True)
    root=output_root/ f"run-{uuid4().hex[:10]}"
    root.mkdir()
    train_shipments,carrier_file,holdout_file,label_file,_=_source_rows(root)
    source_paths=[str(train_shipments),str(carrier_file)]
    model=LogisticsAuthoringDouble()
    catalog=profile_sources(source_paths,sample_limit=1000).catalog
    unit_field=next(field for table in catalog.tables if table.name=="shipments" for field in table.fields if field.name=="delay_amount")
    relationship=next(item for item in catalog.relationship_hypotheses if item.from_table=="shipments"
        and item.from_field=="carrier_code" and item.to_table=="carriers" and item.to_field=="carrier_code")
    clarification_question={"questions":model.questions,"profile_evidence":{"delay_amount_type":unit_field.inferred_type,
        "delay_amount_unit_hint":unit_field.unit_hint,"delay_amount_unit_evidence":unit_field.unit_evidence,
        "carrier_hypothesis":relationship.model_dump(mode="json")}}
    attempt_workspace=root/"ontology-initial-attempt"
    args=argparse.Namespace(source=source_paths,sample_limit=1000,workspace=str(attempt_workspace),goal=GOAL,
        proposal_file=None,clarification="",provider="codex",model="scripted-test-double",api_timeout=1,
        signal_entity="shipment",signal_semantic="delay",time_semantic="promised_at",id_semantic="id",
        relationship_id="shipment-carrier",multiplier=3.0,reference=None)
    try:
        prepare(args,model=model)
        raise AssertionError("unclarified ontology should not stage")
    except ValueError as error:
        if "clarification required" not in str(error): raise
        clarification_question["staged"] = False
        clarification_question["rejection"] = str(error)
    # The test double returns the schema-grounded map after the explicit operator clarification.
    args.workspace=str(root/"ontology")
    args.clarification=CLARIFICATION
    authoring=prepare(args,model=model)
    ontology_dir=root/"ontology"
    approved=approve(ontology_dir)
    candidate=json.loads((ontology_dir/"candidate.json").read_text())
    proposal=OntologyProposal.model_validate(candidate["ontology"])
    train_bundle=profile_sources(source_paths,sample_limit=1000)
    training_rows=_mapping(train_bundle,proposal)
    policy=candidate["policy"]
    reaction,registry=_reaction(policy,candidate["ontology_sha256"])
    candidate["approval_record"]=approved
    approved_copy=root/"approved-ontology-v1.json"; approved_copy.write_text(json.dumps(candidate,indent=2)+"\n")
    # A compatible reviewer calibration proposal is staged from training only. V1 remains pinned to intake.
    v2_fit_count=int(candidate["split"]["training"])
    v2_policy=_fit_signal(training_rows[:v2_fit_count],2.5)
    v2_reaction,_=_reaction(v2_policy,candidate["ontology_sha256"])
    revision={"status":"staged","version":"ontology-v2-compatible-calibration",
        "based_on_approved_version":candidate["version"],"reaction_version":v2_reaction.version,
        "reviewer_context":"For a reviewer-requested sensitivity check, compare a 2.5 robust-scale multiplier using fit data only.",
        "policy":v2_policy,"replay":{"training_rows":v2_fit_count,"labels_used":False},
        "active":False,"approval_required":True}
    (root/"ontology-compatible-revision-v2.json").write_text(json.dumps(revision,indent=2)+"\n")

    # Materialize arrivals with the approved semantic mapping; labels remain in a separate evaluator-only file.
    arrivals_bundle=profile_sources([str(holdout_file),str(carrier_file)],sample_limit=1000)
    arrivals=_mapping(arrivals_bundle,proposal)
    arrivals_by_id={str(meta["source_record_id"]):(event,meta) for event,meta in arrivals}
    labels={row["shipment_id"]:row["severe_delay"] in (True,"True","true","1")
        for row in csv.DictReader(label_file.open(encoding="utf-8"))}
    # Append in arrival order, with one earlier-arriving shipment delivered last.
    ordered=[event for event,_ in arrivals]
    late=ordered.pop(5); ordered.append(late)
    feature_file=root/"incoming-logistics.jsonl"; feature_file.write_bytes(b"")
    stream_root=root/".stream"; stream_root.mkdir()
    ledger_path=stream_root/"events.duckdb"; state_path=stream_root/"state.sqlite"
    checkpoint=StreamCheckpointStore(stream_root/"checkpoints.sqlite")
    training_sample=training_rows[0][0]
    agent_id="ontology-logistics"; source_id="logistics-arrivals"
    checkpoint.register(agent_id=agent_id,source_id=source_id,source_path=str(feature_file.resolve()),
        config_path=str(approved_copy),sample_path=str(train_shipments),profile="ontology-logistics",
        agent_version=candidate["version"],config_sha256=hashlib.sha256(approved_copy.read_bytes()).hexdigest(),
        event_ledger_path=str(ledger_path),runtime_state_path=str(state_path),proposed_schema=event_schema(training_sample))
    pending=checkpoint.get(agent_id,source_id)
    checkpoint.approve_schema(agent_id,source_id,pending["pending_schema_sha256"],
        "Approved ontology-mapped shipment event fields")
    event_store=EventStore(ledger_path); state_store=StateStore(state_path)
    from reflex.runtime import ReactionRuntime
    runtime=ReactionRuntime(event_store,state_store,registry)
    def process(event):
        run_id=stable_id("reflex-run",reaction.reaction_id,reaction.version,event.event_id,"live")
        reused=state_store.get("execution","run:"+run_id) is not None
        result=runtime.process(event,reaction)
        if result.status!="succeeded": raise RuntimeError("ontology Reaction failed: "+"; ".join(result.errors))
        observations=[row for row in event_store.all_events() if row.event_kind=="observation" and row.parent_event_ids==(event.event_id,)]
        if not observations: raise RuntimeError("ontology Reaction emitted no observation")
        finding=observations[-1]
        return {"reaction_run_id":result.run_id,"observation_event_id":finding.event_id,
            "review":finding.payload["review"],"threshold":finding.payload["threshold"],
            "observed":finding.payload["observed"],"action":finding.payload["action"],
            "ontology_version":candidate["version"],"external_action_enabled":False},reused
    pull=IncrementalEventPull(AppendOnlyJsonlSource(source_id,feature_file),checkpoint,agent_id,process)
    batches=[]
    # 24 held-back rows delivered in three batches of 8. No labels enter the runtime.
    for start in range(0,len(ordered),8):
        with feature_file.open("ab") as stream:
            for event in ordered[start:start+8]: stream.write(event.model_dump_json().encode()+b"\n")
        batches.append(pull.poll(limit=20))
        if start == 0:
            event_store.close(); state_store.close()
            event_store=EventStore(ledger_path); state_store=StateStore(state_path)
            runtime=ReactionRuntime(event_store,state_store,registry)
    # Restart the processor/runtime from the durable ledger and retry an identical source event.
    event_store.close(); state_store.close()
    event_store=EventStore(ledger_path); state_store=StateStore(state_path); runtime=ReactionRuntime(event_store,state_store,registry)
    with feature_file.open("ab") as stream: stream.write(ordered[0].model_dump_json().encode()+b"\n")
    duplicate=IncrementalEventPull(AppendOnlyJsonlSource(source_id,feature_file),checkpoint,agent_id,process).poll()
    final_state=checkpoint.get(agent_id,source_id)
    # Batch baseline is a fresh Reaction runtime over the same approved reaction and feature events.
    baseline_ledger=EventStore(stream_root/"batch-baseline.duckdb")
    baseline_state=StateStore(stream_root/"batch-baseline.sqlite")
    baseline_runtime=ReactionRuntime(baseline_ledger,baseline_state,registry)
    baseline={}
    for event in arrivals:
        source_event=event[0]
        run_result=baseline_runtime.process(source_event,reaction)
        finding=next(item for item in baseline_ledger.all_events() if item.event_kind=="observation" and item.parent_event_ids==(source_event.event_id,))
        baseline[source_event.event_id]=bool(finding.payload["review"])
    with closing(checkpoint.connect()) as db:
        stored={row["event_id"]:json.loads(row["decision_json"])["review"] for row in db.execute(
            "SELECT event_id,decision_json FROM stream_seen WHERE agent_id=? AND source_id=?",(agent_id,source_id)).fetchall()}
    predicted={event.event_id:stored[event.event_id] for event,_meta in arrivals}
    truth={event.event_id:labels[str(meta["source_record_id"])] for event,meta in arrivals}
    tp=sum(predicted[key] and truth[key] for key in truth); fp=sum(predicted[key] and not truth[key] for key in truth)
    fn=sum(not predicted[key] and truth[key] for key in truth); tn=sum(not predicted[key] and not truth[key] for key in truth)
    metrics={"rows":len(truth),"tp":tp,"fp":fp,"fn":fn,"tn":tn,
        "precision":tp/(tp+fp) if tp+fp else 0.0,"recall":tp/(tp+fn) if tp+fn else 0.0,
        "false_positive_rate":fp/(fp+tn) if fp+tn else 0.0}
    # Add an incompatible row to demonstrate fail-closed schema review while v1 remains active.
    changed=json.loads(ordered[-1].model_dump_json()); changed["event_id"]="H-SCHEMA-CHANGE"
    changed["attributes"]["weather_delay_code"]="WX"
    with feature_file.open("ab") as stream: stream.write(json.dumps(changed,separators=(",",":")).encode()+b"\n")
    schema_pause=IncrementalEventPull(AppendOnlyJsonlSource(source_id,feature_file),checkpoint,agent_id,process).poll()
    event_store.close();state_store.close();baseline_ledger.close();baseline_state.close()
    result={"status":"complete","workspace":str(root),"provider":{"name":"scripted deterministic test double",
        "calls":model.calls,"real_llm_calls":0,"paid_api_calls":0},"goal":GOAL,
        "clarification_exchange":clarification_question|{"human_clarification":CLARIFICATION},
        "profile_evidence":{"tables":[{"name":t.name,"rows":t.sampled_rows,"fields":len(t.fields)} for t in catalog.tables],
            "delay_amount":{"type":unit_field.inferred_type,"unit_hint":unit_field.unit_hint,"unit_evidence":unit_field.unit_evidence},
            "relationship":relationship.model_dump(mode="json")},
        "semantic_mapping":authoring["mapping"],"approval":approved,"reaction_version":reaction.version,
        "training_events":len(training_rows),"training_split":candidate["split"],
        "approved_policy":policy,"training_labels_used":False,
        "heldback_events":len(arrivals),"released_batch_counts":[p["processed"] for p in batches],
        "runtime_restarted_after_batch":1,
        "duplicate_retry":duplicate,"late_arrival_count":final_state["late_count"],
        "batch_decisions_match":all(stored.get(key)==value for key,value in baseline.items()),
        "label_metrics":metrics,"revision_v2":revision,"serving_version_during_revision":candidate["version"],
        "schema_change_review":schema_pause,"final_stream_status":checkpoint.get(agent_id,source_id)["status"],
        "runtime_model_calls":0,"external_actions":False,
        "limitations":"Synthetic workload and scripted authoring test double; labels are generated independently for demonstration, not a real logistics validation."}
    result["artifacts"]={"candidate":str(ontology_dir/"candidate.json"),"approved_v1":str(approved_copy),
        "staged_revision_v2":str(root/"ontology-compatible-revision-v2.json"),
        "heldback_features":str(holdout_file),"evaluator_labels_separate":str(label_file),
        "intake_jsonl":str(feature_file),"stream_checkpoints":str(stream_root/"checkpoints.sqlite"),
        "report":str(root/"acceptance-report.json")}
    report=root/"acceptance-report.json"; report.write_text(json.dumps(result,indent=2,default=str)+"\n")
    return result


def main(argv: list[str] | None = None) -> int:
    parser=argparse.ArgumentParser(prog="reflex ontology stream-demo",
        description="Run an offline ontology-to-incremental-stream logistics acceptance example")
    parser.add_argument("--workspace",type=Path)
    args=parser.parse_args(argv)
    result=run(args.workspace)
    print(json.dumps({"status":result["status"],"workspace":result["workspace"],
        "authoring_test_double_calls":result["provider"]["calls"],"approved_reaction":result["reaction_version"],
        "goal":result["goal"],"clarification_questions":result["clarification_exchange"]["questions"],
        "human_clarification":result["clarification_exchange"]["human_clarification"],
        "profile_evidence":result["profile_evidence"],"semantic_mapping":result["semantic_mapping"],
        "approval":result["approval"],"training_split":result["training_split"],
        "approved_threshold":result["approved_policy"]["threshold"],
        "holdback_rows":result["heldback_events"],"released_batches":result["released_batch_counts"],
        "runtime_restarted_after_batch":result["runtime_restarted_after_batch"],
        "batch_decisions_match":result["batch_decisions_match"],"label_metrics":result["label_metrics"],
        "duplicate_count":result["duplicate_retry"]["duplicates"],"late_arrivals":result["late_arrival_count"],
        "schema_change_status":result["schema_change_review"]["status"],
        "compatible_revision_status":result["revision_v2"]["status"],
        "serving_version_during_revision":result["serving_version_during_revision"],
        "runtime_model_calls":0,"external_actions":False,
        "report":result["artifacts"]["report"]},indent=2))
    return 0


if __name__=="__main__": raise SystemExit(main())
