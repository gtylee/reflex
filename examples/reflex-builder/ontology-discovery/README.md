# Source-agnostic ontology discovery

This example builds a semantic map from two local files with the same workflow
used for CSV, TSV, JSON, JSONL, and SQLite inputs. The profiler records inferred
types, nulls, sampled uniqueness, likely key fields, ISO timestamp evidence,
explicit unit hints, and cross-file value-overlap hypotheses. It does not
decide what a field means. A measured join is labeled `hypothesis_only` until a
reviewer approves the candidate; overlap is not proof of business semantics.

The generic source profiler and ontology contract live outside `reflex.core`.
The example's amount threshold and review Reaction stay in the CLI integration
layer. NVIDIA Auto Ontology inspired the metadata-first shape, but this
workflow uses REFLEX's deterministic local adapters and does not need the
NVIDIA package, a database service, or the upstream server.

## Inspect the sample

The sample has 40 chronological trades in `data/trades.jsonl` and 6 reference
counterparties in `data/counterparties.csv`. Each trade has a USD amount, a
timestamp, and a `counterparty_code`; the counterparty file has unique
`counterparty_id` values. These file examples are synthetic.

```bash
uv run reflex ontology profile \
  --source examples/reflex-builder/ontology-discovery/data/trades.jsonl \
  --source examples/reflex-builder/ontology-discovery/data/counterparties.csv
```

The report detects `amount_usd` as numeric with explicit USD name evidence,
`occurred_at` as ISO-8601 time, and proposes both directed views of a
counterparty relationship. The `trades.counterparty_code →
counterparties.counterparty_id` hypothesis has 6/6 distinct-value overlap,
100% target uniqueness, and a sample-derived `many-to-one` cardinality. The
reverse direction is separately reported as a `one-to-many` hypothesis. Both
remain hypotheses; an ontology must select a direction and a person must
approve its business meaning.

Profiles use a deterministic first-N row sample (default 5,000). They record
the sample size, null and distinct counts, type inference, uniqueness ratio,
timestamp parses, and unit-name evidence. Values and absolute paths are not
sent to Luna. Its prompt contains field names, profile statistics, and
relationship overlap/cardinality evidence only.

## Stage, review, approve, and score

The command below makes one bounded build-time Codex Luna call. The manual
reference is read only after the proposal has passed validation; it is never
part of the prompt or used to edit the proposal.

```bash
uv run reflex ontology prepare \
  --source examples/reflex-builder/ontology-discovery/data/trades.jsonl \
  --source examples/reflex-builder/ontology-discovery/data/counterparties.csv \
  --goal "Review unusually large USD trades with counterparty context." \
  --signal-entity trade \
  --reference examples/reflex-builder/ontology-discovery/gold-ontology.json \
  --workspace /tmp/reflex-trade-ontology

# Review candidate.json and prepare-report.json, then explicitly approve:
uv run reflex ontology approve --workspace /tmp/reflex-trade-ontology
uv run reflex ontology score --workspace /tmp/reflex-trade-ontology
```

If Luna returns `open_questions`, `prepare` refuses to stage the proposal and
prints the questions. Resolve them in the business context and rerun `prepare`
with `--clarification "..."`. Missing source fields, unsupported joins,
insufficient overlap, ambiguous cardinality, or changed source files fail
closed. The reference is also compared after Luna authoring for exact semantic
field mapping, join direction/cardinality, joined row identities, and
held-out Reaction decisions. Differences are reported rather than silently
rewritten.

`prepare` splits chronologically: the earlier 75% fits a robust threshold and
the later 25% produces a review preview. There are no anomaly labels in the
sample. `approve` binds the human decision to the source fingerprint and
ontology SHA-256. `score` re-profiles inputs, checks staleness, and runs the
approved deterministic Reaction with no model calls or external actions. The
evidence ledger stores the source row ID, event ID, relationship hypothesis,
observation, and Reaction run.

## Optional OpenAI API author

Codex CLI Luna remains the default author. To use the optional OpenAI Responses
API provider, make `OPENAI_API_KEY` available in the process environment and
add `--provider openai`. Its default model is `gpt-6.2-sol`; choose another
supported API model with `--model` or `REFLEX_OPENAI_MODEL`.

```bash
uv run reflex ontology prepare \
  --source examples/reflex-builder/ontology-discovery/data/trades.jsonl \
  --source examples/reflex-builder/ontology-discovery/data/counterparties.csv \
  --goal "Review unusually large USD trades with counterparty context." \
  --signal-entity trade --provider openai \
  --reference examples/reflex-builder/ontology-discovery/gold-ontology.json \
  --workspace /tmp/reflex-trade-ontology-openai \
  --clarification "Use amount_usd, occurred_at, and trade_id; the observed counterparty join is a hypothesis requiring reviewer approval."
```

The API request is limited to one call, 90 seconds, and 4,000 output tokens. It
sends the goal, clarification, field names, profile statistics, and join
hypothesis metadata, but no raw record values or local file paths. It requests
JSON output, enables no tools, disables response storage, and validates the
ontology locally before staging. The API key is read from the environment and
is never written into the workspace or report. Held-out scoring remains
deterministic and makes no API calls. See the official
[Responses API quickstart](https://platform.openai.com/overview) for API and
model details.

The first live API smoke attempt on 3 December 2026 was rejected with HTTP
401 in 0.289 seconds. No proposal was staged and the response provided no
token usage, so there is no OpenAI-vs-Luna output comparison yet. The
credential or account cause cannot be distinguished safely from the response
metadata alone; no secret was inspected or changed. Mocked provider and CLI
tests cover successful structured output and model selection. The Luna result
below remains the only successful live authoring comparison for this sample.

The approval authorizes a local review-only workflow; it does not make the
sampled join a verified business fact. This example demonstrates metadata
profiling, proposal validation, approval, and replay, not anomaly precision or
production readiness. SQLite metadata uses Python's built-in reader. No
NVIDIA semantic compiler or external database service is required.

## Observed run

On 3 December 2026, a real bounded `gpt-6-luna` authoring call staged the
proposal in 27.9 seconds (one call; 17,010 prompt and 732 completion tokens).
The typed mapping selected the expected tables, columns, and many-to-one join.
Against the independent reference, 8/9 source fields matched (100% precision,
88.9% recall); the omitted field was the optional trade `side`. Join direction,
sample-derived cardinality, joined row IDs, and all 10 held-out review decisions
matched. Five held-out rows were flagged at the training-derived threshold of
371.5315 USD. The 30 training rows produced zero flags. This is a wiring and
mapping check on synthetic data, not anomaly accuracy: there are no labels and
the sample was designed for this example.

After inspecting the staged candidate, the local demo was explicitly approved
and scored. The deterministic runtime made zero LLM calls and no external
actions. It persisted 10 source-linked observations to the local evidence
ledger. To inspect the complete output, see `/tmp/reflex-source-agnostic-final/`
after running the commands above (or choose another `--workspace`). A saved
typed proposal can be reused with `--proposal-file` while developing without
spending another authoring call.

## Test

```bash
uv run pytest tests/test_ontology_discovery.py -q
```

The tests cover all three file representations (CSV, JSON, JSONL), SQLite,
null/type/key/time/unit evidence, both one-to-many directions, source-only join
validation, prompt redaction, explicit approval, stale invalidation, and the
runtime's zero-model-call boundary. Provider tests simulate successful OpenAI
Responses API output, token accounting, call limits, and redacted HTTP errors.
