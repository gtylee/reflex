# REFLEX FrontierOR practice application

Run the bounded local first pass from the repository root:

```bash
uv run python -m reflex.frontieror --out reports/frontieror/first-pass

# one real gpt-6-luna proposal; safe registered templates only
uv run python -m reflex.frontieror --luna --out reports/frontieror/luna-first-pass
```

The run generates one candidate folder per public practice problem, creates a
small deterministic synthetic instance in the published JSON schema, and runs
the generated entry point in a fresh Python subprocess. Candidate files are
generated from versioned deterministic templates and are not hand-edited after
generation. They use the Python standard library only and have no network or
tool integrations. The parent imposes a 60 second CPU and wall-clock limit per
candidate. A 4 GiB address-space cap is attempted where supported; the current
managed macOS host rejects `RLIMIT_AS`, so that cap is not enforced here.

The output contains `candidates/<slug>/solve.py` and `solver.py`,
`instances/<slug>/instance.json` and `solution.json`, `workflow.json`,
`report.json`, `evidence.jsonl`, and the REFLEX DuckDB ledger `evidence.duckdb`.
The evidence links candidate/code and instance hashes to evaluation events,
review decisions, and hypotheses. Versions are recorded in `workflow.json`.

## Scope and limits

The six problem definitions and schemas follow the public challenge pages:
`cordeau2006`, `fischetti1998`, `barnhart2000`, `hoffman1993`, `bodur2017`,
and `nagy2015`. The challenge page requires sign-in to download its public
instance JSON files and checkers. This workflow does not create an account or
submit anything, so its cases are clearly labelled synthetic and the local
checker is an independent feasibility gate, not the official verifier.

The generator is deterministic and deliberately small. It uses insertion for
DARP, prize-per-extra-distance insertion for orienteering, greedy residual
capacity paths for ODIMCF, branch-and-bound exact cover for small SPP,
facility-subset enumeration with a greedy transport allocation for SCFLP, and
whole-request packing plus nearest-neighbor ordering for VRPDDP. This is a
reproducible implementation check, not a claim of performance on the published
large cases, hidden cases, or a leaderboard.

The `--luna` mode makes one bounded call through REFLEX's shared read-only
Codex CLI provider, validates the JSON selection against the exact registered
strategy schema, then executes only the corresponding local template. Invalid
provider output is recorded as an abstention/error; it is never replaced by a
pretend LLM choice. The output records the provider, CLI/model metadata,
prompt/response/candidate hashes, rationale, and held-out outcomes. See
[`docs/frontieror.md`](../../docs/frontieror.md) for the comparison protocol.

## Candidate constraints

`solver.py` is statically checked so imports are limited to `itertools`,
`math`, `json`, `sys`, and `argparse`. Each candidate runs with Python isolated
mode, an empty Python path, no installed project imports, empty stdin, and no
network or general-purpose tool interface. Standard output is ignored. Only
the solution file is read by the evaluator. This is a process/resource bound
on the local host, not a hardened OS network namespace; the generated
allowlisted source has no networking code.

