# Observed lifecycle demo

Run with:

```bash
uv run reflex ontology lifecycle demo --workspace /tmp/reflex-ontology-lifecycle-final
```

This run used the built-in deterministic authoring test double so it made no Luna or OpenAI call. The normal `stage` CLI defaults to Codex Luna; the optional OpenAI provider is kept available but was not invoked.

Observed sequence:

1. The first source snapshot was classified `first_seen`. A typed candidate was staged but stayed inactive.
2. Two deterministic dependent Reactions replayed successfully: one validated the mapped physical fields, and one validated and locally materialized the relationship hypothesis. Only then did explicit approval activate version 1.
3. The CSV schema added `channel`. The profiler reported `schema_changed`; status kept version 1 in the audit history but marked it unsafe for the new fingerprint. Replaying version 1 against the changed source was rejected.
4. A new candidate replayed both dependent Reactions and remained `validated` and inactive before separate approval. Explicit approval activated version 2.
5. Repeating the unchanged profile and authoring request deduplicated. The ledger held 2 source snapshot events and 2 authoring request events across the evolution, despite the repeated calls.

Both candidate approvals were explicit. Profile, validation replay, and approval made zero LLM calls; no external actions were enabled. The example's authoring provider is clearly recorded as `deterministic-demo-test-double`; it demonstrates wiring and lifecycle controls, not model quality or production readiness.

The run workspace in this environment was `/private/tmp/reflex-ontology-lifecycle-final/run-37049c25af05`. It contains the local DuckDB event ledger, SQLite state history, both profile snapshots, and both candidate versions.
