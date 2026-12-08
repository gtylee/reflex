## What the lens means

This is a **review-only detector of realized variability surprises**, not a
classification of economic regimes, market-direction predictor, trading
strategy, or independent label of anomalous market behaviour. A finished
market hour can be unusual because of news, session activity, or bad data;
the human reviewer decides whether to investigate. There are no external
actions and no LLM inference in the runtime.

### Source-to-window contract

Only the positive finite Close column is used. The EUR/USD semicolon header
describes High, Low, Open, Close, but the first three positions fail that
declared OHLC ordering frequently; do not relabel them, infer an OHLC
mapping, or use volume. EUR timestamps are source-clock labels with
unverified timezone, provisionally tagged UTC solely to preserve calendar
ordering. BTC/USDT epoch milliseconds must agree with the UTC date field.
Do not synchronize these two markets or infer session clocks. Sort valid
minutes ascending, check declared input ordering, invalidate duplicate
timestamps, exclude partial hours and gaps; never pad a closed or missing
market with zero returns. Crypto gaps indicate absent records; FX closures
and missing records are not distinguished.

A window begins on a source-clock hour boundary and requires exactly 60
successive unique minutes. Score at the window end (final minute label plus
one minute). Each observation preserves all 60 raw minute identifiers, linked
to the full source SHA-256. No minute is reused between windows. In each
half use 30 prices, 29 within-half returns; intentionally omit the return
crossing the half-hour boundary.

Let `x_j = 10,000 log(C_j/C_0)`, for `j=0..29` in one half-hour. All
price-valued quantities are log-return basis points, not annualized:

| Feature | Definition |
|---|---|
| Observed variability | second-half sqrt(sum of squared increments of x) |
| Context variability | first-half same measure |
| Context movement | signed first-half x_29 |
| Context path shape | signed first-half antisymmetric level-two time-price signature area; t_j=j/29, piecewise linear segments, A=(S_(t,x)-S_(x,t))/2 = 0.5 sum(t_j Δx_j - x_j Δt_j) |

Only the earlier half supplies context. Variability magnitude, absolute end
move and absolute signature area are mapped with log1p. The target is
log1p(second-half variability in bp). Thus the signature adds one
path-order-sensitive statistic; it is not a deep signature model.

### Fitted reference and score

Each candidate uses a separate historical reference per market. The median
baseline predicts the training median of log1p(target); the context baseline
uses first-half variability and absolute movement; the signature candidate
adds absolute path area. For the latter two, standardize transformed features
using training mean and population standard deviation; drop constant predictors
explicitly. Solve ridge least squares with penalty 0.05 on standardized
coefficients (average squared error, unpenalized intercept), then set intercept
to the training median of target minus fitted feature term. Clip the expected
log variability at zero. The residual scale is 1.4826 times median absolute
deviation, computed only from training residuals. Constant residual scale,
unknown market and malformed windows are unsupported.

With expected log variability m and fitted residual scale s, score =
max(0, (log1p(observed bp)-m)/s). The displayed comparison in physical units
is expm1(m) bp. The one-sided surprise is attributed entirely to the observed
variability; context only sets the reference. This is not a causal
explanation or distributed feature importance.

### Selection/calibration and time separation

The study partitions use source-calendar dates, each interval half-open:
fit Oct 1–Dec 1, 2020; selection Dec 1–16; calibration Dec 16–Jan 18,
2021; immutable heldback replay Jan 18–Feb 1. Fit every candidate on the same
earlier observations. After selection, the common builder refits the chosen
model on fit plus selection observations; each one-candidate comparison also
refits on those same rows. Selection loss is the equally market-weighted median
absolute prediction error in log1p(bp); add a predeclared 1% multiplicative
loss surcharge to the signature candidate as a complexity preference,
not a monetary estimate. Candidate models, including the selected one,
are saved before opening heldback scores. Separate time windows avoid raw
minute overlap; the sample is historical, not independently timestamped
prospective evidence.

Use the pooled empirical 98th-percentile calibration score with NumPy
`method="higher"`. Flag only strictly greater scores, so ties reduce the
calibration count. The 2% target is a nominal review-workload preference,
not a future rate guarantee. The frozen refit may use selection, but calibration cutoff estimation uses
only calibration rows, never replay data; observed per-market review rates need not equal one another.
The heldback loss diagnostic has no ground-truth anomaly labels. No
precision/recall, investment or economic improvement is inferred.

### Runtime and review

A new NativeEvent represents a completed normalized hour; the same saved
lens package is bound to a versioned registered Reaction. Historical
heldback windows are released in three batches; stores are reopened between
batches, with repeated prior inputs to demonstrate idempotence. No live
broker or stream is connected. Derived observation IDs, score, flag and
raw evidence are checked against offline scoring. A human should compare
each flag with the earlier price path, an unflagged hour in the same market
with similar fitted expectation, and independently documented events/data
coverage; record whether the lead was useful. No fabricated verdicts or
automatic retraining. Human usefulness acceptance remains pending.
