# From activity events to a reviewable case

A process lens should see a complete case, not pretend that each incoming
activity is an independent case. `CaseIntake` is a bounded, deterministic
local topic consumer that collects normalized activity evidence by explicit
case ID. A separately declared closure event is the only way to emit a
completed case. The resulting normalized NativeEvent can feed an existing
approved REFLEX Reaction; no model or LLM is called at intake time.

## Source contract and approval

The host supplies a typed `CaseIntakeConfig` and a named approver. The
configuration specifies the source identity and topic, activity and closure
event types, string case-ID and activity field names, completed event type
and topic, and separate late-review event type and topic. It also fixes
resource bounds. All three topics and all four event types must differ.
For example:

```python
from reflex.case_intake import CaseIntake, CaseIntakeConfig
from reflex.event_listener import EventListener

listener = EventListener("application-topics.sqlite")
config = CaseIntakeConfig(
    intake_id="application-cases-v1",
    source_topic="application-activities",
    completed_topic="application-completed",
    late_topic="application-late",
    source_identity="source.applications",
    activity_event_type="application.activity",
    closure_event_type="application.closed",
    case_id_attribute="application_id",
    activity_attribute="activity_name",
    completed_event_type="application.completed",
    late_event_type="application.late-review",
    max_open_cases=1000,
    max_events_per_case=100,
    max_case_duration_seconds=30 * 86400,
    max_input_payload_bytes=65536,
)
intake = CaseIntake.approve(listener, config, approved_by="review-owner")
# The host's normalized source adapter publishes raw NativeEvents:
# listener.publish(config.source_topic, normalized_event)
result = intake.poll(limit=100)
```

The configuration and its approver are immutable and digest-bound in the
local database. Reopening an existing intake needs only its ID and database;
a changed contract must be separately reviewed and registered under a new
intake ID. Approval here concerns aggregation only: to score completions,
subscribe a consumer group to the completed topic and bind a separately
approved review-only Reaction and its allowlisted executable version through
the existing EventListener. Late events are evidence for a separate human
review queue; do not send them to the completed-case scoring Reaction.

A JSON representation of the typed config can also be registered and polled
through the local CLI:

```sh
reflex listener case-init --listener-db application-topics.sqlite \
  --config case-intake-config.json --approved-by review-owner
reflex listener case-poll --listener-db application-topics.sqlite \
  --intake-id application-cases-v1 --limit 100
reflex listener case-status --listener-db application-topics.sqlite \
  --intake-id application-cases-v1
```

The source producer still publishes normalized NativeEvents through the
existing `EventListener.publish` API. This is not a broker protocol, remote
subscription, autonomous action integration or raw BPI file reader.

## Completion, late evidence and retention

- Incomplete cases produce **no** completed event. A closure must identify an
  already buffered case and may not predate its latest buffered activity.
- Within an open case, records can arrive out of event-time order. The
  completed activity sequence is sorted by (normalized UTC event time,
  source event ID). The explicit closure provides the end timestamp; duration
  is from earliest included activity to closure. The closure record is parent
  evidence but is not counted as an activity.
- The completed event has a stable identity derived from the approved
  configuration and case ID. It contains case ID, activity names/count,
  start/close time and duration, with ordered raw parent IDs and source
  payload SHA-256 values. Source evidence is checked again before closure.
  Source identities and access-scope tuples must match exactly; aggregation
  must not mix access scopes or copy arbitrary private attribute payloads.
- An unseen record that arrives **after** a case closes produces a separately
  identifiable late-review event, linking the original raw ID and immutable
  completed case. It cannot rescore, amend or reopen that case. An identical
  raw duplicate is suppressed by the topic log; the same ID with changed
  content or another topic is rejected.
- Offset, open-case evidence and the derived topic append commit in the
  **same** short SQLite write transaction. Failure prior to commit leaves
  the entire record retryable after restart; SQLite serializes local writers.
- Open state is bounded by maximum simultaneous cases, activities per case,
  source payload bytes and case event-time span. Closed state is removed
  immediately. The immutable completed topic record acts as the tombstone
  and is verified against its original closure evidence on subsequent
  late delivery. The existing append-only topic log itself retains raw,
  completed and late records for evidence. No implicit TTL, truncation,
  silent eviction, or unbounded in-memory case collection is introduced.
  An idle case remains open (within the configured capacity); a case
  never automatically completes simply because time has passed.

Unknown event types, mismatched source identity/access scopes, missing
evidence, invalid fields, closure without activity, chronology or capacity
violations pause **before** the offending row and retain a durable reason.
The CLI returns nonzero on such a pause; status exposes the blocked source
ID, cursor and buffered counts. Review the source contract or approve a new
configuration/intake rather than skipping evidence or widening bounds
silently. Retaining the local append-only log and its evidence is an
operational requirement; backup, log rotation/retention, ACL enforcement,
cross-host leases and production recovery are not provided by this prototype.

## Held-back synthetic BPI-like exercise

Run:

```sh
python -m reflex listener case-demo --workspace /tmp/reflex-case-demo
```

The demo publishes 12 synthetic application records in batches of 3, 3 and
6 through the actual topic listener, restarts the listener, intake and
Reaction state handles after batch 1, and sends a duplicate raw record and
an out-of-order late record. At the first checkpoint two cases and three
activities are buffered, with no scoring yet. The final output is three
completed cases and one separate late-review record; one active-case
out-of-order activity is correctly included and ordered. Closed buffers
are empty. Exactly one case crosses the explicitly synthetic 48-hour
duration review threshold. The raw duplicate produces no further finding.
A separate batch reference using the identical arrival-order closure cut
reconciles each completed case's activities, duration, parent evidence,
review decision, and late record ID. Runtime model calls and external
actions are zero.

The demo records the held-back and arrived JSONL, approved config and
Reaction, topic log, reaction decisions, and a detailed case-intake JSON
report under its isolated workspace. These are functional acceptance checks
for an event-driven case workflow, not evidence of actual BPI data accuracy,
a trained detector, or a human no-code pilot.
