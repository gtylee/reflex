# Ontology discovery as a REFLEX lifecycle step

This local workflow records dataset profiles and semantic ontology changes as REFLEX events and registered Reactions. It separates deterministic profiling, a single bounded authoring request, deterministic dependent replay, and explicit approval.

## Run the schema-evolution example

```bash
uv run reflex ontology lifecycle demo --workspace /tmp/reflex-ontology-lifecycle-demo
```

The demo creates two local CSV sources, stages and replays an ontology, explicitly approves version 1, adds a source field, and detects that the prior approved version is no longer safe for the new source. It rejects replay of the stale candidate, stages a new version, runs both dependent validation Reactions, proves the new version stays inactive until approval, then approves it. It repeats the unchanged profile and authoring request to show idempotent deduplication.

The demo uses a clearly labeled deterministic authoring test double so it runs offline. The normal `stage` command defaults to Codex CLI Luna and one bounded authoring call; `--provider openai` retains the optional OpenAI Responses provider. The demo makes no live provider calls. Neither authoring nor replay can execute generated code or external actions.

## Use the lifecycle with local files

Profile first. The deterministic profile Lens records the source fingerprint, a separate schema digest, field evidence, and a profile event. Identical file retries deduplicate. Data-only changes and schema changes are reported separately.

```bash
uv run reflex ontology lifecycle profile \
  --source ./customers.csv \
  --source ./orders.csv \
  --workspace ./reflex-ontology \
  --dataset-id quarterly-orders
```

Stage a semantic proposal. Authoring runs only when explicitly requested. The authoring Reaction accepts table and field evidence, the goal, optional trusted context, and clarification. It returns a typed proposal or a recorded rejection with open questions. Nothing is approved or active yet.

```bash
uv run reflex ontology lifecycle stage \
  --workspace ./reflex-ontology \
  --dataset-id quarterly-orders \
  --goal "Explain orders and their account references for review." \
  --source-context "The source files are a local operations export."
```

Inspect the returned candidate ID and version, then validate and replay its two deterministic dependent Reactions: one checks physical field and derived-measure references; the other checks measured relationships and materializes local joins. Neither step calls an LLM.

```bash
uv run reflex ontology lifecycle replay \
  --workspace ./reflex-ontology --dataset-id quarterly-orders \
  --candidate-id "<candidate-id>"
uv run reflex ontology lifecycle status \
  --workspace ./reflex-ontology --dataset-id quarterly-orders
```

Only after replay passes and the current data/schema fingerprints still match can a person approve the candidate:

```bash
uv run reflex ontology lifecycle approve \
  --workspace ./reflex-ontology --dataset-id quarterly-orders \
  --candidate-id "<candidate-id>"
```

The approved version stays in the audit history if files change. The status view marks it unsafe for the new source until a fresh candidate passes replay and gets a separate approval. A repeated profile or authoring request with the same identity returns its recorded result instead of making another model call. A clarification creates a new request identity.

An authoring response with unresolved questions is recorded under `authoring-rejections/<request-event-id>.json`; it does not create a candidate.

## Local evidence

- `lifecycle-events.duckdb`: source snapshots, authoring request/results, replay triggers, and findings.
- `lifecycle-state.sqlite`: profile head, candidate transitions, approvals, and Reaction run records.
- `profiles/<fingerprint>.json`: deterministic catalog snapshot and local source paths.
- `candidates/<candidate-id>.json`: typed proposal, lineage, replay results, and approval digest.

The profile and authoring prompts contain field names, aggregate statistics, and measured relationship evidence, not raw row values. Normal downstream scoring is not part of this lifecycle command and makes no model calls. Relationship overlap remains a hypothesis; validation never converts it into semantic truth.

For an observed real Codex Luna run through schema evolution, including the actual semantic candidate, clarification, replay, stale-version check, and provider token/timing record, see [LUNA-RESULTS.md](LUNA-RESULTS.md). It used synthetic local data, made two bounded Luna calls, and made no OpenAI API calls.
