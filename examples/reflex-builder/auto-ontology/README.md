# Optional NVIDIA Auto Ontology bridge

This synthetic demo uses the official NVIDIA Auto Ontology **v1.3.0** SQLite
connector and catalog extractor to read tables, columns, primary keys, and
foreign keys from a generated two-table payment database. Codex Luna receives
only the extracted metadata and the stated human-review goal, and authors one
strictly typed candidate ontology. REFLEX checks every mapped field and join
against source evidence before generating deterministic SQL, fitting a review
lens, and replaying it. REFLEX stores the schema and ontology digests in the
typed Reaction version and keeps the evidence ledger locally.

The package is not added to REFLEX's core dependencies. Its isolated checkout
has a large service dependency set, and its full web application normally uses
PostgreSQL/pgvector plus configurable model endpoints. This path runs the real
SQLite metadata extractor; it does not start or claim to run NVIDIA's full
semantic compiler. Ontology generation is the separate Luna authoring step.

## Ontology provenance and model boundary

The example uses REFLEX's shared read-only Codex CLI Luna provider, not NVIDIA's
model endpoint. One bounded Luna call (maximum 180 seconds) receives the small
synthetic schema metadata and review goal. The prompt does not include the
manual reference ontology. The output must cite a source table/column for every
entity/field and the exact foreign key for every relationship. Unsupported
joins, ungrounded mappings, invalid JSON, or unresolved ambiguity prevent
staging and approval. A manual reference is loaded only after authoring, for
comparison. It is not used to repair or post-edit Luna's answer. REFLEX derives
relationship cardinality from the extracted keys rather than asking Luna to
guess it.

## Install the optional, pinned checkout

Use a separate directory and its own virtual environment:

```bash
git clone --depth 1 --branch v1.3.0 https://github.com/NVIDIA/auto-ontology.git /tmp/reflex-auto-ontology
uv sync --project /tmp/reflex-auto-ontology --no-dev
```

The runner verifies distribution version `1.3.0` and Git commit
`25318762ed36b717b4d87a6826e09ea42fccef3f` before importing metadata APIs.
The code is licensed Apache-2.0. See NVIDIA's
[official repository](https://github.com/NVIDIA/auto-ontology) and
[v1.3.0 license](https://github.com/NVIDIA/auto-ontology/blob/v1.3.0/LICENSE).

## Three-step, human-approved run

Run from the REFLEX checkout. Use a fresh workspace to repeat the demonstration:

```bash
export PYTHONPATH="$PWD/src"
AO_PY=/tmp/reflex-auto-ontology/.venv/bin/python
WORKSPACE=/tmp/reflex-auto-ontology-demo

$AO_PY -m reflex.cli auto-ontology-demo prepare --workspace "$WORKSPACE"
$AO_PY -m reflex.cli auto-ontology-demo approve --workspace "$WORKSPACE"
$AO_PY -m reflex.cli auto-ontology-demo score --workspace "$WORKSPACE"
```

`prepare` extracts metadata, calls Luna once, validates the candidate, fits on
the first 24 chronological rows, replays those training rows, and writes a
staged candidate. Inspect `prepare-report.json`, especially mapping evidence,
generated SQL, comparison results, provider usage, training replay, and
limitations. `approve` is a separate, explicit step. Only then does `score` run
the eight later events through REFLEX's registered function and
`ReactionRuntime`. Runtime scoring makes no model calls. It writes decisions and evidence to
`$WORKSPACE/evidence.duckdb` and a summary to `score-report.json`.

The selected Reaction version contains the full Luna ontology SHA-256 and
fitted policy digest. If the saved ontology changes after approval, scoring
stops with a stale-binding error; stage, replay, and approve a new version.
The test also checks this rejection. Provider metadata records model, CLI
version, latency, call count, and token usage if the CLI reports it. Token
usage is not a monetary cost estimate.

## Observed synthetic run

The pinned library returns 2 tables, 7 columns, and 1 source foreign key. The
real Luna run on 2026-12-03 succeeded after earlier bounded proposals were
rejected by the typed evidence gate. The successful call used `gpt-6-luna`
through Codex CLI 0.171.0-alpha.13.2 in 22.962 seconds, with 16,066 prompt and
510 completion tokens reported. The CLI does not provide monetary cost, so
none is inferred. Rejected attempts write `authoring-rejection.json` with
provider/model, exit status, latency, and token usage when available.

Luna's field mapping, join semantics, generated SQL, all 32 query rows, and
all 8 holdout Reaction decisions exactly matched the independent manual
reference. REFLEX derived the payment-to-account relationship as many-to-one
from the source keys. After separate approval, the holdout routed `pay-024`,
`pay-026`, and `pay-031` for review (3 of 8); the other 5 were not flagged.
Runtime used 0 model calls and enabled no external actions. This is a synthetic
mapping/replay demonstration, not measured anomaly accuracy or evidence of
production performance. NVIDIA's semantic compiler was not run.

The end-to-end test uses a deterministic provider double to exercise the full
approval and holdout path against the real pinned metadata extractor. A
separate independent customer/order schema test checks correct one-to-many
direction and rejects an unsupported join. Tests also verify that changed
ontology versions fail stale binding and that unapproved candidates cannot be
scored. These checks do not turn the synthetic holdout into a measure of
real-world anomaly accuracy.

## Tests

With the pinned optional environment installed, run the integration test using
that interpreter and the local REFLEX source path:

```bash
uv pip install --python /tmp/reflex-auto-ontology/.venv/bin/python pytest
PYTHONPATH="$PWD/src" /tmp/reflex-auto-ontology/.venv/bin/python -m pytest tests/test_auto_ontology_bridge.py -q
```

Without the optional package, the integration test is skipped; REFLEX's normal
test and runtime dependencies remain unchanged.
