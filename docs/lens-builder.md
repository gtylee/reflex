# Training and packaging a REFLEX lens

Before lens authoring, the [ontology discovery workflows](../examples/reflex-builder/ontology-discovery/README.md)
can profile local CSV, JSON/JSONL, or SQLite sources and stage a typed semantic
mapping. The [ontology lifecycle](../examples/reflex-builder/ontology-lifecycle/README.md)
adds versioned profile events, schema-change detection, deterministic dependent
replay, and a separate approval gate. Explicit authoring defaults to bounded
Codex CLI Luna; the offline lifecycle demo uses a deterministic test double.
Overlap-based joins remain hypotheses even after technical validation.

These tools stay outside `reflex.core`. Approval records source semantics; it
does not automatically create an anomaly detector, choose a scoring objective,
or connect a scoring Reaction. A domain adapter still maps reviewed source
fields into normalized events or features. That keeps source parsing, field
meaning, and dataset-specific policy out of the reusable scoring package.

`reflex.core` provides a dataset-neutral builder for selecting a scoring method,
calibrating its threshold, and saving a versioned package. Dataset parsing,
feature meaning, candidate implementations, review policies, labels, and
experiments belong in application code such as `examples/reflex-builder/`.
The core does not import those examples.

## Input contract

An adapter converts source records to `EventWindowFeatures`:

```python
EventWindowFeatures(
    subject="account-42",
    window_start=...,                 # timezone-aware
    window_end=...,                   # timezone-aware, after window_start
    feature_values={"amount": 12.5}, # ordered numeric schema
    supporting_event_ids=("src:17",),
    event_count=1,
    cohort="all",
)
```

The row contains normalized numbers and provenance. The core does not know
that `amount` means money, that a `subject` is an account, or how records were
read. Evidence IDs cannot be reused across fit, selection, and calibration
partitions. Those partitions must progress forward by window end.

Feature meaning belongs to the application adapter but must travel with the
versioned package. Pass `feature_metadata` in the same order as the candidate
schema, with `name`, `unit`, a plain-language `description`, and a `source_recipe`
that explains how real source fields became the feature, and a human-readable
`label` distinct from the programmatic feature name. Packages built by older
callers without metadata remain loadable but are marked incomplete; a review UI
should make that visible rather than inventing descriptions.

## Candidate contract

An application supplies one or more candidate objects that implement
`reflex.core.LensBuilderCandidate`. Each candidate declares its feature names and
version, fits model state, reports a training-only selection loss (lower is
better), scores rows, explains an individual score, and encodes/decodes its
fitted state. It can use clustering, a robust baseline, a tree model, or another
method without adding dataset-specific code to `reflex.core`.

Candidate comparisons must use the same metric and units. For example, taxi
and temperature candidates compare median absolute prediction error in their
own source units. The BPI process example compares median normalized
reconstruction error for both its pooled and clustered candidates.
When a candidate's behavior changes, its version must change too; package
loading resolves the exact `lens_id@version` reference from the supplied code.

## Build flow

```python
package = build_lens_package(
    fit_rows=earlier_training_rows,
    selection_rows=later_training_rows,
    calibration_rows=held_back_calibration_rows,
    candidates=application_candidates,
    goal="Review unusually long completed cases",
    calibration_rate=0.02,
    source_fingerprint="sha256-of-source-file",
)
package.save("lens.json")
```

Candidate comparison uses only the fit and selection partitions. The selected
candidate is refit with both training partitions, then the threshold is set to
the requested upper-tail quantile of calibration scores. There is no evaluation
data or label argument in this API. If the review goal counts incidents or
weekly work rather than individual points, keep that grouping and budget policy
in the application layer; a point threshold and a queue cap are separate
decisions.

The package also records actual calibration alert counts and rates by
`EventWindowFeatures.cohort`, with denominators and a configurable warning when
a sufficiently large cohort materially exceeds the pooled target. This is a
diagnostic only: REFLEX does not force equal group rates or adjust thresholds
per group automatically.

The package records its feature schema, candidate/provider reference,
selection metric and results, threshold, calibration count, evidence digests,
time boundaries, source fingerprint, and JSON model parameters. A SHA-256
digest versions the package and detects edits. Loading requires the application
to supply the candidate implementation library:

Candidate explanations may include a `feature_contributions` mapping when the
scoring method supports a well-defined attribution. The package carries those
details into observations alongside feature metadata. Contributors must state
what is being decomposed; a score contribution is not automatically causal or
a probability. Candidate fit diagnostics can persist explicit decisions such
as zero-spread handling.

`reflex.review.build_lens_review_report(package, observations)` builds the
shared evidence-first JSON review report, including source fingerprint, split
boundaries, candidate selection, fit/calibration decisions, group denominators,
actual replay rates, score drivers and flagged/unflagged examples. It sorts
observations deterministically and rejects observations from another package
digest. `VerdictLedger` records a reviewer decision and rationale against the
exact observation, Lens version and package digest; those verdicts are evidence
for later evaluation, not implicit fitting labels or automatic policy changes.

```python
package = load_lens_package("lens.json", candidates=application_candidates)
observations = package.score(new_rows)
```

The package contains portable fitted data, not executable code. This keeps
candidate code independently installable and makes the trust boundary explicit.
`FittedLensPackage.score` returns evidence-linked `Observation` records with a
frozen cutoff; an application can adapt those records to a Reaction or another
host interface.

## Human review and time-series evidence

Use [the time-series playbook](../skills/reflex-builder/references/time-series-playbook.md)
for measurements or events with temporal context. The current builder enforces
disjoint evidence and one positive window per feature row; it does not yet
model forecast origin, available-at time or separate rolling context and
target evidence. A future role-aware row contract needs a separate leakage
and intake acceptance gate, not a relaxed disjoint-evidence check.

`reflex.review_html.render_lens_review_html(report, context=...)` presents a
business-first review. A `ReviewDisplayContext` should provide the real
business question, purpose, expected/reference behaviour, reviewer action,
and limitation. Supply reviewed feature labels and familiar display units.
Optional fields make the claims explicit:

- `review_intent`: `anomaly_review` (default), `forecast_error_review` (completed
  target and residual), `regime_review` (declared sustained changes), or
  `rule_review`. This is a review-count renderer, not a forecast publication
  contract. A real forecast must separately record its origin, horizon,
  prediction and evaluation.
- `reference_kind`: `historical` (default for existing fitted examples),
  `same_capture` (a recorded comparison in one release, not historical
  normality), or `none`. Where a fixed rule has no fitted reference, do not
  invent a normal value to fill a card. A `same_capture_comparison` observation
  can supply the actual unflagged example.
- `material_finding`: one short, measured, evidence-backed headline sentence.
  `group_labels` maps raw group identifiers to domain-approved display names;
  the precise identifier remains in audit details.

For a 30-second first screen, supply a compact `ReviewSummary` on
`ReviewDisplayContext.quick_summary`: `purpose`, `finding`, `normal`,
`action`, `limit` and optionally an `example` in recorded business units.
The business question and summary together must fit within 100 words (aim
75). The compact layout places method, ontology, BAU playback and exact
audit behind separate navigable disclosures. Full technical evidence is
retained below the opening. Test 320px and 390px widths with details open
and closed, and verify with an actual lay reader before claiming human
readiness.

`FeaturePresentation.comparison_kind` distinguishes native measures from
`score_only` or unavailable comparisons. A score driver can name a
different explicit `comparison_feature` with actual native-unit observed
and reference values in the evidence. This permits meaningful display
without presenting a robust score versus zero as if it were a real measured
zero. Leave such references unavailable if not recorded.

When applicable, attach optional report evidence rather than styling raw
implementation output as a human answer:

- `workload_summary`: required measured `eligible` when supplied; optional
  `point_flags` (bounded by eligible points), `abstained`, `incident_count`,
  `queued` and `suppressed`, plus human unit/label strings
  (`eligible_unit`, `incident_unit`, `abstained_label`, `queued_label`,
  `suppressed_label`). Never infer incident or queue counts from point flags;
  omit unavailable counters and identify scope when abstentions are source-wide
  rather than held-back. A default older report only shows its point-review
  denominator and flags.

- `candidate_diagnostics`: `summary` and `rows` containing `label` and
  optional `selection_proxy`, `calibration_reviews`, `heldback_reviews`,
  `overlap_with_approved`, `fit_seconds`, `score_ms_per_case`, `note`.
  The renderer separates these diagnostics from the approved candidate.
  Optional `feature_ablation` has the same shape but a separate heading.
  Explain when metrics or costs are not directly comparable.
- `temporal_contract`: `summary`, `fields` (list of `{label, value}`
  objects), and `limitations`. Show the actual clock, availability,
  window/target and gap semantics, including unknowns.
- `incident_summary`: `summary`, `metrics` (list of `{label, value}`),
  and `limitations`. Report point versus episode workload only when the
  application defined and measured these distinct units.
- `ontology`: measured `facts`, semantic `mappings`, `derived_features`
  and limitations. `bau`: recorded `batches`, exact durable checkpoints,
  batch-comparison result, runtime LLM calls and external-action status.
  Set `observation_grain` to `case` (default), `event` or `window` so an
  event-level demo isn't described as buffering open business cases.

These are reporting contracts; supplying metadata alone does not implement
a new detector, ontology validation, rolling-window engine or incident
policy. Keep source facts, hypotheses, forecasts, review scores and
operational receipts separate. Missing evidence must remain visible, and
the full source IDs, fit information, calculations and exact policy identity
must remain auditable. Render at phone width and ask a lay reviewer to
explain the question, finding, comparison, next action and limitations
before calling the report human-ready.

## Handoff from an event stream to a completed-case Lens

The [bounded case-intake adapter](case-intake.md) consumes normalized activity
and explicit closure events from the local durable topic log. It emits a
completed `NativeEvent` once per approved case identity, with event-time
ordered activities, counts, elapsed seconds and immutable raw source evidence.
Preclosure disorder is sorted, but postclosure arrivals are separate late
review records; they do not revise a previously scored case. The configured
capacity, byte and duration bounds pause before a violating input instead of
inventing closure or silently dropping evidence. Closed buffers are
discarded; the existing append-only evidence log remains required.

The application maps each completed event to the fitted candidate's feature
schema. For example, a single duration feature can take
`completed.attributes["duration_seconds"]` and declare seconds and the
first-activity-to-closure recipe in `feature_metadata`. The feature row's
subject should include the stable completed event identity (or an equivalent
intake-scoped case key), its supporting IDs should point to the completed
event, and the original activity/closure evidence remains reachable from the
completed record's parent IDs and digests. A new separately approved intake
must not accidentally reuse an observation ID for a different case
interpretation. Use the actual start/closure observation boundary where it
has positive duration; a zero-elapsed case requires an explicit abstention or
separately declared positive observation window, not a claimed positive
elapsed time. Do not leak outcome activities used only by the evaluator into
the fitted feature vector.

Score the feature row with the saved fitted package, retain the typed
`Observation` and its package digest, and use `Observation.as_event()` to
emit it from an approved, review-only Reaction. The existing runtime binds
executable artifacts, enforces declared read scopes and inherits the
triggering event's scope when output does not declare one.
`build_lens_review_report` and `VerdictLedger` use those typed, version-bound
Observations; the arbitrary rule-only observation format is not a substitute
for a fitted-package digest or a human verdict. A host that wants to review
persisted runtime observations must preserve/reconstruct the typed scoring
contract explicitly before writing verdicts.

Run the local synthetic rule-based integration exercise:

```sh
python -m reflex listener case-demo --workspace /tmp/reflex-case-demo
```

It validates three completed cases and a separate late record against an
independent batch reference, including restart, duplicate and preclosure
out-of-order handling. It is a bounded synthetic case intake demonstration,
not the trained BPI 2017 model or a human pilot.

## Worked examples

- [NYC taxi demand](../examples/reflex-builder/taxi/README.md): low-demand
  half-hours and weekday/time-slot peers.
- [Office temperature](../examples/reflex-builder/temperature/README.md):
  two-sided deviations with a separate weekly case budget.
- [BPI Challenge 2017](../examples/reflex-builder/bpi2017/README.md):
  completed application cases, outcome activities removed from features, and
  pooled-versus-clustered process profiles.

These examples own their data adapters, feature engineering, interpretation,
and evaluation. Reusable event and package contracts stay under `src/reflex/core`.
