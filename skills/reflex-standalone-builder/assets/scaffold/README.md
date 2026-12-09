# Local monitor scaffold (Python 3.11+)

This is a standard-library-only illustrative application, not a deployed service.
Copy this entire directory into a fresh standalone project (do not import REFLEX).
Replace the demo adapter, feature/observation logic, offline selection/calibration,
semantic manifest and presentation with a measured dataset-specific application.
The runtime is generic; it knows record identity, UTC timestamp, frozen model,
state, score and a review threshold, not temperature or any other business field.

From the project directory:

```sh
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
- Approval binds exact model bytes, runtime module and Lens module. If your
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
