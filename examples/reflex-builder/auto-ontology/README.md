# Optional NVIDIA Auto Ontology bridge

This synthetic demo uses the official NVIDIA Auto Ontology **v1.3.0** SQLite
connector and catalog extractor to read tables, columns, primary keys, and
foreign keys from a generated two-table payment database. REFLEX validates the
semantic field names and payment-to-account relationship against that extracted
catalog, issues a deterministic local query through NVIDIA's connector, then
fits and replays a small review lens. REFLEX stores the schema and ontology
digests in a typed Reaction version, and saves the evidence ledger locally.

The package is not added to REFLEX's core dependencies. Its isolated checkout
has a large service dependency set, and its full web application normally uses
PostgreSQL/pgvector plus configurable model endpoints. This path needs only the
real library's SQLite metadata extractor; it does not start or claim to run the
full Auto Ontology service or its semantic-compilation pipeline.

## Ontology provenance and model boundary

The existing Codex Luna provider is a local CLI subprocess, while Auto Ontology
uses OpenAI-compatible HTTP endpoints. The Luna provider therefore cannot be
used by Auto Ontology directly. The example does **not** substitute a generated
or fake ontology: [manual-ontology.json](manual-ontology.json) is labeled as a
manual fallback. Its business terms and relationship are checked against the
real schema that NVIDIA's extractor reads. The lens threshold is fitted from
the chronological synthetic training rows. No private data, model call, or
external action is involved.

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

`prepare` extracts the metadata, validates mappings, fits on the first 24
chronological rows, replays those training rows, and writes a staged candidate.
Inspect `prepare-report.json`, including the mapped SQL, training replay,
provenance, and limitations. `approve` is a separate, explicit step. Only then
does `score` run the eight later events through REFLEX's registered function
and `ReactionRuntime`. It writes decisions and evidence to
`$WORKSPACE/evidence.duckdb` and a summary to `score-report.json`.

The selected Reaction version contains the full ontology SHA-256 and fitted
policy digest. If the saved manual ontology changes after approval, scoring
stops with a stale-binding error; stage, replay, and approve a new version.
The test also checks this rejection.

## Observed synthetic run

The pinned library returned 2 tables, 7 columns, and 1 source foreign key. The
manual ontology successfully mapped `Payment.amount` to `payments.amount` and
verified `payments.account_id → accounts.account_id` against the extracted
foreign key. The training-derived threshold was then applied to the later
holdout: 3 of 8 synthetic payments were routed for human review. Those are
demonstration outputs, not measured anomaly accuracy.

## Tests

With the pinned optional environment installed, run the integration test using
that interpreter and the local REFLEX source path:

```bash
uv pip install --python /tmp/reflex-auto-ontology/.venv/bin/python pytest
PYTHONPATH="$PWD/src" /tmp/reflex-auto-ontology/.venv/bin/python -m pytest tests/test_auto_ontology_bridge.py -q
```

Without the optional package, the integration test is skipped; REFLEX's normal
test and runtime dependencies remain unchanged.
