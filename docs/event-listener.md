# REFLEX local topic listener

`EventListener` provides named topics, publication deduplication, topic subscriptions, and durable per-consumer-group offsets on a local SQLite event log. Each message is a normalized `NativeEvent`; the subscribed handler routes it to an approved deterministic Reaction and records the resulting observations in the existing REFLEX EventStore and StateStore.

Run the offline demonstration:

```sh
python -m reflex listener demo --workspace /tmp/reflex-listener
```

The synthetic demo publishes 12 payment and 12 logistics events in three held-back batches. The `reflex-review` consumer group subscribes to both topics. Independent `payment-audit` and `logistics-audit` groups subscribe only to their selected topic and keep separate offsets and evidence ledgers. The demo induces one handler failure, verifies the cursor did not advance, recreates the listener and runtime stores, retries successfully, republishes one duplicate event, and compares primary and payment-audit decisions with a separate batch scoring pass.

The JSON report at `run-<id>/listener-report.json` records the actual topics, consumer subscriptions and offsets, duplicate publication count, retry/restart observations, deterministic review counts, Reaction versions, and evidence-ledger paths. The demo makes zero runtime model calls and has no external action integration.

## Python interface

```python
from reflex.event_listener import EventListener

listener = EventListener("work/topics.sqlite")
listener.subscribe("review-process", ["payments", "logistics"])
listener.publish("payments", normalized_payment_event)

def handle(topic, event):
    # Route by topic/type to a previously approved deterministic Reaction.
    # Return the JSON-serializable decision and evidence identifiers.
    return {"event_id": event.event_id, "topic": topic, "review": False}

result = listener.poll("review-process", handle, limit=100)
```

A message is unique by `(topic, event_id)`. Republishing identical content increments the duplicate-publish count without adding another log record; reusing the ID with different content raises an error. Each group advances a separate offset only after its handler succeeds and its decision is stored. Handler failure leaves the failed record available for retry. Because REFLEX evidence stores and the topic database are separate stores, a crash between a successful Reaction write and the topic checkpoint may call the handler again; use stable Reaction run IDs and idempotent handlers.

This is Kafka-like routing for local experiments, not Kafka: there are no partitions, broker protocol, consumer leases, distributed group rebalancing, or cross-host guarantees. Run one poller per consumer group. The example's generated data and decisions demonstrate integration and replay consistency, not domain accuracy, production throughput, or a real-world human review process. Keep integrations review-only; external writes and unrestricted actions are not provided.
