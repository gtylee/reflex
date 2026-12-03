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
```

The workflow generates six isolated problem folders, writes schema-shaped
synthetic instances, executes each candidate as a fresh isolated Python
process, checks the returned solution locally, and records the review decision
and evidence. Candidate artifacts are emitted from deterministic templates;
the workflow does not edit generated algorithms by hand. All candidate code
uses Python's standard library, with no network, model call, subprocess, or
general-purpose tool access inside candidate code. No Ollama service is
reachable locally, so the reproducible rule-based baseline was used.

The run directory contains:

- `workflow.json`: workflow, generator, evaluator, policy, limits, seed, and
  data-access versions/status.
- `candidates/<slug>/`: generated `solve.py` and its generated strategy
  library, with SHA-256 digests in the report.
- `instances/<slug>/`: the synthetic instance and solution JSON files.
- `report.json`: per-problem feasibility, objective, elapsed time, hashes, and
  explicit claim boundary.
- `evidence.jsonl` and `evidence.duckdb`: REFLEX evaluation events, policy
  decisions, and evidence-linked hypotheses.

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

The strategies are intentionally compact baselines: DARP request insertion,
orienteering prize-per-extra-distance insertion, residual-capacity paths for
ODIMCF, exact-cover branch-and-bound for small SPP, facility-subset enumeration
with greedy recourse for SCFLP, and whole-request packing plus nearest-neighbor
ordering for VRPDDP. Exponential enumeration and greedy transportation are
known scale limits; no optimality guarantee is reported.
