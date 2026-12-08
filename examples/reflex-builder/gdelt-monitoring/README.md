# GDELT economics-coverage review: one real release, held-back arrival demonstration

**Question for a human reviewer:** Which publisher labels in a complete GKG
release have a concentrated economics-tagged coverage share under an explicit
fixed majority policy? This is a review of captured news metadata, not a
prediction of prices, economic outcomes, or the truth of reported events.
It is not a calibrated anomaly detector.

## Source discovery and boundary

The existing GDELT discovery run saved a complete GKG 2.1 WEB export for
3 Dec 2026, release 20261203210000. Its compressed archive SHA-256 is
ce79591a687a618a29bd2f242ecc4336609909110ed25c828b01e62119b563b1.
The first-1,000-row TSV is a profile sample, not the denominator. This
example scans the **full raw ZIP** (6,410,263 compressed bytes).

The existing November 23 Event-feed files each contain 10,000 rows with one
identical timestamp. The December GKG export is a different grain: document
metadata, also one release timestamp. They are not independent time windows
and must not be joined into apparently historical GKG training examples.
A public aggregate request to GDELT DOC TimelineVolRaw for economic/business
coverage over Sep–Dec returned HTTP 429; no extra snapshots are available.
Consequently fit, training selection, calibration and temporal test accuracy
are explicitly absent. Do not partition simultaneous publisher observations
and claim time separation. If an authorized longer archive is obtained,
first check contiguous releases, seasonality, duplicate syndication, and
publisher/topic support; then choose time-separated fit, selection,
calibration and evaluation via reflex.core.build_lens_package.

See [GDELT discovery](../gdelt-discovery/README.md), the
[GKG codebook](https://data.gdeltproject.org/documentation/GDELT-Global_Knowledge_Graph_Codebook-V2.1.pdf)
and [DOC API volume definition](https://blog.gdeltproject.org/gdelt-2-0-api-now-supports-raw-result-counts/).
The DOC API and GKG theme proxy are different semantics; don't combine the
measurements into one historical series.

## Source profile and review rule

- 1,499 unique GKG record IDs and 1,499 unique document identifiers;
  280 WEB publisher/source labels; 170 missing legacy Themes.
- 235 records (15.7% of the full release) have at least one exact
  ECON_ prefixed legacy theme. Multiple tags in one row count once.
  Missing themes count as untagged, not evidence of topic absence.
- Aggregate one observation per publisher label × release. Original record
  IDs are in provenance; URLs, titles, locations, people, organisations,
  claims and non-economic themes are not emitted. The nominal preceding
  15-minute slice labels a release, not verified publication or event time.
- Fixed rule: abstain below 10 records; review if the economics-tagged
  count is strictly more than half of the denominator. Exact 50% ties are
  not flagged. This interpretable threshold is an illustration, not tuned
  to a review-budget quantile. No forecast, no fitted comparison,
  no causal or sentiment claim, no external action.

From the complete captured release, 42 publisher labels met the minimum,
238 abstained, and **1 of 42 eligible** (2.4%) exceeded the majority
threshold. The flag had 10/12 records tagged economics (83.3%); an
unflagged, same-volume source in the very same release had 4/12 (33.3%).
This is a descriptive comparison, not a historical baseline or anomaly
label. Review whether editorial mix, GDELT topic labelling, or sparse
coverage explains the difference. Do not interpret the alert fraction
as precision/recall or a future review rate.

## Run it

The archive is a saved local discovery artifact (not checked into this example).
From repository root, pass the path to the existing complete GKG ZIP and a
new ignored output directory:

    uv run python examples/reflex-builder/gdelt-monitoring/run.py \
      --archive reports/reflex-experiments/gdelt-discovery/20261203210000/raw/gkg.zip \
      --discovery-summary reports/reflex-experiments/gdelt-discovery/20261203210000/interpretation-summary.json \
      --output .reflex-gdelt-monitoring/20261203210000

Outputs:

* source-profile.json: counts, release time, source hash and semantics.
* ontology-result.json: source-bound selected safe field meanings from the
  prior staged Luna discovery, two distinct grains, zero approved joins.
  The supplied discovery summary must match the actual GKG archive hash,
  release and full row count. The original proposal remains unapproved.
* reaction-approval.json: exact versioned deterministic rule and registered
  FunctionSpec artifact/Reaction digest; **demo-only** approval, not human/live approval.
* released-aggregates.jsonl, stream.sqlite, topics.sqlite, events.duckdb,
  state.sqlite: local durable arrival and evidence stores.
* observations.json, stream-replay.json, review.json: exact observation/parent
  identities, policy scope and evidence.
* review.html: shared REFLEX human-first renderer with a domain-owned
  context. No fitted historical reference has been invented. Visible
  ontology and BAU sections show source semantics, rejected join checks,
  per-release file cursor, replay/restart, duplicate and synthetic schema
  pause evidence. Inspectable audit details retain exact rule and source identity.

## Arrival/restart evidence

One previously recorded release was held back in **arrival batches,
not synthetic historical windows**. The actual append-only JSONL reader,
source checkpoint, durable EventListener topic and registered
ReactionRuntime processed 280 unique real source aggregate events. The
first batch had 70 complete records and one incomplete line; the incomplete
line waited, runtime stores were reopened, the completed line then arrived,
and subsequent compatible appends finished. Release counts were
70/1/70/70/69. One identical event repeat was suppressed, source cursor
281 and topic offset 280. Finally, an explicitly **synthetic schema-control
row** with one extra field paused before line 282; it was not a real
publisher observation and did not enter the topic. The durable listener
produced exactly 280 observations; independent batch scoring matched every
event's payload and stable observation ID. One release cannot test genuine
late event times. No model calls or action nodes.

The rule cost is constant arithmetic after aggregate/evidence validation.
Source processing is one bounded pass over at most 50,000 GKG rows / 256 MiB
uncompressed; provenance retains one record ID per row, and there is no
rolling fitted state, embedding or LLM call. Local replay of the saved
release took about 3.2–3.7 seconds on the demonstration Mac. Timing includes
file/checkpoint/topic/ledger I/O; not a production throughput claim.

The HTML was rendered at an actual 390 px viewport; all decision-relevant
text fit without horizontal clipping. **Human usability testing and
approval remain pending.** No always-on external feed, automatic refresh,
training deployment, external actions or real-time service are configured.

## Why no more models yet? Time-series playbook

There are many publishers but only **one point in time**. A publisher
concentrating on economics could simply be a business news specialist.
Clustering the 280 publishers would describe differences *within this
release*, not unusual change from a historical norm. There is no earlier
training period, later calibration or untouched future test: no candidate
has won a statistical competition. The fixed majority policy is displayed
as a worked calculation, not a fitted anomaly score. Of 280 publisher
labels, 238 are abstentions (not assessed), not 238 negative results.
83.3% means 10 of 12 metadata records tagged economics, not an 83.3%
chance of an economic event.

Once comparable real releases are available, start with the cheapest
historical median/robust-spread baseline; try time-of-day/weekday profiles
and publisher-specific references only with sufficient repeated support,
and rolling/lightweight models only if measured incremental value warrants
them. Several weeks of complete, consistently interpreted release windows
(e.g., eight to twelve weeks as an initial investigation) are preferable
to one cross-section. Account for missing archives, changes in source
coverage, duplicated/syndicated reporting and missing theme tags. Split
by actual time: fit, later training selection, later calibration, and a
later untouched evaluation. Fifty eligible calibration observations at a
2% target give just one nominal tail slot; correlated reports reduce
effective support, so do not assume that is adequate. Report workload,
stability, eligible and abstained denominators; accuracy needs independent
outcomes or human judgements. All these candidate comparisons are **not
run** in the single-release demo.

The shared review now includes actual **playable saved batch receipts**:
each recorded source cursor, cumulative topic decisions/assessment count,
review count, and new finding from that batch. The last two receipts show
the duplicate (cursor advances, no extra decision), followed by the
explicitly synthetic changed-field record (cursor stops). The ontology
section shows the prior staged interpretation and zero approved joins.

An eventual ongoing connector would consume the upstream release manifest
and remember the last fully committed archive timestamp/digest. Restart
would catch up missing complete archives in order, verifying digests
before scoring; only advance the release cursor after all decisions
commit. A repeated identical source ID is a retry; source revisions or
schema drift pause for approval. Track feed freshness, backlog and errors.
This is a proposed upstream manifest/catch-up design, **not implemented
or live**. The local held-back file/topic checkpoint is what this demo
actually demonstrates.

To revise presentation without a new retrieval or runtime replay, rerender
the exact saved receipt directory. The reader rechecks policy identity,
source archive digest, aggregate and observation IDs/payloads, duplicate
and synthetic stop receipts; it records hashes of every input used.

    uv run python examples/reflex-builder/gdelt-monitoring/render_review.py \
      --receipt .reflex-gdelt-monitoring/20261203210000 \
      --output .reflex-gdelt-monitoring/readable-review

The original source/ledger receipts are unchanged. The revised output
contains HTML and the report JSON only; no new events, external requests,
fitted model or approvals are created.
