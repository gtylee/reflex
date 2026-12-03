# FrontierOR practice research with REFLEX

This application runs a local, versioned research loop over the six public
practice problems. The problem catalog and synthetic record fields follow the
challenge's problem definitions: [DARP](https://frontieror-challenge.com/problems/cordeau2006),
[orienteering](https://frontieror-challenge.com/problems/fischetti1998),
[ODIMCF](https://frontieror-challenge.com/problems/barnhart2000),
[airline crew set partitioning](https://frontieror-challenge.com/problems/hoffman1993),
[stochastic capacitated facility location](https://frontieror-challenge.com/problems/bodur2017),
and [VRPDDP](https://frontieror-challenge.com/problems/nagy2015). They cover
the requested routing, network flow, scheduling, location, stochastic, and
mixed-integer formulations.

## Run

```bash
uv run python -m reflex.frontieror --list
uv run python -m reflex.frontieror --out reports/frontieror/first-pass --seed 23
uv run python -m reflex.frontieror --luna --out reports/frontieror/luna-first-pass
```

The workflow generates six isolated problem folders, writes schema-shaped
synthetic instances, executes each candidate as a fresh isolated Python
process, checks the returned solution locally, and records the review decision
and evidence. Candidate artifacts are emitted from deterministic templates;
the workflow does not edit generated algorithms by hand. All candidate code
uses Python's standard library, with no network, model call, subprocess, or
general-purpose tool access inside candidate code.

The `--luna` mode makes one bounded `gpt-6-luna` proposal call through REFLEX's
shared Codex CLI provider. That provider runs read-only in a temporary isolated
directory with shell access disabled. The prompt includes a strict JSON
strategy schema; the application independently validates every problem key,
enum value, and rationale. The model can choose only registered templates.
No model-generated code is executed. Provider failures, malformed JSON, and
schema violations are recorded as distinct abstentions/errors, with no
deterministic choice substituted for the LLM result.

The run directory contains:

- `workflow.json`: workflow, generator, evaluator, policy, limits, seed, and
  data-access versions/status.
- `candidates/<slug>/`: generated `solve.py` and its generated strategy
  library, with SHA-256 digests in the report.
- `instances/<slug>/`: the synthetic instance and solution JSON files.
- `report.json` (baseline run) or `research-report.json` (Luna run): per-case
  feasibility, objective, elapsed time, comparisons, and explicit claim boundary.
- `evidence.jsonl` and `evidence.duckdb`: REFLEX evaluation events and review
  policy decisions; baseline runs also retain evidence-linked hypotheses.
- `model-proposal.json` (Luna mode): provider and CLI metadata, prompt and
  response hashes, validated strategy choices, rationales, and candidate hash.

The local review policy records a feasible candidate and routes a failed
candidate to investigation. Evidence is tied to immutable event IDs and input,
candidate, and output hashes. Replays with the same seed reproduce instance,
candidate, and solution bytes.

## Data and limits

The challenge lists public development instances and official checkers on the
problem pages, but download requires signing in. This application does not
create an account or submit solutions. It uses clearly labelled synthetic
instances shaped from the published schemas and an independent local
feasibility gate. It does not claim official verifier parity.

The challenge's Main-track environment is 2 vCPU, 4 GB RAM, Python, open-source
dependencies, and no network ([overview](https://frontieror-challenge.com/docs)).
The local process uses at most one CPU, has a 60-second CPU limit and a 63-second
wall timeout, runs isolated Python mode, and sets `OMP_NUM_THREADS=2`. The
managed macOS host rejects address-space `rlimit` changes, so the 4 GB memory
cap is requested but not enforced in this run. The tiny instances use little
work and only standard-library code, but this first pass therefore cannot
establish the 4 GB constraint on this host. Linux hosts apply a 4 GB
address-space limit.

All six synthetic instances passed the local feasibility gate in the first
pass. Repeating seed 23 reproduced all six instance, candidate-library, and
solution hashes. Total observed candidate runtime was under 0.25 seconds for
the six cases on the local host. These are implementation and reproducibility
checks only: they do not establish performance on the challenge's larger
public instances, its official checkers, private instances, or a leaderboard.

Luna mode uses three synthetic development seeds and two disjoint synthetic
held-out seeds by default, pairs each candidate with the deterministic
strategy on the same input, and reports raw objectives plus relative
improvement by objective direction. If any development feasibility gate fails
for a method/problem, that method's held-out cases are skipped; a hard timeout
scores zero even if a solution file was written.

The recorded [Luna run report](../reports/frontieror/luna-final/research-report.json)
and [proposal audit](../reports/frontieror/luna-final/model-proposal.json) contain
one successful `gpt-6-luna` call, its CLI/model/token metadata, and prompt,
response, and candidate hashes. The proposal was schema-valid for all six
problems. All 18 development and 12 held-out candidate runs passed feasibility
and objective recomputation. Their objectives matched the paired deterministic
baseline on every case; this small first pass measured no objective improvement.
The calls and evaluations remained synthetic research only.

The strategies are intentionally compact baselines: DARP request insertion,
orienteering prize-per-extra-distance insertion, residual-capacity paths for
ODIMCF, exact-cover branch-and-bound for small SPP, facility-subset enumeration
with greedy recourse for SCFLP, and whole-request packing plus nearest-neighbor
ordering for VRPDDP. Exponential enumeration and greedy transportation are
known scale limits; no optimality guarantee is reported.
