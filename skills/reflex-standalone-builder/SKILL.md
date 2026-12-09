---
name: reflex-standalone-builder
description: Generate a self-contained, runnable data-monitoring application from raw datasets and a business question, including discovery, analysis, historical replay, review dashboards and ongoing BAU intake. Use when the output must run independently of the REFLEX framework.
---

# Build an independent Reflex application

The goal is a working, reviewable application, not a report about possible code. Given raw data, discover useful business questions, explain the evidence, build the cheapest adequate deterministic monitoring logic, and generate everything needed to run it again. No imports from REFLEX, no REFLEX checkout, no service-specific agent, and no LLM at runtime. The coding agent works during design; the generated application is ordinary executable software.

## 1. Discover before modelling

Profile the supplied data without inspecting hidden evaluation labels, generator source or future outcomes. Inventory files/tables, row counts, physical types, nulls, units, candidate keys, timestamps and availability, join overlap/cardinality, source grain, and any data limitations. Record measured facts separately from semantic hypotheses and approved mappings. Ask only material domain questions; proceed with explicit assumptions for reversible exploratory analysis. A key overlap is not proof of a business relationship.

If the user gives data but no specific question, propose two or three useful business questions grounded in the observed schema; implement a sensible bounded first one, with assumptions visible. Distinguish physical records, derived observations, completed cases and grouped incidents. Freeze which information is known at decision time. For time series read [the temporal playbook](references/time-series-playbook.md).

## 2. Build and select a Lens

Start with deterministic rules, counts/rates, elapsed time, pooled robust statistics or seasonal baselines. Compare defensible peer and ML alternatives on the same chronological selection and workload basis where appropriate: e.g. K-means, Gaussian mixture, density clustering, robust residuals, Isolation Forest, LOF or signatures. Require measured incremental value and cost before using complexity. Do not force clustering onto independent records or choose K-means by habit.

Use chronological development, selection, calibration and independent holdout boundaries; keep simultaneous events together and prevent availability/window leakage. Freeze the selected feature recipe and score before calibration. Record comparator, ties, cutoff, support, group rates, zero-spread decisions, missing/unknown group policies and actual queue workload. For labelled selection compare operating points, false-positive burden, missed-event cost, window vs episode recall and detection delay; for unlabeled data report proxies and workload sensitivity, not invented accuracy. Read [threshold tradeoffs](references/threshold-tradeoffs.md) and [learnability](references/learnability-feedback.md). Do not adapt a frozen model using its holdout without a new independent holdout.

Generate a versioned model/semantic manifest describing the actual executable feature recipes, native units, reference, score, thresholds, training and selection, evidence IDs, fallback/abstention, assumptions, expected cost and lineage. ML scores are not automatically probabilities or causal explanations. See [semantics examples](references/lens-semantics.md).

## 3. Generate the complete application

Read [application contract](references/application-contract.md). Start from the bundled runnable [source scaffold](assets/scaffold/README.md), rather than regenerating durable intake code for every dataset. Run `python3 assets/copy_scaffold.py /path/to/new-project` from this skill directory; the destination must not exist. In the copy, replace the demo Lens, analysis, semantics, and presentation with the discovered business question; extend common runtime contracts only when evidence requires it. Run the scaffold tests, adapt them to dataset-specific behavior, and separately test your application's new paths. The scaffold deliberately uses a strict ordered append-only JSONL source, per-record transactions and explicit capacity pauses; adapt source adapters, closure/window/late policies and retention only with a documented tested contract. Do not claim its demo analysis or receipt table constitutes a finished dataset-specific application.

Produce actual source, dependency lock or declared versions, example configuration, tests, run instructions and machine-readable artifacts. Generate all three independently runnable paths:
- **Analysis:** profile/ontology, causal feature construction, candidate comparison, fit, calibration, frozen artifact, holdout evaluation and readable report.
- **Replay:** historical raw data through the *same* intake, observation construction, scorer and policy used in BAU; release bounded batches with receipts, support restart/resume, compare with a batch reference, demonstrate duplicate/late/schema cases.
- **BAU:** a one-shot poll/consume command suitable for a scheduler plus an optional bounded local listener; durable checkpoints and deduplication, explicit state/closure/revision and retry rules, locally persisted review queue and versioned reviewer feedback. A change in schema or artifact cannot silently alter the approved serving behaviour.

The three commands must not each implement their own feature/scoring logic. Use shared typed contracts and immutable versioned artifacts, source adapters separate from analysis, and application-specific mappings outside common utilities. Fit offline only; BAU loads a frozen approved version. Keep output review-only: do not transmit data, execute external actions, deploy a scheduler/service, or enable active actions unless separately requested and authorized. Do not present replay as a live service.

## 4. Show the business result

Build a portable local HTML report from saved receipts, with real data charts, a graphical ontology/lineage map, flagged and comparable unflagged examples in familiar units, and recorded BAU playback. Start with an understandable question, actual denominator/queue counts, what normal looks like, an example, next action and limitation in at most 100 words. Keep methods, formulas, actual split/counts, candidate tradeoffs, score drivers, evidence hashes, fallback and exact timings available in expandable sections. Never invent a reference, label, causality or live receipt; distinguish actual observations from synthetic fault tests. Follow [visual review guidance](references/visual-review-playbook.md).

## 5. Prove it works in isolation

Run in a fresh project directory and environment where REFLEX is unavailable. Check all three entrypoints, replay-vs-batch parity, checkpoint continuity after a simulated restart/failure, idempotent duplicate, late/tied timestamps, incomplete input, compatible append and breaking schema pause. Test bounded state/retention, immutable artifact digest and approval binding, review queue/feedback identity, and no runtime AI/network calls. Test withheld labels only after predictions are frozen. Report measured throughput, state/memory and review workload with scope; do not imply distributed/production readiness.

Deliver the project itself, generated report and exact commands, actual test evidence, approval status and remaining limitations. No pass claim unless the relevant check ran. If a human reviewer has not actually tested readability, mark that acceptance pending.
