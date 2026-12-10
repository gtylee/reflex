# Standard REFLEX runbook: raw data to a working checker

This is the default recipe for both the repository builder and the
standalone application builder. The user need not know the data or the
maths. Begin with the [human-context playbook](human-context-playbook.md);
explain each stage in familiar terms, using real examples, counts and
units. Do not ask the user to decide which model to use.

## 1. Understand the data and the business question

Before analysis, use the measured ontology to explain in beginner-friendly
language who and what exists in the records, how entities and roles interact
in a normal example, lifecycle, event grain and timing, and what meanings are
confirmed versus inferred. State the relevant business outcome and what
problem REFLEX thinks the user wants solved; explain why the data can or
cannot answer it. Anchor confirmed meanings to ontology evidence and keep
hypotheses labeled. Do not dump schema or rely on unexplained jargon. Ask a
targeted question if ambiguity could change the framing, while continuing
unrelated work.

Assume the reader has no shared context and has never seen the dataset. Begin
with a concrete human vignette that explains who/what is involved and how the
process normally works; define unfamiliar event terms immediately. Then open
the report with a plain-language account of the business objective,
entity/process, represented population and units, what success or a useful
decision means, the questions being answered and why, and the chosen
outcome/metric definitions. Explain what the investigation intends to learn
separately from what the available evidence permits. Give each chart
its question, axes/units, denominator, finding and implication; give each
model its business purpose and reason it fits. Every analysis section, Lens,
chart, model and recommendation repeats its business question, why it matters,
represented population/time/units, intended outcome or decision, metric
meaning and the evidence that would support or disconfirm it before technical
details. Keep incidence, rate, duration and volume distinct. Attributed burden
contributions must be disjoint and reconcile, or be clearly marked overlapping
and never summed. An unfamiliar reader must be able to explain each item and
the decision from the report alone; otherwise it fails even if the analysis is
statistically correct. Order each explanation as question, answer,
interpretation, concrete case/chart and action. Put technical evidence in an
appendix after the story; compliance headings are not a substitute for one.
Explain the working theory as a hypothesis unless a suitable causal design
supports stronger language, and show supporting/contradictory evidence,
ranked alternatives and what would change the interpretation. Every headline
metric must pass the business-meaning gate: intuitive units, denominator,
normal comparator, affected cases/frequency, typical magnitude, materiality
and persistence when supported. If unsupported, say what is missing. An
excess-day aggregate or anomaly score is only a prioritization aid or technical
appendix measure, never actual delay or loss. Follow the
[investigation and independent verifier loop](investigation-and-verification.md).

The first page must also stand alone as a concise overall summary: explain the
business/objective and normal process, dominant findings and consequences, the
best-supported working explanation and key unknowns, and two or three
prioritized actions. A contents list or metric table is not an executive
summary. The verifier reads only the first page first and checks that an
unfamiliar reader can explain the overall picture and decision from it.

Profile the actual source before looking at labels or the answer.
Show what a record means, dates, counts, units, examples, missing
information and relationships. Separate measured facts from hypotheses.
Propose two or three supported business questions when the user has not
picked one. Choose a bounded, reversible first question and explain why
it helps. Ask only focused questions for semantics that materially alter
the decision. Keep provisional meanings visible.

When these findings will be useful again, keep a proportionate local Markdown
wiki following the [data knowledge wiki playbook](data-knowledge-wiki.md).
Record source lineage, field semantics, observed workflow shapes, aggregate
profiles, exceptions, evidence/model recipes, decisions and follow-ups. Link
to deterministic profiles and ontology lifecycle artifacts; keep measured
facts, hypotheses and user-confirmed meanings distinct. A small analysis may
fit on one page or omit a separate wiki when little durable knowledge is
expected. Do not copy row-level secrets or personal data into it.

For a process-improvement goal, use the [process-improvement playbook](process-improvement-playbook.md). First establish the case/activity/lifecycle
contract and endpoint uncertainty. Profile observed stages and path
archetypes, separate paired hands-on time from evidenced waits and unknown
gaps, then compare repeats and outcomes with explicit denominators and
censoring. Do not default to generic outlier detection for a process
improvement question.

For each question, keep an answerability ledger: what is answerable now,
what evidence and coverage support it, what cannot be inferred, and the
exact data or business definition needed next. Assess history, label
meaning/timing, decision-time feature availability, order, stable keys,
coverage and independent sample support against the requested target and
horizon. There is no universal adequate row count. Say when a forecast,
warning or subgroup result is under-supported, while continuing independent
profiling, data-quality work and descriptive analysis. Follow the
[business-context and answerability playbook](business-context-and-answerability.md).

Ask ranked plain-language follow-up questions only when an answer could
change the decision, target, origin, horizon, review action, acceptable
misses or required data. Give a concrete source example, reasonable
alternatives, their consequences and a provisional assumption; do not ask
the user to pick fields, metrics or algorithms. After an answer, record
what changed and rerun only affected work. If the target changed, treat it
as a new experiment and use fresh validation evidence. Do not wait on a
clarification to complete unrelated work.

## 2. Define what one reviewable item is

Compare plausible raw-record, causal window, completed-case and incident
representations where relevant. Identify the physical source, subject,
event/effective/availability timestamps, features, native units, direction
of interest, expected behaviour, evidence and desired review action.
Freeze usable information available at the decision time; prohibit
future-outcome or label leakage. Agree practical review capacity and
what a missed problem costs. Do not claim that data contains a signal
it cannot contain.

If a future decision is useful, state whether it is a fixed-horizon
forecast, a time-to-event estimate with censoring, an early warning from
an open-case prefix, process-path prediction, sustained-change warning,
or reconciliation/data-quality check. Read the [predictive and temporal
playbooks](predictive-playbooks.md). A completed-case anomaly does not
become an early warning by relabeling it. Require the source's actual
point-in-time information, target timing, stable unit, outcome definition
and enough independent support for the intended claim.

## 3. Design the experiment BEFORE fitting

Separate chronological development, candidate-selection, calibration and
untouched holdout periods; group simultaneous observations and preserve
past-only windows/relationships. Use rolling or blocked folds for
candidate selection inside development. If time is not inherently
ordered, use a defensible grouped split that prevents related records
leaking. Record row/item/incident counts and support at every boundary.
Choose the *same* target, grain-aware matching rule, metric, decision
timing and reviewer workload across candidates, with explicit mapping
when comparing different representations. Do not use holdout results
to choose method, feature, threshold or policy.

## 4. Run a broad champion/challenger tournament

**Try every applicable method family, not just the first one that looks
good.** Inventory candidates before fitting. Execute every technically
and economically plausible family using at least one sensible
configuration, small bounded variants where worthwhile, and inexpensive
defaults. If a method genuinely does not apply, lacks required
information/support, or cannot run within a stated resource budget,
mark it *not applicable* or *not run* with the specific reason and
material consequence. Do not label an unexecuted method as worse.
Do not skip a feasible challenger because the first baseline looks
satisfactory. Distinguish measured one-time fitting/selection costs
from recurring scoring/state costs. Do not use complexity merely
because it was tried.

### Candidate inventory (adapt configurations to the actual question)

| Family | Candidate(s) to compare when relevant | What it looks for in ordinary words |
| --- | --- | --- |
| Rule / exact checks | SQL/predicate, bounds, join/reconciliation, missing/stale/duplicate records, counts and rates | A clearly defined process or data-quality issue |
| Pooled robust statistics | Median/MAD or IQR, percentiles, z-score when justified, simple residual | A value unusually far from the usual values |
| Conditional/peer reference | Keyed/segmented baselines, pooled fallback, regression/context adjustment | Unusual compared with genuinely similar items |
| Peer grouping | K-means, Gaussian mixture, density-based clustering (e.g. DBSCAN/HDBSCAN), no-clustering control | Whether meaningful groups reveal different normal behaviours |
| Multivariate anomaly score | Robust covariance/regularized distance where supported, Isolation Forest, LOF | An unusual combination even when individual fields look ordinary |
| Reconstruction or representation | PCA/residual, lightweight autoencoder if adequate data, feature or sequence representation | Does the combination resemble patterns learned from earlier data? |
| Temporal context | Rolling robust/seasonal baseline, EWMA, lagged residual/volatility ratio, simple forecast benchmark | Is something surprising given what happened before? |
| Forecast alternatives | Naive persistence/seasonal, statistical autoregression/volatility (e.g. HAR where appropriate), regression/ML if justified | Which method most reliably predicts the stated future quantity? |
| Process improvement | Stage/variant counts, flow and throughput, lifecycle-paired work, event-gap decomposition, archetype-specific repeat comparison | Where does recorded work flow, where is elapsed time observed, and which repeat patterns merit an operational check? |
| Process conformance | Compare discovered paths with an explicitly confirmed reference process | Which traces differ from the agreed process definition? |
| Survival / time to event | Kaplan–Meier, a simple parametric or proportional-hazards model if assumptions/support hold | How long until the event, accounting for cases still open at the observation cutoff? |
| Early warning / process prediction | Age/status rule, pooled logistic or tree baseline, prefix/sequence candidates if supported | Which not-yet-resolved items will have a defined future outcome, based only on evidence known now? |
| Reconciliation | Exact keyed joins, tolerated numeric differences, duplicate/stale/missing checks | Which records or totals disagree under an explicit reviewed relationship? |
| Change/episode | CUSUM/change-point, sustained threshold/hysteresis, regime candidate such as HMM when justified | Has behaviour changed and stayed different? |
| Sequence/relational | Counts/transition/rework/aggregates, rough-path signatures or appropriate sequence learner; compare simple causal representation | A subtle pattern across events or linked entities |
| Supervised | Simple interpretable logistic/tree baseline and appropriate challenger if independently available development labels | Which already-known outcomes can be predicted from information available at decision time? |

This inventory is not a demand to run unrelated models: e.g. an exact
duplicate check needs no autoencoder, a static data table need not
have a forecast, and a time series with insufficient history cannot
support a seasonal model. All plausible options must nevertheless be
actually tested, including simple alternatives and no-clustering.
Label unavailable families explicitly. In high-dimensional or large data,
subsample/limit training fairly and validate on equivalent chronological
selection slices. A moderate fit-phase experiment is worthwhile; BAU
must remain cheap, deterministic and bounded.

## 5. Make a fair comparison and select on evidence

On the *same* selection data, compare relevant representations and
models, not their names. Report a candidate table with executed status,
feature/grain/context, decision and score meaning, metric and units,
actual outcome counts or unlabeled proxy, alert/incident workload at
comparable operating points, support/group tails, false-positive and
missed-event evidence (where labels exist), fit time, scoring throughput,
p95 latency, state/retention and dependency cost. Supply observed and
comparable unflagged examples for the leading candidates. Explain the
actual result in business terms. Show quantitative improvement and
whether it is material, not a cosmetic ranking.

For unlabeled data, distinguish proxy fit/reconstruction error from
detection quality; report workload stability and disagreements, and
request review evidence if ranking cannot be resolved. Never invent
precision/recall. For label-backed comparison use the agreed grain,
both window and episode metrics where appropriate, detection delay,
workload, missed-event cost and coverage/abstentions. Compare defensible
threshold choices on frozen scores; do not test unseen holdout repeatedly.

When the goal is process improvement, compare process-flow, stage-duration,
lifecycle-pairing, repeat/rework and applicable conformance methods on the
same eligible cases. Report volume, event-to-event gaps, paired work and
coverage separately. An unexplained gap is not a wait label; a repeated
activity is not automatically rework. Compare outcome aggregates only with
explicit outcome definitions, eligible denominators and open/censored-case
coverage. A generic anomaly model is only a challenger when unusual cases
match the operational decision.

Choose the cheapest reliable candidate on the measured
quality/workload/cost frontier, not always the simplest or most complex.
If no candidate meets the requirements, say so and leave review use
unapproved. Record why each challenger lost or was excluded and
what would justify revisiting it. Explain the choice in plain language:
"we tried A, B and C; B finds more useful cases for the same queue size;
C was slower without measurable improvement."

## 6. Freeze, calibrate and test once

Refit selected candidate on allowed development data if predeclared;
freeze actual feature recipe, fitted score, assumptions/units, source
mapping, model and input artifact digests. Calibrate cutoff and tie rule
on a later separate slice, record group rates, zero spread and fallback/
abstention, and translate alternatives into human workload. Save
untouched holdout predictions before opening labels, compare against
the specified decision and disclose remaining uncertainty. Any post-holdout
revision is a new candidate requiring a new untouched holdout.

## 7. Build the actual reusable checker

Generate shared typed source adapter, feature logic, semantic manifest,
frozen Lens and policy, review-only Reaction and receipt-producing report.
Build **analysis, historical replay and BAU** as three entrypoints over
the same approved executable logic. Keep deterministic runtime and
bounded state, no per-event LLM inference. Preserve original evidence
IDs and the candidate tournament table, not just the winning model.

Add a lightweight BAU knowledge handoff when a wiki is useful: give its local
path and current snapshot/model digests, explain who reviews stale markers,
and name the small set of source or exception changes that trigger a profile
refresh and human review. This can be a short README/runbook section; it does
not require a separate service or scheduled job. Keep wiki refresh
deterministic and deliberate, with no per-event LLM call or retraining. A
refresh may mark claims stale and add measured aggregate facts; it cannot
silently alter approved meanings, policy or serving behavior.

## 8. Demonstrate and explain the day-to-day process

Replay held-back real arrivals in bounded batches; show an actual record
moving from source to meaning/features to score/review queue. Demonstrate
duplicate, late/incomplete input, restart/retry, changed schema and a
paused approval; compare with an independent batch reference. Make
cursor, status, volume, expected next event and human action clear.
Playback is recorded, not live. Confirm no external action or deployment
without explicit authorization.

## 9. Deliver a human-ready report and handoff

Lead with the business question, what the data represents, measured
finding, familiar-unit examples, reviewer workload/action and one
limitation. Every chart/tab/approval explains its own data and why
it matters. Include graphical ontology, candidate tournament and cost
frontier, model math in expandable details, threshold tradeoffs, actual
flag/unflagged examples and BAU receipts. Retain exact lineage and
reproducible commands. Real lay-reader understanding remains an explicit
acceptance gate; do not substitute an automated check for a human.
When knowledge is likely to be reused, link the local Markdown wiki and its
version in this handoff. Explain in ordinary words that it is a compact guide
to what the dataset appears to contain, what people have confirmed, what the
evidence says, and what still needs checking. Make stale or superseded entries
visible; keep the real lay-reader check pending until it has happened.
For process improvement, also name the verified stage/archetype snapshot,
definitions still awaiting process-owner confirmation, source changes that
invalidate pairing or stage metrics, and aggregate BAU measures with their
denominators. Keep any intervention under human process-owner review.

## 10. Learn from review without silently changing production

Persist review verdict linked to exact observation/version; stage revisions
with new independent evidence, repeat the relevant tournament/calibration
and approval, maintain the prior approved version until explicit approval.
Measure whether the changes actually improve useful-review rate and
reduce missed incidents at acceptable cost. Do not learn from labels that
were reserved for final evaluation.

## Acceptance examples for answerability and prediction

- **BPI process outcome (conditional):** a day-one warning of a confirmed
  day-30 outcome can be evaluated only if ordered case prefixes, feature
  availability, case IDs, outcome meaning/time and adequate case support
  exist. Use only fields known at the origin; hold later outcomes aside;
  compare a simple age/activity baseline and feasible challengers on
  forward case splits at equal review capacity. Assert no feature is
  available after the origin and no case leaks across folds. Report
  outcomes, workload, lead time, false/missed cases and uncertainty. For
  the supplied blind BPI XES, outcome-like `Accepted`/`Selected` fields
  have undocumented meaning/availability and formal completion is not
  established; the standalone example therefore excludes them and makes
  only a retrospective trace-span review. Do not claim that this dataset
  meets the predictive path without resolving those gaps.
- **Insufficient-data case:** 12 completed rows, no timestamps, labels,
  stable entity key or repeated history cannot support a next-quarter
  churn forecast or 30-day warning. The acceptable result says what can
  be checked now, what cannot be inferred, and requests dated entity
  history, a business-defined confirmed outcome and its time, and
  point-in-time features. It continues independent profiling and
  completeness checks without fabricating risk or accuracy.

See [predictive and temporal playbooks](predictive-playbooks.md) for
specific candidate families, leakage assertions, useful questions and
acceptance details.

Record durable meaning changes and follow-ups in the wiki only with their
source/observation time, scope, confidence and provenance. Link each change
to the evidence and exact version it concerns. Mark old statements
superseded rather than erasing them. Use the source fingerprint or other
declared change trigger for refresh; avoid heavyweight always-on wiki
infrastructure for small datasets. The wiki is documentation and evidence
navigation, not a new approval channel or a way to activate changes.
