from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import time

import pytest

from reflex.contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from reflex.core.models.events import NativeEvent, ObservationEvent, stable_id
from reflex.core.storage import EventStore, StateStore
from reflex.event_listener import ConsumerGroupBusyError, EventListener
from reflex.event_listener_demo import run, run_append_only_stream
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
    artifact_digest=sha256(stable_id("test.function.artifact",reaction.version).encode()).hexdigest()
    registry.register(reaction.nodes[0].function,review,provider="test",provider_version="1",artifact_digest=artifact_digest)
    config=tmp_path/f"approved-{version}.json"
    config.write_text(json.dumps({"approved":True,"review_only":True,"external_actions":False,
        "function_artifact_digest":artifact_digest,"runtime_artifact_sha256":registry.artifact_digest(reaction),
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


def test_legacy_cross_topic_event_id_collision_pauses_without_fabricated_lineage(tmp_path):
    import sqlite3
    path=tmp_path/"topics.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE topic_events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,topic TEXT NOT NULL,event_id TEXT NOT NULL,
            payload_sha256 TEXT NOT NULL,payload_json TEXT NOT NULL,published_at TEXT NOT NULL,publish_attempts INTEGER NOT NULL DEFAULT 1,
            UNIQUE(topic,event_id))""")
    listener=EventListener(path)
    item=event("legacy-alias")
    listener.publish("payments",item)
    payload=json.dumps(item.model_dump(mode="json"),sort_keys=True,separators=(",",":"))
    with listener.connect() as db:
        db.execute("INSERT INTO topic_events(topic,event_id,payload_sha256,payload_json,published_at) VALUES(?,?,?,?,?)",
            ("logistics",item.event_id,sha256(payload.encode()).hexdigest(),payload,"2026-01-01T00:00:00Z"))
    listener.subscribe("legacy-group",["payments","logistics"])
    result=listener.poll("legacy-group",{})
    assert result["processed"]==0 and result["quarantined"]==0
    assert result["errors"][0]["failure_kind"]=="operational_pause"
    assert all(row["sequence"]==0 for row in result["offsets"])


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
    registry.register(reaction.nodes[0].function,review,provider="test",provider_version="1",
        artifact_digest=config["function_artifact_digest"])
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
    # The kernel releases the per-group advisory lock when the child exits.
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
        "config_sha256":restarted.bindings("crash-group")[0].config_sha256,
        "runtime_artifact_sha256":restarted.bindings("crash-group")[0].runtime_artifact_sha256}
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
    assert all(row["runtime_artifact_sha256"] for bindings in result["bindings"].values() for row in bindings)
    assert result["quarantine"]==[]
    report=json.loads(open(result["report"],encoding="utf-8").read())
    assert report["review_counts"]==result["review_counts"]


def test_legacy_409c_schema_migrates_without_fabricating_binding_provenance(tmp_path):
    import sqlite3
    path=tmp_path/"legacy.sqlite"
    source_event=event("legacy-1")
    payload=json.dumps(source_event.model_dump(mode="json"),sort_keys=True,separators=(",",":"))
    payload_digest=sha256(payload.encode()).hexdigest()
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE topic_events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,topic TEXT NOT NULL,event_id TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL,payload_json TEXT NOT NULL,published_at TEXT NOT NULL,publish_attempts INTEGER NOT NULL DEFAULT 1,
                UNIQUE(topic,event_id));
            CREATE TABLE consumer_topics(consumer_group TEXT NOT NULL,topic TEXT NOT NULL,created_at TEXT NOT NULL,
                PRIMARY KEY(consumer_group,topic));
            CREATE TABLE consumer_offsets(consumer_group TEXT NOT NULL,topic TEXT NOT NULL,sequence INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,PRIMARY KEY(consumer_group,topic));
            CREATE TABLE consumer_decisions(consumer_group TEXT NOT NULL,topic TEXT NOT NULL,event_id TEXT NOT NULL,
                sequence INTEGER NOT NULL,payload_sha256 TEXT NOT NULL,result_json TEXT NOT NULL,
                processed_at TEXT NOT NULL,PRIMARY KEY(consumer_group,topic,event_id));
        """)
        db.execute("INSERT INTO topic_events(topic,event_id,payload_sha256,payload_json,published_at) VALUES(?,?,?,?,?)",
            ("payments",source_event.event_id,payload_digest,payload,"2026-01-01T00:00:00Z"))
        db.execute("INSERT INTO consumer_topics VALUES('legacy','payments','2026-01-01T00:00:00Z')")
        db.execute("INSERT INTO consumer_offsets VALUES('legacy','payments',0,'2026-01-01T00:00:00Z')")
        db.execute("INSERT INTO consumer_decisions VALUES('legacy','payments','legacy-1',1,?,'{\"review\":true}','2026-01-01T00:00:00Z')",
            (payload_digest,))
    listener=EventListener(path)
    decision=listener.decisions("legacy")[0]
    assert decision["event_id"]=="legacy-1"
    assert decision["binding_digest"] is None
    assert decision["provenance_status"]=="legacy_unverified"
    assert decision["result"]["review"] is True
    # Reopening is idempotent, and an offset-behind legacy callback result is
    # preserved and paused rather than attributed to a newly approved Reaction.
    listener=EventListener(path)
    reaction,_,config=approved_runtime(tmp_path)
    bind(listener,"legacy","payments",reaction,config)
    runtime_registry=approved_runtime(tmp_path)[1]
    runtime=make_runtime(reaction,runtime_registry,tmp_path/"legacy.duckdb",tmp_path/"legacy-state.sqlite")
    polled=listener.poll("legacy",{(reaction.reaction_id,reaction.version):runtime})
    assert polled["processed"]==0 and polled["quarantined"]==0
    assert polled["errors"][0]["failure_kind"]=="operational_pause"
    assert "legacy decision has no approved Reaction provenance" in polled["errors"][0]["error"]
    assert listener.status("legacy")["offsets"][0]["sequence"]==0
    new_event=event("after-migration")
    new_payload=json.dumps(new_event.model_dump(mode="json"),sort_keys=True,separators=(",",":"))
    with listener.connect() as db:
        db.execute("INSERT INTO topic_events(topic,event_id,payload_sha256,payload_json,published_at) VALUES(?,?,?,?,?)",
            ("payments",new_event.event_id,sha256(new_payload.encode()).hexdigest(),new_payload,"2026-01-01T00:00:01Z"))
    listener.subscribe("modern","payments")
    bind(listener,"modern","payments",reaction,config)
    modern_runtime=make_runtime(reaction,runtime_registry,tmp_path/"modern.duckdb",tmp_path/"modern-state.sqlite")
    modern=listener.poll("modern",{(reaction.reaction_id,reaction.version):modern_runtime})
    assert modern["processed"]==2
    assert all(row["binding_digest"] for row in listener.decisions("modern"))


def test_group_os_lock_excludes_live_poller_and_releases_on_exit(tmp_path):
    listener=EventListener(tmp_path/"topics.sqlite")
    with listener._lease("one-poller",2):
        with pytest.raises(ConsumerGroupBusyError,match="already has a live poller"):
            with listener._lease("one-poller",2):pass
    with listener._lease("one-poller",2):pass


def test_runtime_artifact_mismatch_pauses_without_quarantine_or_cursor_advance(tmp_path):
    listener=EventListener(tmp_path/"topics.sqlite")
    reaction,registry,config=approved_runtime(tmp_path)
    bind(listener,"group","payments",reaction,config)
    listener.publish("payments",event("artifact-mismatch"))
    other_registry=FunctionRegistry()
    original=registry.resolve(reaction.nodes[0].function)
    other_registry.register(original.ref,original.function,provider="test",provider_version="1",
        artifact_digest="f"*64)
    runtime=make_runtime(reaction,other_registry,tmp_path/"ledger.duckdb",tmp_path/"state.sqlite")
    result=listener.poll("group",{(reaction.reaction_id,reaction.version):runtime})
    assert result["processed"]==0 and result["quarantined"]==0
    assert result["errors"][0]["failure_kind"]=="operational_pause"
    assert listener.status("group")["offsets"][0]["sequence"]==0
    assert listener.quarantined("group")==[]


def test_missing_runtime_pauses_then_recovers_without_quarantine(tmp_path):
    listener=EventListener(tmp_path/"topics.sqlite")
    reaction,registry,config=approved_runtime(tmp_path)
    bind(listener,"group","payments",reaction,config)
    listener.publish("payments",event("runtime-unavailable"))
    paused=listener.poll("group",{})
    assert paused["errors"][0]["failure_kind"]=="operational_pause"
    assert listener.status("group")["offsets"][0]["sequence"]==0
    runtime=make_runtime(reaction,registry,tmp_path/"ledger.duckdb",tmp_path/"state.sqlite")
    resumed=listener.poll("group",{(reaction.reaction_id,reaction.version):runtime})
    assert resumed["processed"]==1 and listener.quarantined("group")==[]


def test_missing_config_pauses_then_recovers_without_quarantine(tmp_path):
    listener=EventListener(tmp_path/"topics.sqlite")
    reaction,registry,config=approved_runtime(tmp_path)
    bind(listener,"group","payments",reaction,config)
    listener.publish("payments",event("config-unavailable"))
    backup=config.with_suffix(".offline")
    config.rename(backup)
    runtime=make_runtime(reaction,registry,tmp_path/"ledger.duckdb",tmp_path/"state.sqlite")
    paused=listener.poll("group",{(reaction.reaction_id,reaction.version):runtime})
    assert paused["errors"][0]["failure_kind"]=="operational_pause"
    assert listener.status("group")["offsets"][0]["sequence"]==0
    assert listener.quarantined("group")==[]
    backup.rename(config)
    assert listener.poll("group",{(reaction.reaction_id,reaction.version):runtime})["processed"]==1


def test_append_only_source_through_approved_listener_restart_and_report(tmp_path):
    result=run_append_only_stream(tmp_path)
    assert result["source_checkpoint"]["line_number"]==12
    assert result["source_checkpoint"]["processed_count"]==12
    assert result["topic_decisions"]==12 and result["topic_offset"]==12
    assert result["duplicate_publishes"]==1
    assert result["baseline_matches"] is True
    assert result["runtime_model_calls"]==0 and result["external_actions"] is False
    assert result["poll_results"][0]["cursor_line"]==0
