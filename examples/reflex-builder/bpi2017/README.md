# BPI Challenge 2017 process-profile example

This example uses the shared REFLEX package builder to compare two
application-owned candidates: a pooled robust process profile and a clustered
profile. It demonstrates that a process lens can be added without editing
`src/reflex/core`.

## What the lens sees

The adapter groups events by application case and emits one feature row per
completed case. Its six features describe event count, elapsed process hours,
activity and resource diversity, offer count, and repeated activities. The
feature list and candidate code live in `lens.py`; XES parsing and case
aggregation live in `build.py`.

The five outcome-status activities (`A_Cancelled`, `A_Denied`, `O_Accepted`,
`O_Cancelled`, and `O_Refused`) are excluded from feature values and supporting
evidence. Their timestamps can identify when the case is complete, but the
outcome itself is not a model input. Feature evidence points to the remaining
process events.
The resulting score is post-completion review, not an early warning.

## Training and review

Cases are split chronologically by completion time, keeping ties together.
About 80% of the first training block fits candidate models; its later 20%
selects the candidate. The next block calibrates a 98th-percentile cutoff. The
remaining cases are scored only after the package is saved and reloaded.
Selection uses median normalized reconstruction error for both candidates.

The original log has outcomes but no independent anomaly labels. The example
reports flagged counts and evidence for inspection; it does not report
precision or recall and does not treat a case outcome as anomaly truth.

## Run result

The local run used 31,509 cases and 1,202,267 source events. It used
1,145,262 process events in feature evidence and excluded 57,005 final status
events. Keeping equal completion timestamps together produced 14,217 fit cases,
3,554 candidate-selection cases, 7,720 calibration cases, and 6,018 held-out
cases. The clustered candidate won with a median normalized
reconstruction-error proxy of 0.386, compared with 0.687 for the pooled
candidate. The 98th-percentile calibration cutoff was 0.940; it flagged 154
calibration cases and 165 held-out cases.

One highest-scoring held-out case was `Application_2011518740` (score 3.682,
cluster 1): 54 process events, 16 distinct activities, 8 resources, 38 repeated
activity instances, one offer, and 6,866 hours between its first and last
feature events. This is a process-profile lead for manual review. The score
does not say the application is fraudulent, erroneous, or otherwise bad.

The score is the mean absolute residual across six features, each scaled by
the fitted robust spread and measured against the assigned peer centre. Each
feature's score contribution is its absolute normalized residual divided by
six; the contributions sum to the actual score. The dashboard shows the
assigned peer reference in native feature units, with the pooled median,
scale, signed residual and source evidence available in a collapsed details
section. Contributions explain the calculation, not the cause of a case.

The updated run kept the original cutoff and all 165 held-out flags. All
165 scores had complete additive explanations. Feature-level principal
drivers (largest contribution, one driver per flag) were duration (83),
offers created (45), repeated activities (26) and resources (11). Each
driver has one highest-scoring flagged example.

The pooled 2% calibration target did not imply uniform cluster rates.
The fourth assigned cluster had 71 flags / 476 calibration cases (14.92%)
and 88 flags / 530 held-back cases (16.60%), so the report explicitly warns
about this concentration. Labels are fitted cluster identifiers, not
business categories. Review the feature distribution before deciding on a
different model or calibration policy. Offer count had zero median absolute
deviation; the example explicitly uses a fixed domain scale of one offer,
recorded for review (rather than silently defaulting to 1). This preserves
the original score arithmetic; a different domain-scale choice would require
a fresh replay and approval.

## Run

The raw file is kept locally at `.reflex-bpi2017/raw/BPI Challenge 2017.xes.gz`
and is not included in the repository.

```sh
uv run python examples/reflex-builder/bpi2017/build.py \
  ".reflex-bpi2017/raw/BPI Challenge 2017.xes.gz" \
  .reflex-bpi2017/builder-run
```

The run writes a verified `lens.json`, `case-scores.csv`, and `summary.json`.
It also writes a shared `review-report.json` and an offline
`review-dashboard.html` (open it in any browser). The common renderer
uses the versioned feature meanings, group diagnostics, and exact
score-contribution data, without knowing the BPI schema.
`case-scores.csv` contains held-out case IDs, completion times, feature
summaries, scores, cluster assignments, and source evidence IDs. Review the
highest-scoring cases against their source process histories before assigning
meaning to any flag.

The HTML review dashboard is designed for a non-technical operations reviewer.
It starts with the business purpose, review frequency, a concrete comparison,
and the next review action. It shows duration in days and counts in plain
units; exact raw measurements, fit statistics and evidence IDs remain behind
audit details. Re-render the saved report without a new fit or replay:

```sh
uv run python examples/reflex-builder/bpi2017/render_review.py \
  .reflex-bpi2017/builder-run/review-report.json \
  .reflex-bpi2017/builder-run/review-dashboard.html
```

### Actual ontology and recorded BAU replay

After the full build above, run:

```sh
uv run python examples/reflex-builder/bpi2017/workflow_demo.py \
  ".reflex-bpi2017/raw/BPI Challenge 2017.xes.gz" \
  .reflex-bpi2017/builder-run/review-report.json \
  .reflex-bpi2017/builder-run/lens.json \
  .reflex-bpi2017/workflow-run
```

The source profile reads the original XES trace/event structure and records
field counts/types, distinct IDs, activity counts and trace cardinality.
The semantic mapping is the explicit domain-owned adapter interpretation,
not an auto-ontology LLM result. The report distinguishes physical facts,
case/event relationships, the demo closure assumption and derived features.

The workflow demo selects two flagged held-back application traces and one
unflagged trace from a matching comparison group. Only normalized activity
records from these real archived cases are replayed, using the exact saved
Lens package. Explicit end-of-trace closure receipts are demo-generated, as
are the duplicate/reorder/late transport tests. Intake checkpoints and
completed-case review decisions are captured after each of three release
batches; an independent offline batch reference checks scores, feature
values and original eligible evidence IDs. The local topic store is not a
live or distributed production broker. Cases are intentionally selected for
illustration; the resulting review proportion is not a prevalence estimate.
The demo records its durable topic and Reaction state locally, and writes
`workflow-review-report.json` plus a phone-friendly, advance-batch dashboard
showing actual receipts. It also checks zero runtime LLM calls and no external
actions. No historical origin is claimed for the synthetic closure or faults.

### Compare alternatives without changing the demonstration

Once the package, held-back scores and workflow report above are available,
run a separate diagnostic. It reads those artifacts, verifies their source
and package identities, re-collects the **same** completion-time blocks, and
requires the exact 165 approved flag IDs and all 6,018 held-back case IDs to
reconcile. It creates a new report rather than replacing the package, replay,
ontology or recorded three-case BAU receipts.

```sh
uv run python examples/reflex-builder/bpi2017/compare_candidates.py \
  ".reflex-bpi2017/raw/BPI Challenge 2017.xes.gz" \
  .reflex-bpi2017/builder-run/lens.json \
  .reflex-bpi2017/workflow-run/workflow-review-report.json \
  .reflex-bpi2017/builder-run/case-scores.csv \
  .reflex-bpi2017/staged-candidate-comparison
```

The 8 December 2026 replay on the complete archive gave:

| Approach | Median normalized reference distance (selection) | Calibration reviews / 7,720 | Held-back reviews / 6,018 | Also marked by serving K-means |
|---|---:|---:|---:|---:|
| One pooled reference | 0.6871 | 154 | 182 | 81 |
| K-means peers (serving) | 0.3857 | 154 | 165 | 165 |
| Gaussian mixture peers | 0.3618 | 154 | 163 | 103 |
| Isolation Forest | Not comparable | 154 | 174 | 97 |

All methods use the identical six features, fit/selection/calibration/holdback
blocks and strict upper-quantile review-budget rule. The Gaussian mixture
uses up to four components with diagonal covariance and a positive variance
floor (the event, distinct activity and repeat counts are linearly related).
It assigns a case to the highest-posterior component and measures the **same**
absolute normalized distance to that component's mean. We do not compare its
likelihood with the reference-distance loss. Isolation Forest uses 128 trees
with at most 256 observations per tree; its isolation score has no comparable
reference-distance interpretation. Each candidate is refitted only on the
combined earlier training block before calibration. None is fitted using the
held-back cases or evaluator outcomes.

Gaussian mixture improves the comparison proxy by 6.2% relative to K-means,
but adds 60 different reviews and omits 62 previously marked applications.
162 of its 163 reviews are in one component. Isolation Forest adds 77 and
omits 68; its most extreme missed case took about 286 days and remains a clear
K-means review lead. These disagreements are **not detection accuracy**. There
are no independent anomaly labels. Two prescribed refit seeds produced the
same held-back review sets for pooled, K-means and GMM; Isolation Forest's
Jaccard overlap across seeds was about 80%. Numeric-only single-case median
scoring on that run was about 0.01 ms for pooled/K-means, 0.05 ms for GMM and
3.0 ms for Isolation Forest. Times are illustrative, excluding data intake,
feature extraction, explanations and audit output. The report records more
precise scores, per-group counts, actual disagreeing case examples, parameter
state bounds and measured batch/single-row scoring costs.

K-means remains the inexpensive, explainable serving comparison. Review the
GMM disagreements and concentration with an operations colleague before
proposing a replacement; do not automatically switch to a more complex
method simply because its ordinary-case reconstruction distance fell.
The staged diagnostic becomes a separate section of `review-dashboard.html`;
`candidate-diagnostics.json` preserves the evidence. A real layperson usability
review is still required; rendering at mobile width and content tests are not
human acceptance.

### Feature ablation and honest group assignment

The full archive has the exact identity `event_count = activity_count +
rework_count` in all 31,509 scored applications. Therefore three of six
positions in the original mean-absolute-distance score belong to the same
count family. The following staged experiment removes the total, retains
both distinct and repeated counts and compares the old and new models **on
one common five-coordinate selection metric**: the median of each case's
mean absolute standardized reference residual over duration, distinct
activities, distinct resources, offers and repeated activities. All models
use the identical earlier-fit scales for that common measure. The original
six-feature score, its cutoff and its 165 flags are not changed. Each
alternative calibrates its own score on the same 7,720 cases. Its raw
score/cutoff (dimension five or six) is not compared across dimensions.

```sh
uv run python examples/reflex-builder/bpi2017/compare_ablation.py \
  ".reflex-bpi2017/raw/BPI Challenge 2017.xes.gz" \
  .reflex-bpi2017/builder-run/lens.json \
  .reflex-bpi2017/staged-candidate-comparison/workflow-review-report.json \
  .reflex-bpi2017/builder-run/case-scores.csv \
  .reflex-bpi2017/staged-feature-ablation
```

| Grouping and score | Common five-coordinate proxy | Held-back reviews / 6,018 | Overlap with serving 165 |
|---|---:|---:|---:|
| Pooled five | .67013 | 173 | 83 |
| Serving K-means six | .38776 | 165 | 165 |
| K-means five (drop total) | .39641 | 152 | 138 |
| GMM six | .38096 | 163 | 103 |
| GMM five (drop total) | .46402 | 187 | 86 |
| K-means five, duration excluded from grouping | .40945 | 160 | 130 |

All six gave 154 calibration flags. Removing the total from K-means reduces
exact redundant weighting, changes 14 reviewed cases in and 27 out, and
increases the common reference-distance proxy slightly. GMM's small earlier
advantage is not robust to dropping the redundant coordinate. These are
operational disagreements, **not** label-based accuracy estimates. The
remaining five variables need not be statistically independent.

The original K-means group is chosen using the *same completed-case six
measurements it scores*, including elapsed time. It is not a peer type known
independently of the case's outcome or duration. With the serving centres
held fixed, removing only duration from assignment changes 92 of 685
held-back cases above the calibration duration p90 (839.42 hours / 35 days).
All 92 had smaller duration residuals when duration could choose its own
group. One unflagged archived case took 38.7 days, against 31.8 days in its
chosen group and 11.7 days in the group selected without using duration. This
is an assignment-only diagnostic, **not an alternative calibrated flag**.
The separate duration-blind K-means fits four non-duration features to
training groups, sets their duration references from assigned training
cases, and scores all five features including duration. It marks 117 of
those 685 longer cases, compared with the serving model's 113.

The XES trace fields `ApplicationType`, `LoanGoal` and `RequestedAmount`
are present on all 31,509 traces, but do not have attribute availability
or revision timestamps. Their names and presence do not prove they were
pre-known and immutable at the relevant process decision time. The ablation
therefore does not use them to invent independent business categories, nor
does it use outcomes or labels. The duration-blind option remains an
end-of-process comparison of observed work counts; it is not certified
like-for-like segmentation. Review the actual disagreements before creating
and approving any new serving candidate.

The new report adds a separate `feature_ablation` section and a compact
business opening backed by the existing historical and BAU receipts. A real
operations colleague's usability and usefulness review remains outstanding.
