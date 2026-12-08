"""Synthetic two-topic EventListener acceptance demo using approved Reactions."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import inspect
from pathlib import Path
import tempfile
from typing import Any
from uuid import uuid4

from reflex.builder import BuilderSession
from reflex.contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from reflex.core.models.events import NativeEvent, ObservationEvent, stable_id
from reflex.core.storage import EventStore, StateStore
from reflex.event_listener import EventListener
from reflex.registry import FunctionRegistry, FunctionSpec
from reflex.runtime import ReactionRuntime, TransientReactionError
from reflex.streaming import AppendOnlyJsonlSource, IncrementalEventPull, StreamCheckpointStore, event_schema


PAYMENT_SAMPLE=Path(__file__).resolve().parents[2]/"examples/reflex-builder/conversational/payment-events.jsonl"


def _payment_events()->list[NativeEvent]:
    values=[52,49,420,46,62,53,400,51,46,55,70,430]
    start=datetime(2026,12,4,10,tzinfo=timezone.utc)
    return [NativeEvent(event_id=f"topic-payment-{index+1:03}",event_type="payment.review",
        event_time=start+timedelta(minutes=index*3),entity_ids=(f"account-{index%4+1}",),
        attributes={"amount":value,"status":"settled" if value<300 else "exception","exception_code":"" if value<300 else "REVIEW"},
        source="synthetic.payments",provenance={"fixture":"event-listener-demo"}) for index,value in enumerate(values)]


def _logistics_events()->list[NativeEvent]:
    values=[1,2,4,6,8,10,14,16,20,35,3,7]
    start=datetime(2026,12,4,11,tzinfo=timezone.utc)
    return [NativeEvent(event_id=f"topic-shipment-{index+1:03}",event_type="logistics.shipment",
        event_time=start+timedelta(minutes=index*4),entity_ids=(f"shipment-{index+1:03}",),
        attributes={"delay_hours":value,"route_id":f"route-{index%3+1}"},
        source="synthetic.logistics",provenance={"fixture":"event-listener-demo"}) for index,value in enumerate(values)]


def _logistics_reaction(training_values:list[float]):
    ordered=sorted(training_values);center=ordered[len(ordered)//2]
    deviations=sorted(abs(value-center) for value in ordered);mad=deviations[len(deviations)//2]
    scale=1.4826*mad if mad else max(max(ordered)-min(ordered),1.0)
    policy={"center":center,"mad":mad,"scale":scale,"multiplier":3.0,
        "threshold":center+3.0*scale,"fit_count":len(ordered),"labels_used":False}
    ref=FunctionRef(function_id="reflex.demo.logistics-delay",version="1",kind="lens")
    reaction=ReactionDefinition(reaction_id="reflex.demo.logistics-review",
        version="v1."+sha256(json.dumps(policy,sort_keys=True).encode()).hexdigest()[:12],
        subscriptions=("logistics.shipment",),nodes=(ReactionNode(node_id="delay-review",function=ref,
            accepts_event_types=("logistics.shipment",)),))
    registry=FunctionRegistry()
    def score(event:NativeEvent,_state:dict[str,Any]):
        observed=float(event.attributes["delay_hours"]);review=observed>policy["threshold"]
        return [ObservationEvent(event_id=stable_id(ref.ref,reaction.version,event.event_id),
            event_type="observation.logistics_review",event_time=event.event_time,
            entity_ids=event.entity_ids,source="reflex.event_listener_demo",
            parent_event_ids=(event.event_id,),causation_id=event.event_id,lens_id=ref.function_id,
            lens_version=ref.version,subject=event.event_id,payload={"review":review,
                "observed":observed,"threshold":policy["threshold"],
                "reason":"training-derived robust upper-tail delay","action":"review" if review else "record",
                "external_action_enabled":False})]
    registry.register(ref,score,description="Synthetic deterministic logistics review lens",
        provider="reflex.event_listener_demo",provider_version="1",
        artifact_digest=sha256((json.dumps(policy,sort_keys=True)+inspect.getsource(score)).encode()).hexdigest())
    return reaction,registry,policy


def _processor(root:Path,group:str,payment:BuilderSession,payment_reaction,logistics_reaction,
               logistics_registry,transient_failed:set[str]):
    folder=root/"consumers"/group;folder.mkdir(parents=True,exist_ok=True)
    events=EventStore(folder/"events.duckdb");state=StateStore(folder/"state.sqlite")
    payment_registry=payment.function_registry()
    if group=="reflex-review":
        function_ref=FunctionRef(function_id=payment.spec.function_ref.rsplit("@",1)[0],
            version=payment.spec.function_ref.rsplit("@",1)[1],kind="lens")
        registered=payment_registry.resolve(function_ref)
        def flaky(event,snapshot):
            if event.event_id=="topic-payment-001" and event.event_id not in transient_failed:
                transient_failed.add(event.event_id)
                raise TransientReactionError("synthetic one-time storage timeout")
            return registered.function(event,snapshot)
        replacement=FunctionRegistry()
        replacement.register(function_ref,flaky,description=registered.description,
            deterministic=registered.deterministic,provider=registered.provider,
            provider_version=registered.provider_version,artifact_digest=registered.artifact_digest)
        payment_registry=replacement
    pay_runtime=ReactionRuntime(events,state,payment_registry)
    log_runtime=ReactionRuntime(events,state,logistics_registry)
    return events,state,{(payment_reaction.reaction_id,payment_reaction.version):pay_runtime,
        (logistics_reaction.reaction_id,logistics_reaction.version):log_runtime}


def run(workspace:str|Path|None=None)->dict[str,Any]:
    output=Path(workspace or tempfile.mkdtemp(prefix="reflex-event-listener-")).expanduser().resolve()
    output.mkdir(parents=True,exist_ok=True)
    root=output/f"run-{uuid4().hex[:10]}";root.mkdir()
    payment=BuilderSession();payment.load_jsonl(PAYMENT_SAMPLE)
    payment.propose(domain="payment-exception",goal="Review unusually large payment amounts for human inspection.",
        rationale="Compare with historical payment amounts.",source_field="amount",review_rate=.1)
    approved_path=root/"approved-payment.json";payment.approve(approved_path)
    payment=BuilderSession.load_approved(approved_path);payment_reaction=payment.reaction();payment_registry=payment.function_registry()
    payments=_payment_events();logistics=_logistics_events()
    logistics_reaction,logistics_registry,logistics_policy=_logistics_reaction([0,1,2,3,4,5,6,7,8,9,10])
    payment_config=root/"payment-reaction-approval.json"
    payment_config.write_text(json.dumps({"approved":True,"review_only":True,"external_actions":False,
        "approved_by":"synthetic-reviewer","reaction":payment_reaction.model_dump(mode="json"),
        "runtime_artifact_sha256":payment_registry.artifact_digest(payment_reaction),
        "builder_config_sha256":sha256(approved_path.read_bytes()).hexdigest()},indent=2)+"\n")
    logistics_config=root/"logistics-reaction-approval.json"
    logistics_config.write_text(json.dumps({"approved":True,"review_only":True,"external_actions":False,
        "approved_by":"synthetic-reviewer","reaction":logistics_reaction.model_dump(mode="json"),
        "runtime_artifact_sha256":logistics_registry.artifact_digest(logistics_reaction),
        "policy":logistics_policy},indent=2)+"\n")
    broker=EventListener(root/"topics.sqlite")
    broker.subscribe("reflex-review",["payments","logistics"])
    broker.subscribe("payment-audit",["payments"])
    broker.subscribe("logistics-audit",["logistics"])
    for group in ("reflex-review","payment-audit"):
        broker.bind_approved_reaction(group,"payments","payment.review",payment_config,approved_by="synthetic-reviewer")
    for group in ("reflex-review","logistics-audit"):
        broker.bind_approved_reaction(group,"logistics","logistics.shipment",logistics_config,approved_by="synthetic-reviewer")
    groups={"reflex-review":["payments","logistics"],"payment-audit":["payments"],"logistics-audit":["logistics"]}
    handles={};transient_failed:set[str]=set();retry_evidence={}
    for group in groups:
        handles[group]=_processor(root,group,payment,payment_reaction,logistics_reaction,logistics_registry,transient_failed)
    heldback={"payments":payments,"logistics":logistics};publish_batches=[];poll_batches={group:[] for group in groups}
    for start in range(0,12,4):
        published=[]
        for topic in ("payments","logistics"):
            for event in heldback[topic][start:start+4]:published.append(broker.publish(topic,event))
        publish_batches.append(published)
        for group in groups:
            poll_batches[group].append(broker.poll(group,handles[group][2],limit=20,max_attempts=3))
        if start==0:
            first=poll_batches["reflex-review"][-1]
            offsets={row["topic"]:row["sequence"] for row in first["offsets"]}
            retry_evidence={"first_error":first["errors"][0] if first["errors"] else None,
                "processed_despite_payment_failure":first["processed"],
                "payment_offset_held":offsets.get("payments")==0,
                "logistics_offset_advanced":offsets.get("logistics",0)>0,
                "other_topics_continued":first["processed"]>0}
        if start==0:
            # Close and recreate each process's event/state stores and broker handle.
            for events,state,_ in handles.values():events.close();state.close()
            broker=EventListener(root/"topics.sqlite")
            handles={group:_processor(root,group,payment,payment_reaction,logistics_reaction,logistics_registry,transient_failed)
                for group in groups}
    duplicate_publish=broker.publish("payments",payments[0])
    # Duplicate publication is suppressed at topic-log ingress; independent groups retain their own offsets.
    for group in groups:
        poll_batches[group].append(broker.poll(group,handles[group][2],limit=20,max_attempts=3))
    # Independent batch decisions use approved deterministic scoring without topic or offset state.
    baseline={"payments":{event.event_id:payment.score_new(event.model_dump(mode="json"))["is_anomaly"] for event in payments},
        "logistics":{event.event_id:float(event.attributes["delay_hours"])>logistics_policy["threshold"] for event in logistics}}
    decisions={group:broker.decisions(group) for group in groups}
    primary={row["event_id"]:bool(row["result"]["review"]) for row in decisions["reflex-review"]}
    primary_baseline={**baseline["payments"],**baseline["logistics"]}
    batch_match=primary==primary_baseline
    independent_payment={row["event_id"]:bool(row["result"]["review"]) for row in decisions["payment-audit"]}
    independent_match=independent_payment==baseline["payments"]
    report={"status":"complete","workspace":str(root),"provider_calls_runtime":0,"external_actions":False,
        "topics":broker.status()["topics"],"consumers":broker.status()["consumer_groups"],
        "subscriptions":groups,"published_batches":[{"payments":4,"logistics":4} for _ in range(3)],
        "transient_failure_retry":retry_evidence,"runtime_restart_after_batch":1,
        "duplicate_publish":duplicate_publish,"primary_processed":len(primary),
        "primary_decisions":decisions["reflex-review"],
        "primary_batch_baseline_match":batch_match,"payment_audit_processed":len(independent_payment),
        "payment_audit_baseline_match":independent_match,
        "logistics_audit_processed":len(decisions["logistics-audit"]),
        "bindings":{group:[binding.model_dump(mode="json") for binding in broker.bindings(group)] for group in groups},
        "quarantine":broker.quarantined(),
        "reaction_versions":{"payment":payment_reaction.version,"logistics":logistics_reaction.version},
        "logistics_policy":logistics_policy,"review_counts":{
            group:sum(bool(item["result"]["review"]) for item in rows) for group,rows in decisions.items()},
        "evidence_ledgers":{group:str(root/"consumers"/group/"events.duckdb") for group in groups},
        "topic_store":str(root/"topics.sqlite"),
        "limitations":"Synthetic local SQLite topic log. It demonstrates approved typed routing, independent group offsets, bounded transient retry, crash recovery, and deterministic review Reactions; it is not a Kafka broker, multi-host service, or production throughput result."}
    report_path=root/"listener-report.json";report["report"]=str(report_path)
    report_path.write_text(json.dumps(report,indent=2,default=str)+"\n",encoding="utf-8")
    for events,state,_ in handles.values():events.close();state.close()
    return report


def run_append_only_stream(workspace:str|Path|None=None)->dict[str,Any]:
    """Release staged JSONL arrivals through the source adapter and topic listener."""
    output=Path(workspace or tempfile.mkdtemp(prefix="reflex-listener-stream-" )).expanduser().resolve()
    output.mkdir(parents=True,exist_ok=True)
    root=output/f"stream-{uuid4().hex[:10]}";root.mkdir()
    builder=BuilderSession();builder.load_jsonl(PAYMENT_SAMPLE)
    builder.propose(domain="payment-exception",goal="Review unusually large payment amounts for human inspection.",
        rationale="Compare with historical payment amounts.",source_field="amount",review_rate=.1)
    builder_path=root/"builder-approved.json";builder.approve(builder_path)
    builder=BuilderSession.load_approved(builder_path)
    reaction=builder.reaction().model_copy(update={"max_retries":0})
    registry=builder.function_registry()
    config=root/"reaction-approval.json"
    config.write_text(json.dumps({"approved":True,"review_only":True,"external_actions":False,
        "reaction":reaction.model_dump(mode="json"),
        "runtime_artifact_sha256":registry.artifact_digest(reaction)},indent=2)+"\n")
    listener_path=root/"listener.sqlite";broker=EventListener(listener_path)
    broker.subscribe("stream-review",["payments"])
    broker.bind_approved_reaction("stream-review","payments","payment.review",config,approved_by="synthetic-reviewer")
    source_path=root/"held-back-payments.jsonl";source_path.touch()
    source_id="heldback-payments"
    checkpoints=StreamCheckpointStore(root/"stream-cursors.sqlite")
    events=_payment_events()
    source=AppendOnlyJsonlSource(source_id,source_path)
    state_paths=root/"stream-review"
    checkpoints.register(agent_id="stream-demo",source_id=source_id,source_path=str(source_path.resolve()),
        config_path=str(config.resolve()),sample_path=str(PAYMENT_SAMPLE.resolve()),profile="payment-exception",
        agent_version=str(builder.spec.version),config_sha256=sha256(config.read_bytes()).hexdigest(),
        event_ledger_path=str(state_paths/"events.duckdb"),runtime_state_path=str(state_paths/"state.sqlite"),
        proposed_schema=event_schema(events[0]))
    status=checkpoints.get("stream-demo",source_id)
    checkpoints.approve_schema("stream-demo",source_id,status["pending_schema_sha256"],"Reviewed normalized event envelope")
    failed_once:set[str]=set()

    def make_runtime():
        folder=state_paths;folder.mkdir(parents=True,exist_ok=True)
        event_store=EventStore(status["event_ledger_path"]);state_store=StateStore(status["runtime_state_path"])
        base_registry=builder.function_registry()
        ref=reaction.nodes[0].function;entry=base_registry.resolve(ref)
        def flaky(event,snapshot):
            if event.event_id=="topic-payment-001" and event.event_id not in failed_once:
                failed_once.add(event.event_id)
                raise TransientReactionError("synthetic temporary stream consumer failure")
            return entry.function(event,snapshot)
        functions=FunctionRegistry()
        functions.register(ref,flaky,description=entry.description,deterministic=entry.deterministic,
            provider=entry.provider,provider_version=entry.provider_version,artifact_digest=entry.artifact_digest)
        runtime=ReactionRuntime(event_store,state_store,functions)
        return event_store,state_store,runtime

    event_store,state_store,runtime=make_runtime()
    def dispatch(event:NativeEvent):
        broker.publish("payments",event)
        result=broker.poll("stream-review",{(reaction.reaction_id,reaction.version):runtime},max_attempts=4)
        decision=next((row["result"] for row in broker.decisions("stream-review") if row["event_id"]==event.event_id),None)
        if decision is None:
            raise RuntimeError("topic listener has no committed decision yet: "+json.dumps(result.get("errors",[])))
        return {"review":decision.get("review"),"listener_decision":decision,"external_actions":False},bool(result["recovered_saved_runs"])

    def pull():
        live_source=AppendOnlyJsonlSource(source_id,source_path)
        return IncrementalEventPull(live_source,StreamCheckpointStore(root/"stream-cursors.sqlite"),"stream-demo",dispatch).poll(limit=20)

    reports=[];released_batches=[]
    try:
        for batch_no,start in enumerate(range(0,len(events),4),start=1):
            batch=events[start:start+4]
            with source_path.open("ab") as target:
                for item in batch:target.write((json.dumps(item.model_dump(mode="json"),separators=(",",":"))+"\n").encode())
            released_batches.append({"batch":batch_no,"released":len(batch)})
            current=pull();reports.append(current)
            if batch_no==1:
                # The source cursor did not move on the failed delivery. Retry
                # after closing and rebuilding all delivery handles.
                if current["cursor_line"]!=0:raise AssertionError("failed listener delivery advanced the source cursor")
                event_store.close();state_store.close()
                broker=EventListener(listener_path)
                event_store,state_store,runtime=make_runtime()
                reports.append(pull())
    finally:
        event_store.close();state_store.close()
    decisions=broker.decisions("stream-review")
    actual={row["event_id"]:row["result"]["review"] for row in decisions}
    baseline={item.event_id:bool(builder.score_new(item.model_dump(mode="json"))["is_anomaly"]) for item in events}
    status=checkpoints.get("stream-demo",source_id)
    topic_status=broker.status("stream-review")
    report={"result":"ok","source_adapter":"AppendOnlyJsonlSource JSONL",
        "topic":"payments","consumer_group":"stream-review","released_batches":released_batches,
        "poll_results":reports,"source_checkpoint":{"line_number":status["line_number"],"byte_offset":status["byte_offset"],
            "processed_count":status["processed_count"],"duplicate_count":status["duplicate_count"],"status":status["status"]},
        "topic_decisions":len(decisions),"topic_offset":topic_status["offsets"][0]["sequence"],
        "duplicate_publishes":broker.status()["topics"][0]["duplicate_publishes"],
        "baseline_matches":actual==baseline,"review_count":sum(bool(value) for value in actual.values()),
        "runtime_model_calls":0,"external_actions":False,"workspace":str(root),
        "limitations":"Controlled synthetic staged arrivals through the local append-only JSONL adapter and SQLite topic log; not an external live feed or Kafka service."}
    report_path=root/"append-only-listener-report.json";report["report"]=str(report_path)
    report_path.write_text(json.dumps(report,indent=2,default=str)+"\n")
    return report


def main(argv:list[str]|None=None)->int:
    import argparse
    parser=argparse.ArgumentParser(prog="reflex listener",description="Local durable topic listener demo")
    sub=parser.add_subparsers(dest="action",required=True)
    demo=sub.add_parser("demo",help="publish synthetic payment and logistics topics and run approved Reactions")
    demo.add_argument("--workspace",type=Path)
    stream=sub.add_parser("stream-demo",help="release held-back JSONL events through the source adapter and approved topic listener")
    stream.add_argument("--workspace",type=Path)
    case_demo=sub.add_parser("case-demo",help="release held-back activities, assemble explicit cases and review completions")
    case_demo.add_argument("--workspace",type=Path)
    init=sub.add_parser("case-init",help="register an explicitly approved bounded case intake")
    init.add_argument("--listener-db",type=Path,required=True)
    init.add_argument("--config",type=Path,required=True)
    init.add_argument("--approved-by",required=True)
    for action in ("case-poll","case-status"):
        case=sub.add_parser(action,help="consume or inspect a durable case intake")
        case.add_argument("--listener-db",type=Path,required=True)
        case.add_argument("--intake-id",required=True)
        if action=="case-poll":case.add_argument("--limit",type=int,default=100)
    args=parser.parse_args(argv)
    if args.action=="case-demo":
        from reflex.case_intake_demo import run as run_case_demo
        result=run_case_demo(args.workspace)
        print(json.dumps({key:result[key] for key in (
            "status","workspace","release_batches","completed_cases","review_count",
            "duplicate_publish","case_intake_status","batch_match","runtime_model_calls",
            "external_actions","report")},indent=2))
        return 0 if result["status"]=="complete" else 1
    if args.action in {"case-init","case-status","case-poll"}:
        from reflex.case_intake import CaseIntake, CaseIntakeConfig
        listener=EventListener(args.listener_db)
        if args.action=="case-init":
            config=CaseIntakeConfig.model_validate_json(args.config.read_bytes())
            result=CaseIntake.approve(listener,config,approved_by=args.approved_by).status()
        else:
            intake=CaseIntake(listener,args.intake_id)
            result=intake.poll(limit=args.limit) if args.action=="case-poll" else intake.status()
        print(json.dumps(result,indent=2))
        return 1 if result.get("paused") else 0
    if args.action=="stream-demo":
        result=run_append_only_stream(args.workspace)
        print(json.dumps({"result":result["result"],"released_batches":result["released_batches"],
            "source_checkpoint":result["source_checkpoint"],"topic_decisions":result["topic_decisions"],
            "topic_offset":result["topic_offset"],"duplicate_publishes":result["duplicate_publishes"],
            "baseline_matches":result["baseline_matches"],"runtime_model_calls":0,
            "external_actions":False,"report":result["report"]},indent=2))
        return 0
    result=run(args.workspace)
    print(json.dumps({"status":result["status"],"workspace":result["workspace"],
        "topics":result["topics"],"subscriptions":result["subscriptions"],
        "transient_failure_retry":result["transient_failure_retry"],
        "runtime_restart_after_batch":result["runtime_restart_after_batch"],
        "duplicate_publish":result["duplicate_publish"],"primary_processed":result["primary_processed"],
        "primary_batch_baseline_match":result["primary_batch_baseline_match"],
        "payment_audit_processed":result["payment_audit_processed"],
        "payment_audit_baseline_match":result["payment_audit_baseline_match"],
        "logistics_audit_processed":result["logistics_audit_processed"],
        "review_counts":result["review_counts"],"runtime_model_calls":0,
        "external_actions":False,"report":result["report"]},indent=2))
    return 0


if __name__=="__main__":raise SystemExit(main())
