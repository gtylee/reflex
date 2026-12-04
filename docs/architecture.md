# REFLEX architecture

REFLEX is an event-driven workflow system. It turns an input event into a traceable observation, checks whether a response is allowed, and records any action and result as more events.

## Main flow

```mermaid
flowchart LR
    S[Source records] --> PR[Deterministic profile Lens]
    PR -->|optional semantic authoring| C[Typed staged ontology]
    C --> V[Deterministic dependent replay]
    V -->|human approval| AD[Domain adapter]
    S -->|already normalized source| AD
    AD --> EV[Normalized events/features]
    EV --> L[(Immutable event ledger)]
    L --> M[Match a Reaction]
    M --> R[Run registered Lens/functions]
    R --> O[Observation with evidence]
    O --> P[Policy and state checks]
    P --> H[Human review]
    H -->|clarify source meaning| C
    H -->|scoped policy or feature correction| RC[New scoring candidate]
    RC --> RR[Replay and separate approval]
    RR --> M
    P -->|only if host permits| A[Registered action function]
    A --> X[Action result event]
    O --> L
    X --> L
```

Every event keeps its identity and event time. Derived observations and action results are new events, so the input history stays intact. Replaying the same event does not repeat a completed action when its idempotency key already exists.

## Source meaning and ontology lifecycle

The profile Lens records field types and aggregate evidence, a source fingerprint, and a separate schema digest. When source data or schema changes, it emits a new profile finding. Only a deliberate authoring command invokes a semantic provider. The result must pass the typed schema and source-reference checks; unresolved questions stop staging.

The lifecycle then runs deterministic Reactions for field references and measured relationship hypotheses. Approval requires both checks to pass against the current fingerprints and an explicit human command. A prior version remains in the history after source evolution but is marked unsafe for the changed source. Runtime scoring does not call the semantic provider.

Ontology approval is a source-understanding step, not detector approval. It does not create a Lens, choose a review objective or threshold, or wire a scoring Reaction automatically. A domain adapter must map approved meanings into normalized events or feature rows; the application then fits/selects/calibrates a Lens, defines its Reaction and replay, and separately approves the scoring version. Reviewer feedback returns as a scoped candidate that must be replayed and approved as another version. The current lifecycle is a separate CLI workflow rather than an integrated Workbench authoring control. See the [lifecycle example](../examples/reflex-builder/ontology-lifecycle/README.md) and [Builder-to-Lens handoff](lens-builder.md).

## Core parts

- **Event**: immutable fact with a timestamp, type, source, entity IDs, and attributes.
- **Lens**: versioned function that extracts a pattern or score from events.
- **Observation**: finding with evidence references and a confidence or result value.
- **Policy**: checks permissions, current state, and resource limits before work proceeds.
- **Reaction**: versioned workflow that connects event matching, functions, state, and outputs.
- **Action executor**: allowlisted boundary for actions. It records success or failure as an event.
- **State store**: versions named state updates and writes an audit reason and time.

The event ledger uses DuckDB. Durable state and candidate-lens transitions use SQLite. Statistical model artifacts store their feature schema, training boundary, calibration data, seed, and content hash.

## Reusable core and experiment profiles

The reusable core owns event and observation records, storage, SQL Lens execution, generic feature-matrix conversion, schema-driven model fitting and scoring, policy, and bounded investigation tools. It accepts normalized `Event` and `EventWindowFeatures` values without assuming transaction attributes or access to evaluator labels.

The experiment package owns synthetic generators, benchmark labels, dataset adapters, transaction-specific feature engineering, example SQL profiles, metrics, and report commands. These modules compose the core for a particular dataset or study. They can change without making those dataset assumptions part of the reusable API.

Use `reflex replay --sql-file lens.sql` for a caller-supplied core Lens. Use commands under `reflex experiments` for prepared profiles, such as `reflex experiments transaction-replay`, `reflex experiments discovery demo`, and `reflex experiments demo-news`. Older top-level demo and benchmark routes remain available for compatibility.

## Time and evidence boundaries

Training, calibration, and evaluation use chronological splits. Training data fits models. Calibration data chooses thresholds. Later events measure performance. Hidden synthetic labels stay in a separate evaluator object and do not enter the adapter input.

The held-out experiment scores exact event IDs. Evidence checks confirm that a reference is in the same input, shares an entity with the prediction, and is not from the future. Those checks measure trace consistency; they do not prove that the cited events cause the outcome.

## Where the implementation lives

| Code | Responsibility |
|---|---|
| `src/reflex/core/models/base.py` | Shared immutable record behavior |
| `src/reflex/core/models/events.py` | Input events, observations, action requests/results, and stable IDs |
| `src/reflex/core/models/lenses.py` | Lens versions, observations, and Lens-candidate lifecycle |
| `src/reflex/core/models/policy.py` | Policy decisions and evidence-backed hypotheses |
| `src/reflex/core/models/features.py` | Typed event-window feature summaries |
| `src/reflex/contracts/reactions.py` | Versioned Reaction functions, nodes, edges, and graph validation |
| `src/reflex/contracts/schemas.py` | Exploratory observation type and persistent schema registry |
| `src/reflex/experiments/models/inputs.py` | Experiment settings, visible inputs, and hidden truth labels |
| `src/reflex/experiments/models/results.py` | Adapter outputs, per-variant runs, and experiment reports |
| `src/reflex/core/storage.py` | Event history and versioned state/audit storage |
| `src/reflex/core/features.py` | Generic feature-record to numeric matrix conversion |
| `src/reflex/core/discovery.py` | Schema-driven fitting, calibration, artifact loading, and scoring |
| `src/reflex/ontology_sources.py` | Source-agnostic CSV, JSON/JSONL, and SQLite profiling and join hypotheses |
| `src/reflex/ontology_lifecycle.py` | Profile events, semantic staging, dependent validation Reactions, and approval history |
| `src/reflex/workbench.py` | Local review-only Workbench host and its explanatory UI |
| `src/reflex/core/policy.py` | Permission checks, bounded tools, and investigation traces |
| `src/reflex/experiments/transaction_features.py` | Transaction-specific event and window features |
| `src/reflex/experiments/synthetic_data.py` | Experiment-only synthetic events and hidden labels |
| `src/reflex/experiments/evaluation.py` | Experiment metrics and manual benchmark records |
| `src/reflex/experiments/news_adapters.py` | Example news-source adapter to native events |
| `src/reflex/experiments/news_demo.py` | Synthetic portfolio-news Reaction example |
| `src/reflex/experiments/portfolio_benchmark.py` | Portfolio-news A/B/C protocol and report |
| `src/reflex/runtime.py` | Reaction matching, function execution, and result recording |
| `src/reflex/experiments/` | Synthetic cases, adapters, metrics, and dataset replayers |

The [plain-language guide](REFLEX-GUIDE.md) explains the concepts. The [core guide](core-guide.md) walks through the records, data boundaries, storage, feature windows, model fitting, policy, and extension points. The [experiment notes](REFLEX-EXPERIMENTS.md) list measured results and limits.

## Limits

- A statistical score or relationship is a lead for review. It is not proof of a cause.
- The local examples use synthetic data and simulated action systems.
- Public news ingestion does not provide article relevance labels or causal market evidence.
- External agent baselines need real, pinned runs before comparative claims can be made.
- The project is a single-machine research prototype, not a production banking system.
