# Predictive and temporal playbooks

Use these when the user needs an estimate of something not yet observed, an early warning, or a decision about how a process is changing. First say what decision is made and when, what one row/case represents, what the source knows by then, and what action a useful answer could change. Then select applicable playbooks below. A surprising completed record is retrospective anomaly review; it is not by itself a forecast or warning.

## Match the question to the playbook

| Business question | Playbook and unit | Useful simple comparison | Evidence to evaluate |
|---|---|---|---|
| What value/event volume is likely next week? | Forecast at a fixed origin and horizon | Last value, seasonal naive, or pooled seasonal median | Later horizon-specific error versus baseline, interval coverage if intervals are claimed, stability across time folds |
| Which open cases are likely to miss a deadline? | Supervised early warning at explicit case ages/origins | Current status/age rule, pooled rate, simple regularized logistic model | Case-level recall at agreed lead time, precision/workload, false warnings, missed outcomes, performance by time/cohort |
| How long until a process outcome, accounting for still-open cases? | Survival/time-to-event with censoring and a frozen risk origin | Kaplan–Meier or a simple stratified survival curve | Time-dependent calibration/discrimination, censoring support, observed-vs-predicted survival at named horizons |
| Which process path or delay is developing? | Prefix/process prediction or process monitoring | Current activity, elapsed time, simple transition/age baseline | Outcome or next-step quality at fixed prefixes, lead time, path coverage and per-case false warnings |
| Has performance shifted and stayed shifted? | Change/regime or sequential warning | Fixed limit, rolling reference, EWMA/CUSUM | False episode rate, detection delay, recovery and episode matching |
| Do sources disagree or is a step missing? | Reconciliation and data-quality checks | Exact keyed join, counts, tolerances, stale/missing rules | Matched/unmatched denominators, tolerated differences, late-arrival behavior, and independently checked exceptions |

Forecasting predicts a quantity at a future horizon. Survival estimates time until an event while properly retaining cases whose event has not yet appeared. Early warning predicts a defined future event from evidence available before it. Process methods use a case prefix or activity sequence. Change detection looks for a sustained shift. Reconciliation finds mismatches under an explicit key and rule. Choose only playbooks supported by the source; run each plausible one, plus a simple baseline, using comparable chronological evidence.

## Decision-time information and leakage tests

For each prediction origin, construct an explicit “known then” table. Each field needs a source, event time, earliest availability time, transformation, missingness rule and allowed window. Keep future outcomes and label-derived fields only in the evaluation table. Exclude a field if its availability cannot be demonstrated or if it encodes the result indirectly.

Before reporting predictive value, check all of the following:

- Freeze the target definition, prediction origin, horizon/lead-time requirement, unit (case/incident/series), and what counts as actionable before looking at holdout outcomes.
- Split chronologically by the time information becomes available and group the same case/customer/event together. Keep outcomes that cross a fold boundary out of training; purge/embargo where feature or target windows overlap.
- Fit imputation, normalization, peer assignment, vocabulary, feature selection and model parameters on development data only. Never use final case summaries, closure times, subsequent activities, future status, confirmed outcome, target-window aggregates, or label-informed IDs as early-warning features.
- Compare the simplest credible baseline and every feasible family on the same folds, outcome definition, origin, horizon and review workload. Do not compare methods at unrelated thresholds or select on the final holdout.
- Freeze predictions before opening independent labels. Report denominators, coverage/abstentions, uncertainty, calibration where relevant, lead time, false warnings, missed events, queue cost, and results across meaningful cohorts/time blocks. Do not turn a retrospective fit score into accuracy.
- For a claimed probability, test calibration on later data. For a claimed interval, measure horizon-specific coverage. State the population, dates and uncertainty; a single point estimate is not certainty.

If the source cannot recreate historical “known then” information, say that early-warning performance is not identifiable from this extract. Provide the supported retrospective analysis and exact requirement for a new prospective or point-in-time dataset; do not approximate a live warning by removing the last few rows from a completed case unless that emulates the actual decision-time feed.

## BPI process outcomes: an acceptance example

For a BPI-style event log, one case contains an ordered sequence such as *application created → validation → assessment → offer → completion*. A useful prospective question might be: “At the end of the first day after application creation, which still-open cases will be rejected or remain unfinished after 30 days, so an operator can intervene?” This is only a candidate question; the outcome meaning, formal completion, day-one availability and practical intervention must be confirmed with the business owner.

If and only if event time/order, case identity, point-in-time case prefix, a trustworthy outcome, outcome time and enough independent cases exist, build a row per eligible case at the declared origin. Use only prefix evidence known by that origin: elapsed age, activities already seen, elapsed gaps, prior counts and documented application attributes available then. Do not use eventual `Accepted`/`Selected`, final case outcome, last activity, full-case duration or later activities as predictors. Keep the later confirmed outcome in the separate label table. Compare a simple case-age/activity rule and a pooled or regularized supervised baseline with appropriate process/sequence candidates, on chronological case-level folds and the same review budget. Report outcome counts, warning lead time, false/missed cases, cohort/time stability and uncertainty; use the untouched holdout once.

Acceptance checks for this feasible path:

1. A reviewer can state what is known at the day-one origin and what outcome is predicted at day 30.
2. Automated assertions prove every feature's `available_at <= origin`, each target occurs after origin, no case crosses partitions, and all preprocessing is training-only.
3. Baseline and challengers are compared on identical held-forward cases and operating capacity; predictions are saved before labels are opened.
4. Results include eligible/abstained cases, positive outcomes, precision/recall or explicit uncertainty, warning lead time, false/missed cases, calibration if probability is claimed, and workload by material cohort.
5. If confirmed outcomes, point-in-time prefixes, or sufficient independent cases are absent, the run marks prediction “not answerable from this extract,” gives supported retrospective work, and names the exact missing evidence. It does not report a fabricated BPI prediction.

For the supplied blind BPI XES example in this package, `Accepted` and `Selected` are outcome-like attributes with undocumented meaning/availability; the export does not establish formal completion or real-time prefix availability. The existing standalone analysis correctly excludes those fields and describes trace span as retrospective triage, not early warning. Retain that limit unless source documentation and a valid point-in-time target/feature contract resolve it. An explicit predictive acceptance case is conditional guidance, not a claim that this particular extract passes it.

## Deliberately insufficient data: acceptance example

Suppose an extract has only 12 completed cases, no event timestamps or snapshots, no outcome labels, no stable customer key, and only one month of history. The request is to predict which customers will churn next quarter and warn staff 30 days ahead.

The correct answer is not a model score. State that the extract can support a count of supplied records and checks for missing values, but cannot establish churn risk, customer-level repeat behavior, a 30-day warning, seasonal patterns, or predictive accuracy. Do not infer customer identity from a coincidental name overlap. Ask targeted questions that change the path: what business event constitutes churn; what date the team must act; and whether dated customer histories/outcome confirmations can be supplied. Continue independent field profiling and data-quality checks. Offer a later prospective design once the evidence exists.

Acceptance checks:

1. The report separates “can do now,” “cannot infer,” and exact extra data needed (dated stable customer history, point-in-time fields, confirmed churn definition/outcome and outcome date, and representative volume/coverage).
2. It does not claim forecast accuracy, customer-level risk, seasonality or causality, and does not fabricate sample-size adequacy.
3. Independent data checks and a plain-language data request continue without pretending the blocked prediction ran.

## Evidence-driven questions and iteration

When a semantic ambiguity changes the candidate task, give a real example and ask the smallest high-value question. Examples include whether “completed” means a documented end event, whether a still-open case is a miss or censored, whether a warning at 2 days or 5 business days is actionable, or whether staff can intervene at a given process stage. State what each answer changes and continue unaffected discovery. Incorporate the answer into the target/origin/metric, preserve the prior interpretation, and rerun the affected comparison with a fresh validation slice if the goal changed. See [business context and answerability](business-context-and-answerability.md).
