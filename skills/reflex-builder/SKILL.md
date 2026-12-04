---
name: reflex-builder
description: Build reviewable REFLEX lenses, Reactions, and bounded local event-intake workflows from data and a detection goal. Use for source profiling, ontology mapping, calibration, replay, and review-only ongoing monitoring.
---

# Build a REFLEX

Translate the user's goal into one decision a reviewer can make. Record what an observation represents, when the decision is made, the direction of interest, the unit and the review budget. If the goal is broad, propose one measurable interpretation and disclose it. If a requested outcome needs a field the source does not contain, clarify the gap before treating a proxy as the target.

## Fit the comparison

Inspect source records, timestamps, gaps, repeated IDs, missing fields, units and group sizes. Keep raw IDs for evidence. Write down the information available at scoring time. Store future outcomes and anomaly labels in the evaluator. For time-ordered data, split by time, keeping simultaneous observations together and feature windows on the correct side of the boundary. If only training data is available, reserve a later portion for calibration when feasible. Describe any remaining evaluation gap.

Build a simple baseline in the units of the goal. Examples include a median and robust scale for a measurement, the frequency of a category, or elapsed time between two process steps. Choose features from the goal and the training profile. Use one or more later blocks *inside training* to compare candidate baselines. For unlabeled data report what the proxy measures, such as median absolute prediction error. A lower prediction error alone cannot establish detection precision.

When working in the REFLEX repository, normalize rows to `EventWindowFeatures` and use `reflex.core.build_lens_package` for training-only candidate comparison, refitting, calibration, and package creation. Implement each candidate as its own type with a declared feature schema, selection metric, score, explanation, and encode/decode methods. Supply the candidate list explicitly; load a saved package with the matching candidate library. Do not put dataset readers, feature meaning, labels, evaluation code, or example-specific policies in `reflex.core`.

Where peers matter, cluster training profiles using features a new observation can be assigned from before seeing the outcome being scored. Inspect cluster counts, typical values, within-group spread and concrete members. Compare a peer lens with the simple baseline. Use a pooled fallback for unsupported groups. Handle missing observations and zero spread explicitly. Persist the mapping, preprocessing, scale and fallback. For data with no defensible segmentation, retain the pooled lens and report why.

## Calibrate and explain

Freeze the selected score, then apply it to a later calibration slice to set the cutoff. Record the comparator, ties, actual alert count, denominator and unit of the review budget. A point-level cutoff and an incident-level budget require different counting. Keep the evaluation slice out of design choices. When training support or calibration resolution is too small for the requested tail rate, report that limit.

Score later observations with the frozen artifact. Link each flag to the source ID and show the observed value, expected value, peer group, score, threshold and plain-language reason. Group related flags for review using a stated rule, such as consecutive misses in the same direction on one series. Preserve individual evidence and count both flags and cases. Show a comparable unflagged observation. If labels are available, open them after predictions are saved and state the matching unit and denominator.

## Deliver a usable Reaction

Place fitted parameters and the feature schema in a versioned artifact. Record the source fingerprint, time boundaries, objective, calibration result and method version. The core package stores fitted data and candidate references, not executable application code. Provide a callable that takes a REFLEX Event and emits an ObservationEvent with stable identity, parent evidence and the review flag. Use a FunctionSpec and a ReactionDefinition so a host can load the lens through its FunctionRegistry. Keep dataset mappings and examples outside the reusable core. Exercise a saved lens on a source event through the runtime and show the result.

For worked examples in the REFLEX repository, see `examples/reflex-builder/`. Taxi and temperature show event-level Reactions; BPI 2017 shows a case-level process lens. Their source mappings, feature definitions, candidate classes, thresholds and policies belong to those examples. The shared package contract is described in `docs/lens-builder.md`.

## Discover source meaning before building the lens

When a source is unfamiliar or spans related files, profile it before choosing features or writing a detector. In this repository, `reflex ontology profile` supports local CSV, TSV, JSON, JSONL, and SQLite sources. Inspect row counts, field types, nulls, key candidates, timestamp and unit evidence, and measured relationship overlap and cardinality. A join is only a hypothesis: overlapping values and a plausible many-to-one ratio do not prove that two fields mean the same business key.

State the review goal in plain language. If a field's unit, grain, timestamp meaning, sign, or relationship meaning is unclear, ask a focused clarification and keep the candidate unstaged until it is resolved. Require a typed mapping to real source fields, evidence for each mapping, and a validated relationship hypothesis. Keep calculated measures separate from physical columns. Do not let the ontology author see evaluator labels or use them to choose source mappings. Re-profile changed sources, validate mappings and dependent Reactions, and require explicit approval before activating a new ontology version. For the current workflows, see `examples/reflex-builder/ontology-discovery/README.md` and `examples/reflex-builder/ontology-lifecycle/README.md`.

## Construct bounded ongoing intake

Treat business-as-usual (BAU) processing as a separately approved deterministic Reaction over an explicit source contract. Record the source identity, event ID and time semantics, feature mapping, approved ontology and policy digests, review-only outcome, cursor, and evidence links. Define who owns the source and review queue, polling cadence, expected volume, acceptable lateness, retry behavior, monitoring, and escalation for errors or pending schema review.

The current incremental intake supports bounded local append-only JSONL containing normalized REFLEX `NativeEvent` records, with one local poller per source. It is not a broker, distributed consumer, CSV stream reader, or high-availability production service. The cursor is checkpointed after durable event, Reaction, and decision writes. Expect retries at the file boundary: stable event IDs and Reaction runs deduplicate unchanged events; reuse of an ID with different content fails closed. Late events are scored and counted. An unterminated last line waits for its newline. New rows with a compatible schema are ordinary appends and do not require ontology reauthoring. A changed field/type/event shape pauses before that row for explicit schema review; a semantic change can require a manual hold even when the physical shape is unchanged. Re-profile and validate a materially changed ontology before approving a new version.

Do not silently replace a serving approved version with a feedback proposal. Record reviewer context and scope, stage a typed compatible revision, replay it against the approved historical slice, compare alert counts and label-based measures where labels exist, then explicitly approve or reject it. Keep the prior approved version serving while a compatible revision remains staged. Runtime event scoring must stay deterministic and must not call an LLM for each event. Keep actions limited to review outputs unless the user separately authorizes an explicitly scoped action integration; never enable unrestricted generated actions.

Before BAU use, release held-back events in bounded batches through the actual intake command. Include restart/retry, an identical duplicate, a late event, an incomplete row, compatible appends, and a breaking schema case. Compare event-level stream decisions against a batch run of the same approved Reaction. Save predictions before opening independent labels, then report TP/FP/FN/TN, precision/recall, the review denominator, duplicate and late counts, errors, cursor continuity, and any abstentions or schema pauses. Do not treat synthetic labels or a scripted author as a human pilot.

For the current synthetic integration path, run `python -m reflex ontology stream-demo --workspace /tmp/reflex-logistics-demo` after installing the repository into the selected Python environment. The scripted authoring test double asks about the missing `delay_amount` unit and the carrier join, then accepts a supplied clarification; it makes no real LLM/API call. The held-out synthetic run produced 7 TP, 5 FP, 0 FN, and 12 TN, with stream decisions matching batch decisions. These are acceptance checks for the workflow, not evidence of logistics accuracy or general no-code production readiness. The report, source boundaries, and local JSONL setup are documented in `examples/reflex-builder/streaming/README.md`.
