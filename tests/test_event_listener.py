from datetime import datetime, timezone
import json
import os
import time

import pytest

from reflex.contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from reflex.core.models.events import NativeEvent, ObservationEvent, stable_id
from reflex.core.storage import EventStore, StateStore
from reflex.event_listener import ConsumerGroupBusyError, EventListener
from reflex.event_listener_demo import run
from reflex.registry import FunctionRegistry
from reflex.runtime import ReactionRuntime, TransientReactionError


def event(event_id="evt-1", amount=10):
    return NativeEvent(event_id=event_id,event_type="payment.review",event_time=datetime(2026,12,4,tzinfo=timezone.utc),
        attributes={"amount":amount})


def approved_runtime(tmp_path, *, behavior=None, version="1"):
    reaction=ReactionDefinition(reaction_id="test.payment.review",version=version,
        subscriptions=("payment.review",),nodes=(ReactionNode(node_id="review",
        function=FunctionRef(function_id="test.payment.lens",version="1",kind="lens"),
        accepts_event_types=("payment.review",)),))
    registry=FunctionRegistry()
    def review(source,_state):
        if behavior: behavior(source)
        flagged=float(source.attributes["amount"])>50
        return [ObservationEvent(event_id=stable_id("test-observation",reaction.version,source.event_id),
            event_type="observation.test_review",event_time=source.event_time,entity_ids=source.entity_ids,
            source="test",parent_event_ids=(source.event_id,),lens_id="test.payment.review.lens",lens_version="1",
            subject=source.event_id,payload={"review":flagged,"action":"review" if flagged else "record"})]
    registry.register(reaction.nodes[0].function,review,provider="test",provider_version="1")
    config=tmp_path/f"approved-{version}.json"
    config.write_text(json.dumps({"approved":True,"review_only":True,"external_actions":False,
        "reaction":reaction.model_dump(mode="json")},indent=2)+"\n")
    return reaction,registry,config


def bind(listener,group,topic,reaction,config):
    listener.subscribe(group,[topic])
    return listener.bind_approved_reaction(group,topic,"payment.review",config,approved_by="test-reviewer")


def make_runtime(reaction,registry,ledger,state):
    return ReactionRuntime(EventStore(ledger),StateStore(state),registry)


def test_listener_routes_with_persisted_bindings_and_independent_offsets(tmp_path):
    listener=EventListener(tmp_path/"topics.sqlite")
    reaction,registry,config=approved_runtime(tmp_path)
    bind(listener,"payments-main","payments",reaction,config)
    bind(listener,"payments-audit","payments",reaction,config)
    item=event()
    listener.publish("payments",item)
    runtimes={("test.payment.review","1"):make_runtime(reaction,registry,tmp_path/"main.duckdb",tmp_path/"main.sqlite")}
    result=listener.poll("payments-main",runtimes)
    assert result["processed"]==1
    assert listener.status("payments-main")["offsets"][0]["sequence"]>0
    assert listener.status("payments-audit")["offsets"][0]["sequence"]==0
    audit_runtime={("test.payment.review","1"):make_runtime(reaction,registry,tmp_path/"audit.duckdb",tmp_path/"audit.sqlite")}
    assert listener.poll("payments-audit",audit_runtime)["processed"]==1
    decision=listener.decisions("payments-main")[0]
    assert decision["result"]["config_sha256"]==listener.bindings("payments-main")[0].config_sha256
    assert decision["result"]["topic_sequence"]==decision["sequence"]
    assert decision["result"]["reaction_version"]=="1"


def test_global_event_identity_rejects_cross_topic_alias(tmp_path):
    listener=EventListener(tmp_path/"topics.sqlite")
    item=event();assert listener.publish("payments",item)["duplicate"] is False
    with pytest.raises(ValueError,match="already assigned to topic"):
        listener.publish("logistics",item)
    with pytest.raises(ValueError,match="different content"):
        listener.publish("payments",item.model_copy(update={"attributes":{"amount":99}}))


def test_transient_failure_persists_retries_and_other_topic_advances(tmp_path):
    path=tmp_path/"topics.sqlite";listener=EventListener(path)
    reaction,registry,config=approved_runtime(tmp_path)
    # One group gets both topics, but the payment binding is the only selected Reaction here.
    listener.subscribe("mixed",["payments","logistics"])
    listener.bind_approved_reaction("mixed","payments","payment.review",config,approved_by="reviewer")
    listener.publish("payments",event("fail-once",20))
    logistics=NativeEvent(event_id="logistics-ok",event_type="payment.review",event_time=datetime(2026,12,4,tzinfo=timezone.utc),attributes={"amount":70})
    # Same normalized event type routes through a second topic but has no explicit approved binding.
    # Bind the second topic explicitly to the same review Reaction.
    listener.bind_approved_reaction("mixed","logistics","payment.review",config,approved_by="reviewer")
    listener.publish("logistics",logistics)
    calls={"n":0}
    def once(source):
        if source.event_id=="fail-once" and calls["n"]==0:
            calls["n"]+=1;raise TransientReactionError("temporary storage issue")
    # A second runtime has the same approved version but a process-local transient error.
    retry_reaction,retry_registry,retry_config=approved_runtime(tmp_path,behavior=once)
    # Keep the persisted binding pinned to the same Reaction version/config digest.
    retry_config.write_bytes(config.read_bytes())
    runtimes={("test.payment.review","1"):make_runtime(retry_reaction,retry_registry,tmp_path/"runtime.duckdb",tmp_path/"runtime.sqlite")}
    first=listener.poll("mixed",runtimes,max_attempts=3)
    assert first["processed"]==1
    assert first["errors"][0]["failure_kind"]=="transient"
    first_offsets={row["topic"]:row["sequence"] for row in first["offsets"]}
    assert first_offsets["payments"]==0 and first_offsets["logistics"]>0
    second=listener.poll("mixed",runtimes,max_attempts=3)
    assert second["processed"]==1
    assert second["errors"]==[]
    assert {row["event_id"] for row in listener.decisions("mixed")}=={"fail-once","logistics-ok"}
    assert listener.status("mixed")["offsets"]


def test_terminal_failure_is_quarantined_with_source_evidence_and_offset(tmp_path):
    listener=EventListener(tmp_path/"topics.sqlite")
    listener.subscribe("consumer",["payments"])
    listener.publish("payments",event("unbound"))
    result=listener.poll("consumer",{})
    assert result["quarantined"]==1
    assert listener.status("consumer")["offsets"][0]["sequence"]>0
    record=listener.quarantined("consumer")[0]
    assert record["event_id"]=="unbound" and record["status"]=="pending_review"
    listener.resolve_quarantine("consumer","payments","unbound",reviewer="reviewer",resolution="Reviewed missing binding; leave unscored")
    assert listener.quarantined("consumer")[0]["status"]=="reviewed"


def _crash_after_durable_reaction(db_path,config_path,ledger_path,state_path):
    listener=EventListener(db_path)
    config=json.loads(open(config_path,encoding="utf-8").read())
    reaction=ReactionDefinition.model_validate(config["reaction"])
    registry=FunctionRegistry()
    def review(source,_state):
        return [ObservationEvent(event_id=stable_id("crash-test-observation",reaction.version,source.event_id),
            event_type="observation.crash_test",event_time=source.event_time,entity_ids=source.entity_ids,
            source="crash-test",parent_event_ids=(source.event_id,),lens_id="test.crash.lens",lens_version="1",
            subject=source.event_id,payload={"review":True})]
    registry.register(reaction.nodes[0].function,review,provider="crash-test",provider_version="1")
    runtime=make_runtime(reaction,registry,ledger_path,state_path)
    original=ReactionRuntime.process
    def die_after_reaction(self,*args,**kwargs):
        original(self,*args,**kwargs)
        os._exit(73)
    ReactionRuntime.process=die_after_reaction
    listener.poll("crash-group",{(reaction.reaction_id,reaction.version):runtime},lease_seconds=.35)
    os._exit(74)


def test_process_interruption_after_reaction_before_offset_reuses_one_evidence_result(tmp_path):
    db_path=tmp_path/"topics.sqlite";ledger=tmp_path/"evidence.duckdb";state=tmp_path/"state.sqlite"
    listener=EventListener(db_path)
    reaction,registry,config=approved_runtime(tmp_path)
    bind(listener,"crash-group","payments",reaction,config)
    listener.publish("payments",event("crash-gap",80))
    child=os.fork()
    if child==0:_crash_after_durable_reaction(db_path,str(config),ledger,state)
    _pid,status=os.waitpid(child,0)
    assert os.WEXITSTATUS(status)==73
    with pytest.raises(ConsumerGroupBusyError):
        listener.poll("crash-group",{},lease_seconds=.35)
    time.sleep(.4)
    restarted=EventListener(db_path)
    runtime=make_runtime(reaction,registry,ledger,state)
    result=restarted.poll("crash-group",{("test.payment.review","1"):runtime},lease_seconds=.35)
    assert result["processed"]==1 and result["recovered_saved_runs"]==1
    decision=restarted.decisions("crash-group")[0]["result"]
    assert decision["runtime_run_reused"] is True
    assert decision["topic"]=="payments" and decision["topic_sequence"]==1
    assert decision["observation_event_ids"]
    assert runtime.event_store.count_events()==2
    observations=[row for row in runtime.event_store.all_events() if row.event_kind=="observation"]
    assert len(observations)==1
    assert observations[0].provenance["reflex_topic_listener"]=={
        "topic":"payments","sequence":1,"consumer_group":"crash-group",
        "binding_digest":restarted.bindings("crash-group")[0].approval_digest,
        "config_sha256":restarted.bindings("crash-group")[0].config_sha256}
    runtime.event_store.close();runtime.state.close()


def test_two_topic_reflex_listener_demo_matches_independent_baseline(tmp_path):
    result=run(tmp_path)
    assert [batch["payments"] for batch in result["published_batches"]]==[4,4,4]
    assert result["subscriptions"]["reflex-review"]==["payments","logistics"]
    assert result["subscriptions"]["payment-audit"]==["payments"]
    assert result["transient_failure_retry"]["payment_offset_held"] is True
    assert result["transient_failure_retry"]["logistics_offset_advanced"] is True
    assert result["runtime_restart_after_batch"]==1
    assert result["duplicate_publish"]["duplicate"] is True
    assert result["primary_processed"]==24 and result["primary_batch_baseline_match"] is True
    assert result["payment_audit_processed"]==12 and result["payment_audit_baseline_match"] is True
    assert result["logistics_audit_processed"]==12
    assert result["provider_calls_runtime"]==0 and result["external_actions"] is False
    retry=next(row for row in result["primary_decisions"] if row["event_id"]=="topic-payment-001")
    assert retry["result"]["runtime_failed_run_retried"] is True
    assert all(row["config_sha256"] for bindings in result["bindings"].values() for row in bindings)
    assert result["quarantine"]==[]
    report=json.loads(open(result["report"],encoding="utf-8").read())
    assert report["review_counts"]==result["review_counts"]
