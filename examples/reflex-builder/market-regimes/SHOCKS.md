# Realized volatility shocks, not forecast errors

## Two questions, kept separate

The original half-hour experiment (see `SEMANTICS.md`) measures a
completed second-half realized-variability residual against a conditional
expectation based on the first half. The signature candidate happened to win
its predeclared selection loss by a negligible amount after the complexity
surcharge. On the single historical heldback block all of its 14 flags
were also among the simpler recent-context candidate's 15 flags. There
are no independent anomaly labels or human verdicts. This is not evidence
that signatures detect a new economic regime; the exact archived packages
and results remain unchanged. Stage the simpler context candidate with
`reframe_forecast.py`, recognizing that the revised recommendation was
formed **after** seeing that heldback block. A genuinely untouched later
period would be needed for a prospective acceptance claim.

The separate shock study asks when **whole-hour realized variability**
exceeds its own earlier rolling history and whether elevation persists.
The input data and originally predeclared date boundaries are the same:
no paid data, future market observations, or trading.

## Source, temporal contract, and feature semantics

Use positive finite minute closes only. A source hour requires exactly 60
consecutive distinct bars; full-hour RV in bp is
`1e4 * sqrt(sum(diff(log(close))**2))` (59 returns, not annualized).
The observed hour is assessed only once complete, at hour-start plus
one hour, rather than claiming the move was known at hour-start. No
inter-hour return, missing-hour interpolation, or cross-market joining.
EUR timestamp timezone and OHLC header meanings remain ambiguous, so
neither EUR calendar seasonality nor verified cross-market chronology is
inferred. BTC timestamps are verified against the UTC epoch.

For each market, maintain a deque of the previous 48 **eligible completed**
hours, with a maximum age of seven source-calendar days. This is not
necessarily the preceding 48 clock hours (FX closes on weekends).
The current hour is excluded from the reference. Insufficient history or
zero prior spread abstains. Label a gap explicitly and reset EWMA and
CUSUM at missing hours; the past reference may include prior valid hours
within the seven-day limit. No claims about seasonality.

Calculate:
- `m = median(log1p(RV_past))`, reference in bp `expm1(m)`.
- `s = 1.4826 * median(abs(log1p(RV_past) - m))`.
- signed `z = (log1p(RV_current)-m)/s`.
- immediate shock score: `max(0,z)`.
- EWMA excess: `E_t = .35*max(0,z_t) + .65*E_(t-1)`.
- CUSUM excess: `C_t = max(0,C_(t-1)+z_t-.5)`.

The statistics are dimensionless, not probabilities or confidence
intervals. EWMA and CUSUM represent memory of recent contiguous evidence,
not forecast errors or actual economic regime labels. The same rolling
features are calculated for all three fixed-statistic candidates. No
IF/GMM is needed for these prescribed, one-sided temporal definitions:
generic density methods also flag low or unusual states and would add
fitting complexity without labels or a clear benefit. The robust rolling
baseline remains the comparator.

The previous 48 hour IDs and prior fitted center/scale are written to
`rolling-lineage.json`; each observation retains its own 60 raw-minute IDs.
Reference history can cross the train/test boundary **only forward in
time**, as it would in a continuation deployment, never the reverse.

## Locked folds, calibration and incident policy

| Block | Source-clock range (half-open) | Assessed hours |
|---|---|---:|
| Fit | 1 Oct–1 Dec 2020 | 2,391 |
| Selection | 1–16 Dec | 622 |
| Calibration | 16 Dec–18 Jan 2021 | 1,301 |
| Held back | 18 Jan–1 Feb | 575 |

96 fit-block hours are warm-up abstentions (48 per market). All other
eligible hours in the reference run are assessed. Thresholds are fixed
using the 98th-percentile higher order statistic, strict greater-than.
As a secondary diagnostic each candidate's training cutoff is applied
on the selection block; absolute deviation from nominal 2% review rate
measures workload stability, not detection quality. All three candidates
are staged independently before scoring heldback. EWMA is the predeclared
primary *persistence demonstration*, not an accuracy-selected winner.

An incident starts on the first flag and is marked sustained on a second
flag before recovery. Recover only after two assessed consecutive
unflagged hours. Gaps close the observed prefix with recovery unknown;
right-edge incidents are right-censored. The timestamps in the summary
are **hour-start labels**; a decision is available at the corresponding
hour end. The policy is deterministic and causal, not an inferred latent
state classifier.

| Score | Calibration flags | Held-back flags | Incidents | Sustained |
|---|---:|---:|---:|---:|
| Rolling MAD | 26 | 2 | 1 | 1 |
| EWMA | 26 | 2 | 1 | 1 |
| CUSUM | 26 | 0 | 0 | 0 |

The single observed held-back episode is BTC/USDT, 29 Jan 2021.
The instantaneous MAD flags hour-start 08:00 and 09:00 UTC; EWMA
flags 09:00 and 10:00; both capture the same broad episode. It illustrates
the one-hour delayed persistence behavior, not superiority. CUSUM has
a much higher frozen cutoff and flags nothing on this held-back period.
The protocol does not label missed or false incidents. Peak observed
hourly variability in the EWMA episode: 620.57bp (5.17× rolling typical).
The chosen chart is a deliberately prominent real observed episode,
not a random or independently labeled one.

The nominal workload target does not transfer mechanically: 26/1,301
calibration flags (~2%) became 2/575 (~0.35%) for MAD and EWMA, none for
CUSUM. Costs are separately recorded: raw source scanning, feature
generation, package build, scored observation creation and actual
durable raw-hour Reaction replay. Times are machine/run dependent.

## Recorded BAU rehearsal

Release actual raw 60-minute slices in three historical batches; derive
RV and rolling features afresh from each arriving slice. Start the
first holdout batch using the end-of-calibration rolling state derived
only from earlier complete hours. Write completed-hour inspection events
with raw source IDs and their rolling-reference lineage, run the same
versioned fitted Reaction, persist the cursor and rolling state, then
close/reopen DuckDB and SQLite between releases. Check every output
ID, score, flag and raw evidence against independent offline batch
scoring. Recompute causal incident policy on the available prefix (not a
separate autonomous incident service). Actual batch receipt counts:
192, 191, 192; new flags 0, 0, 2. No external actions or model calls.
All 575 observations matched. This is **recorded raw-to-window playback**,
not a live minute listener, venue integration or deployment approval.

## Reproduce

From the repository root:

```sh
export PYTHONPATH=src:examples/reflex-builder/market-regimes
export OPENBLAS_NUM_THREADS=1

# Stage the cheaper residual review from the archived first run produced by build.py.
python examples/reflex-builder/market-regimes/reframe_forecast.py \
  --archive /tmp/reflex-market-regimes-demo \
  --out /tmp/reflex-market-forecast-staged

# Separate real historical shock review, no archived model inputs.
python examples/reflex-builder/market-regimes/shock_demo.py \
  --eurusd "$HOME/Documents/Deep Signature Forecasting/Data/eurusd-1m.csv" \
  --btc "$HOME/Documents/WSKMeans/data/Binance_BTCUSDT_minute.csv" \
  --out /tmp/reflex-market-shocks

# Single user-facing report including both questions and real episode chart.
python examples/reflex-builder/market-regimes/combined_report.py \
  --forecast /tmp/reflex-market-forecast-staged \
  --shock /tmp/reflex-market-shocks \
  --out /tmp/reflex-market-combined.html
```

Each build writes a distinct output directory, no source or archived
artifact changes. Candidate packages staged for review only. No human
review or independent economic regime truth is available; no strategy,
future prediction, precision/recall or trading result is asserted.
