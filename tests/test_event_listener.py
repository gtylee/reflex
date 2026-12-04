from datetime import datetime, timezone

import pytest

from reflex.core.models.events import NativeEvent
from reflex.event_listener import EventListener
from reflex.event_listener_demo import run


def event(event_id="evt-1", amount=10):
    return NativeEvent(event_id=event_id,event_type="payment.review",event_time=datetime.now(timezone.utc),
        attributes={"amount":amount})


def test_listener_routes_to_topics_and_keeps_group_offsets_independent(tmp_path):
    listener=EventListener(tmp_path/"topics.sqlite")
    listener.publish("payments",event())
    listener.subscribe("payments-main",["payments"])
    listener.subscribe("payments-audit",["payments"])
    handler=lambda _topic,item:{"amount":item.attributes["amount"]}
    assert listener.poll("payments-main",handler)["processed"]==1
    assert listener.status("payments-main")["offsets"][0]["sequence"]>0
    assert listener.status("payments-audit")["offsets"][0]["sequence"]==0
    assert listener.poll("payments-audit",handler)["processed"]==1


def test_listener_retry_after_handler_failure_and_deduplicates_publish(tmp_path):
    path=tmp_path/"topics.sqlite"
    listener=EventListener(path);listener.subscribe("consumer",["payments"])
    item=event();assert listener.publish("payments",item)["duplicate"] is False
    assert listener.publish("payments",item)["duplicate"] is True
    with pytest.raises(ValueError,match="reused with different content"):
        listener.publish("payments",event(amount=11))
    failed=listener.poll("consumer",lambda *_:(_ for _ in ()).throw(RuntimeError("temporary")))
    assert failed["last_error"] and failed["offsets"][0]["sequence"]==0
    restarted=EventListener(path)
    handled=restarted.poll("consumer",lambda _topic,payload:{"amount":payload.attributes["amount"]})
    assert handled["processed"]==1 and handled["last_error"] is None
    assert restarted.status()["topics"][0]["duplicate_publishes"]==1


def test_two_topic_reflex_listener_demo_matches_independent_baseline(tmp_path):
    result=run(tmp_path)
    assert [batch["payments"] for batch in result["published_batches"]]==[4,4,4]
    assert result["subscriptions"]["reflex-review"]==["payments","logistics"]
    assert result["subscriptions"]["payment-audit"]==["payments"]
    assert result["transient_failure_retry"]["offsets_unchanged"] is True
    assert result["runtime_restart_after_batch"]==1
    assert result["duplicate_publish"]["duplicate"] is True
    assert result["primary_processed"]==24 and result["primary_batch_baseline_match"] is True
    assert result["payment_audit_processed"]==12 and result["payment_audit_baseline_match"] is True
    assert result["logistics_audit_processed"]==12
    assert result["provider_calls_runtime"]==0 and result["external_actions"] is False
    report=__import__("json").loads(open(result["report"],encoding="utf-8").read())
    assert report["review_counts"]==result["review_counts"]
