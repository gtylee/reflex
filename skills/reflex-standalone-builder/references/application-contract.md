# Portable monitoring application contract

**Explain before technical detail.** All three entrypoints must explain themselves to a person unfamiliar with the dataset: analysis shows what the data means and what was found; replay shows what happens to a few actual records and why; ongoing checking shows the last processed item, review queue, next step and any pause. All commands, reports, errors, chart labels and approval prompts should convey that context alongside technical evidence. Apply the [human-context playbook](human-context-playbook.md) at each stage. The [standard runbook](standard-runbook.md) requires the full applicable candidate tournament and a measured selection decision; retain candidate outcomes, not only the winner.

Use ordinary Python (or another language requested by the user), pinned or declared dependencies, and a local durable store such as SQLite. Choose complexity to fit data scale. The skill itself should be sufficient to generate the project: no runtime dependency on the source REFLEX repository, its examples, templates, or private paths. Copy the bundled pinned core/contracts and generic ontology source/discovery/lifecycle/registry/runtime closure instead of regenerating those primitives; generated domain adapters import canonical models and profiling/mapping functions from the local vendored `reflex` package. Do not use package imports that requisition another monitoring framework. Standard numerical/ML libraries may be used when justified.

## Suggested project layout and command surface

```
generated-project/
  pyproject.toml                 # package and declared dependencies
  README.md                      # user-facing quickstart and limitations
  config/                        # source mapping, review policy, bounds
  src/monitor/
    cli.py                       # profile, analyse, replay, poll, report, feedback
    contracts.py                 # typed records, observation, artifact, receipt
    source.py                    # source-specific adapter and schema validation
    ontology.py                  # thin local CLI for canonical profile/proposal lifecycle
    features.py                  # shared causal transformations / keyed state
    candidates.py                # fit, score, explain, persist
    decision.py                  # threshold, incident grouping, queue policy
    store.py                     # checkpoint, dedup, state, queue, feedback
    workflow.py                  # one processing path used by replay and poll
    report.py                    # report from persisted receipts
  tests/
  artifacts/                     # versioned manifests, frozen scores and receipts
```

Names are illustrative; small projects can combine modules if responsibilities remain clear. Derive filenames/config from the requested domain, not example datasets. Provide runnable commands for analysis, replay, BAU polling and report generation. Do not require a daemon to reproduce a historical result. Support an isolated staged configuration with explicit approval before a fitted artifact becomes serving.

## Contracts

- Raw record: source identity/schema version, stable evidence ID, event time, arrival/availability time, raw evidence hash and source cursor. Preserve original records without silently coercing missing fields.
- Observation: deterministic identity, observation grain, cutoff time, entity/key, feature values and unit metadata, raw evidence IDs. Distinguish abstain, eligible, flagged and queued.
- Fitted artifact: content digest, selected candidate/version, training and calibration boundaries, feature and ontology digests, coefficients or portable fitted representation, thresholds/tie policy, allowed fallbacks, dependency/serialization version. Treat untrusted serialized code as data, not an instruction to execute.
- Review evidence: source and observation identity, frozen version, observed/reference in native units when available, numerical score, cutoff, reason and contributors when mathematically defined, queue ID. No causal or guilt claim by default.
- Feedback: append-only verdict (useful/not useful/uncertain, reason, reviewer context, timestamp), exact observation/version and evidence lineage; no automated retraining or activation.
- Replay receipt: source cursor before/after, attempted, accepted, duplicate, late/quarantined, abstained/eligible/flagged/queued, open/closed cases, state bounds, execution time, version, explicit error. Reconcile counts without double-counting.

## One runtime

```text
raw source -> durable intake -> shared causal feature state
           -> frozen scorer -> explicit review policy -> durable queue/receipts
```

Historical analysis may fit and select on a separate chronological path, but final holdout predictions and BAU must use the same frozen scoring and feature semantics. Replay releases the original raw records in bounded recorded arrival batches; do not just score precomputed feature rows and claim to have tested raw intake.

Use an atomic local transaction for advancing the checkpoint, storing dedup/evidence, updating bounded feature state and emitting the queue entry (or a transactional outbox). Crash before commit means retry; after commit means no duplicate. Detect conflicting reuse of an identity. Pin each source and approval to a hash of its schema, mapping and model; pause before consuming incompatible input. Distinguish a malformed record eligible for quarantine from a transient infrastructure failure that must retry. Log failure without dropping data. Avoid automatic unbounded accumulation: define record/window/case/state bounds, explicit retention, and safe backpressure/pausing. Do not infer case completion from silence or a hidden label; use an explicit event, timeout approved as such, or abstain. Specify late-event handling, revision policy, ordering of ties and incomplete line handling; test against the same arrival-order cutoff. Append-only local files and one bounded poller are a useful default, not a distributed streaming guarantee.

Approval of a report does not activate an unapproved new version. Stage revisions, compare on a common frozen population and independent holdout where warranted, record scope, then explicitly approve and activate by digest; preserve old serving version until then. Do not schedule or send externally without separate authorization.

## Verification

Generate synthetic faults separately from actual evidence, test restart before/after commit, retry, duplicate identity, conflicting duplicate, late record and breaking schema. For case/temporal workloads compare the same completed observations against an independent batch reference, including open cases, suppressed incidents and evidence IDs. Test missing data, unknown peer, tied cutoff, zero spread, group workload, causal boundary and correct label matching. Validate commands from a fresh checkout with no REFLEX module present; inspect dependencies and generated imports. Report runtime network/LLM count, state bounds, representative throughput and measured failure/recovery behavior. Keep a genuine held-out evaluation separate from integration faults. For a local demo, do not claim deployment, live service, or human usability validation.
