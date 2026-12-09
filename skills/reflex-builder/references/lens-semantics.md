# Lens semantics and cost examples

**Explain before technical detail.** Every rule, statistic or ML Lens must open with the actual business question, what one item represents, how each feature maps to real-world evidence, one observed-versus-normal example, why a reviewer should care, and what to do. Explain score/cutoff and algorithm in everyday language before the formula. Keep unknown semantics explicitly unknown. Apply the [human-context playbook](human-context-playbook.md) at each stage. The [standard runbook](standard-runbook.md) requires the full applicable candidate tournament and a measured selection decision; retain candidate outcomes, not only the winner.

Use these as adaptable examples, not a fixed schema. The author should retain the reviewed specification as an application-owned document alongside the fitted artifact, with version and digest references. Keep executable candidate code, approval and scoring semantics aligned. A reviewer should be able to reproduce the decision from the described inputs, model state and threshold.

## Low-cost deterministic example: late invoice

- Decision: review a payment milestone that is overdue by more than 48 hours. One observation per invoice at the clock event, in UTC.
- Inputs: invoice ID, due timestamp, paid timestamp (only if already available), and current event timestamp. Calculate elapsed hours as max(0, observed time minus due time); paid invoices are excluded. Reject missing/ambiguous due times.
- Score: overdue hours; higher means later. Flag strictly above 48, not equal. The score is a duration, not probability. Queue policy groups repeated flags by invoice ID.
- Example: invoice A, due 1 June 09:00, still unpaid at 3 June 10:00, 49 hours: review. Invoice B with the same due time at 3 June 08:00, 47 hours: don't review.
- Cost: constant arithmetic and lookup per event, one small state per outstanding invoice; no model fitting or runtime LLM. Record evidence and review budget.

## Low-cost statistical example: volume deviation

- One store/hour; feature = event count in the completed prior UTC hour. Compare to training-only median and median absolute deviation for weekday and hour. Use pooled median/scale fallback when a group has insufficient training history; if scale is zero, use a separately declared absolute deviation rule or abstain.
- One-sided score = max(0, expected count minus observed count) / robust scale. The denominator and any epsilon are part of fitted state; score is dimensionless and not a probability. Calibrate cutoff on a later block; describe ties and the review denominator.
- Example: expected 100, scale 10, count 65 → 3.5, cutoff 3 → review; count 92 → 0.8 → no review. These are illustrative frozen values, not measured accuracy.
- Cost: O(1) keyed lookups and arithmetic per completed window, bounded retained counts. Compare peer model against pooled baseline before retaining segmentation.

## ML example: isolation-based process anomaly

- Goal: review completed cases with unusual process patterns, not predict fraud. One completed case/observation; only events available by its completion may be used. Features: log1p elapsed hours, transition counts, and rework count; fit preprocessing on early training only, and preserve feature order/units.
- Model: isolation forest with declared tree count, subsample size, random seed and fitted preprocessing. A point that is isolated in fewer splits receives a higher anomaly score. Specify the actual scoring library/sign convention (for example, negate a library's normality score); no probability interpretation without separate calibration.
- Calibration: freeze fitted model, score later cases, select cutoff on review rate with explicit tie handling. Compare against a robust elapsed-time/transition-count Lens under the same budget; only keep ML if measured evidence warrants higher complexity.
- Explanation: show observed feature values relative to training summaries and reproducibly computed score contributions or perturbations, explicitly labelled as association rather than causal attribution. Provide two saved replay rows, including observed feature values, score/cutoff, flag, supporting evidence and review reason.
- Cost: fitting/retraining separate from inference; bound tree count and depth, feature-window state and per-case work. Benchmark representative p50/p95 latency and throughput with the cheap baseline. Declare missing-feature/OOD abstention or cheap fallback; drift triggers review, not automatic model replacement.

For any Lens, report which cost and quality claims were measured versus estimates, and never use the held-out evaluator outcomes to design the Lens.
