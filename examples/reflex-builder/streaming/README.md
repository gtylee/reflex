# Incremental local event intake

`reflex stream` is a single-machine pull adapter for normalized, newline-delimited REFLEX `NativeEvent` records. It attaches to an already approved Builder payment or portfolio-news agent. It runs that agent's typed, deterministic Reaction and records event and observation lineage locally. Runtime intake makes no model calls and exposes no external action sink.

## Held-back release demo

Run:

```sh
uv run reflex stream demo --workspace /tmp/reflex-stream-demo
```

The demo builds and explicitly approves an offline synthetic payment Reaction, then releases a held-back 14-event stream in three batches of four plus late and repaired records. It also retries an unchanged poll, repeats one event ID, pauses on an incomplete final line, and stages a physical schema change for review. It compares all 14 scored unique events with a separate batch scoring pass using the same approved lens. The report is written to `demo-report.json` in the chosen workspace. This is a correctness demonstration on synthetic inputs, not an operational performance or accuracy claim.

## Attach a source to an approved Workbench agent

Each nonblank complete line must be one normalized event JSON object. The first complete event establishes the candidate physical schema. For example:

```json
{"event_id":"pay-001","event_type":"payment.review","event_time":"2026-12-04T10:00:00Z","entity_ids":["acct-1"],"attributes":{"amount":45,"status":"settled","exception_code":""}}
```

Register and review the schema digest printed by `init`:

```sh
uv run reflex stream --workbench-dir .reflex-workbench init \
  --agent-id agent-123 --source-id payment-drop --source ./incoming.jsonl
uv run reflex stream --workbench-dir .reflex-workbench approve-schema \
  --agent-id agent-123 --source-id payment-drop --digest DIGEST \
  --reason "Reviewed the source fields and event type"
uv run reflex stream --workbench-dir .reflex-workbench poll \
  --agent-id agent-123 --source-id payment-drop --limit 100
uv run reflex stream --workbench-dir .reflex-workbench status --agent-id agent-123
```

The cursor is a byte offset and line number in `streams.sqlite`; the committed prefix digest detects edits and truncation. A final row without a newline remains pending. SQLite checkpoints the normalized input digest and decision after the EventStore and Reaction StateStore have persisted the observation. On restart, an interrupted row is retried through stable Reaction identity. Identical event IDs and content are recorded as duplicates; reuse of an ID with changed content stops the stream. Late event times are scored and counted. New fields, types, or event types stage schema review and pause before the changed row. Use `hold-review` to pause for a semantic change that cannot be inferred from field shape; resume with `clear-review` after a recorded human review.

The intake is a bounded local file adapter with one poller per source. It does not support multi-host leases, brokers, CSV, arbitrary generated code, live trades, publishing, or other external actions. File rows are treated as normalized event envelopes; upstream source parsing and semantic correctness remain the operator's responsibility.
