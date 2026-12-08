# Northwind: completed-order shipment delay review

**Decision:** once a shipment is recorded, ask whether the elapsed order-to-shipment
calendar days merit a human review. This is a retrospective comparison, not an
early warning, promised delivery date, carrier scorecard, or causal diagnosis.
Microsoft Northwind is a teaching database, not real or representative customer
activity.

## Run the example

Use the six privacy-minimized CSVs produced by the adjacent
[Northwind discovery example](../northwind-discovery/README.md), and the exact
pinned Microsoft SQL sample at the revision recorded there. Its SQL SHA-256 must
be `3cc62b3fca6d244a47dbde698b809331e4f85988a0685b2b370717d431e94871`.
The discovery `orders.csv` has an order date but **no shipment date**. This
example recovers `Orders.ShippedDate` locally from the pinned SQL, using the
same discovery extractor, and checks that every discovery CSV row matches the
allowlisted original fields. It never fabricates missing dates or writes raw
contact/address fields, and requires no external provider or credentials.

```sh
uv run python examples/reflex-builder/northwind-monitoring/build.py \
  --data /tmp/reflex-northwind-data \
  --sql /path/to/instnwnd.sql \
  --out .reflex-northwind-monitoring/run-1
```

Use a fresh output folder each time. `--skip-stream` runs just the fit and
historical report. The default run also releases all held-back completions
through the actual bounded append-only JSONL adapter and topic listener.

Open `review-dashboard.html` in a browser. It uses the shared mobile-friendly
REFLEX review renderer, with an explicit domain-specific technical walkthrough.
From the header, jump to **Orders to review** for the actual queue, **What the
data means** for all five verified foreign keys, measured cardinality and row
lineage, **Compare methods** for the measured comparison options, or **See
ongoing review** to expand the recorded
receipt at each release. These are static records of the actual local replay,
not a live dashboard sending new events. The build-only option explicitly
shows that no BAU execution was performed.
The following local artifacts are written; they are not committed:

- `source-receipt.json`: source digests, row counts, documented join evidence,
  observed many-to-one cardinalities, mapping, and abstained order IDs.
- `lens.json`: frozen package; feature meanings, exact training and calibration
  boundaries, candidate selection, fitted references, threshold and digest.
- `order-scores.csv`, `held-back-completed-orders.jsonl`: every held-back
  completed order, its score, flag, exact source evidence, and normalized event.
- `review-report.json`: evidence-first review, group diagnostics, all three
  flagged examples, comparable unflagged order, exact additive contributions.
- `summary.json`: compact actual fit/calibration/replay outcome.
- `candidate-audit.json`: extra method diagnostics on the same original fit
  and selection blocks, separate from the frozen candidate decision.
- `stream/`: demonstration approval, actual append-only source, SQLite cursors
  and topic log, event ledger, runtime state, and `stream-report.json`. The latter includes the actual
  per-release committed observation/review IDs, cursor/offsets, duplicate/late
  counts, and pending review state.

## Meaning and temporal availability

All five relationships are explicitly declared in the **pinned SQL**, not
assumed from numeric overlap. Verify child references and unique target keys
on the complete local extracts:

| Relationship | Matched source rows | Unique target keys |
|---|---:|---:|
| Orders.CustomerID → Customers.CustomerID | 830/830 | 91 |
| Orders.ShipVia → Shippers.ShipperID | 830/830 | 3 |
| Order Details.OrderID → Orders.OrderID | 2,155/2,155 | 830 |
| Order Details.ProductID → Products.ProductID | 2,155/2,155 | 77 |
| Products.SupplierID → Suppliers.SupplierID | 77/77 | 29 |

The `(OrderID, ProductID)` composite detail key is verified unique. Aggregate
line count at **one order header** before scoring, rather than repeat and sum
header facts across detail rows. Customer, product and supplier joins verify
integrity only; current catalog inventory, supplier assignment, product price,
order value, required delivery date, freight and employee identity are **not**
scoring features. No historical modification timestamps exist, so line and
shipper fields are assumed available by shipment completion; the example
never claims they were available at order placement. Date-only resolution
uses midnight UTC strictly for sorting, with no inferred intraday times.

There are 830 orders, 809 with positive recorded completed intervals (1–37
calendar days), and 21 without a shipment date. The latter **abstain**:
missing shipment information proves neither delay nor completion. The source
receipt uses an explicit code-owned mapping backed by declared source keys;
it is not an LLM-authored ontology or a human-pilot approval. Related rows
remain traceable from each normalized completion event but repeated customer,
product or shipper IDs are not used as unique event evidence across cases.

## Score and actual measured results

Split by **completion date**, keeping equal completion dates together:

| Block | Completion dates | Orders |
|---|---|---:|
| Fit | 1996-07-10 to 1997-06-30 | 327 |
| Candidate selection | 1997-07-01 to 1997-09-30 | 105 |
| Calibration | 1997-10-01 to 1998-01-30 | 166 |
| Held back | 1998-02-02 to 1998-05-06 | 211 |

Compare a pooled median to medians conditioned on shipper ID and one-vs-many
line count. Peer assignment never sees the duration being scored; groups with
less than 20 fitting cases use the pooled fallback. Both candidates achieved
2 calendar days of median absolute error on the later training block. The
simpler pooled candidate won the declared tie break. Refit it on the combined
432 training orders to a 7-day median. This is useful evidence that a more
complex comparison is not necessarily better; MAE is not anomaly precision.

### Why not a more elaborate detector?

The original two candidates participated in frozen model selection. As a
separate diagnostic, use the same 327 early training orders and the same 105
later training orders to examine four other ordinary-time comparisons. None
participates in package selection or changes the calibration or held-back
results. Groups require at least 20 earlier cases and otherwise use the
all-order median.

| Comparison | Median absolute error (days) | Mean absolute error (days) |
|---|---:|---:|
| All-order median (selected) | 2.0 | 3.39048 |
| Shipper × one/multiple lines (original alternative) | 2.0 | 3.39048 |
| Shipper only (diagnostic) | 2.0 | 3.39048 |
| Line count category only (diagnostic) | 2.0 | 3.40952 |
| Order quarter (diagnostic) | 2.0 | 3.39048 |
| Order month (diagnostic) | 2.0 | 3.55714 |

The original shipper/size model falls back to the all-order reference for 20
of 105 later training cases. All three shipper medians are 7 days. None of
the four extra variants improves either error measure. The fitting period
has only about one year of completed shipments, so the seasonal comparisons
cannot establish repeatable annual effects.

We do not introduce unsupervised clustering or Gaussian mixtures merely
because they exist: grouping on the observed shipment duration could make
slow orders their own peers, while a shipper ID is a category rather than a
distance. More elaborate grouping would need defensible features and evidence
of useful reviews. These are measures of usual-time estimate quality, not
detection accuracy or causal explanations. The separate review budget
controls workload, not the prevalence of genuinely problematic orders.

The measured fitted package version is `ddd1dd85dbc68f86` (SHA-256
`ddd1dd85dbc68f8661ffc84b323d3009e03aa072fc5cd22ac671b93a22031478`),
with the complete verified source fingerprint
`e3750451dcd1cbf6980d3737a82ddd0a9ea2b3238957e4192fdeca05c5b02d30`.

The one-sided score is `max(0, actual shipment days − historical median days)`.
Its unit is calendar days, so no scale transform is necessary. Line count and
shipper are contextual grouping features with zero direct score contribution.
The separate calibration block sets a 5% review-budget cutoff of 22 extra days;
score **strictly greater than** 22 is flagged (two ties not flagged). On that
block, 8/166 (4.82%) are flagged. Held-back replay flags 3/211 (1.42%), which
is the measured later workload, not a guaranteed future review rate.

- Order 10924: 35 days versus typical 7; score 28, above 22.
- Order 10927: 34 days versus typical 7; score 27.
- Order 10970: 31 days versus typical 7; score 24.
- Comparable unflagged Order 10851: 7 days versus typical 7; score 0.

All three flagged scores have exact additive explanations. These flags tell a
reviewer which order records to investigate, not why shipments took longer.
Northwind has no independent anomaly labels or delivery outcomes; no TP/FP,
precision/recall, or SLA claim follows. A real operator would verify the
actual order and shipping history and record useful / not useful / needs context
with a rationale, attached to the exact observation and approved lens version.
No human verdict is simulated here. The dashboard's actual mapping example
shows Order 10924, ordered 4 March 1998, shipped 8 April 1998, 3 distinct
detail lines, recorded shipper ID 2, and 35 calculated calendar days. It
links each derived fact to the precise source row keys and source fingerprint.

## Held-back append-only replay

After saving and reloading the fitted artifact and separately scoring the batch,
stream the 211 actual held-back completed-order events through the existing
`FunctionRegistry`, `ReactionRuntime`, `AppendOnlyJsonlSource`, `IncrementalEventPull`,
and `EventListener` (no custom core or external actions). The runtime registers
an exact artifact digest covering the package and example source/lens code.
The local demonstration uses an explicit scripted review-only approval; this
does not authorize real business deployment. The already-completed snapshot
provides one normalized completion event per order, **not** a synthetic process
activity sequence or proof of a real-time production feed.

The measured replay delivered 70, 72 and 70 complete appended records (one
identical duplicate). One partially written row waited for its newline across
a restart; one actual completion was deliberately released late and scored
once. At completion the cursor recorded 212 lines/177,684 bytes, 211 unique
processed events, one duplicate and one late event; topic offset 211 and zero
quarantines. Every stored observation's full score, review flag, package
identity and parent evidence matched the frozen batch output, retaining exactly
3 reviews and 211 observations. A separate synthetic incompatible schema probe
at line 213 paused before that row, without scoring or advancing the cursor.
There were **zero runtime model calls and zero external actions**. The
expandable BAU receipts show 70, 71, 70, and 0 new unique observations,
with 0, 2, 1, and 0 new reviews, and cursor line numbers 70, 142, 212, and
212 respectively. Those counts are read from the actual committed decisions,
not a prewritten timeline.

A real BAU source needs an independently approved source mapping and version,
a trusted data owner, source freshness/correctness checks, review queue owner,
poll cadence, acceptable lateness, retry/error escalation and retention policy.
This is the bounded local replay contract, not a distributed broker or a
production high-availability claim. Semantic changes require a new mapping,
versioned lens replay, and explicit approval; the demo never silently changes
the serving package.

## Tests

`pytest tests/test_northwind_monitoring.py` exercises synthetic normalization,
score-time and peer invariants, invalid input rejection, exact package reload and
local append-only replay. The exact pinned sample/dashboard comparison is optional:

```sh
REFLEX_NORTHWIND_DATA=/tmp/reflex-northwind-data \
REFLEX_NORTHWIND_SQL=/path/to/instnwnd.sql \
uv run pytest tests/test_northwind_monitoring.py
```

With both paths supplied the real extract tests also verify that tampered input
fails closed. The actual demonstration regenerates the dashboard from the
saved observations rather than fabricating examples or changing the fitted model.
