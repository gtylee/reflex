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

The home page also explains the ontology lifecycle, but it is not an ontology editor. Run `reflex ontology lifecycle` from the CLI to profile local sources, request semantic authoring, replay field/join checks, and approve ontology versions. This lifecycle records source meaning; it does not automatically make an anomaly Lens or connect one to a scoring Reaction. A domain adapter still has to map the reviewed fields into the supported profile or normalized feature contract. See the [lifecycle guide](../examples/reflex-builder/ontology-lifecycle/README.md) for the runnable example and [real Luna run](../examples/reflex-builder/ontology-lifecycle/LUNA-RESULTS.md).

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

These checks do not establish cross-machine identity, production capacity, crash consistency for arbitrary storage failures, live feed completeness, or production service availability. The news watcher is a local shadow reviewer and can poll an installed read-only source, but saved-data detector runs do not assert a live provider was reachable.

## Local users and permissions

Workbench identity is a local bearer token, not an organization identity provider. On first launch, the server creates an administrator identity and prints its random token once; enter that token in the sign-in screen. The browser keeps it in the current tab's session storage, and Workbench stores only the token's SHA-256 hash. Keep the token private. The roles are `admin`, `reviewer`, and `reader`. Reviewers can create and operate their own agents. Readers can view only their own agents. Administrators can view and manage all agents and create users. There is no sharing or group-access feature. Legacy agent records are assigned to the local `admin` identity when imported.

An administrator can create users through the authenticated API; each new token is returned once:

```bash
curl -X POST http://127.0.0.1:8765/api/users \
  -H "Authorization: Bearer <admin-token>" \
  -H "Content-Type: application/json" \
  -d '{"user_id":"reviewer-1","role":"reviewer"}'
```

Each state-changing request runs in a SQLite `BEGIN IMMEDIATE` transaction. The shared local database `.reflex-workbench/workbench.sqlite` is canonical for agent ownership, report snapshots, approved configuration pointers, users, audit lineage, and decision deduplication. Local JSON and versioned lens files remain compatibility artifacts. Audit rows record actor, operation, timestamp, and status/version transitions. Score decisions are keyed by agent, event ID, and policy version. Repeating identical event content returns the stored decision; reusing the key with changed content is rejected. A new policy version can evaluate the same event independently. These writes serialize across Workbench processes sharing the same local database.

## Bounded two-worker soak

Run a sustained local writer/replay check over 25,000 copies of the saved read-only portfolio-news ledger:

```bash
uv run reflex workbench-soak --events 25000 --workers 2 --seconds 5 \
  --source .reflex-news-watch/events.duckdb
```

The command opens DuckDB strictly read-only, copies source facts into a temporary SQLite database, starts two independent writer processes, retries the same IDs for the requested duration, reopens the database, and replays the committed rows in event-time/ID order. It reports the source hash and row count, accepted unique rows, duplicate retries, errors, ingestion and replay rates, replay digest, worker memory high-water marks, and restart continuity. The default input is the saved synthetic payment JSONL sample. No network or external actions are used.

On the local saved portfolio-news ledger on 3 December 2026, the 25,000-row, 5-second run completed with 25,000 unique rows, 2,700,000 duplicate retries, zero errors, 4,567 unique insertions/s, about 493,220 duplicate retries/s, a 0.00367-second replay, and restart continuity. Each worker's peak resident memory was about 115 MB. The replay digest was `ec9b776132b39603bf867f12fa87da858cbf91400acd4473e3e21fb4c1921cd9`. These are measurements of local SQLite ingestion and replay, not detector scoring throughput or live-market capacity.

## Approved detector scoring soak

Measure the approved lenses, their evidence writes, and duplicate replay separately from the SQLite writer soak:

```bash
uv run reflex workbench-detector-soak
```

By default the command uses the saved synthetic payment sample, the saved local portfolio-news ledger, and the local NYC taxi NAB CSV. Each profile is fitted from its supported training inputs, explicitly approved as a review-only Reaction, and scored through its registered deterministic function. The news ledger is copied before replay; the source file is not modified. Results and evidence are written to temporary local ledgers, reopened, and checked for exact duplicate replay. No network calls, model calls during scoring, or external actions occur. Use `--profiles payment news taxi` to select profiles; `builder-news` selects the synthetic news Builder sample instead of saved portfolio news.

The report includes source, Reaction, decision, and evidence SHA-256 digests, events scored, review yield, end-to-end score-and-persist throughput, detector-call latency, per-profile process peak memory, errors, evidence counts after reopening, and duplicate replay matches. Review yield is the fraction flagged for human attention, not precision or accuracy. Payment and Builder-news examples are synthetic. NYC taxi holdout observations are NAB anomaly windows without independent point labels. The saved finance-news replay is not expert adjudication. These sample sizes and a local run do not establish sustained production capacity. Run the acceptance pack with:

On the saved local inputs on 3 December 2026, the measured result was:

| Profile | Rows scored | Review flags (yield) | Score + persistence | Detector p95 | Peak memory | Duplicate replays |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Payment sample | 25 | 1 (4.00%) | 207.81 events/s | 0.090 ms | 114.6 MB | 25/25 |
| Portfolio news | 55 | 4 (7.27%) | 316.87 events/s | 0.538 ms | 118.9 MB | 55/55 |
| NYC taxi holdout | 4,416 | 628 (14.22%) | 218.88 events/s | 0.068 ms | 323.6 MB | 4,416/4,416 |

Throughput includes writing each decision and event/finding pair to the temporary local ledgers. Detector latency measures just the registered function call. These are one-shot local measurements; the low row counts for payment and news make their throughput especially noisy. The yield is not a measure of anomaly correctness.

### Verification rerun on 4 December 2026

I reran the documented detector-soak command against the same saved local inputs after the current code changes. It used fresh temporary ledgers, explicitly approved each deterministic Reaction, reopened the evidence, and checked exact duplicate replay. These are new one-run measurements, separate from the 3 December results above; throughput is noisy on the small samples and is not a capacity promise.

| Profile | Rows / flags | Review yield | Score + persistence | Detector p95 | Peak memory | Duplicate matches |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Payment sample | 25 / 1 | 4.00% | 217.01 events/s | 0.102 ms | 114.6 MB | 25/25 |
| Portfolio news | 55 / 4 | 7.27% | 314.55 events/s | 0.545 ms | 118.6 MB | 55/55 |
| NYC taxi holdout | 4,416 / 628 | 14.22% | 225.75 events/s | 0.061 ms | 322.4 MB | 4,416/4,416 |

All three profiles had zero errors, zero model calls during scoring, and no external actions. Source SHA-256 prefixes were payment `fbe52d93`, saved news `2f88c3e7`, and taxi `d8fa6f7f`; the taxi source is the 4,416-row NAB sample. These yields are outputs for review, not precision or accuracy. Payment is synthetic, the saved news is not expert-adjudicated, and NAB labels are broad time windows rather than point-level truth.

```bash
uv run pytest tests/test_workbench_detector_soak.py tests/test_workbench.py tests/test_workbench_resilience.py -q
```

The Workbench home page explains the event-source → lens → Reaction → reviewer → feedback/replay path and distinguishes design, approval, and runtime. Agent cards display only counts from saved replay reports; detail views retain evidence, governance, approval, and revision controls.

## Optional semantic mapping before Builder authoring

The Workbench points to a separate synthetic example that uses NVIDIA Auto Ontology v1.3.0's actual SQLite schema extractor before REFLEX authors and runs a typed review Reaction. Because the existing Codex Luna CLI is not an HTTP model endpoint accepted by Auto Ontology, the sample business ontology is supplied manually and labeled as such; Auto Ontology does not generate or certify it. The demo verifies its table/column mappings and join against actual metadata, pins the ontology SHA-256 into the Reaction version, requires a separate approval command, and rejects a changed ontology on scoring. The full optional checkout, run steps, measured output, and limitations are in [the Auto Ontology bridge guide](../examples/reflex-builder/auto-ontology/README.md).

Run the focused access and concurrency suite with:

```bash
uv run pytest tests/test_workbench.py tests/test_workbench_resilience.py -q
```

It covers unauthenticated rejection, reviewer/reader scope, admin provisioning, event-ID deduplication and conflict rejection, audit entries, two separate server processes sharing agent state, and two independent soak workers writing to one SQLite store.

## Remaining limits

SQLite WAL and `BEGIN IMMEDIATE` provide single-host serialized Workbench state changes. There is no network deployment, TLS, SSO, token expiry/revocation, group sharing, or formal security review. The news watcher still uses DuckDB and a separate SQLite knowledge store; a transaction spanning those files and the Workbench database is not atomic. Direct concurrent writes from external REFLEX commands are not covered. Configuration/lens files are versioned to preserve the previous approved version during a revision, but filesystem writes and the database commit remain separate. The soak uses a saved public-news snapshot; it does not exercise a running feed, every profile's scoring function, power loss during arbitrary disk writes, or production-scale availability.
