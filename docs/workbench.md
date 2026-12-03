# REFLEX Workbench

The Workbench is a local UI for authoring, reviewing, and managing multiple review-only REFLEX agents. It is a thin host over the existing Builder, the existing NYC taxi dataset adapter, and the portfolio news watcher. It does not add new scoring functions or external action capability.

## Start it

```bash
uv run reflex workbench
```

Open `http://127.0.0.1:8765`. The server accepts loopback addresses only. Use `--port 8766` if that port is already in use. Stop it with Ctrl-C. Agent records, versioned configurations, replay reports, news ledger copies, and approval state are stored under `.reflex-workbench/` in this checkout.

## Create a demo agent

Choose one of the available profiles:

- **Portfolio news** stages the registered portfolio exposure lens against locally saved article evidence. Once approved, it can poll the finance-news MCP in shadow mode; polling stores input and findings locally and makes no model call per story.
- **Payment exceptions** and **Portfolio news sample** use the existing conversational Builder on synthetic JSONL examples.
- **NYC taxi anomalies** uses the existing NAB adapter and the local `.reflex-nab/source/data/realKnownCause/nyc_taxi.csv` file. Install the NAB sample using the real-data Builder setup if the profile is listed as unavailable.

Enter a name, review goal, rationale, and calibration review budget. The deterministic option is the default and makes no LLM call during creation. Selecting Codex Luna makes one bounded conversation call on creation; it can summarize or ask a short question, while the executable proposal stays bound to the existing registered profile. An optional follow-up clarification is also bounded. The measured provider name, call count and token counts (when supplied) appear in Activity.

The replay view shows training, selection, calibration, and held-out counts for the NYC taxi profile, plus representative review and non-review examples. The Builder profiles show their historical sample replay and calibration summary. The news profile previews saved articles. Inspect the replay, examples, source IDs, and limitation note before approving.

## Approve and run

Approval writes a versioned review-only configuration. Synthetic and anomaly profiles can score a new event entered through the UI. The portfolio-news profile changes to shadow status; Run performs a bounded publisher poll (maximum five rows per selected publisher) and stores the source events, observations, and latest review queue in the agent's local ledger. No trades, messages, publications, or other external actions are performed.

The Evidence tab links finance stories to their publisher URLs and shows source event IDs. The Feedback tab lets a reviewer attach context to a selected saved event, stage a revised review budget, replay the candidate, and approve the resulting version separately. For the portfolio-news profile, feedback is constrained to an exact headline and portfolio-scoped correction. Anomaly sample labels are never used for fitting; the NYC taxi data provides broad anomaly windows rather than independent point labels.

## Limits

This is a local research workbench, not a production service. Agent records and plain-language conversation notes persist between server restarts. Dataset selection is limited to installed, listed profiles. The UI reports only counts and measurements produced by the existing adapters. A replay score is a review lead, not a verified anomaly, trading signal, or measured real-world performance claim.

## Recovery and governance evidence

The review page has **Download governance bundle**. It exports a JSON record with the agent identity and profile, source path/hash and evidenced event IDs, typed Reaction or proposal and digest, approved policy file digest, provider metadata and digest, current version and approval timestamp, reviewer correction and timestamp, latest decision/run, and the replay report. NYC taxi exports omit holdout prediction rows. The envelope contains a SHA-256 integrity digest; `reflex.workbench.verify_governance_bundle(bundle)` verifies that the exported bytes have not changed after export. This detects accidental/tampering edits to the bundle; it does not independently prove source authenticity or reviewer identity.

The local ledger's ordering and retry contract is explicit: identical event IDs with identical contents are idempotent; reusing an ID with different contents rejects the batch. Late and reordered events are accepted. Replay reads committed records in `(event_time, event_id)` order, regardless of arrival order. There is no watermark, so REFLEX does not claim a feed is complete or that late data will not arrive. `EventStore.add_events` commits each supplied batch transactionally. The acceptance check kills a writer after one committed batch and before its next batch, restarts the ledger, and retries the input; it does not simulate power loss in the middle of a filesystem or DuckDB page write.

Run the bounded resilience and Workbench end-to-end acceptance pack with:

```bash
uv run pytest tests/test_workbench_resilience.py tests/test_workbench.py -q
```

It exercises payment, taxi (when the local NAB source is installed), and saved portfolio-news flows; a process stop/restart; exact duplicate and conflicting-ID behavior; late/reordered replay; an unapproved revision rollback to the saved approved version; and scoring from an approved typed config while the conversational provider is unavailable. Synthetic results remain review-only. A staged revision can be rejected from the UI; rejection restores the prior saved policy and keeps the rejection in the governance record.

These checks do not establish cross-machine identity, access control for multiple users, concurrent multi-process write safety, production throughput, crash consistency for arbitrary storage failures, live feed completeness, or production service availability. The news watcher is a local shadow reviewer and can poll an installed read-only source, but these acceptance checks do not assert a live provider was reachable.
