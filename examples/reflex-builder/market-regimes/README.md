# REFLEX market-regime review demo

## Update: two separate review questions

This original study is a **completed forecast-residual review**, not a
sustained economic regime detector. Keep the archived result intact and
stage the simpler recent-context model for review using the new
`reframe_forecast.py` command: all 14 signature flags were contained in
the simple model's 15 flags, so signatures add no distinct review leads
on this historical slice. This is a post-holdout staging recommendation,
not fresh acceptance.

See [SHOCKS.md](SHOCKS.md) for the separate full-hour, past-only rolling
volatility shock and persistence demo with real BTC onset/recovery chart,
three candidate workload comparisons, and actual checkpointed raw-to-window
replay. It preserves the original run and does not approve a live lens.

## What does the original study do?

This example asks a deliberately answerable question: *which completed market
hours had unexpectedly high variability compared with their earlier context
and historical behaviour?* It compares a historical median, an inexpensive
conditional volatility reference and a single rough-path signature statistic.
The output is a versioned review lens, a historical held-back replay through an
actual REFLEX Reaction, and a human-readable shared review dashboard.

No data download, paid service, LLM calls at runtime or live trading is
needed. The two historical input files must already exist; they are not
copied into this repository.

## Run

From the repository root with the normal project environment:

```sh
PYTHONPATH=src:examples/reflex-builder/market-regimes \
OPENBLAS_NUM_THREADS=1 python examples/reflex-builder/market-regimes/build.py \
  --eurusd "$HOME/Documents/Deep Signature Forecasting/Data/eurusd-1m.csv" \
  --btc "$HOME/Documents/WSKMeans/data/Binance_BTCUSDT_minute.csv" \
  --out /tmp/reflex-market-regimes-demo
```

Use a new output directory; an existing one is never silently overwritten.
The full input bytes are hashed without retaining the entire file in memory.
Only the predeclared Oct 2020–Jan 2021 date interval is decoded. The EUR file
is 6.74 million rows, so the scan does read its bytes, but fitting is bounded
to 4,985 complete source-clock hours.

Artifacts:

- `review-dashboard.html`: standalone shared REFLEX review report.
- `lens.json`, `lens-semantics.md`: selected fitted package and its bound
  interpretation, version, source fingerprint and review cutoff.
- `source-profile.json`: source hashes, column-order/timezone warnings, gaps
  and eligibility counts; preserves distinction between missing and quiet.
- `candidate-*.json`, `heldback-*.csv`: frozen comparison artifacts and
  holdout scores, with raw minute evidence identifiers.
- `summary.json`: exact dated partitions, candidate losses, costs, rates, and
  per-market representative flagged/unflagged windows.
- `runtime-replay.json`, DuckDB/SQLite stores: three releases and actual
  durable Reaction outcomes.

See [SEMANTICS.md](SEMANTICS.md) for exact formulae, time boundaries,
field metadata, model fitting, calibration and score interpretation.

## Measured reference run

| Input | EUR/USD | BTC/USDT |
|---|---:|---:|
| Full source rows | 6,740,696 | 360,724 |
| Selected valid Close rows | 124,196 | 176,770 |
| Gap intervals > 1 minute | 278 | 3 |
| Missing minutes between selected bars | 52,924 | 350 |
| Incomplete nonempty hours excluded | 43 | 1 |
| Eligible complete hours | 2,039 | 2,946 |

EUR's declared OHLC header is inconsistent in 123,741 selected rows.
We do **not** guess a corrected mapping: only Close is used. EUR's source
timezone is unknown, and FX session closures are not filled. BTC timestamps
have verified epoch/date correspondence; it has no inferred quiet periods
during missing bars. These aren't cross-market synchronized observations.

| Stage | Eligible hours (EUR / BTC) |
|---|---:|
| Fit | 2,487 (1,024 / 1,463) |
| Selection | 622 (262 / 360) |
| Calibration | 1,301 (514 / 787) |
| Heldback replay | 575 (239 / 336) |

| Candidate | Selection loss (unpenalized) | Heldback loss |
|---|---:|---:|
| Market-specific median | 0.284807 | 0.573048 |
| Recent variability + abs move | 0.164902 | 0.223437 |
| Plus signature area | 0.163268 | 0.220315 |

The loss is equally market-weighted median absolute error in log1p(bp),
not a detector precision measure. The signature wins selection **by a hair**
after its predeclared 1% multiplicative loss surcharge (0.164900 versus
0.164902). Its incremental heldback loss reduction is 1.40% pooled: 2.49%
BTC, but EUR's error rises about 0.38%. Almost all the gain is explained by
cheap earlier-window variability and movement. A single time split and
small improvement are not enough to establish general superiority; the
context-only model is a credible simpler alternative and is preserved.

Example measured costs on the reference machine (not performance promises):
raw candidate scoring ~0.8/1.1/1.2 microseconds per row respectively,
earlier-half feature extraction ~4.4 microseconds baseline versus ~7.1
with area, and actual persistent Reaction ~6 milliseconds median
(around 167 completed-hour events/sec). The shared schema records a signature
even when a cheaper model is selected; feature-cost tests separately
measure the work that could be omitted. The selected historical package
flagged 26/1,301 calibration observations and 14/575 heldback observations
(2.43%). Heldback EUR 7/239, BTC 7/336. Rate drift is not automatically
recalibrated or claimed to be false positives.

A prominent BTC observation is 29 Jan 2021 08:00–09:00 UTC. Second-half
observed variability is 438.3 bp versus 62.3 bp expected from the fitted
context; earlier-half variability was 81.7 bp. This is a lead asking the
reviewer to inspect data and documented market activity, not evidence that
a particular event caused it or that a future return was predictable.
The JSON report also records flags and comparable unflagged hours separately
for each market (nearest fitted expectation on the same market):

| Market / source hour | Observed bp | Expected bp | Review? |
|---|---:|---:|---|
| BTC Jan 29 08:00 UTC | 438.34 | 62.33 | Yes |
| BTC Jan 26 09:00 UTC | 96.72 | 62.10 | No |
| EUR Jan 27 08:00 source clock | 17.62 | 5.43 | Yes |
| EUR Jan 22 05:00 source clock | 5.05 | 5.44 | No |

The reference run actually reloaded the package and released every heldback
window in three batches, reopened local stores twice, and released two
duplicate inputs. All 575 unique observations agreed exactly with offline
scores, flags, and evidence. Each batch persisted a checkpoint with its last
successful receipt, source event, cursor and cumulative flags; the next
release verified it survived reopen.

| Release | New scored hours | New flags | Record-only | Cumulative cursor |
|---|---:|---:|---:|---:|
| 1 | 192 | 6 | 186 | 192 |
| 2 | 191 | 1 | 190 | 383 |
| 3 | 192 | 7 | 185 | 575 |

No human has yet judged usefulness. The source ontology view is a
deterministic profiled mapping (not an automatic LLM semantic inference):
source entities, fields, time labels, grain, child-to-window lineage,
derived feature recipes, and explicit unresolved/abstained meanings.

## Tests

`pytest -q tests/test_market_regimes_demo.py` uses small synthetic minute
files and independently checked signature mathematics; no dependency on the
large machine-local history.
