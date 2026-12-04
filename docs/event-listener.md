# REFLEX local topic listener

`EventListener` is a durable, single-host topic adapter for sending normalized
`NativeEvent` records through explicitly approved, deterministic REFLEX
Reactions. It uses SQLite for the topic log, group offsets, approval bindings,
failure counts, quarantine, and poller leases. It does not implement the Kafka
protocol or provide a distributed broker.

## Run the two-topic demonstration

Activate the project environment first so `python` uses REFLEX and its
dependencies:

```sh
source .venv/bin/activate
python -m reflex listener demo --workspace /tmp/reflex-listener
```

The demo stages 12 synthetic payment and 12 synthetic logistics events in
three batches. The `reflex-review` group consumes both topics; two independent
audit groups consume one topic each. One payment delivery gets a synthetic
transient failure: its payment cursor stays put while logistics advances. The
next poll retries it, then the demo closes and recreates listener/runtime
handles, republishes a duplicate payment, and compares decisions with separate
deterministic batch scoring.

The generated `run-<id>/listener-report.json` records poll counters, offsets,
bindings, retry evidence, duplicate publication, review totals, and batch
comparison. Expected totals are 24 primary decisions, 12 payment-audit
decisions, and 12 logistics-audit decisions; all should match the independent
baseline. The run makes zero model calls during scoring and has no external
actions. These synthetic counts establish adapter behavior, not detector
accuracy or production readiness.

To exercise the append-only file adapter as well as the topic listener:

```sh
python -m reflex listener stream-demo --workspace /tmp/reflex-listener-stream
```

This releases three synthetic payment batches through `AppendOnlyJsonlSource`,
the durable source checkpoint, and an approved topic Reaction. It injects one
transient delivery failure, restarts the listener/runtime handles, retries the
same source row, and compares all decisions against the approved batch scorer.
The report is `stream-<id>/append-only-listener-report.json`.

## Bind an approved Reaction

Create a JSON config through the normal Builder or another review flow. Its
shape must include `approved: true`, `review_only: true`,
`external_actions: false`, `runtime_artifact_sha256` from the registered
allowlisted runtime, and a typed `reaction` object. Then subscribe and
persist the explicit group/topic/event-type binding:

```python
from reflex.event_listener import EventListener

listener = EventListener("work/topics.sqlite")
listener.subscribe("payment-review", ["payments"])
binding = listener.bind_approved_reaction(
    "payment-review", "payments", "payment.review",
    "work/approved-reaction.json", approved_by="reviewer@example.test",
)
```

Approval stores the Reaction definition, config file SHA-256, approver, and an
approval digest. At delivery, REFLEX verifies the file and digest again and
requires a host-supplied `ReactionRuntime` registered under the exact
`(reaction_id, version)`. The runtime's `FunctionRegistry` remains the code
allowlist; the topic message cannot supply executable code. A changed or
missing config, missing runtime, unapproved event type, or action permission
fails closed into reviewer quarantine.

```python
from reflex.event_listener import EventListener
from reflex.runtime import ReactionRuntime

listener = EventListener("work/topics.sqlite")
runtime = ReactionRuntime(event_store, state_store, approved_function_registry)
result = listener.poll(
    "payment-review",
    {("payment.review", "v1"): runtime},
    limit=100,
    max_attempts=3,
)
```

Replace the example Reaction ID and version with the approved values. Poll
returns counts for records examined, attempted, processed, quarantined,
deferred after a topic failure, retries, and recovered saved runs.

## Delivery and recovery semantics

- Event IDs are globally unique, matching REFLEX run/ledger identity. The same
  ID and content on the same topic is a suppressed duplicate; changed content
  or publishing that ID on another topic is rejected. Topic sequence and topic
  name remain in decision and observation provenance.
- A decision and its topic offset are committed together in SQLite, after the
  Reaction has durably written its run/evidence to the REFLEX stores. If the
  process stops between those writes, retry uses the deterministic Reaction
  run ID and reuses its completed run before committing one listener decision.
- Only `TransientReactionError` raised by an allowlisted Reaction function is
  retried. Attempt counts persist across polls. A transient failure blocks
  later records on that topic for the current poll, while other subscribed
  topics may advance. Generic exceptions, invalid configuration, and failed
  contracts are terminal. Terminal failures, or transient failures at the
  configured attempt limit, create a durable quarantine entry before advancing
  that topic cursor. Reviewers can inspect and resolve quarantine records.
- A SQLite lease allows one live poller per consumer group. A heartbeat extends
  the lease record; an OS advisory lock is the actual local ownership fence.
  Process death releases the kernel lock immediately. Commits also verify the
  owner token. This is single-host coordination, not cross-machine fencing.
- The approved config pins `runtime_artifact_sha256` in addition to its own
  exact-byte SHA-256. Registered functions supply an artifact digest covering
  their implementation and fitted parameters; the Builder digest includes its
  scorer implementation and serialized fitted lens package. A matching
  Reaction name/version with a different executable digest pauses delivery.
- Missing config/runtime dependencies, changed config, or an executable
  mismatch pause that topic without advancing the offset or quarantining its
  events. Invalid normalized events and exhausted deterministic Reaction
  failures are recorded in reviewer quarantine. Operational errors can be
  retried after the dependency or approval is restored.
- Databases created by the original `409c6fb` listener are migrated in place.
  Legacy decision rows are preserved with a null `binding_digest` and labeled
  `legacy_unverified`; if a cursor would replay one, REFLEX pauses because its
  original callback cannot be attributed to a newly approved Reaction. Legacy
  event-ID collisions across topics also pause; no lineage is inferred.
- Observation lookup uses the emitted event IDs from the Reaction run, avoiding
  a full ledger scan for each message.

The listener is a local acceptance/demo adapter. It does not prove distributed
exactly-once effects, high availability, broker-grade ordering, production
throughput, identity-provider integration, or real-world review quality. Keep
consumers review-only; external writes and unrestricted actions are not
provided.
