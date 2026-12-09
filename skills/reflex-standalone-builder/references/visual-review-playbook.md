# Visual evidence and reviewer acceptance

**Explain before technical detail.** Every chart, tab, expandable technical area, review card and playback state is a standalone explanation. Title it by the business question; state what one point/item represents, actual units/denominators, reference, why it matters and what the person should do. Never assume the reader saw the overview or knows field names, cluster IDs, acronyms, scores or the data itself. Test without coaching. Apply the [human-context playbook](human-context-playbook.md) at each stage. The [standard runbook](standard-runbook.md) requires the full applicable candidate tournament and a measured selection decision; retain candidate outcomes, not only the winner.

Use this when delivering a report or dashboard for a Lens. The report is a decision aid, not a promotional summary of the model. Generate charts from the frozen receipt and presentation schema, never from an LLM-written restatement of the data.

## Choose the graphic that answers the decision

| Review question | Preferred view | Evidence requirement |
| --- | --- | --- |
| Which peer group needs attention? | Review-rate bars with actual `marked / eligible`, sorted or meaningfully ordered | Show calibration and holdback separately; small groups and fallback are visible. A pooled budget is not a fairness target for each group. |
| Which cases exceeded an ordinary range? | Observed-versus-reference marks and a threshold on the same native-unit axis | Show comparable unflagged cases, cutoff inclusivity, missing reference and units. Never plot an anomaly score on the measurement axis. |
| Which source measurements drove a score? | Ranked contributions or paired native-unit measurements | Include exact score decomposition only if the scorer actually returns it; otherwise label the available diagnostic and omit causal explanations. |
| How much data was assessable? | Disjoint coverage partition with total | Flagged, eligible-unmarked and abstained are mutually exclusive. Distinguish review queue items from point flags. |
| When did a change happen? | Recorded time series, prior-only reference, distinct markers for onset, decision and recovery | Preserve gaps and separate clocks; include units, reference window and incident grouping. Do not fabricate samples or forecast from a retrospective detection. |

Build one reusable renderer driven by report receipts and domain-specific presentation context; do not embed example-specific scoring logic in it. Keep the summary and primary graphic visible; details remain expandable. The ontology map should distinguish observed fields, approved relationships, derived measures and unresolved joins rather than imply that every source field contributes to a Lens. Show the supported join cardinality or explicitly mark it unknown.

## Model changes are decisions, not automatically improvements

When comparing models, first audit redundant or derived duplicate features, zero spread, peer support and information available at scoring time. If assignment uses the very outcome being judged, compare with an outcome-blind grouping where meaningful; report whether an anomalous case was assigned to a more permissive reference. Compare with the simplest credible baseline and measurable cost. For every staged revision, prefer a visual comparison on the same frozen eligible population: existing flags retained, removed and newly added (counts, not just total); review rates by group, and a real changed case with the old and proposed reference. Report timing and metric definitions on the same units; if no labels exist, do not claim precision improved from proxy improvement. Keep the serving model unchanged until a reviewer approves the evidence.

## Follow the event to its review outcome

The BAU view is a recorded state transition, not decorative animation. Each step must use an actual batch receipt with source count, distinct processed identity, cursor, completed/open cases where relevant, observations, review queue, and explicit duplicate/late/schema or restart status. Counts are monotone only where the underlying measure is cumulative. Label test-injected records and unusable rows separately. Provide previous/next/direct-step and reset controls when more than one receipt exists; do not pretend that a recording is a live feed. Where a receipt is absent, disclose the missing demonstration instead of inventing a value.

## Final handoff

- Reconcile every chart series, denominator, unit, reference and highlighted point to its underlying receipt; check that charts still work with no color or script.
- Verify mobile first screen, keyboard controls and expanded details. Link each flag to stable evidence; retain full-precision inputs and approved artifact fingerprints in audit details.
- Ask a real reader who has not seen the model to describe the question, reference, reason for review, next action and limitation in their own words. Record interpretation errors and improve the report rather than coaching the reader. If no reader is available, record usability acceptance as pending.
- A frozen artifact and a polished dashboard do not imply a live deployment. Report what was actually run, what was simulated, who approves changes, and what remains unresolved.
