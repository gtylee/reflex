# Local monitor scaffold (Python 3.12–3.14)

This is an illustrative application, not a deployed service.
Copy this entire directory into a fresh standalone project. Its local
`src/reflex/core` and `src/reflex/contracts` directories are byte-identical
canonical source at the revision pinned in `src/reflex/_vendor_manifest.json`.
The lightweight package root deliberately omits the full framework and its
runtime/experiment imports. No separately installed REFLEX or repository is
needed. Install declared numerical libraries in a clean virtual environment; never
resolve an existing editable REFLEX install in place of the local source.
Replace the demo adapter, feature/observation logic, offline selection/calibration,
semantic manifest and presentation with a measured dataset-specific application.
The runtime is generic: canonical NativeEvent, Observation, LensVersion,
ReactionDefinition, SchemaRegistry and PolicyDecision; it knows identity,
UTC timestamp, frozen model, state, score and a review threshold, not a
business field. The existing canonical EventStore/StateStore remain available
for local analytic workflows; the intake adapter uses its own single SQLite
transaction to avoid claiming atomicity across those two different databases.

From the project directory:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
export PYTHONPATH=src
python3 -m unittest discover -s tests -v
python3 -m standalone_monitor generate-demo ./example
python3 -m standalone_monitor analysis example/training.jsonl example/holdout.jsonl example/model.json
```

Read the model and analysis output. The synthetic training median is 20°C;
the fixed illustrative tolerance is 4°C; two of five holdout readings need review.
There are no ground truth incident labels. If and only if approved by the
reviewer, save the exact SHA-256 of the model bytes as `example/approved.txt`.
On macOS/Linux:

```sh
shasum -a 256 example/model.json | awk '{print $1}' > example/approved.txt
python3 -m standalone_monitor replay example/state.db example/holdout.jsonl example/model.json example/approved.txt --batch 2
python3 -m standalone_monitor replay example/state.db example/holdout.jsonl example/model.json example/approved.txt --batch 2
python3 -m standalone_monitor bau example/state.db example/holdout.jsonl example/model.json example/approved.txt
python3 -m standalone_monitor report example/state.db example/holdout.jsonl example/model.json example/approved.txt example/report.html
```

Use report receipt offsets for `feedback DB SOURCE ARTIFACT APPROVAL OFFSET confirmed|dismissed|uncertain`.
Optionally add `--reason "measurement verified" --reviewer-context "local reviewer"`.
Each feedback revision records UTC time, artifact, exact receipt digest, reason and
reviewer context (each text field bounded to 4096 UTF-8 bytes by default).
Context is user-supplied, not authenticated. Every committed raw line, including
duplicate and quarantined lines, has a SHA-256 receipt with byte offset/range.
Feedback is append-only versioned and never automatically retrains. No automatic
approval, scheduling, external action, network call or LLM. Approval is a local
reviewer's digest file, not user authentication or a cryptographic signature.
Never include the approval command in an automatic build/run step.

## Operational contract

- Append-only newline-delimited JSON input, one stream, fixed schema. A trusted
  producer must not rewrite existing bytes. Source inode, length and last
  committed line hash are checked; older prefix edits are **not** continuously
  rehashed. Move/replace a source only via an explicit migration.
- Each complete accepted record, duplicate or quarantine advances the cursor
  with its receipt in a SQLite transaction. State and dedup IDs commit together;
  faults roll back and retry. Partial last lines remain pending. Equal timestamps
  preserve arrival order; earlier timestamps quarantine. Revisions/window
  grouping/watermarks beyond this strict policy must be designed in the Lens.
- Conflicting duplicate IDs, schema changes, oversize lines, changed approval or
  model and exhausted capacity pause rather than skip. Investigate the original
  source and receipts, and use a reviewed migration/new database; there is no
  blind resume command. Individual invalid records are quarantined.
- Fixed positive caps on committed records, per-line bytes, feature state,
  receipt payload, feedback and per-poll work. Exact dedup history and queue
  are not silently evicted. At the cap, explicitly archive/migrate rather than
  presenting the system as indefinite BAU. This is not a byte quota on SQLite
  storage or a cap on arbitrary Lens CPU/memory during execution.
- Approval binds exact model bytes, runtime module, canonical vendor source digests and Lens module. If your
  Lens uses additional implementation files or external dependencies, extend
  the implementation manifest to include their digests and pin versions.
  Trusted local code and a trusted approval file are prerequisites.
- The HTML example is a small escaped receipt table, not a finished business
  dashboard. Add charts, ontology, comparable normal/flagged records and
  playback built from actual receipts; retain frozen evaluation evidence.
- The demo calibration reads small offline inputs into memory. Replace with
  appropriate bounded/chunked analysis for larger data. Production security,
  authentication, distributed intake, historical mutation detection and
  resource isolation are not provided.

## Canonical source and realistic generated example

The standalone skill's authoring-only command (outside the copied app) verifies
or refreshes pinned canonical source:

```sh
python3 assets/vendor_core.py
python3 assets/vendor_core.py --repo /path/to/ELOPS --revision <reviewed-commit>
```

A refresh reads committed files, not working tree changes; repeat verification
and application tests, inspect upstream diffs, and approve new artifact versions
before serving. Copy refuses a digest divergence. The manifest records the
canonical commit and SHA-256 of each copied file; the generated app also checks
these digests and binds them to artifact approval. The upstream pinned tree has
no LICENSE/COPYING file; this copy grants no new license or redistribution rights.

Canonical modules that deliberately provide deprecated compatibility aliases
(`core.evaluation`, `core.synthetic`, `core.ingestion`, and legacy names in
`core.features` / `core.lenses`) are preserved byte-for-byte but their optional
experiment-specific aliases are not supported here. Use the documented generic
interfaces; do not import `reflex.experiments` data or models. Full canonical
Reaction graph execution, source ontology discovery modules outside core/contracts,
LLM integrations, connector runtimes and deployment are not bundled. The local
adapter restricts Reaction definitions to one Lens node with zero external
permissions; it records canonical PolicyDecision routing as a local queue.

The richer synthetic shipping example creates completed shipments by carrier
and genuinely uses the canonical `EventWindowFeatures` and `build_lens_package`
to select pooled versus carrier-specific median on a later training split,
refit, calibrate with a strict > threshold and save complete feature metadata.
Replay and BAU use the canonical `load_lens_package` and `FittedLensPackage.score`
without refitting. It is a retrospective completed-shipment review, not an
early-warning model. Run it with `--example shipping` before each CLI subcommand,
using its own separate example directory, DB and manually approved artifact:

```sh
python -m standalone_monitor --example shipping generate-demo shipping-example
python -m standalone_monitor --example shipping analysis shipping-example/training.jsonl shipping-example/holdout.jsonl shipping-example/model.json
# Only after independent artifact review and approval:
shasum -a 256 shipping-example/model.json | awk '{print $1}' > shipping-example/approved.txt
python -m standalone_monitor --example shipping replay shipping-example/state.db shipping-example/holdout.jsonl shipping-example/model.json shipping-example/approved.txt --batch 10
python -m standalone_monitor --example shipping bau shipping-example/state.db shipping-example/holdout.jsonl shipping-example/model.json shipping-example/approved.txt
python -m standalone_monitor --example shipping report shipping-example/state.db shipping-example/holdout.jsonl shipping-example/model.json shipping-example/approved.txt shipping-example/report.html
```

The test suite verifies canonical source paths and all copied modules import,
full receipt parity with offline predictions, an independently calculated
strict threshold against carrier medians, schema validation and a no-external-
permissions gate. Source and model approval are local trust controls, not
sandboxing; use trusted local Lens code and explicitly reviewed artifacts.
