# REFLEX

REFLEX turns an event stream into evidence, a decision, and a bounded action. It keeps incoming events immutable, records derived findings separately, and requires explicit policy and approval before an action runs.

## Reusable core and experiments

`reflex.core` contains the reusable event records, stores, SQL Lens runner, schema-driven statistical fitting/scoring, policy, and bounded investigation tools. It accepts normalized `Event` and `EventWindowFeatures` records and does not assume a transaction schema or read evaluator labels.

`reflex.experiments` contains dataset adapters, synthetic generators, transaction-specific features, example lenses, benchmark labels, evaluation, and report commands. Those profiles compose the core for a particular study. New application code should import reusable operations from `reflex.core` and import a profile only when it needs that dataset or experiment.

For training-only candidate selection, threshold calibration, and versioned lens artifacts, use [`reflex.core.build_lens_package`](docs/lens-builder.md). The taxi, temperature, and BPI examples show application-specific adapters and lens types kept outside `reflex.core`.

## From a source file to a review run

The overall path is source → profile and optional ontology → domain adapter → Lens → Reaction → replay → human approval → deterministic runtime → scoped feedback and a new version. The source profile measures fields, types, missing values, keys, timestamps, and possible joins. Semantic authoring can explain those fields, but a join stays a hypothesis until reviewed. A domain adapter then maps approved meanings into normalized REFLEX events or feature rows. A Lens measures a chosen pattern; a Reaction connects registered functions and review policy; chronological replay shows what it would find before a person approves a version.

These parts are related but are not yet one automatic authoring wizard. `reflex ontology lifecycle` versions and validates source semantics; it does not create a domain anomaly Lens or wire one into a Reaction by itself. Workbench authoring currently uses installed profiles, while ontology lifecycle is a separate CLI workflow. This boundary keeps unresolved source meaning from silently becoming executable scoring logic. See the [plain-language guide](docs/REFLEX-GUIDE.md), [ontology lifecycle example](examples/reflex-builder/ontology-lifecycle/README.md), and [lens builder guide](docs/lens-builder.md).

The CLI follows the same boundary: use `reflex replay --sql-file lens.sql` for a caller-defined core Lens, and `reflex experiments ...` for prepared examples such as `reflex experiments transaction-replay` and `reflex experiments discovery demo`.

A running Reaction host can load lenses and policies from installed Python packages with
`runtime.functions.load_library("portfolio-news")`. Training-set lens selection can also
discover optional statistical detector libraries through its detector entry-point group.
Reaction run records retain the state supplied to each function and the provider version.
See [runtime and detector libraries](docs/core-guide.md#runtime-and-detector-library-registration).

## Get started

```bash
uv sync --python 3.13 --extra dev
uv run reflex experiments demo-news --out .reflex-news-demo
uv run reflex experiments discovery demo --out .reflex-demo
```

The news demo uses synthetic data and a local simulated publisher. The discovery demo creates synthetic events, fits statistical lenses on earlier data, and scores against hidden labels only after predictions are complete. Neither demo connects to a live portfolio, messaging, or operations system.

## Watch portfolio news

The [portfolio news watcher](docs/news-watch.md) reads six public finance feeds through MCP and writes a ranked manager brief with source links, signed holding weights, shared factor exposures and review questions. After the one-time setup, run a single poll or add `--interval 900` for continuous monitoring.

For one local UI to create, replay, approve, and manage review-only agents, run `uv run reflex workbench`. The home page shows the event source → lens → Reaction → reviewer → feedback/replay flow and separates design from explicit approval and deterministic runtime. It brings together the existing finance-news shadow workflow, synthetic payment/news Builder, and installed NYC taxi NAB adapter. See the [REFLEX Workbench guide](docs/workbench.md) for setup and limits.

The Workbench provisions local admin/reviewer/reader tokens on first launch and stores scoped state and audit history in SQLite. `reflex workbench-soak` measures concurrent SQLite storage retries. `reflex workbench-detector-soak` measures approved deterministic scoring, evidence persistence, latency, memory, review yield, restart, and duplicate replay on saved payment, finance-news, and NYC taxi samples. Neither run has external actions; review yield is not accuracy. See the guide for measured results and limitations.

For source-agnostic schema and ontology discovery over CSV, JSON/JSONL, and SQLite, use `reflex ontology`. It profiles field types, nulls, key candidates, units/times, and relationship overlap hypotheses. The `prepare → approve → score` workflow stages a typed mapping, requires approval, then runs a deterministic scoring Reaction. The newer `ontology lifecycle` subcommand instead replays dependent field/join validation before explicit ontology approval and marks versions stale after source changes. The worked two-file trade/counterparty flow is in the [ontology-discovery guide](examples/reflex-builder/ontology-discovery/README.md). The separately pinned [NVIDIA Auto Ontology bridge](examples/reflex-builder/auto-ontology/README.md) demonstrates its optional metadata extractor.

To treat ontology discovery itself as a versioned REFLEX lifecycle, run `uv run reflex ontology lifecycle demo`. It profiles a source, stages and replays an ontology candidate, requires explicit approval, then detects schema evolution and rejects stale replay. See the [ontology lifecycle guide](examples/reflex-builder/ontology-lifecycle/README.md) and [observed demo results](examples/reflex-builder/ontology-lifecycle/RESULTS.md).

```bash
uv run --extra news reflex news-watch --portfolio examples/news-watch/portfolio.json
```

## Run the experiments

```bash
# List the six synthetic discovery scenarios
uv run reflex experiments list

# Score exact event IDs across 30 new seeds in each scenario
uv run reflex experiments heldout --first-seed 101 --seed-count 30 \
  --entities 40 --days 60 --out reports/reflex-experiments/heldout-seeds-101-130

# Run the synthetic news and operations examples
uv run reflex experiments news --out reports/reflex-experiments/news
uv run reflex experiments operations --count 40 --out reports/reflex-experiments/operations

# Replay a selected official GDELT event archive
uv run reflex experiments gdelt --date 20261123 --limit 10000 \
  --out reports/reflex-experiments/gdelt-20261123

# Run the full automated suite
uv run pytest
```

The held-out command uses new synthetic generator seeds. It reports exact event matches and checks evidence references for input membership, same-entity alignment, and event-time order. Its labels are synthetic, not expert judgments. Results do not establish real-world performance or a win over an external agent.

## Compare REFLEX approaches

For a worked investigation, see the [blind REFLEX model comparison](docs/model-comparison.md), with the Luna, Sol and Astra reports and the independent review notes.

The A/B/C protocol keeps the input, objective, and resource limits fixed. The local command can run C. A and B need actual external runs; missing runs remain missing.

```bash
uv run reflex experiments portfolio-benchmark init --out reflex-benchmark.json --seeds 11,23,37
uv run reflex experiments portfolio-benchmark run-c --protocol reflex-benchmark.json --out .reflex-benchmark-c --seed 11
uv run reflex experiments portfolio-benchmark report --protocol reflex-benchmark.json
```

For the separate A–E statistical-discovery protocol, use its experiment command:

```bash
uv run reflex experiments discovery benchmark pilot --out reports/reflex-pilot --seeds 11,23,37
uv run reflex experiments discovery benchmark correlation-shift --out reports/reflex-experiments/correlation-shift-v2 --first-seed 101 --seed-count 30
```

The correlation-shift report pairs the same held-out cases across a legacy univariate lens and calibration-selected correlation and multivariate lenses. A–E run recording now requires pinned input-file hashes and a saved output artifact for each recorded run; it still does not execute the external agent variants.

## Conversational REFLEX Builder

Try the local, review-only authoring walkthrough with an event sample:

```bash
uv run reflex builder --sample examples/reflex-builder/conversational/payment-events.jsonl \
  --out payment-review.json
```

The CLI uses Ollama at `http://localhost:11434` by default. Set `REFLEX_OLLAMA_MODEL` and optionally `REFLEX_OLLAMA_URL`; pass `--model deterministic` for an offline walkthrough or `--model codex` for the bounded Codex CLI provider. The guide, synthetic payment and news files are in [`examples/reflex-builder/conversational/`](examples/reflex-builder/conversational/README.md). Both profiles use the reusable lens-package builder with training-only candidate selection and a chronological calibration review-rate budget. Review the replay and explicitly approve the saved configuration. It emits review observations only and does not perform external actions. See the [Codex CLI provider guide](docs/codex-cli-provider.md) for its safety limits and measured token overhead.

The same proposal, chronological replay, explicit approval, and new-event scoring flow also supports the existing real-data taxi, office-temperature, and BPI 2017 lenses. See the [real-data Builder walkthrough](examples/reflex-builder/real-data-builder.md) for commands, corrections, measured results, and label limitations.

## Compare review plans offline

`reflex lab` compares a locked rule, constrained LLM mapping, constrained lens selection, and an explicitly labeled free-form test double on the same held-out synthetic event IDs. The report includes clean, feature-shift, wording-shift, source-mix, and missing-field cases; labels remain evaluator-only until predictions freeze.

```bash
uv run reflex lab --sample examples/reflex-builder/conversational/payment-events.jsonl \
  --domain payment-exception --model deterministic --out reflex-lab-report.json
```

Use `--model ollama` for local mapping and selection calls, or `--model codex` for two bounded Codex CLI calls. Token usage is reported as unavailable when the provider does not supply metering. The harness does not compare a deployable general-purpose agent and does not enable tools or external actions.

## Code map

| Location | What it contains |
|---|---|
| `src/reflex/core/models/` | Immutable event, Lens, policy, and feature types, grouped by domain |
| `src/reflex/experiments/models/` | Experiment inputs, label-separated records, adapter outputs, and reports |
| `src/reflex/core/storage.py` | Event ledger, durable state, and audit trail |
| `src/reflex/registry.py` | Versioned Reaction functions and training-only detector libraries |
| `src/reflex/experiments/lens_selection.py` | Training-based detector choice and calibration |
| `src/reflex/core/features.py` | Generic feature-row to matrix conversion |
| `src/reflex/core/discovery.py` | Schema-driven statistical fitting, calibration, and scoring |
| `src/reflex/core/lens_builder.py` | Training-only candidate selection, calibration, and portable lens packages |
| `src/reflex/core/policy.py` | Policy decisions, bounded tools, and local investigation |
| `src/reflex/experiments/transaction_features.py` | Transaction-specific event and window features |
| `src/reflex/experiments/synthetic_data.py` | Synthetic stream generation and separate evaluator labels |
| `src/reflex/experiments/evaluation.py` | Synthetic metrics and benchmark protocol records |
| `src/reflex/experiments/news_adapters.py` | Example adapter for normalized news records |
| `src/reflex/experiments/news_demo.py` | Synthetic portfolio-news Reaction example |
| `src/reflex/experiments/portfolio_benchmark.py` | Portfolio-news A/B/C protocol |
| `src/reflex/runtime.py` | Reaction execution and controlled action publishing |
| `src/reflex/contracts/` | Reaction graph contracts and schema registry types |
| `src/reflex/experiments/` | Seeded scenarios, adapters, metrics, and held-out evaluation |
| `tests/` | Event, storage, runtime, workflow, and benchmark checks |

Read the [REFLEX guide](docs/REFLEX-GUIDE.md), [core implementation guide](docs/core-guide.md), [architecture](docs/architecture.md), [benchmark protocol](docs/benchmark-protocol.md), and [experiment notes](docs/REFLEX-EXPERIMENTS.md). A simple visual overview is in [the REFLEX explainer](docs/reflex-explainer.html).

## Data and limits

Dataset adapters are available for BPI Challenge 2017, Loghub, GDELT, FNSPID-style financial news, Reuters-21578, and normalized market prices. They live in the experiment layer. Public data downloads are opt-in. News-to-market relationships are predictive diagnostics; they do not establish causation.

REFLEX is a research prototype. Synthetic results are checks of the implementation and its known test cases. Use human review and independent labels before relying on discoveries or actions in operational settings.
